#!/usr/bin/env bash
# deploy.sh <branch> - run from the "deploy" branch.
#
# The deploy branch starts from a single root commit (tag: deploy-root) that
# contains only this script and other static files, so the tooling is shared with the team but never lands on other branches. On every run:
#   1. the deploy branch is reset to the root commit
#   2. all files of the target branch are overlaid in a new commit
#   3. the deploy steps run on that tree
#
set -euo pipefail

# 32-char alphanumeric password without pipes that can SIGPIPE under pipefail.
gen_pass() {
  local p
  p="$(openssl rand -base64 48 | tr -dc 'A-Za-z0-9')"
  printf '%s' "${p:0:32}"
}

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY_DIR="$REPO/.deploy"
URL="https://djangogirls-sse.miramorphosis.com/en/"
SERVICE="djangogirls"
DEPLOY_BRANCH="deploy"
ROOT_TAG="deploy-root"

TARGET="${1:?usage: ./deploy.sh <branch-to-deploy>}"
cd "$REPO"

if [ "$(git branch --show-current)" != "$DEPLOY_BRANCH" ]; then
  echo "error: run this script from the '$DEPLOY_BRANCH' branch" >&2
  exit 1
fi

# Only the secrets file is git-excluded. The rest of .deploy/ (nginx conf,
# requirements-deploy.txt, nginx-gzip.conf) is tracked in the deploy root commit.
grep -qxF '.deploy/postgres_secrets.txt' .git/info/exclude 2>/dev/null || echo '.deploy/postgres_secrets.txt' >> .git/info/exclude

# Ensure the virtualenv exists and is active before any git hook can run.
if [ ! -f .venv/bin/activate ]; then
  uv venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate

# .venv may contain root-owned files (e.g. benchmark deps installed via sudo
# by benchmark/run_bench.sh); hand them back so uv can modify/remove them.
if [ -n "$(find .venv ! -user "$(id -un)" -print -quit 2>/dev/null)" ]; then
  echo "==> fixing ownership of root-owned files in .venv"
  sudo chown -R "$(id -un):$(id -gn)" .venv
fi

command -v pre-commit >/dev/null 2>&1 || uv pip install pre-commit

git fetch origin

# Park a local untracked uv.lock before overlaying the target tree.
if [ -f uv.lock ] && ! git ls-files --error-unmatch uv.lock >/dev/null 2>&1; then
  mv uv.lock uv.lock.local.bak
  echo "==> parked local uv.lock"
fi

# 1. Back to the root commit (deploy.sh + the tracked .deploy assets).
git reset --hard "$ROOT_TAG"

# 2. Overlay all files of the target branch into the index and commit.
# No "git add -A": untracked/ignored files (.environment, .venv, secrets)
# must never enter the deploy branch. The tracked .deploy assets from the
# root commit stay in the index across the reset and the overlay.
git checkout "origin/$TARGET" -- .
git commit -m "deploy $TARGET from $(git rev-parse --short "origin/$TARGET")" \
  || echo "==> nothing new to commit"

# Restore the parked uv.lock if the target branch does not track one.
if ! git ls-files --error-unmatch uv.lock >/dev/null 2>&1 && [ -f uv.lock.local.bak ]; then
  mv uv.lock.local.bak uv.lock
  echo "==> restored local uv.lock"
fi

echo "==> deploying $TARGET on branch $DEPLOY_BRANCH"

# Deploy assets live in .deploy/ and are tracked in the deploy root commit.
# If one is missing (fresh checkout), generate it here; commit it into the
# root with: git add .deploy && git commit --amend --no-edit && git tag -f deploy-root HEAD
mkdir -p "$DEPLOY_DIR"
if [ ! -f "$DEPLOY_DIR/requirements-deploy.txt" ]; then
cat > "$DEPLOY_DIR/requirements-deploy.txt" <<'EOF'
gunicorn==23.0.0
EOF
fi
if [ ! -f "$DEPLOY_DIR/nginx-djangogirls.conf" ]; then
cat > "$DEPLOY_DIR/nginx-djangogirls.conf" <<'EOF'
# Managed by deploy.sh. Copy to /etc/nginx/sites-available/djangogirls and symlink into sites-enabled.
server {
    listen 8080;
    server_name _;

    location = /favicon.ico {
        alias /home/maria/djangogirls_SSE/staticfiles/img/favicon.ico;
        access_log off;
    }

    location /static/ {
        alias /home/maria/djangogirls_SSE/staticfiles/;
    }

    location /uploads/ {
        alias /home/maria/djangogirls_SSE/uploads/;
    }

    # Tooling files are never served over HTTP.
    location ~ ^/(deploy\.sh|\.deploy(/|$)) {
        return 404;
    }

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-Proto https;
    }
}
EOF
fi
if [ ! -f "$DEPLOY_DIR/nginx-gzip.conf" ]; then
cat > "$DEPLOY_DIR/nginx-gzip.conf" <<'EOF'
gzip on;
gzip_vary on;
gzip_min_length 256;
gzip_proxied any;
gzip_comp_level 6;
gzip_types text/css application/javascript application/json image/svg+xml application/xml text/plain;
EOF
fi

# Ensure gzip lives in the http context (via conf.d, which nginx.conf includes).
# Skip if the running config already has it, otherwise nginx -t fails on duplicates.
NGINX_T="$(sudo nginx -T 2>&1 || true)"
if ! grep -q 'gzip on;' <<<"$NGINX_T"; then
  sudo cp "$DEPLOY_DIR/nginx-gzip.conf" /etc/nginx/conf.d/00-gzip-deploy.conf
fi

# Install nginx site config, validate, reload.
sudo cp "$DEPLOY_DIR/nginx-djangogirls.conf" /etc/nginx/sites-available/djangogirls
sudo ln -sf /etc/nginx/sites-available/djangogirls /etc/nginx/sites-enabled/djangogirls
sudo nginx -t
sudo systemctl enable nginx >/dev/null 2>&1 || true
sudo systemctl restart nginx
echo "==> nginx installato e riavviato"

# Bootstrap secrets: create .environment from the repo template if missing.
ENV_FILE="$REPO/.environment"
if [ ! -f "$ENV_FILE" ]; then
  cp .environment-example "$ENV_FILE"
  SECRET="$(openssl rand -hex 32)"
  PG_PASS="$(gen_pass)"
  sed -i \
    -e 's/^export DJANGO_DEBUG=.*/export DJANGO_DEBUG="FALSE"/' \
    -e 's/^export POSTGRES_USER=.*/export POSTGRES_USER="djangogirls"/' \
    -e "s/^export POSTGRES_PASSWORD=.*/export POSTGRES_PASSWORD=\"$PG_PASS\"/" \
    "$ENV_FILE"
  printf 'export DJANGO_SECRET_KEY="%s"\n' "$SECRET" >> "$ENV_FILE"
  echo "==> created $ENV_FILE with generated secrets"
fi
chmod 600 "$ENV_FILE"

# Export secrets for every manage.py call below.
set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

# Parse the values, then fill any hole: an existing .environment may have empty fields.
get_env() { sed -n "s/^export $1=\"\(.*\)\"/\1/p" "$ENV_FILE"; }
set_env() { # key value: create or update the export line in .environment
  if grep -q "^export $1=" "$ENV_FILE"; then
    sed -i "s|^export $1=.*|export $1=\"$2\"|" "$ENV_FILE"
  else
    printf 'export %s="%s"\n' "$1" "$2" >> "$ENV_FILE"
  fi
}

PG_USER="$(get_env POSTGRES_USER)"; PG_USER="${PG_USER:-djangogirls}"
PG_PASS="$(get_env POSTGRES_PASSWORD)"
[ -n "$PG_PASS" ] || PG_PASS="$(gen_pass)"
PG_DB="$(get_env POSTGRES_DB)"; PG_DB="${PG_DB:-djangogirls}"
SECRET_KEY="$(get_env DJANGO_SECRET_KEY)"
[ -n "$SECRET_KEY" ] || SECRET_KEY="$(openssl rand -hex 32)"

set_env POSTGRES_USER "$PG_USER"
set_env POSTGRES_PASSWORD "$PG_PASS"
set_env POSTGRES_DB "$PG_DB"
set_env DJANGO_SECRET_KEY "$SECRET_KEY"
set_env DJANGO_DEBUG "FALSE"

# Re-export so manage.py sees the fixed values too.
set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

# Persist DB credentials outside git reach: only this file is git-excluded
# (see .git/info/exclude) and chmod 600.
SECRETS_FILE="$DEPLOY_DIR/postgres_secrets.txt"
umask 077
printf 'POSTGRES_USER="%s"\nPOSTGRES_PASSWORD="%s"\nPOSTGRES_DB="%s"\n' \
  "$PG_USER" "$PG_PASS" "$PG_DB" > "$SECRETS_FILE"
chmod 600 "$SECRETS_FILE"
echo "==> DB credentials saved to $SECRETS_FILE (chmod 600, git-excluded)"

# Ensure PostgreSQL is running and the role/database exist (idempotent).
sudo systemctl enable postgresql >/dev/null 2>&1 || true
sudo systemctl start postgresql
if [ "$(sudo -u postgres psql -tAc "SELECT 1 FROM pg_roles WHERE rolname='$PG_USER'")" != "1" ]; then
  sudo -u postgres psql -c "CREATE USER \"$PG_USER\" WITH PASSWORD '$PG_PASS';"
fi
if [ "$(sudo -u postgres psql -tAc "SELECT 1 FROM pg_database WHERE datname='$PG_DB'")" != "1" ]; then
  sudo -u postgres psql -c "CREATE DATABASE \"$PG_DB\" OWNER \"$PG_USER\";"
fi
sudo -u postgres psql -c "GRANT ALL PRIVILEGES ON DATABASE \"$PG_DB\" TO \"$PG_USER\";"
echo "==> postgres pronto (user=$PG_USER db=$PG_DB)"

# Make sure the systemd unit loads .environment for gunicorn.
UNIT=/etc/systemd/system/djangogirls.service
if ! sudo grep -q 'EnvironmentFile' "$UNIT"; then
  sudo sed -i "\|^\[Service\]|a EnvironmentFile=$ENV_FILE" "$UNIT"
  sudo systemctl daemon-reload
fi

# Python deps: exact sync with requirements.txt, then deploy extras (gunicorn).
echo "==> sync dipendenze python"
uv pip sync requirements.txt
uv pip install -r "$DEPLOY_DIR/requirements-deploy.txt"

# Front-end build, static files, migrations.
echo "==> build front-end e collectstatic"
npm install
npm run build
./manage.py collectstatic --noinput
# Generate any missing migrations (no-op when models are in sync), then apply.
# Generated files stay untracked in the deploy worktree; commit them on the
# content branch (upstream/sonarqube) to make them permanent.
echo "==> makemigrations"
./manage.py makemigrations
echo "==> migrate"
./manage.py migrate

# Sample data (idempotent: loaddata works by primary key).
echo "==> sample data"
./manage.py loaddata sample_db.json || echo "==> sample data non caricato (forse gia' presente)"

# Admin user, created once; credentials go to the secrets file.
ADMIN_USER="$(get_env ADMIN_USER)"; ADMIN_USER="${ADMIN_USER:-admin}"
ADMIN_EMAIL="$(get_env DEFAULT_FROM_EMAIL)"; ADMIN_EMAIL="${ADMIN_EMAIL:-hello@djangogirls.org}"
# The custom user model has no "username" field (USERNAME_FIELD is email): check by email.
if ! ./manage.py shell -c "from django.contrib.auth import get_user_model as g; import sys; sys.exit(0 if g().objects.filter(email='$ADMIN_EMAIL').exists() else 1)"; then
  ADMIN_PASS="$(gen_pass)"
  DJANGO_SUPERUSER_USERNAME="$ADMIN_USER" \
  DJANGO_SUPERUSER_EMAIL="$ADMIN_EMAIL" \
  DJANGO_SUPERUSER_PASSWORD="$ADMIN_PASS" \
    ./manage.py createsuperuser --noinput
  printf 'ADMIN_USER="%s"\nADMIN_PASSWORD="%s"\n' "$ADMIN_USER" "$ADMIN_PASS" >> "$SECRETS_FILE"
  echo "==> admin creato: $ADMIN_USER (credenziali in $SECRETS_FILE)"
fi

# Restart the app service.
echo "==> restart $SERVICE"
sudo systemctl restart "$SERVICE"

# Health checks: gunicorn needs a moment after restart, so retry the HTTP check.
echo "==> checks:"
systemctl is-active "$SERVICE"
code=""
for _ in $(seq 1 30); do
  code="$(curl -s -o /dev/null -w '%{http_code}' "$URL")"
  [ "$code" = "200" ] && break
  sleep 2
done
echo "HTTP $code"
echo "==> done: $DEPLOY_BRANCH at $(git log --oneline -1)"
