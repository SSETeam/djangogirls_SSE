#!/usr/bin/env python3
"""pyperf microbenchmark: raw event-card photo vs easy-thumbnails 356x210 crop.

Context: templates/includes/_event.html renders cards for /en/events with
    style="background-image: url({{ event.photo.url }})"
and we want to know the server-side cost of switching to
    {% thumbnail event.photo "356x210" crop as im %} ... {{ im.url }} ...
    (easy-thumbnails 2.8.5: no {% endthumbnail %}, the tag is a simple tag)

Measured scenarios (server-side CPU time inside the Django process, via pyperf):
    raw_url          event.photo.url
                     what the current template costs the app per card
    raw_read_bytes   read the full original JPEG from storage
                     what the app process pays per request when IT serves the
                     media file (DEBUG=True dev server, djangogirls/urls.py
                     static() view). In production nginx serves /uploads/
                     directly (.deploy/nginx-djangogirls.conf), so this cost
                     leaves the app process and becomes pure bandwidth.
    card_raw         render includes/_event.html for one event (current template)
    thumb_warm       get_thumbnailer(photo).get_thumbnail({'size': (356, 210), 'crop': True})
                     with the thumbnail already generated (cached-hit path:
                     DB lookup + storage.exists + url)
    card_thumb_warm  render the {% thumbnail %} card variant with warm cache
    thumb_cold       same get_thumbnail call with the thumbnail cache cleared
                     before EVERY iteration (untimed cleanup) = first-hit cost:
                     PIL decode of the 3091x2048 original + scale_and_crop +
                     JPEG encode + write to storage + DB rows

Run from the repo root with the project venv. Install the pinned benchmark
dependencies first (pyperf) -- after every deploy, because deploy.sh's
`uv pip sync requirements.txt` removes anything not in requirements.txt:

    .venv/bin/pip install -r benchmark/requirements-bench.txt

    # quick smoke run on dev environment (hermetic sqlite, scratch media)
    .venv/bin/python benchmark/bench_event_cards.py --fast -o benchmark/results/dev.json

    # serious run: more values/processes for tighter stats
    .venv/bin/python benchmark/bench_event_cards.py --rigorous -o benchmark/results/$(hostname).json

    # on the deployment server: use the production Postgres and run while idle
    set -a; source .environment; set +a
    BENCH_USE_REAL_DB=1 nice -n -10 taskset -c 2-3 \
        .venv/bin/python benchmark/bench_event_cards.py --rigorous -o benchmark/results/server.json

    # inspect / compare (pyperf matches benchmarks by name)
    .venv/bin/python -m pyperf show benchmark/results/dev.json
    .venv/bin/python -m pyperf compare_to benchmark/results/run1.json benchmark/results/run2.json
    .venv/bin/python -m pyperf check benchmark/results/dev.json   # variance sanity check

Environment knobs (see benchmark/bench_settings.py):
    BENCH_IMAGE        source JPEG (default: benchmark/test.jpg)
    BENCH_MEDIA_ROOT   scratch media dir (default: temp dir next to uploads/)
    BENCH_USE_REAL_DB  1 = benchmark against the production Postgres server

pyperf re-executes this script in worker processes, so all setup happens in
main(); each worker gets a fresh in-memory SQLite DB and scratch media dir.
"""

import atexit
import os
import shutil
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "benchmark.bench_settings")

import django

django.setup()

import pyperf
from django.conf import settings
from django.core.management import call_command
from django.template import engines
from django.template.loader import render_to_string
from easy_thumbnails.files import get_thumbnailer
from easy_thumbnails.models import Source

from core.models import Event

# default: the image vendored next to this script; override with BENCH_IMAGE.
# resolved against the script dir, not the CWD, because pyperf re-executes
# this file in worker processes with an arbitrary working directory
SRC_IMAGE = Path(os.environ.get("BENCH_IMAGE", Path(__file__).resolve().parent / "test.jpg"))
# exactly what {% thumbnail event.photo "356x210" crop %} resolves to
THUMB_OPTIONS = {"size": (356, 210), "crop": True}
USE_REAL_DB = os.environ.get("BENCH_USE_REAL_DB", "0") == "1"

THUMB_CARD_TEMPLATE = (
    "{% load thumbnail %}{% thumbnail event.photo '356x210' crop as im %}style=\"background-image: url({{ im.url }})\""
)

event: Event
raw_bytes = 0
thumb_bytes = 0
_thumb_card_tpl = None


def setup():
    """Runs in every pyperf worker process: fresh DB, scratch media, one Event."""
    global event, raw_bytes, thumb_bytes  # noqa: PLW0603
    if not SRC_IMAGE.is_file():
        raise SystemExit(f"benchmark image not found: {SRC_IMAGE} (set BENCH_IMAGE to override)")
    if not USE_REAL_DB:
        call_command("migrate", run_syncdb=True, verbosity=0)
    dest_dir = Path(settings.MEDIA_ROOT) / "event" / "cities"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / SRC_IMAGE.name
    shutil.copy(SRC_IMAGE, dest)
    raw_bytes = dest.stat().st_size
    event = Event.objects.create(
        email="bench@djangogirls.org",
        city="Bench",
        name="Bench Event",
        country="Benchland",
        date="2080-01-01",
        page_url="bench-event",
        is_page_live=True,
        photo=f"event/cities/{SRC_IMAGE.name}",
    )
    # generate once so the warm scenarios have a cache hit and we can report sizes
    thumb = get_thumbnailer(event.photo).get_thumbnail(THUMB_OPTIONS)
    thumb_bytes = thumb.size
    atexit.register(_cleanup_bench_data)


def _cleanup_bench_data():
    """Remove the benchmark's own DB rows at exit.

    Scoped to the benchmark's source name and page_url, so it is safe to run
    against the production database (BENCH_USE_REAL_DB=1).
    """
    ev = globals().get("event")
    if ev is None:
        return
    Source.objects.filter(name=ev.photo.name).delete()
    Event.objects.filter(page_url="bench-event").delete()


def clear_thumbnail():
    """Untimed per-iteration reset for the cold scenario.

    Scoped to the benchmark's own source name, so it is safe to run against
    the production database: deleting the Source row cascades to its
    Thumbnail rows, and only files other than the source image are removed.
    """
    Source.objects.filter(name=event.photo.name).delete()
    keep = (Path(settings.MEDIA_ROOT) / event.photo.name).resolve()
    for path in Path(settings.MEDIA_ROOT).rglob("*"):
        if path.is_file() and path.resolve() != keep:
            path.unlink()


def raw_url():
    # not a no-op: FieldFile.url is a property that calls storage.url(name)
    return event.photo.url


def read_raw_bytes():
    event.photo.open()
    event.photo.read()
    event.photo.close()


def render_card_raw():
    return render_to_string("includes/_event.html", {"event": event})


def get_thumb():
    return get_thumbnailer(event.photo).get_thumbnail(THUMB_OPTIONS)


def render_card_thumb():
    global _thumb_card_tpl  # noqa: PLW0603
    if _thumb_card_tpl is None:
        _thumb_card_tpl = engines["django"].from_string(THUMB_CARD_TEMPLATE)
    return _thumb_card_tpl.render({"event": event})


def time_thumb_cold(loops):
    total = 0.0
    for _ in range(loops):
        clear_thumbnail()  # untimed
        t0 = time.perf_counter()
        get_thumbnailer(event.photo).get_thumbnail(THUMB_OPTIONS)
        total += time.perf_counter() - t0
    return total


def main():
    setup()
    runner = pyperf.Runner()
    meta = {
        "image": SRC_IMAGE.name,
        "raw_bytes": raw_bytes,
        "thumb_bytes": thumb_bytes,
        "thumb_options": str(THUMB_OPTIONS),
        "db": "postgres" if USE_REAL_DB else "sqlite-memory",
    }
    # bench_func lets pyperf run its own timing loop over a plain callable;
    # bench_time_func is only needed for thumb_cold, which requires an untimed
    # cache reset before every timed iteration. Cold runs last.
    runner.bench_func("raw_url", raw_url, metadata=meta)
    runner.bench_func("raw_read_bytes", read_raw_bytes, metadata=meta)
    runner.bench_func("card_raw", render_card_raw, metadata=meta)
    runner.bench_func("thumb_warm", get_thumb, metadata=meta)
    runner.bench_func("card_thumb_warm", render_card_thumb, metadata=meta)
    runner.bench_time_func("thumb_cold", time_thumb_cold, metadata=meta)
    print(f"source={raw_bytes} B, thumbnail={thumb_bytes} B ({raw_bytes / max(thumb_bytes, 1):.1f}x smaller)")


if __name__ == "__main__":
    main()
