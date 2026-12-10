#!/usr/bin/env bash
# run_bench.sh -- run the event-card pyperf benchmark (bench_event_cards.py).
#
# Works both on dev environment (hermetic sqlite, no .environment) and on the
# deploy server (production postgres via .environment, BENCH_USE_REAL_DB=1).
#
# Quick start on the deploy server:
#   INSTALL_DEPS=1 ./benchmark/run_bench.sh          # strict run, real postgres
#
# On dev:
#   ./benchmark/run_bench.sh --rigorous              # strict run, sqlite memory
#
# All knobs are environment variables (defaults shown):
#   MACHINE       label for the output file        (default: hostname)
#   PROCESSES     pyperf -p worker processes       (default: 20; --rigorous doubles the pyperf default)
#   VALUES        pyperf -n values per process     (default: 5)
#   WARMUPS       pyperf -w warmup values          (default: 2)
#   MIN_TIME      pyperf --min-time seconds        (default: 0.3; raise on slow/noisy machines)
#   CPUS          taskset -c cpu list              (default: 2-7; set e.g. 0-15 on dev)
#   NICE_LEVEL    nice -n level                    (default: -10; negative needs root: the script
#                                                  re-execs with `sudo -E` if sudo is granted,
#                                                  otherwise falls back to 0 with a warning)
#   USE_REAL_DB   BENCH_USE_REAL_DB for the script (default: 0 dev / set 1 on server)
#   ENV_FILE      env file with prod secrets       (default: $LIVE_CHECKOUT/.environment, sourced only if USE_REAL_DB=1)
#   LIVE_CHECKOUT path of the live deploy checkout  (default: /home/maria/djangogirls_SSE)
#   INSTALL_DEPS  0 = nothing (default); add = ONLY add benchmark/requirements-bench.txt to the
#                 existing .venv (additive, safe on the live checkout -- re-run after every deploy,
#                 because deploy.sh's `uv pip sync requirements.txt` removes pyperf);
#                 1 = full venv build with requirements.txt too (refused on the live 'deploy'
#                 branch checkout -- use a worktree of origin/benchmark for that)
#   UV            absolute path to uv if it is not on PATH (sudo's secure_path drops ~/.local/bin)
#   RESULTS_DIR   where JSON results go            (default: benchmark/results, gitignored)
#   DRY_RUN       1 = print the command, run nothing
#
# Extra args are passed to pyperf, e.g.: ./benchmark/run_bench.sh --rigorous -v
# After the run, `pyperf check` (stability gate) and `pyperf stats` run automatically.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"
cd "$REPO_ROOT"

MACHINE="${MACHINE:-$(hostname)}"
PROCESSES="${PROCESSES:-20}"
VALUES="${VALUES:-5}"
WARMUPS="${WARMUPS:-2}"
MIN_TIME="${MIN_TIME:-0.3}"
CPUS="${CPUS:-2-7}"
NICE_LEVEL="${NICE_LEVEL:--10}"
USE_REAL_DB="${USE_REAL_DB:-0}"
LIVE_CHECKOUT="${LIVE_CHECKOUT:-/home/maria/djangogirls_SSE}"
ENV_FILE="${ENV_FILE:-$LIVE_CHECKOUT/.environment}"
INSTALL_DEPS="${INSTALL_DEPS:-0}"
RESULTS_DIR="${RESULTS_DIR:-benchmark/results}"
DRY_RUN="${DRY_RUN:-0}"

if [[ "${1:-}" == "--help" || "${1:-}" == "-h" ]]; then
    sed -n '2,30p' "$0" | sed 's/^# \{0,1\}//'
    exit 0
fi

# uv usually lives in ~/.local/bin, which sudo's secure_path drops for root:
# resolve it explicitly (SUDO_USER's home when re-execed via sudo), else fall back to venv+pip
UV_BIN="${UV:-}"
if [[ -z "$UV_BIN" ]]; then
    if command -v uv >/dev/null 2>&1; then
        UV_BIN="$(command -v uv)"
    elif [[ -n "${SUDO_USER:-}" && -x "/home/$SUDO_USER/.local/bin/uv" ]]; then
        UV_BIN="/home/$SUDO_USER/.local/bin/uv"
    elif [[ -x "$HOME/.local/bin/uv" ]]; then
        UV_BIN="$HOME/.local/bin/uv"
    fi
fi

if [[ "$INSTALL_DEPS" == "add" ]]; then
    echo "==> adding benchmark/requirements-bench.txt to the existing .venv (additive: nothing removed)"
    if [[ "$DRY_RUN" == "1" ]]; then
        echo "(dry run -- install skipped)"
    elif [[ -n "$UV_BIN" ]]; then
        "$UV_BIN" pip install -r benchmark/requirements-bench.txt
    else
        echo "(uv not found; falling back to pip -- set UV=/path/to/uv to override)" >&2
        .venv/bin/python -m pip install -r benchmark/requirements-bench.txt
    fi
elif [[ "$INSTALL_DEPS" == "1" ]]; then
    branch="$(git branch --show-current 2>/dev/null || true)"
    if [[ "$branch" == "deploy" ]]; then
        echo "error: refusing to rebuild .venv in the live deploy checkout (branch 'deploy')." >&2
        echo "use INSTALL_DEPS=add to only add the bench deps, or a worktree: git worktree add /home/maria/djangogirls-bench origin/benchmark" >&2
        exit 1
    fi
    echo "==> creating .venv and installing requirements.txt + benchmark/requirements-bench.txt"
    if [[ "$DRY_RUN" == "1" ]]; then
        echo "(dry run -- install skipped)"
    elif [[ -n "$UV_BIN" ]]; then
        "$UV_BIN" venv .venv
        "$UV_BIN" pip install -r requirements.txt -r benchmark/requirements-bench.txt
    else
        echo "(uv not found; falling back to python -m venv + pip -- set UV=/path/to/uv to override)" >&2
        python3 -m venv .venv
        .venv/bin/python -m pip install -r requirements.txt -r benchmark/requirements-bench.txt
    fi
fi

# Installing as root (sudo) leaves root-owned files in .venv, which breaks
# deploy.sh's `uv pip sync` on the live checkout: give the venv back to the
# invoking user.
if [[ "$EUID" -eq 0 && -n "${SUDO_USER:-}" ]]; then
    chown -R "$SUDO_USER:$(id -gn "$SUDO_USER")" .venv
fi

if [[ ! -x .venv/bin/python ]]; then
    echo "error: .venv/bin/python not found -- run with INSTALL_DEPS=1 first" >&2
    exit 1
fi

if [[ "$USE_REAL_DB" == "1" ]]; then
    if [[ ! -f "$ENV_FILE" ]]; then
        echo "error: USE_REAL_DB=1 but ENV_FILE=$ENV_FILE not found (set ENV_FILE or LIVE_CHECKOUT)" >&2
        exit 1
    fi
    echo "==> sourcing prod environment from $ENV_FILE"
    set -a; source "$ENV_FILE"; set +a
fi

# negative nice levels need root/CAP_SYS_NICE: re-exec with sudo if granted, else degrade to 0
if [[ "$NICE_LEVEL" != "0" ]]; then
    if [[ "$EUID" -eq 0 ]]; then
        : # already root
    elif sudo -n true 2>/dev/null; then
        echo "==> re-executing with sudo to honor NICE_LEVEL=$NICE_LEVEL"
        # INSTALL_DEPS=0: the venv was already built by the invoking user; don't rebuild it as root
        exec sudo -E INSTALL_DEPS=0 "$0" "$@"
    else
        echo "warning: sudo not granted; falling back to NICE_LEVEL=0 (run with sudo for max priority)" >&2
        NICE_LEVEL=0
    fi
fi

mkdir -p "$RESULTS_DIR"
OUT="$RESULTS_DIR/${MACHINE}-$(date +%Y%m%d-%H%M%S).json"

CMD=(nice -n "$NICE_LEVEL" taskset -c "$CPUS" env BENCH_USE_REAL_DB="$USE_REAL_DB"
     .venv/bin/python benchmark/bench_event_cards.py
     -p "$PROCESSES" -n "$VALUES" -w "$WARMUPS" --min-time "$MIN_TIME"
     -o "$OUT" "$@")

echo "==> ${CMD[*]}"
if [[ "$DRY_RUN" == "1" ]]; then
    echo "(dry run -- nothing executed)"
    exit 0
fi

"${CMD[@]}"

echo "==> results: $OUT"
.venv/bin/python -m pyperf check "$OUT" || echo "WARNING: pyperf check flagged instability -- rerun with more -n/-p in a quieter window"
.venv/bin/python -m pyperf stats "$OUT"
