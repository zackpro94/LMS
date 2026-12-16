"""Send the daily reminder about letters that have no attachment."""
import datetime
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.utils import timezone

from letters.attachment_reminders import send_missing_attachment_reminders


class Command(BaseCommand):
    help = 'Remind users about letters they registered without an attachment (once a day).'

    def add_arguments(self, parser):
        parser.add_argument('--daemon', action='store_true',
                            help='Keep running and send the reminders every day at --hour.')
        parser.add_argument('--hour', type=int, default=9,
                            help='Local hour (Africa/Addis_Ababa) to send at in daemon mode. Default 9.')

    def handle(self, *args, **options):
        if not options['daemon']:
            self._run()
            return

        hour = options['hour']
        self.stdout.write(f'Attachment reminder daemon started; sends daily at {hour:02d}:00.')
        while True:
            now = timezone.localtime()
            # Catch up after a restart: users already reminded today are skipped.
            if now.hour >= hour:
                self._run()
            next_run = timezone.make_aware(datetime.datetime.combine(
                now.date() + datetime.timedelta(days=1 if now.hour >= hour else 0),
                datetime.time(hour=hour),
            ))
            time.sleep(max((next_run - timezone.localtime()).total_seconds(), 60))

    def _run(self):
        close_old_connections()
        try:
            counts = send_missing_attachment_reminders(log=self.stdout.write)
            self.stdout.write(self.style.SUCCESS(
                f"Attachment reminders: {counts['users']} user(s), {counts['letters']} letter(s); "
                f"Telegram {counts['telegram']}, SMS {counts['sms']}, email {counts['email']}"
            ))
        except Exception as e:
            self.stderr.write(f'Attachment reminders failed: {e}')
        finally:
            close_old_connections()
