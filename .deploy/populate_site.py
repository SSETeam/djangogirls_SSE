#!/usr/bin/env python3
"""
populate_site.py - deploy-branch tooling (lives in the deploy root commit).

Populates the site database with synthetic data that mirrors the *current
public state of djangogirls.org* 1:1 in its headline counters:

    2654 volunteers, 1233 events, 620 cities in 111 countries,
    26866 attendees, 15 upcoming events, $770 of $2500 pledged (30%).

Event photos are generated locally as 3091x2048 JPEGs (the resolution of the
production event photos), but like production they are SHARED: a pool of
~420 unique covers under uploads/event/cities/ plus ~30 stock covers under
uploads/stock_pictures/ are reused across all events (production assigns
random stock covers to most events via Event.set_random_cover). The number of
distinct photo files is computed at runtime so that the request count of
/en/events/ is mathematically equal to the official site's (468 by default,
see --target-requests); 1200+ would be fetched if every event had its own
file. Each photo is grain-calibrated to ~590 KB on average, so the page size
(~269 MB on the official /en/events/) matches as well.

All targets (homepage counters and per-page request counts for /en/, /en/events/,
/en/story/, /en/jobs/, /en/events/map/) are fetched LIVE from the official site
at runtime (--live, on by default) via a polite same-origin-only fetcher with a
hard request budget and rate limiting (--max-fetch-requests, --min-delay), so
the live site is never overloaded. --no-live falls back to embedded constants.

Generated images are cached in MEDIA_ROOT: --flush wipes only the database, and
existing valid JPEGs are reused instead of re-rendered (fast re-runs on slow
machines). Use --flush --purge-media to force full image regeneration.

This script deliberately does NOT copy production content: photos, organizer
accounts and other personal data are generated placeholders, never scraped
from the live site. For a true 1:1 copy of production *content* (real photos,
real organizer records), restore an authorized database dump and media
backup instead (see core/management/commands/backup_postgres_to_s3.py).

Usage on the hosting machine (after deploy.sh has overlaid a content branch
onto the deploy branch, so the full app tree is present):

    .venv/bin/python .deploy/populate_site.py --flush

Local deploy (any branch with the full app tree; the file is only tracked on
the deploy branch, so copy it over first: git checkout deploy -- .deploy):

    .venv/bin/python .deploy/populate_site.py --local --flush

--local targets a local SQLite database at <repo>/db.sqlite3 (unless
DATABASE_URL is already exported), applies pending migrations, and defaults
to --no-live (embedded targets instead of fetching djangogirls.org).

The script bootstraps Django itself (loads .environment, django.setup()), so
it runs standalone, no manage.py needed. All counts are CLI-overridable.
"""

import argparse
import colorsys
import os
import random
import re
import shutil
import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import date, timedelta

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "djangogirls.settings")

# --local must be known before django.setup(): settings read DATABASE_URL at
# import time. Pre-parse just this flag; the full parser runs in main().
_pre_parser = argparse.ArgumentParser(add_help=False)
_pre_parser.add_argument("--local", action="store_true")
if _pre_parser.parse_known_args()[0].local:
    # setdefault: an explicitly exported DATABASE_URL still wins. load_dotenv
    # below does not override existing vars, so --local also wins over a
    # DATABASE_URL line in .environment.
    os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(REPO_ROOT, "db.sqlite3"))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(os.path.join(REPO_ROOT, ".environment"))

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.auth.models import Group  # noqa: E402
from django.contrib.staticfiles import finders  # noqa: E402
from django.core.management import call_command  # noqa: E402
from django.db import transaction  # noqa: E402
from django.test import Client  # noqa: E402
from django.db.models import Count, Sum  # noqa: E402
from django.template.loader import render_to_string  # noqa: E402
from django.utils import timezone  # noqa: E402
from django.utils.text import slugify  # noqa: E402
from django_countries import countries as ALL_COUNTRIES  # noqa: E402

# The internal test client must render real pages even in production mode:
# with DEBUG=False, SecurityMiddleware would 301 every request to https and
# the resource counters would see bare redirect pages.
settings.SECURE_SSL_REDIRECT = False

from applications.models import Answer, Application, ApplicationAuditLog, Form, Question, Score  # noqa: E402
from applications.questions import DEFAULT_QUESTIONS  # noqa: E402
from coach.models import Coach  # noqa: E402
from core.default_eventpage_content import get_default_menu  # noqa: E402
from core.models import Event, EventPageContent, EventPageMenu, User  # noqa: E402
from globalpartners.models import GlobalPartner  # noqa: E402
from jobboard.models import Job  # noqa: E402
from organize.constants import ACCEPTED, DEPLOYED, IN_REVIEW, NEW  # noqa: E402
from organize.models import EventApplication  # noqa: E402
from patreonmanager.models import FundraisingStatus, Patron, Payment  # noqa: E402
from pictures.models import StockPicture  # noqa: E402
from sponsor.models import Donor, Sponsor  # noqa: E402
from story.models import Story  # noqa: E402

# Snapshot of the public counters on https://djangogirls.org/ (homepage),
# taken when this script was written. Any of them can be overridden via CLI.
TARGETS = {
    "organizers": 2654,  # "an army of N volunteers"
    "events": 1233,  # "organized N events"
    "cities": 620,  # "N cities"
    "countries": 111,  # "in N countries"
    "attendees": 26866,  # "A total of N incredible women attended"
    "upcoming": 15,  # "Show all N upcoming events"
    "amount_raised": 770,  # "$770 of $2500 monthly goal pledged" -> 30%
    "patrons": 31,  # number_of_patrons shown in admin
}

EVENT_PHOTO_SIZE = (3091, 2048)  # production event photo resolution, px
FIRST_EVENT_DATE = date(2014, 7, 21)  # Django Girls Berlin, the first event
PHOTO_QUALITY = 85
FLICKR_LINK = "https://www.flickr.com/photos/djangogirls/"

# Photo distribution measured on https://djangogirls.org/en/events/:
# 1227 event cards reference only ~450 distinct upload files, because most
# events share a random stock cover. The script computes the exact number of
# distinct photo files needed so the page's total request count matches
# --target-requests (default: the 468 measured on the official /en/events/).
STOCK_POOL_SIZE = 30  # distinct stock_pictures/ covers (share of the pool)
TARGET_PAGE = "/en/events/"
# Pages whose request counts are matched dynamically (fetched from the live
# site with --live; the constants below are the offline fallbacks, measured on
# https://djangogirls.org at the time of writing).
TARGET_PAGES = {
    "home": "/en/",
    "events": "/en/events/",
    "story": "/en/story/",
    "jobs": "/en/jobs/",
    "map": "/en/events/map/",
}
OFFICIAL_EVENTS_REQUESTS = 468  # /en/events/
OFFICIAL_HOME_REQUESTS = 42  # /en/ (1 doc + 10 html assets + 10 css-internal + 21 uploads)
OFFICIAL_STORY_UPLOADS = 113  # distinct /uploads/stories/ on /en/story/
# Homepage nav slugs that are not event pages (used to find an event page sample):
STATIC_SLUGS = {
    "donate", "contact", "contribute", "events", "story", "jobs", "organize", "coc", "faq",
    "newsletter", "foundation", "governing-document", "terms-conditions", "privacy-cookies",
    "resources", "2015", "2016-2017", "apply", "dispatch",
}
# Average bytes of one production event photo at 3091x2048 (~269 MB page size
# / 468 requests on djangogirls.org/en/events/). Real photos are high-entropy;
# a flat generated gradient compresses to ~100 KB, so we add calibrated grain.
PHOTO_BYTES = 590_000

# Event page sections mirroring core.default_eventpage_content, but pointing
# at background files that exist in MEDIA_ROOT (see ensure_backgrounds).
SECTIONS = [
    ("about", "event/backgrounds/about1.jpg"),
    ("values", None),
    ("apply", "event/backgrounds/apply.jpg"),
    ("faq", None),
    ("coach", "event/backgrounds/coach1.jpg"),
    ("partners", None),
    ("footer", "event/backgrounds/footer1.jpg"),
]
BACKGROUND_SOURCES = ["about1.jpg", "about2.jpg", "apply.jpg", "coach1.jpg", "coach2.jpg", "footer1.jpg", "footer2.jpg"]

FIRST_NAMES = [
    "Anna", "Maria", "Julia", "Kasia", "Ola", "Zuzia", "Sophie", "Emma", "Laura", "Lena",
    "Chloe", "Mia", "Amelia", "Hannah", "Sofia", "Isabella", "Aisha", "Fatima", "Priya", "Mei",
    "Yuki", "Hana", "Lucia", "Carmen", "Elena", "Nina", "Tara", "Ines", "Clara", "Freya",
    "Nadia", "Sara", "Leila", "Amara", "Zara", "Klara", "Maja", "Livia", "Rosa", "Ewa",
    "Anya", "Vera", "Daria", "Olga", "Iryna", "Jana", "Tereza", "Marta", "Agnieszka", "Ruth",
    "Deborah", "Miriam", "Noa", "Tamar", "Ayla", "Ece", "Selin", "Dana", "Kamil", "Lena",
]
LAST_NAMES = [
    "Nowak", "Kowalska", "Weber", "Muller", "Schmidt", "Fischer", "Rossi", "Russo", "Garcia",
    "Silva", "Santos", "Smith", "Jones", "Brown", "Dubois", "Martin", "Bernard", "Petit",
    "Novak", "Horvat", "Petrov", "Ivanova", "Popov", "Kim", "Lee", "Park", "Nguyen", "Tran",
    "Ahmed", "Hassan", "Ali", "Okafor", "Mensah", "Diallo", "Rahman", "Kaur", "Singh", "Chen",
    "Wang", "Zhang", "Tanaka", "Suzuki", "Sato", "Mendez", "Lopez", "Hernandez", "Gonzalez", "Torres",
    "Costa", "Ferreira", "Andersen", "Nielsen", "Larsen", "Bakker", "Jansen", "Novotna", "Svoboda", "Kral",
]
REAL_CITIES = [
    "Berlin", "Paris", "London", "Madrid", "Rome", "Amsterdam", "Warsaw", "Prague", "Vienna", "Lisbon",
    "Dublin", "Oslo", "Stockholm", "Helsinki", "Copenhagen", "Athens", "Budapest", "Bucharest", "Kyiv", "Istanbul",
    "Zurich", "Brussels", "Barcelona", "Milan", "Munich", "Hamburg", "Lyon", "Manchester", "Edinburgh", "Zagreb",
    "Ljubljana", "Riga", "Tallinn", "Vilnius", "Bratislava", "Belgrade", "Sofia", "Valletta", "Reykjavik", "Luxembourg",
    "New York", "Los Angeles", "Chicago", "Houston", "Toronto", "Vancouver", "Mexico City", "Bogota", "Lima",
    "Santiago", "Buenos Aires", "Sao Paulo", "Rio de Janeiro", "Caracas", "Quito", "Panama City", "San Jose",
    "Guatemala City", "Havana", "Kingston",
    "Puebla", "Monterrey", "Guadalajara", "Austin", "Seattle", "Boston", "Miami", "Denver", "Portland", "Philadelphia",
    "Lagos", "Nairobi", "Cairo", "Cape Town", "Johannesburg", "Accra", "Dakar", "Tunis", "Casablanca", "Addis Ababa",
    "Kigali", "Kampala", "Dar es Salaam", "Harare", "Lusaka", "Maputo", "Umuahia", "Tamale", "Sogakope", "Mombasa",
    "Nakuru", "Port Harcourt", "Monrovia", "Quelimane", "Chibuto", "Cochabamba", "Sucre", "La Paz", "Medellin", "Cali",
    "Tokyo", "Seoul", "Beijing", "Shanghai", "Shenzhen", "Hong Kong", "Taipei", "Singapore", "Bangkok", "Jakarta",
    "Manila", "Hanoi", "Ho Chi Minh City", "Kuala Lumpur", "Mumbai", "Delhi", "Bangalore", "Chennai", "Colombo",
    "Kathmandu",
    "Dhaka", "Yangon", "Phnom Penh", "Vientiane", "Dubai", "Tel Aviv", "Beirut", "Amman", "Riyadh", "Doha",
    "Baku", "Tbilisi", "Yerevan", "Almaty", "Tashkent", "Bishkek", "Dushanbe", "Ashgabat", "Ankara", "Izmir",
    "Sydney", "Melbourne", "Auckland", "Wellington", "Perth", "Brisbane", "Suva", "Port Moresby", "Honiara", "Noumea",
]
CITY_PREFIXES = [
    "New ", "San ", "Saint ", "Port ", "Fort ", "Mount ", "Lake ", "North ",
    "South ", "East ", "West ", "Los ", "Las ", "Porto ", "Villa ", "Cape ",
]
COMPANY_A = [
    "Nimbus", "Quantum", "Cobalt", "Lumen", "Vertex", "Hexa", "Polar",
    "Orbit", "Zephyr", "Maple", "Solar", "Data",
]
COMPANY_B = [
    "Labs", "Cloud", "Systems", "Works", "Dyne", "Soft", "AI", "Data",
    "Robotics", "Studio", "Analytics", "Hub",
]
JOB_ROLES = [
    "Junior Python Developer", "Backend Engineer (Django)", "DevOps Engineer", "QA Engineer",
    "Data Analyst", "Frontend Developer", "Python Tutor", "ML Engineer", "Technical Writer", "Support Engineer",
]
STORY_TITLES = [
    "Meet {name}: from accountant to developer", "My Django Story: {name}",
    "How {name} built her first web app in one day", "From zero to Django: {name}'s journey",
    "{name} on learning Python at 40", "Why {name} volunteers as a Django Girls coach",
]
BLOG_TITLES = [
    "How we scored applications for Django Girls {city}", "Announcing our new global partner",
    "10 years of Django Girls: a look back", "Tips for organizing your first workshop in {city}",
    "New in the tutorial: the Django 5 edition", "Community spotlight: the {city} chapter",
]
LOREM = (
    "Lorem ipsum dolor sit amet, consectetur adipiscing elit. Django Girls is a one-day workshop "
    "about programming in Python and Django tailored for women. Sed do eiusmod tempor incididunt "
    "ut labore et dolore magna aliqua. Ut enim ad minim veniam, quis nostrud exercitation."
)
# Homepage renders only diamond + gold partner logos; production shows 3.
PARTNER_LEVELS = [10000, 2500, 2500]  # 1 diamond + 2 gold, displayed


# ---------------------------------------------------------------------------
# Image generation (placeholder photos at production resolution)
# ---------------------------------------------------------------------------

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]


def _load_font(size):
    from PIL import ImageFont

    for path in FONT_CANDIDATES:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _photo_colors(rng):
    if rng.random() < 0.5:
        # Django Girls brand-ish orange gradient
        c1 = (255, 148, 0)
        c2 = (rng.randint(120, 210), rng.randint(40, 100), rng.randint(110, 190))
    else:
        h1 = rng.random()
        h2 = (h1 + rng.uniform(0.05, 0.35)) % 1.0
        c1 = tuple(int(x * 255) for x in colorsys.hsv_to_rgb(h1, rng.uniform(0.45, 0.8), rng.uniform(0.55, 0.9)))
        c2 = tuple(int(x * 255) for x in colorsys.hsv_to_rgb(h2, rng.uniform(0.4, 0.7), rng.uniform(0.35, 0.65)))
    return c1, c2


def _encode_photo(img, target_bytes):
    """Encode a photo JPEG with gaussian grain calibrated to `target_bytes`.

    Real 3091x2048 photos are high-entropy (~0.1-2 MB each); a flat gradient
    compresses to ~100 KB. Adding noise raises the JPEG size realistically.
    """
    import io

    from PIL import Image, ImageChops

    width, height = img.size
    sigma = 5.0
    buf = io.BytesIO()
    for _ in range(4):
        noise = Image.effect_noise((width, height), sigma)
        out = ImageChops.add(img, Image.merge("RGB", (noise, noise, noise)), 1.0, -127)
        buf = io.BytesIO()
        out.save(buf, "JPEG", quality=PHOTO_QUALITY, optimize=True)
        size = buf.tell()
        if abs(size - target_bytes) <= 0.08 * target_bytes:
            break
        sigma = min(48.0, sigma * 1.8 + 1) if size < target_bytes else max(0.0, sigma / 1.8)
    return buf.getvalue()


def render_image(job):
    """Render one placeholder JPEG. Module-level so it can be pickled to workers."""
    from PIL import Image, ImageDraw

    path, seed, label, width, height, style, target_bytes = job
    rng = random.Random(seed)
    os.makedirs(os.path.dirname(path), exist_ok=True)

    if style == "logo":
        img = Image.new("RGB", (width, height), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        accent = (255, 148, 0)
        draw.rectangle([0, 0, width - 1, height - 1], outline=accent, width=max(2, width // 100))
        font = _load_font(max(10, height // 3))
        text = label if width > 250 else label[: max(1, len(label) * width // 250)]
        bbox = draw.textbbox((0, 0), text, font=font)
        draw.text(
            ((width - (bbox[2] - bbox[0])) / 2, (height - (bbox[3] - bbox[1])) / 2 - bbox[1]),
            text,
            font=font,
            fill=(40, 40, 40),
        )
    else:
        c1, c2 = _photo_colors(rng)
        small = Image.new("RGB", (64, 42))
        px = small.load()
        for y in range(42):
            for x in range(64):
                t = (x / 63.0 + y / 41.0) / 2.0
                px[x, y] = tuple(int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3))
        img = small.resize((width, height), Image.BICUBIC)

        overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        odraw = ImageDraw.Draw(overlay)
        for _ in range(rng.randint(4, 9)):
            x0 = rng.randint(-width // 4, width)
            y0 = rng.randint(-height // 4, height)
            w = rng.randint(width // 8, width // 2)
            h = rng.randint(height // 8, height // 2)
            fill = rng.choice([(255, 255, 255), (0, 0, 0), (255, 148, 0)]) + (rng.randint(16, 48),)
            if rng.random() < 0.5:
                odraw.ellipse([x0, y0, x0 + w, y0 + h], fill=fill)
            else:
                odraw.rounded_rectangle([x0, y0, x0 + w, y0 + h], radius=min(w, h) // 4, fill=fill)
        img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")

        draw = ImageDraw.Draw(img)
        font = _load_font(max(24, width // 22))
        x = width // 14
        y = height - height // 5
        draw.text((x + 4, y + 4), label, font=font, fill=(0, 0, 0))
        draw.text((x, y), label, font=font, fill=(255, 255, 255))

    if style == "photo" and target_bytes:
        with open(path, "wb") as fh:
            fh.write(_encode_photo(img, target_bytes))
    else:
        img.save(path, "JPEG", quality=PHOTO_QUALITY, optimize=True)
    return path


def _valid_image(path, width, height):
    """True if the file exists and is a JPEG of the expected size (cache hit)."""
    try:
        from PIL import Image

        with Image.open(path) as im:
            return im.format == "JPEG" and im.size == (width, height)
    except Exception:
        return False


def ensure_images(jobs, workers):
    """Render only the image jobs whose file is missing/invalid; reuse the rest.

    Generated images live in MEDIA_ROOT and are NOT deleted by --flush, so on
    slow machines re-running the script is fast: only new/changed files are
    rendered. Use --purge-media to force full regeneration (e.g. after
    changing --photo-bytes or --seed).
    """
    todo = [job for job in jobs if not _valid_image(job[0], job[3], job[4])]
    print(f"==> images: {len(jobs) - len(todo)}/{len(jobs)} cached on disk, rendering {len(todo)}")
    if not todo:
        return
    if workers <= 1:
        for i, job in enumerate(todo):
            render_image(job)
            if (i + 1) % 100 == 0:
                print(f"  images: {i + 1}/{len(todo)}")
        return
    done = 0
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for _path in pool.map(render_image, todo, chunksize=8):
            done += 1
            if done % 100 == 0 or done == len(todo):
                print(f"  images: {done}/{len(todo)}")


# ---------------------------------------------------------------------------
# Data generation
# ---------------------------------------------------------------------------

def pick_countries(n, rng):
    names = [name for _code, name in ALL_COUNTRIES]
    step = max(1, len(names) // n)
    picked = [names[min(i * step, len(names) - 1)] for i in range(n)]
    rng.shuffle(picked)
    return list(dict.fromkeys(picked))[:n]


def build_places(cities_n, countries_n, rng):
    """Build `cities_n` unique cities, each pinned to a country and a latlng."""
    country_names = pick_countries(countries_n, rng)
    names = list(REAL_CITIES)
    combos = [p + c for p in CITY_PREFIXES for c in REAL_CITIES]
    rng.shuffle(combos)
    for name in combos:
        if name not in names:
            names.append(name)
        if len(names) >= cities_n:
            break
    city_names = names[:cities_n]

    places = []
    for i, city in enumerate(city_names):
        country = country_names[i] if i < len(country_names) else rng.choice(country_names)
        lat = round(rng.uniform(-55, 72), 6)
        lng = round(rng.uniform(-179, 179), 6)
        places.append({"city": city, "country": country, "latlng": f"{lat}, {lng}"})
    return places


def distribute(total, n, rng, lo=15, hi=60):
    """Split `total` into n positive integers (weighted random), summing exactly to total."""
    if n <= 0:
        return []
    weights = [rng.randint(lo, hi) for _ in range(n)]
    s = sum(weights)
    vals = [max(1, round(total * w / s)) for w in weights]
    diff = total - sum(vals)
    guard = 0
    while diff != 0 and guard < 100000:
        i = rng.randrange(n)
        if diff > 0:
            vals[i] += 1
            diff -= 1
        elif vals[i] > 1:
            vals[i] -= 1
            diff += 1
        guard += 1
    return vals


def unique_slugs(city_names):
    slugs = []
    used = set()
    for city in city_names:
        base = slugify(city)[:50] or "event"
        slug = base
        n = 2
        while slug in used:
            suffix = f"-{n}"
            slug = base[: 50 - len(suffix)] + suffix
            n += 1
        used.add(slug)
        slugs.append(slug)
    return slugs


def build_events(args, places, rng):
    """Build event dicts: args.events total, the last args.upcoming in the future."""
    today = timezone.now().date()
    past_count = args.events - args.upcoming
    last_past = today - timedelta(days=1)
    span = max(1, (last_past - FIRST_EVENT_DATE).days)

    # Spread events over the places; the first len(places) get their own city
    # so every city/country appears in the aggregates.
    city_cycle = list(places)
    rng.shuffle(city_cycle)
    event_places = [city_cycle[i % len(city_cycle)] for i in range(args.events)]

    slugs = unique_slugs([p["city"] for p in event_places])

    past_dates = [FIRST_EVENT_DATE + timedelta(days=rng.randint(0, span)) for _ in range(past_count)]
    future_dates = [today + timedelta(days=rng.randint(7, 330)) for _ in range(args.upcoming)]
    dates = past_dates + future_dates

    attendees = distribute(args.attendees, past_count, rng)
    events = []
    for i in range(args.events):
        place = event_places[i]
        slug = slugs[i]
        name = f"Django Girls {place['city']}"
        is_future = i >= past_count
        att = None if is_future else attendees[i]
        events.append(
            {
                "name": name,
                "city": place["city"],
                "country": place["country"],
                "latlng": place["latlng"],
                "date": dates[i].isoformat(),
                "photo": None,  # assigned from the shared photo pool in main()
                "photo_credit": f"Django Girls {place['city']} (CC)",
                "photo_link": FLICKR_LINK,
                "email": f"{slug}@djangogirls.org",
                "page_url": slug,
                "page_title": name,
                "attendees_count": att,
                "applicants_count": None if att is None else att * rng.randint(2, 3) + rng.randint(0, 5),
            }
        )
    return events


def make_names(rng, n, prefix=""):
    names = []
    for i in range(n):
        names.append(f"{rng.choice(FIRST_NAMES).strip()} {rng.choice(LAST_NAMES)} {prefix}{i}".strip())
    return names


# ---------------------------------------------------------------------------
# Database population
# ---------------------------------------------------------------------------

def ensure_backgrounds():
    """Copy the default event-page background photos from static into MEDIA_ROOT."""
    dest_dir = os.path.join(settings.MEDIA_ROOT, "event", "backgrounds")
    os.makedirs(dest_dir, exist_ok=True)
    for static_dir in settings.STATICFILES_DIRS:
        src_dir = os.path.join(static_dir, "img", "photos")
        if not os.path.isdir(src_dir):
            continue
        for fname in BACKGROUND_SOURCES:
            src = os.path.join(src_dir, fname)
            dest = os.path.join(dest_dir, fname)
            if os.path.exists(src) and not os.path.exists(dest):
                shutil.copyfile(src, dest)


def flush(media_root, purge_media=False):
    print("==> flushing existing data" + (" (and purging media)" if purge_media else " (media kept as render cache)"))
    with transaction.atomic():
        # Children first: several FKs are PROTECT (Answer/Score/Application -> Form/User,
        # Application -> Form, Payment -> Patron/Reward), so deleting parents first
        # would raise ProtectedError.
        Answer.objects.all().delete()
        Score.objects.all().delete()
        ApplicationAuditLog.objects.all().delete()
        Application.objects.all().delete()
        Question.objects.all().delete()
        Form.objects.all().delete()
        Payment.objects.all().delete()
        EventApplication.objects.all().delete()
        Event.all_objects.all().delete()  # hard delete, bypasses the soft-delete override
        User.objects.filter(is_superuser=False).delete()
        Story.objects.all().delete()
        Sponsor.objects.all().delete()
        Donor.objects.all().delete()
        Coach.objects.all().delete()
        StockPicture.objects.all().delete()
        Job.objects.all().delete()
        GlobalPartner.objects.all().delete()
        Patron.objects.all().delete()
        FundraisingStatus.objects.all().delete()
    if purge_media:
        # Full regeneration: wipe generated images. Without this flag the
        # images stay on disk and are reused as a render cache (see ensure_images).
        for sub in ("event/cities", "event/coaches", "event/sponsors", "stock_pictures", "stories", "uploads"):
            shutil.rmtree(os.path.join(media_root, sub), ignore_errors=True)


def create_organizers(target, rng):
    existing = User.objects.count()
    to_create = max(0, target - existing)
    print(f"==> organizers: creating {to_create} (target total {target}, {existing} already present)")
    users = []
    for i in range(to_create):
        first = rng.choice(FIRST_NAMES).strip()
        last = rng.choice(LAST_NAMES)
        email = f"{slugify(first)}.{slugify(last)}{i}@example.com"
        users.append(User(email=email, first_name=first[:30], last_name=last[:30], is_staff=True, is_active=True))
        if len(users) >= 500:
            User.objects.bulk_create(users)
            users = []
    if users:
        User.objects.bulk_create(users)
    group, _ = Group.objects.get_or_create(name="Organizers")
    group.user_set.add(*User.objects.filter(is_superuser=False))
    return list(User.objects.filter(is_superuser=False).values_list("id", "email"))


def save_events(event_dicts, user_ids, rng):
    print(f"==> events: creating {len(event_dicts)}")
    for ev in event_dicts:
        ev["main_organizer_id"] = rng.choice(user_ids)
        ev["is_on_homepage"] = True
        ev["is_page_live"] = True
    objs = [Event(**ev) for ev in event_dicts]
    Event.objects.bulk_create(objs, batch_size=400)
    if objs and objs[0].pk is None:  # DB without RETURNING support
        id_map = dict(
            Event.objects.filter(page_url__in=[e["page_url"] for e in event_dicts]).values_list("page_url", "id")
        )
        for obj in objs:
            obj.pk = id_map[obj.page_url]
    team_through = Event.team.through
    rows = []
    for obj in objs:
        members = {obj.main_organizer_id}
        extra = rng.randint(0, 3)
        if extra:
            members.update(rng.sample(user_ids, min(extra, len(user_ids))))
        rows.extend(team_through(event_id=obj.pk, user_id=uid) for uid in members)
    team_through.objects.bulk_create(rows, batch_size=1000)
    return objs


def save_event_pages(events, sponsor_ids, coach_ids, rng):
    print("==> event pages: content + menu")
    rendered = {name: render_to_string(f"default/{name}.html") for name, _bg in SECTIONS}
    menu_links = [(str(link["title"]), link["url"]) for link in get_default_menu()]
    section_names = [name for name, _bg in SECTIONS]

    content_objs = []
    for ev in events:
        for pos, (name, bg) in enumerate(SECTIONS):
            content_objs.append(
                EventPageContent(
                    event_id=ev.pk, name=name, content=rendered[name], background=bg, position=pos, is_public=True
                )
            )
    EventPageContent.objects.bulk_create(content_objs, batch_size=1000)
    if content_objs and content_objs[0].pk is None:  # DB without RETURNING support
        for i, ev in enumerate(events):
            ids = dict(EventPageContent.objects.filter(event_id=ev.pk).values_list("name", "id"))
            for pos, name in enumerate(section_names):
                content_objs[i * len(SECTIONS) + pos].pk = ids[name]

    menu_objs = [
        EventPageMenu(event_id=ev.pk, title=title, url=url, position=pos)
        for ev in events
        for pos, (title, url) in enumerate(menu_links)
    ]
    EventPageMenu.objects.bulk_create(menu_objs, batch_size=1000)

    # Attach local sponsors/coaches to the "partners"/"coach" sections, like real chapter pages.
    sponsor_through = EventPageContent.sponsors.through
    coach_through = EventPageContent.coaches.through
    srows, crows = [], []
    per = len(SECTIONS)
    partners_idx = section_names.index("partners")
    coach_idx = section_names.index("coach")
    for i, ev in enumerate(events):
        partners_section = content_objs[i * per + partners_idx]
        coach_section = content_objs[i * per + coach_idx]
        for sid in rng.sample(sponsor_ids, rng.randint(0, min(3, len(sponsor_ids)))):
            srows.append(sponsor_through(eventpagecontent_id=partners_section.pk, sponsor_id=sid))
        for cid in rng.sample(coach_ids, rng.randint(1, min(4, len(coach_ids)))):
            crows.append(coach_through(eventpagecontent_id=coach_section.pk, coach_id=cid))
    sponsor_through.objects.bulk_create(srows, batch_size=1000)
    coach_through.objects.bulk_create(crows, batch_size=1000)


def save_secondary(args, event_dicts, future_events, user_records, places, rng, names, pools):
    """Stories, sponsors, donors, coaches, partners, jobs, patrons, fundraising,
    stock pictures, organize applications, application forms. Returns (sponsor_ids, coach_ids)."""
    print("==> stories/blog")
    stories = []
    for i in range(args.stories + args.blogposts):
        is_story = i < args.stories
        title_pool = STORY_TITLES if is_story else BLOG_TITLES
        title = rng.choice(title_pool).format(name=names["story"][i], city=rng.choice(places)["city"])
        stories.append(
            Story(
                name=title[:200],
                content=LOREM,
                post_url=f"https://blog.djangogirls.org/post/{900000000 + i}",
                image=f"stories/story-{i}.jpg" if is_story else "stories/blog-shared.jpg",
                is_story=is_story,
            )
        )
    Story.objects.bulk_create(stories, batch_size=200)
    today = timezone.now().date()
    for s in stories:
        s.created = today - timedelta(days=rng.randint(0, 1100))
    Story.objects.bulk_update(stories, ["created"], batch_size=200)

    print("==> sponsors/donors")
    sponsors = [
        Sponsor(
            name=names["sponsor"][i],
            logo=f"event/sponsors/sponsor-{i}.jpg",
            url=f"https://{slugify(names['sponsor'][i])}{i}.example.com",
            description=LOREM[:200],
        )
        for i in range(args.sponsors)
    ]
    Sponsor.objects.bulk_create(sponsors)
    Donor.objects.bulk_create(
        [Donor(name=name, amount=round(rng.uniform(5, 500), 2), visible=True) for name in names["donor"]]
    )
    sponsor_ids = list(Sponsor.objects.values_list("id", flat=True))

    print("==> coaches")
    coaches = [
        Coach(
            name=names["coach"][i][:200],
            twitter_handle=f"coach{i}",
            photo=f"event/coaches/coach-{i}.jpg",
            url=f"https://twitter.com/coach{i}",
        )
        for i in range(args.coaches)
    ]
    Coach.objects.bulk_create(coaches)
    coach_ids = list(Coach.objects.values_list("id", flat=True))

    print("==> global partners/jobs")
    partners = []
    for i, level in enumerate(PARTNER_LEVELS):
        name = names["partner"][i]
        partners.append(
            GlobalPartner(
                company_name=name[:100],
                contact_person=names["contact"][i],
                contact_email=f"contact{i}@{slugify(name)}{i}.example.com",
                sponsor_level_annual=level,
                date_joined=timezone.now().date() - timedelta(days=rng.randint(30, 1500)),
                logo=f"uploads/partner-{i}.jpg",
                is_active=True,
                is_displayed=True,
                website_url=f"https://{slugify(name)}{i}.example.com",
            )
        )
    for i in range(3):  # prospective sponsors, not displayed on the homepage
        partners.append(
            GlobalPartner(
                company_name=f"Prospective {names['partner'][i]}",
                contact_person=names["contact"][i],
                contact_email=f"prospective{i}@example.com",
                prospective_sponsor=True,
                is_active=False,
                is_displayed=False,
            )
        )
    GlobalPartner.objects.bulk_create(partners)
    partner_ids = list(GlobalPartner.objects.filter(is_displayed=True).values_list("id", flat=True))
    Job.objects.bulk_create(
        [
            Job(
                company_id=rng.choice(partner_ids),
                role=rng.choice(JOB_ROLES),
                location=rng.choice(places)["city"],
                summary=LOREM[:300],
                open=rng.random() < 0.8,
                remuneration=f"${rng.randint(30, 120)}k",
                apply=f"https://jobs.example.com/apply/{i}",
            )
            for i in range(args.jobs)
        ]
    )

    print("==> patrons/fundraising")
    Patron.objects.bulk_create(
        [
            Patron(
                name=names["patron"][i],
                email=f"patron{i}@example.com",
                twitter=f"patron{i}",
                since=timezone.now() - timedelta(days=rng.randint(30, 2000)),
            )
            for i in range(args.patrons_count)
        ]
    )
    FundraisingStatus.objects.create(number_of_patrons=args.patrons_count, amount_raised=args.amount_raised)

    # Stock pictures (used by Event.set_random_cover): one row per shared cover file
    stock = [
        StockPicture(photo=f, photo_credit="Django Girls (CC)", photo_link=FLICKR_LINK, kind=StockPicture.COVER)
        for f in pools["stock"]
    ]
    stock += [
        StockPicture(photo=f, photo_credit="Django Girls (CC)", photo_link=FLICKR_LINK, kind=StockPicture.BACKGROUND)
        for f in pools["backgrounds"]
    ]
    StockPicture.objects.bulk_create(stock)

    print("==> organize applications")
    statuses = [NEW, IN_REVIEW, ACCEPTED, DEPLOYED, NEW, IN_REVIEW, ACCEPTED, DEPLOYED]
    user_emails = [u[1] for u in user_records]
    for i in range(min(args.applications, len(statuses))):
        place = rng.choice(places)
        EventApplication.objects.create(
            date=(timezone.now().date() + timedelta(days=rng.randint(30, 300))).isoformat(),
            city=place["city"],
            country=place["country"],
            latlng=place["latlng"],
            main_organizer_email=rng.choice(user_emails),
            main_organizer_first_name=rng.choice(FIRST_NAMES).strip()[:30],
            main_organizer_last_name=rng.choice(LAST_NAMES)[:30],
            about_you=LOREM,
            why=LOREM,
            involvement="newcomer",
            experience=LOREM,
            venue=LOREM,
            sponsorship=LOREM,
            coaches=LOREM,
            safety=LOREM,
            diversity=LOREM,
            status=statuses[i],
        )

    print("==> application forms for upcoming events")
    questions = []
    for ev in future_events:
        form = Form.objects.create(
            event=ev,
            open_from=timezone.now() - timedelta(days=30),
            open_until=timezone.now() + timedelta(days=60),
        )
        for order, q in enumerate(DEFAULT_QUESTIONS):
            questions.append(
                Question(
                    form=form,
                    title=str(q["title"]),
                    help_text=str(q.get("help_text", "")),
                    question_type=q["question_type"],
                    is_required=q.get("is_required", True),
                    choices=str(q.get("choices", "")),
                    is_multiple_choice=q.get("is_multiple_choice", False),
                    order=order,
                )
            )
    Question.objects.bulk_create(questions, batch_size=500)

    return sponsor_ids, coach_ids


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def page_resource_counts(html):
    """Split resource URLs referenced by a rendered page into (uploads, other).

    Counts what a browser fetches on load: script src, link href, img src,
    inline style url() and <style> block url(). Anchor <a href> is not fetched.
    """
    urls = set(re.findall(r'<script[^>]+src="([^"]+)"', html))
    urls |= set(re.findall(r'<link[^>]+href="([^"]+)"', html))
    urls |= set(re.findall(r'<img[^>]+src="([^"]+)"', html))
    for m in re.findall(r'style="([^"]*)"', html):
        urls |= set(re.findall(r"url\(([^)]*)\)", m))
    for m in re.findall(r"<style[^>]*>(.*?)</style>", html, re.S):
        urls |= set(re.findall(r"url\(([^)]*)\)", m))
    urls = {u.strip("'\"") for u in urls}
    urls = {u for u in urls if u and not u.startswith(("data:", "#", "mailto:", "tel:"))}
    uploads = {u for u in urls if "/uploads/" in u}
    other = {u for u in urls if "/uploads/" not in u}
    if not any("icon" in tag for tag in re.findall(r"<link[^>]*>", html)):
        other.add("/favicon.ico")  # browsers request it even without a link tag
    return uploads, other


def _css_url_count(css):
    """Distinct url() references a browser would actually fetch from a CSS file.

    data: URIs are not fetched; legacy font formats (.eot/.ttf/.woff) are
    skipped because modern browsers only download .woff2.
    """
    urls = {x.strip("'\"") for x in re.findall(r"url\(([^)]*)\)", css)}
    return len(
        {u for u in urls if u and not u.startswith("data:") and not re.search(r"\.(eot|ttf|woff)(\?|#|$)", u)}
    )


def count_css_subresources(other_urls):
    """Count url() references inside local CSS files (fonts, images): F."""
    total = 0
    for u in other_urls:
        if u.endswith(".css") and u.startswith("/static/"):
            rel = u[len("/static/"):]
            path = finders.find(rel)
            if not path:  # finders don't search STATIC_ROOT; fall back to it
                candidate = os.path.join(settings.STATIC_ROOT, rel)
                path = candidate if os.path.exists(candidate) else None
            if path:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    total += _css_url_count(fh.read())
    return total


class PoliteFetcher:
    """Same-origin-only fetcher with a hard request budget and rate limiting,
    so populating never overloads the live site. ~9 requests, >=1s apart."""

    def __init__(self, base, min_delay=1.0, max_requests=12):
        self.base = base.rstrip("/")
        self.min_delay = min_delay
        self.max_requests = max_requests
        self.count = 0
        self._last = 0.0

    def get(self, path):
        import time

        import requests

        if not path.startswith("/") or path.startswith("//"):
            raise ValueError(f"refusing non-same-origin path: {path!r}")
        if self.count >= self.max_requests:
            raise RuntimeError(f"live-site request budget exhausted ({self.max_requests})")
        wait = self.min_delay - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()
        self.count += 1
        resp = requests.get(
            self.base + path,
            timeout=20,
            headers={"User-Agent": "djangogirls-SSE-populate-script (1 request per page, rate-limited)"},
        )
        resp.raise_for_status()
        return resp.text


def page_total_requests(html, fetcher=None):
    """(total, uploads, other, css_subresources) for an HTML page.

    total = 1 (document) + len(other) + F + len(uploads), where F counts url()
    references inside local CSS files (fetched via the polite fetcher when
    given, read from local staticfiles otherwise).
    """
    uploads, other = page_resource_counts(html)
    f = 0
    if fetcher is not None:
        for u in other:
            if u.endswith(".css") and u.startswith("/"):
                try:
                    css = fetcher.get(u)
                    f += _css_url_count(css)
                except Exception:
                    pass
    else:
        f = count_css_subresources(other)
    return 1 + len(other) + f + len(uploads), len(uploads), len(other), f


def fetch_live_targets(fetcher):
    """Fetch the official site (politely) and derive all targets dynamically.

    Returns (counters, page_targets): homepage counters (events, cities, ...)
    and per-page request totals for TARGET_PAGES plus one event-page sample.
    """
    base = fetcher.base
    home_html = fetcher.get("/en/")

    def num(pattern, default=None):
        m = re.search(pattern, home_html, re.S)
        return int(m.group(1).replace(",", "")) if m else default

    counters = {
        "organizers": num(r'highlighted-number">([\d,]+)\s*volunteers'),
        "events": num(r'highlighted-number">([\d,]+)\s*events'),
        "cities": num(r'highlighted-number">([\d,]+)\s*cities'),
        "countries": num(r'highlighted-number">([\d,]+)\s*countries'),
        "attendees": num(r'highlighted-number">([\d,]+)\s*incredible women'),
        "amount_raised": num(r'highlighted-number">\$([\d,]+)'),
        "upcoming": num(r"Show all.*?(\d+)\s*upcoming events"),
    }

    page_targets = {}
    for name, path in TARGET_PAGES.items():
        html = home_html if name == "home" else fetcher.get(path)
        total, uploads, other, css = page_total_requests(html, fetcher)
        page_targets[name] = {"path": path, "total": total, "uploads": uploads, "other": other, "css": css}
    counters["stories"] = page_targets["story"]["uploads"]  # distinct story images -> story count

    # One event-page sample: first upcoming-event link on the homepage.
    for href in re.findall(r'href="(/en/([a-z0-9-]+)/)"', home_html):
        slug = href[1]
        if slug not in STATIC_SLUGS:
            try:
                html = fetcher.get(href[0])
                total, uploads, other, css = page_total_requests(html, fetcher)
                page_targets["event_page"] = {
                    "path": href[0], "total": total, "uploads": uploads, "other": other, "css": css,
                }
            except Exception:
                pass
            break
    return counters, page_targets


def measure_own_page(client, path):
    """Same totals as page_total_requests but for our own rendered page."""
    html = client.get(path).content.decode()
    return page_total_requests(html, fetcher=None)


def calibrate_homepage(client, t_home, future_events, big_pool_files):
    """Make the homepage request total exactly t_home.

    Only the upcoming events' photo fields change, drawn from pool files that
    already exist, so the /en/events/ total is unaffected. The homepage's
    upload count is: distinct upcoming-event photos + story images + partner
    logos; we control the first term and measure the rest from our own page.
    """
    path = TARGET_PAGES["home"]
    last = None
    for _ in range(4):
        html = client.get(path).content.decode()
        ups, other = page_resource_counts(html)
        fixed = 1 + len(other) + count_css_subresources(other)
        future_names = {ev.photo.name for ev in future_events}
        future_urls = {u for u in ups if u.split("/uploads/")[-1] in future_names}
        rest = len(ups - future_urls)
        need = max(1, min(t_home - fixed - rest, len(future_events)))
        sub = big_pool_files[:need]
        for j, ev in enumerate(future_events):
            name = sub[j % len(sub)]
            if ev.photo.name != name:
                ev.photo = name
                ev.save(update_fields=["photo"])
        last = measure_own_page(client, path)[0]
        if last == t_home:
            break
    return last


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument(
        "--flush", action="store_true", help="delete existing generated DB rows first (media is kept as render cache)"
    )
    p.add_argument(
        "--purge-media", action="store_true", help="with --flush, also delete generated images (force full re-render)"
    )
    p.add_argument("--dry-run", action="store_true", help="fetch live targets and print them, then exit (no DB writes)")
    p.add_argument("--seed", type=int, default=20261207, help="RNG seed for reproducible output")
    p.add_argument(
        "--local", action="store_true",
        help="local deploy: SQLite database at <repo>/db.sqlite3 (unless DATABASE_URL is set), "
        "apply pending migrations, and default to --no-live",
    )
    p.add_argument(
        "--live", action=argparse.BooleanOptionalAction, default=None,
        help="fetch targets from the live official site (polite, rate-limited, same-origin only; "
        "default: on, off when --local is given)",
    )
    p.add_argument("--live-base", default="https://djangogirls.org", help="official site base URL")
    p.add_argument("--min-delay", type=float, default=1.0, help="min seconds between live-site requests")
    p.add_argument("--max-fetch-requests", type=int, default=12, help="hard cap on live-site requests")
    # Counter defaults are None: resolved at runtime as CLI flag > live fetch > embedded constant.
    p.add_argument("--events", type=int, default=None)
    p.add_argument("--organizers", type=int, default=None)
    p.add_argument("--cities", type=int, default=None)
    p.add_argument("--countries", type=int, default=None)
    p.add_argument("--attendees", type=int, default=None)
    p.add_argument("--upcoming", type=int, default=None)
    p.add_argument("--amount-raised", type=int, default=None)
    p.add_argument("--patrons-count", type=int, default=TARGETS["patrons"])
    p.add_argument("--stories", type=int, default=None)
    p.add_argument("--blogposts", type=int, default=20)
    p.add_argument("--coaches", type=int, default=150)
    p.add_argument("--sponsors", type=int, default=25)
    p.add_argument("--donors", type=int, default=30)
    p.add_argument("--jobs", type=int, default=18)
    p.add_argument("--applications", type=int, default=8)
    p.add_argument(
        "--photo-pool", type=int, default=None, help="distinct event/cities/ cover files (default: auto-computed)"
    )
    p.add_argument("--stock-photos", type=int, default=STOCK_POOL_SIZE, help="distinct stock_pictures/ cover files")
    p.add_argument("--photo-bytes", type=int, default=PHOTO_BYTES, help="target average bytes per event photo JPEG")
    p.add_argument("--target-page", default=TARGET_PAGE, help="page whose request count is matched exactly")
    p.add_argument("--target-requests", type=int, default=None, help="override request target for --target-page")
    p.add_argument("--stock-backgrounds", type=int, default=20)
    p.add_argument("--workers", type=int, default=os.cpu_count() or 1, help="parallel image renderers")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if args.live is None:
        args.live = not args.local
    rng = random.Random(args.seed)
    media = settings.MEDIA_ROOT
    os.makedirs(media, exist_ok=True)

    # Resolve targets: CLI flag > live-fetched > embedded constant.
    live_counters, page_targets = {}, {}
    if args.live:
        try:
            fetcher = PoliteFetcher(args.live_base, args.min_delay, args.max_fetch_requests)
            live_counters, page_targets = fetch_live_targets(fetcher)
            print(f"==> live targets from {args.live_base} ({fetcher.count} polite requests):")
            print(f"    counters: {live_counters}")
            print(f"    pages:    { {k: v['total'] for k, v in page_targets.items()} }")
        except Exception as exc:
            print(f"==> live fetch failed ({exc}); using embedded constants")

    def resolve(cli, live, fallback):
        return cli if cli is not None else (live if live is not None else fallback)

    args.events = resolve(args.events, live_counters.get("events"), TARGETS["events"])
    args.organizers = resolve(args.organizers, live_counters.get("organizers"), TARGETS["organizers"])
    args.cities = resolve(args.cities, live_counters.get("cities"), TARGETS["cities"])
    args.countries = resolve(args.countries, live_counters.get("countries"), TARGETS["countries"])
    args.attendees = resolve(args.attendees, live_counters.get("attendees"), TARGETS["attendees"])
    args.upcoming = resolve(args.upcoming, live_counters.get("upcoming"), TARGETS["upcoming"])
    args.amount_raised = resolve(args.amount_raised, live_counters.get("amount_raised"), TARGETS["amount_raised"])
    args.stories = resolve(args.stories, live_counters.get("stories"), 40)
    t_events = args.target_requests or page_targets.get("events", {}).get("total") or OFFICIAL_EVENTS_REQUESTS
    t_home = page_targets.get("home", {}).get("total") or OFFICIAL_HOME_REQUESTS
    if args.cities > args.events:
        print("error: --cities cannot exceed --events", file=sys.stderr)
        return 1
    if args.upcoming > args.events:
        print("error: --upcoming cannot exceed --events", file=sys.stderr)
        return 1

    if args.dry_run:
        print("==> dry run: resolved targets (CLI > live > embedded):")
        print(
            f"    counters: events={args.events} organizers={args.organizers} cities={args.cities} "
            f"countries={args.countries} attendees={args.attendees} upcoming={args.upcoming} "
            f"amount_raised={args.amount_raised} stories={args.stories}"
        )
        print(f"    page request targets: { {k: v['total'] for k, v in page_targets.items()} }")
        print(f"    events-page target={t_events}  homepage target={t_home}")
        return 0

    if args.local:
        print(f"==> --local: applying pending migrations (DATABASE_URL={os.environ.get('DATABASE_URL')})")
        call_command("migrate", interactive=False)

    if args.flush:
        flush(media, purge_media=args.purge_media)
    elif Event.all_objects.exists():
        print("error: events already exist; pass --flush to wipe and repopulate", file=sys.stderr)
        return 1

    ensure_backgrounds()

    places = build_places(args.cities, args.countries, rng)
    event_dicts = build_events(args, places, rng)

    # Pre-generate names so image labels match the DB records.
    names = {
        "story": make_names(rng, args.stories + args.blogposts),
        "sponsor": [f"{rng.choice(COMPANY_A)} {rng.choice(COMPANY_B)} {i}" for i in range(args.sponsors)],
        "coach": make_names(rng, args.coaches),
        "partner": [f"{rng.choice(COMPANY_A)} {rng.choice(COMPANY_B)} {i}" for i in range(len(PARTNER_LEVELS))],
        "contact": make_names(rng, len(PARTNER_LEVELS)),
        "donor": make_names(rng, args.donors),
        "patron": make_names(rng, args.patrons_count),
    }

    # --- Mathematically exact request count for the target page -------------
    # Page load requests = 1 (document) + C (distinct non-upload resources in
    # the HTML) + F (url() subresources inside local CSS files) + D (distinct
    # /uploads/ photo URLs; the browser dedupes repeated URLs). C and F are
    # measured from our own rendered page, then D is chosen so that
    # 1 + C + F + D == t_events, exactly.
    client = Client()
    probe_html = client.get(args.target_page).content.decode()
    _probe_uploads, probe_other = page_resource_counts(probe_html)
    fixed = 1 + len(probe_other) + count_css_subresources(probe_other)
    d_need = t_events - fixed
    stock_n = max(1, args.stock_photos)
    pool_n = args.photo_pool if args.photo_pool else d_need - stock_n
    past_n = args.events - args.upcoming
    pool_n = max(1, min(pool_n, past_n, args.events - stock_n))
    print(
        f"==> {args.target_page}: fixed requests={fixed}, so D={pool_n + stock_n} distinct "
        f"photo files for a total of {fixed + pool_n + stock_n} (target {t_events})"
    )

    photo_pool = [f"event/cities/pool-{i:04d}.jpg" for i in range(pool_n)]
    stock_pool = [f"stock_pictures/picture{i:02d}.jpg" for i in range(stock_n)]
    # Deterministic assignment: pool_n PAST events each get a unique pool file
    # (future events keep stock covers, so the homepage calibration below never
    # orphans a pool file); the rest share stock covers round-robin -> exactly
    # pool_n + stock_n distinct files are referenced on the page.
    own_idx = set(rng.sample(range(past_n), pool_n))
    for j, i in enumerate(sorted(own_idx)):
        event_dicts[i]["photo"] = photo_pool[j]
    for j, i in enumerate(i for i in range(len(event_dicts)) if i not in own_idx):
        event_dicts[i]["photo"] = stock_pool[j % len(stock_pool)]
    pools = {
        "stock": stock_pool,
        "backgrounds": rng.sample(photo_pool, min(args.stock_backgrounds, len(photo_pool))),
    }

    # One render pass: shared photo pool (3091x2048 JPEG, grain-calibrated to
    # ~args.photo_bytes each) + secondary images.
    jobs = [
        (
            os.path.join(media, f),
            rng.randrange(10**9),
            "Django Girls",
            EVENT_PHOTO_SIZE[0],
            EVENT_PHOTO_SIZE[1],
            "photo",
            int(args.photo_bytes * rng.uniform(0.35, 1.65)),
        )
        for f in photo_pool + stock_pool
    ]
    for i in range(args.stories):
        path = os.path.join(media, f"stories/story-{i}.jpg")
        jobs.append((path, rng.randrange(10**9), "Django Girls", 1200, 630, "photo", None))
    # All blog posts share one image, like the official homepage (few distinct story images).
    blog_img = os.path.join(media, "stories/blog-shared.jpg")
    jobs.append((blog_img, rng.randrange(10**9), "Django Girls Blog", 1200, 630, "photo", None))
    for i in range(args.sponsors):
        path = os.path.join(media, f"event/sponsors/sponsor-{i}.jpg")
        jobs.append((path, rng.randrange(10**9), names["sponsor"][i], 300, 120, "logo", None))
    for i in range(args.coaches):
        path = os.path.join(media, f"event/coaches/coach-{i}.jpg")
        jobs.append((path, rng.randrange(10**9), names["coach"][i], 400, 400, "photo", None))
    for i in range(len(PARTNER_LEVELS)):
        path = os.path.join(media, f"uploads/partner-{i}.jpg")
        jobs.append((path, rng.randrange(10**9), names["partner"][i], 400, 160, "logo", None))

    w, h = EVENT_PHOTO_SIZE
    print(f"==> event photos will be {w}x{h} JPEG")
    ensure_images(jobs, args.workers)

    # Drop stale pool files beyond the current range (e.g. after shrinking --photo-pool).
    for sub, prefix, keep in (
        ("event/cities", "pool-", pool_n),
        ("stock_pictures", "picture", stock_n),
    ):
        d = os.path.join(media, sub)
        if not os.path.isdir(d):
            continue
        for f in os.listdir(d):
            m = re.match(rf"{prefix}(\d+)\.jpg$", f)
            if m and int(m.group(1)) >= keep:
                os.remove(os.path.join(d, f))

    user_records = create_organizers(args.organizers, rng)

    with transaction.atomic():
        events = save_events(event_dicts, [u[0] for u in user_records], rng)
        future_events = events[len(events) - args.upcoming:] if args.upcoming else []
        sponsor_ids, coach_ids = save_secondary(
            args, event_dicts, future_events, user_records, places, rng, names, pools
        )
        save_event_pages(events, sponsor_ids, coach_ids, rng)

    # Homepage: closed-loop calibration of the upcoming events' distinct photos.
    if future_events:
        home_total = calibrate_homepage(client, t_home, future_events, stock_pool + photo_pool)
        print(f"    homepage {TARGET_PAGES['home']}: {home_total} requests (target {t_home})")

    # Summary: aggregates as shown on the site, next to the live-site targets
    agg = Event.objects.aggregate(
        total=Count("id"),
        cities=Count("city", distinct=True),
        countries=Count("country", distinct=True),
        attendees=Sum("attendees_count"),
    )
    future = Event.objects.future().count()
    organizers = User.objects.count()
    fs = FundraisingStatus.objects.first()
    print("\n==> populated. Site counters vs live djangogirls.org targets:")
    print(f"    organizers : {organizers:>6}   (target {args.organizers})")
    print(f"    events     : {agg['total']:>6}   (target {args.events})")
    print(f"    cities     : {agg['cities']:>6}   (target {args.cities})")
    print(f"    countries  : {agg['countries']:>6}   (target {args.countries})")
    print(f"    attendees  : {agg['attendees'] or 0:>6}   (target {args.attendees})")
    print(f"    upcoming   : {future:>6}   (target {args.upcoming})")
    if fs:
        print(
            f"    fundraising: ${fs.amount_raised} of ${fs.GOAL} "
            f"({fs.percentage_of_goal}%)   (target ${args.amount_raised})"
        )
    photo_files = {e["photo"] for e in event_dicts if e["photo"]}
    size = 0
    for sub in ("event/cities", "stock_pictures"):
        d = os.path.join(media, sub)
        if os.path.isdir(d):
            for dp, _dn, fn in os.walk(d):
                size += sum(os.path.getsize(os.path.join(dp, f)) for f in fn)
    print(
        f"    event photos: {len(photo_files)} distinct files shared across "
        f"{len(event_dicts)} events, {size / 1e6:.0f} MB"
    )
    print("\n==> request counts per page (official live vs this deploy):")
    for name, path in TARGET_PAGES.items():
        total, ups, _other, _f = measure_own_page(client, path)
        off = page_targets.get(name, {}).get("total")
        mark = "" if off is None else ("OK" if off == total else f"diff {total - off:+d}")
        off_s = str(off) if off is not None else "n/a"
        print(f"    {path:<16} official={off_s:>4}  ours={total:<4} uploads={ups:<4} {mark}")
    if events:
        total, ups, _other, _f = measure_own_page(client, f"/en/{events[0].page_url}/")
        off = page_targets.get("event_page", {}).get("total")
        off_s = str(off) if off is not None else "n/a"
        print(f"    /en/<event>/     official={off_s:>4}  ours={total:<4} uploads={ups:<4}  (sample; event pages vary)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
