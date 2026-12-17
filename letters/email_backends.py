"""
Email backend that sends through Brevo's HTTPS API instead of SMTP.

Railway blocks outbound SMTP below the Pro plan; an HTTPS API works on every
plan. Selected in settings when BREVO_API_KEY is set.
"""
import logging
from email.utils import parseaddr

import requests
from django.conf import settings
from django.core.mail.backends.base import BaseEmailBackend

logger = logging.getLogger(__name__)

BREVO_SEND_URL = 'https://api.brevo.com/v3/smtp/email'


def _address(value):
    name, email = parseaddr(value)
    entry = {'email': email}
    if name:
        entry['name'] = name
    return entry


class BrevoEmailBackend(BaseEmailBackend):
    def __init__(self, fail_silently=False, **kwargs):
        super().__init__(fail_silently=fail_silently, **kwargs)
        self.api_key = getattr(settings, 'BREVO_API_KEY', '')
        self.timeout = getattr(settings, 'EMAIL_TIMEOUT', None) or 10

    def send_messages(self, email_messages):
        sent = 0
        for message in email_messages:
            try:
                if self._send(message):
                    sent += 1
            except Exception:
                logger.exception('Brevo email send failed')
                if not self.fail_silently:
                    raise
        return sent

    def _send(self, message):
        recipients = message.to + message.cc + message.bcc
        if not recipients:
            return False

        payload = {
            'sender': _address(message.from_email or settings.DEFAULT_FROM_EMAIL),
            'to': [_address(a) for a in message.to],
            'subject': message.subject,
        }
        if message.cc:
            payload['cc'] = [_address(a) for a in message.cc]
        if message.bcc:
            payload['bcc'] = [_address(a) for a in message.bcc]
        if message.reply_to:
            payload['replyTo'] = _address(message.reply_to[0])

        html = next((content for content, mimetype in getattr(message, 'alternatives', [])
                     if mimetype == 'text/html'), None)
        if message.content_subtype == 'html':
            html = message.body
        else:
            payload['textContent'] = message.body or ' '
        if html:
            payload['htmlContent'] = html

        response = requests.post(
            BREVO_SEND_URL, json=payload, timeout=self.timeout,
            headers={'api-key': self.api_key, 'accept': 'application/json'},
        )
        if response.status_code >= 400:
            raise RuntimeError(f'Brevo returned {response.status_code}: {response.text[:300]}')
        return True
