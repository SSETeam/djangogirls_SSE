"""Django settings for the pyperf benchmarks in benchmark/.

Hermetic by default: in-memory sqlite, locmem cache and a scratch MEDIA_ROOT
created on the SAME filesystem as the real uploads/ (never /tmp when it is
tmpfs, or disk timings would be fiction).

On the deploy server you can opt into the production postgres instead of
sqlite by running the benchmark with BENCH_USE_REAL_DB=1 after sourcing
.deploy secrets (.environment). The benchmark only ever touches rows whose
source name belongs to the benchmark itself.

Environment knobs:
    BENCH_USE_REAL_DB=1   keep the DATABASES from djangogirls.settings (postgres)
    BENCH_MEDIA_ROOT=...  use this scratch dir instead of an auto-created one
"""

import atexit
import os
import shutil
import tempfile

from djangogirls.settings import *
from djangogirls.settings import MEDIA_ROOT as _PROD_MEDIA_ROOT

DEBUG = False
SECRET_KEY = "benchmark-only-not-a-secret"

USE_REAL_DB = os.environ.get("BENCH_USE_REAL_DB", "0") == "1"

if not USE_REAL_DB:
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}

    class _NoMigrations(dict):
        """Same trick as pytest-django --nomigrations: build tables from models."""

        def __contains__(self, item):
            return True

        def __getitem__(self, item):
            return None

    MIGRATION_MODULES = _NoMigrations()

CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}

if os.environ.get("BENCH_MEDIA_ROOT"):
    MEDIA_ROOT = os.environ["BENCH_MEDIA_ROOT"]
else:
    # Same filesystem as the real uploads/ dir so file I/O is representative.
    MEDIA_ROOT = tempfile.mkdtemp(prefix=".bench-media-", dir=os.path.dirname(_PROD_MEDIA_ROOT))
    # each pyperf worker process imports this module and gets its own dir
    atexit.register(shutil.rmtree, MEDIA_ROOT, True)
MEDIA_URL = "/uploads/"

THUMBNAIL_DEBUG = False
