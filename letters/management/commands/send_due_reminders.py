"""Send today's overdue / due-soon reminders now (normally run by run_reminders)."""
from django.core.management.base import BaseCommand

from letters.due_reminders import send_due_reminders


class Command(BaseCommand):
    help = 'Send due-date and overdue reminders now. People already reminded today are skipped.'

    def handle(self, *args, **options):
        counts = send_due_reminders(log=self.stdout.write)
        self.stdout.write(self.style.SUCCESS(f'Due-date reminders: {counts}'))
