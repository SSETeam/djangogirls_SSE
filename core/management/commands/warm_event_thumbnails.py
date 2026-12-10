from django.core.management.base import BaseCommand
from easy_thumbnails.exceptions import InvalidImageFormatError
from easy_thumbnails.files import get_thumbnailer

from core.models import Event


class Command(BaseCommand):
    help = (
        "Pre-generate event-card thumbnails so the first request after a new event "
        "does not pay the one-time compression cost. Safe to run repeatedly and from "
        "cron"
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--alias",
            default="event_card",
            help="THUMBNAIL_ALIASES entry to warm (default: event_card)",
        )

    def handle(self, *args, **options):
        alias = options["alias"]
        events = Event.objects.filter(photo__isnull=False).exclude(photo="")
        warmed = failed = 0
        for event in events.iterator():
            try:
                _ = get_thumbnailer(event.photo)[alias]
                warmed += 1
            except InvalidImageFormatError:
                failed += 1
                self.stderr.write(f"skipping {event.page_url}: invalid image {event.photo.name}")
        self.stdout.write(self.style.SUCCESS(f"warmed {warmed} thumbnails (alias={alias}), {failed} failed"))
