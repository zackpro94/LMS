"""Send the daily reminder about letters that have no attachment."""
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from letters.attachment_reminders import reminder_due, send_missing_attachment_reminders

CHECK_EVERY_SECONDS = 300


class Command(BaseCommand):
    help = (
        'Remind users about letters they registered without an attachment. '
        'On/off, hour, waiting days and channels come from System Settings on the admin dashboard.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--daemon', action='store_true',
                            help='Keep running; send once a day when the hour set on the admin dashboard comes.')

    def handle(self, *args, **options):
        if not options['daemon']:
            self._run()
            return

        self.stdout.write('Attachment reminder daemon started; schedule is set on the admin dashboard.')
        while True:
            close_old_connections()
            try:
                # Also catches up after a restart: it has not run yet today.
                if reminder_due():
                    self._run()
            except Exception as e:
                self.stderr.write(f'Attachment reminder check failed: {e}')
            close_old_connections()
            time.sleep(CHECK_EVERY_SECONDS)

    def _run(self):
        try:
            counts = send_missing_attachment_reminders(log=self.stdout.write)
            self.stdout.write(self.style.SUCCESS(
                f"Attachment reminders: {counts['users']} user(s), {counts['letters']} letter(s); "
                f"Telegram {counts['telegram']}, SMS {counts['sms']}, email {counts['email']}"
            ))
        except Exception as e:
            self.stderr.write(f'Attachment reminders failed: {e}')
