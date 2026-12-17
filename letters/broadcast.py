"""Custom notification broadcasts from super admins to staff, on any channel."""
import html
import logging

from django.conf import settings

from .models import CustomNotificationLog, Notification

logger = logging.getLogger(__name__)

CHANNELS = ('in_app', 'telegram', 'email', 'sms')


def _site_url():
    return getattr(settings, 'SITE_URL', 'https://lms.pro.et').rstrip('/')


def _letter_block(letter):
    if not letter:
        return ''
    ref = letter.reference_no or f'#{letter.pk}'
    return f'Letter: {ref} - {letter.subject}'


def _send_in_app(user, title, message, letter):
    from .push_utils import send_push_notification

    Notification.objects.create(
        recipient=user, notification_type='announcement', title=title,
        message=message, related_letter=letter,
    )
    try:
        send_push_notification(user, title, message, letter.get_absolute_url() if letter else '/notifications/')
    except Exception as e:
        logger.error(f'Broadcast push failed for {user.pk}: {e}')
    return 'sent'


def _send_telegram(user, title, message, letter):
    from .telegram_utils import send_telegram_message

    profile = getattr(user, 'profile', None)
    if not (profile and profile.telegram_chat_id and profile.telegram_notifications):
        return 'skipped'
    text = f"📢 <b>{html.escape(title)}</b>\n\n{html.escape(message)}"
    if letter:
        url = _site_url() + letter.get_absolute_url()
        text += f"\n\n{html.escape(_letter_block(letter))}\n<a href='{html.escape(url)}'>View Letter</a>"
    return 'sent' if send_telegram_message(profile.telegram_chat_id, text) else 'failed'


def _send_email(user, title, message, letter, sender):
    from .attachment_reminders import email_delivery_configured
    from .email_utils import send_notification_email

    profile = getattr(user, 'profile', None)
    if not user.email or (profile and not profile.email_notifications) or not email_delivery_configured():
        return 'skipped'
    ok = send_notification_email(
        subject=f'AE LMS: {title}',
        template_name='announcement',
        context={'user': user, 'title': title, 'message': message, 'letter': letter,
                 'sender': sender, 'site_url': _site_url()},
        recipient_email=user.email,
    )
    return 'sent' if ok else 'failed'


def _send_sms(user, title, message, letter):
    from .sms_utils import send_sms_notification

    profile = getattr(user, 'profile', None)
    if not (profile and profile.phone_number and profile.sms_notifications):
        return 'skipped'
    url = _site_url() + letter.get_absolute_url() if letter else None
    return 'sent' if send_sms_notification(user, f'AE LMS: {title}', message, url) else 'failed'


def send_broadcast(sender, users, title, message, channels, letter=None, target_type='All Staff'):
    """
    Send one announcement to each user on the chosen channels, respecting each
    person's own Telegram/email/SMS preferences. In-app is always included.
    Returns the CustomNotificationLog.
    """
    channels = ['in_app'] + [c for c in CHANNELS if c in channels and c != 'in_app']
    counts = {c: 0 for c in channels}
    details = []

    for user in users:
        result = {}
        for channel in channels:
            try:
                if channel == 'in_app':
                    status = _send_in_app(user, title, message, letter)
                elif channel == 'telegram':
                    status = _send_telegram(user, title, message, letter)
                elif channel == 'email':
                    status = _send_email(user, title, message, letter, sender)
                else:
                    status = _send_sms(user, title, message, letter)
            except Exception as e:
                logger.error(f'Broadcast {channel} failed for {user.pk}: {e}')
                status = 'failed'
            result[channel] = status
            if status == 'sent':
                counts[channel] += 1
        details.append({
            'name': user.get_full_name() or user.username,
            'username': user.username,
            'channels': result,
        })

    return CustomNotificationLog.objects.create(
        sender=sender, title=title, message=message, related_letter=letter,
        channels=channels, target_type=target_type, total_recipients=len(details),
        channel_counts=counts, delivery_details=details,
    )
