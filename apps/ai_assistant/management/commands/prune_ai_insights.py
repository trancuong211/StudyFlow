from django.core.management.base import BaseCommand

from apps.ai_assistant.tasks import prune_ai_insights


class Command(BaseCommand):
    help = "Delete AI insights older than the given number of days (default 90)."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=90)

    def handle(self, *args, **options):
        days = options["days"]
        deleted = prune_ai_insights(days=days)
        self.stdout.write(f"Deleted {deleted} AI insights older than {days} days.")
