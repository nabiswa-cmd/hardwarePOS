from django.core.management.base import BaseCommand, CommandError

from customers.services import CustomerError, enqueue_overdue_reminders, process_sms_queue


class Command(BaseCommand):
    help = "Queue overdue-account reminders and send pending customer SMS through the configured provider."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=100)

    def handle(self, *args, **options):
        if options["limit"] < 1:
            raise CommandError("--limit must be a positive number.")
        try:
            reminders = enqueue_overdue_reminders()
            result = process_sms_queue(limit=options["limit"])
        except CustomerError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(
            f"Queued {reminders} overdue reminders; provider accepted {result['sent']}; failed {result['failed']}."
        ))
