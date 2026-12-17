"""
Background job for scheduled notifications. Every 5 minutes it checks, from
System Settings on the admin dashboard, whether these are due and sends them:
- attachment reminders (daily)
- due-date / overdue reminders (daily)
- weekly summary for admins
"""
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from letters.attachment_reminders import reminder_due, send_missing_attachment_reminders
from letters.due_reminders import due_reminder_due, send_due_reminders
from letters.weekly_summary import send_weekly_summary, weekly_summary_due

CHECK_EVERY_SECONDS = 300

JOBS = (
    ('Attachment reminders', reminder_due, send_missing_attachment_reminders),
    ('Due-date reminders', due_reminder_due, send_due_reminders),
    ('Weekly summary', weekly_summary_due, send_weekly_summary),
)


class Command(BaseCommand):
    help = 'Send scheduled reminders and summaries when they are due (settings on the admin dashboard).'

    def add_arguments(self, parser):
        parser.add_argument('--daemon', action='store_true', help='Keep running and check every 5 minutes.')

    def handle(self, *args, **options):
        if not options['daemon']:
            self.check_once()
            return
        self.stdout.write('Reminder job started; schedules are set on the admin dashboard.')
        while True:
            self.check_once()
            time.sleep(CHECK_EVERY_SECONDS)

    def check_once(self):
        for name, is_due, send in JOBS:
            close_old_connections()
            try:
                if is_due():
                    counts = send(log=self.stdout.write)
                    self.stdout.write(self.style.SUCCESS(f'{name}: {counts}'))
            except Exception as e:
                self.stderr.write(f'{name} failed: {e}')
        close_old_connections()
