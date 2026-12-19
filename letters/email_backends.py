"""
Email backends that send through an HTTPS API (Resend or Brevo) instead of SMTP.

Railway blocks outbound SMTP below the Pro plan; an HTTPS API works on every
plan. Selected in settings: RESEND_API_KEY first, then BREVO_API_KEY.
"""
import logging
from email.utils import parseaddr

import requests
from django.conf import settings
from django.core.mail.backends.base import BaseEmailBackend

logger = logging.getLogger(__name__)

BREVO_SEND_URL = 'https://api.brevo.com/v3/smtp/email'
RESEND_SEND_URL = 'https://api.resend.com/emails'


def _address(value):
    name, email = parseaddr(value)
    entry = {'email': email}
    if name:
        entry['name'] = name
    return entry


def _html_body(message):
    """The message's HTML version, if it has one."""
    if message.content_subtype == 'html':
        return message.body
    return next((content for content, mimetype in getattr(message, 'alternatives', [])
                 if mimetype == 'text/html'), None)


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

        html = _html_body(message)
        if message.content_subtype != 'html':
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


class ResendEmailBackend(BaseEmailBackend):
    def __init__(self, fail_silently=False, **kwargs):
        super().__init__(fail_silently=fail_silently, **kwargs)
        self.api_key = getattr(settings, 'RESEND_API_KEY', '')
        self.timeout = getattr(settings, 'EMAIL_TIMEOUT', None) or 10

    def send_messages(self, email_messages):
        sent = 0
        for message in email_messages:
            try:
                if self._send(message):
                    sent += 1
            except Exception:
                logger.exception('Resend email send failed')
                if not self.fail_silently:
                    raise
        return sent

    def _send(self, message):
        if not (message.to + message.cc + message.bcc):
            return False

        payload = {
            'from': message.from_email or settings.DEFAULT_FROM_EMAIL,
            'to': list(message.to),
            'subject': message.subject,
        }
        if message.cc:
            payload['cc'] = list(message.cc)
        if message.bcc:
            payload['bcc'] = list(message.bcc)
        if message.reply_to:
            payload['reply_to'] = list(message.reply_to)

        html = _html_body(message)
        if message.content_subtype != 'html':
            payload['text'] = message.body or ' '
        if html:
            payload['html'] = html

        response = requests.post(
            RESEND_SEND_URL, json=payload, timeout=self.timeout,
            headers={'Authorization': f'Bearer {self.api_key}', 'accept': 'application/json'},
        )
        if response.status_code >= 400:
            raise RuntimeError(f'Resend returned {response.status_code}: {response.text[:300]}')
        return True
