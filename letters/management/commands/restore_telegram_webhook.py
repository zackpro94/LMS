"""Django management command to restore the production Telegram webhook."""
from django.core.management.base import BaseCommand
from django.conf import settings
import requests


class Command(BaseCommand):
    help = 'Register the Telegram webhook at SITE_URL, using TELEGRAM_WEBHOOK_SECRET as the secret token'

    def handle(self, *args, **options):
        token = settings.TELEGRAM_BOT_TOKEN
        if not token:
            self.stderr.write(self.style.ERROR('TELEGRAM_BOT_TOKEN not configured in settings.'))
            return

        secret = settings.TELEGRAM_WEBHOOK_SECRET
        if not secret:
            self.stderr.write(self.style.ERROR('TELEGRAM_WEBHOOK_SECRET not configured in settings.'))
            return

        webhook_url = f"{settings.SITE_URL.rstrip('/')}/telegram/webhook/"
        url = f'https://api.telegram.org/bot{token}/setWebhook'
        try:
            # Telegram sends secret_token back in the X-Telegram-Bot-Api-Secret-Token
            # header, so the secret never appears in the URL.
            resp = requests.post(url, json={'url': webhook_url, 'secret_token': secret}, timeout=10)
            res = resp.json()
            if res.get('ok'):
                self.stdout.write(self.style.SUCCESS(f'[SUCCESS] Webhook registered: {webhook_url}'))
            else:
                self.stderr.write(self.style.ERROR(f'Failed to restore webhook: {res}'))
        except (requests.exceptions.RequestException, ValueError) as e:
            self.stderr.write(self.style.ERROR(f'Request failed: {e}'))
