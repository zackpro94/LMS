"""
Send one message to one person on several channels: in-app (with web push and
the live pop-up), Telegram, SMS and email. Each person's own Telegram, SMS and
email preferences apply. Used by the scheduled reminders and summaries.
"""
import logging

from django.conf import settings

from .models import Notification

logger = logging.getLogger(__name__)


def site_url():
    return getattr(settings, 'SITE_URL', 'https://lms.pro.et').rstrip('/')


def deliver(user, *, notification_type, title, message, channels, letter=None, path=None,
            telegram_html=None, sms_text=None, email_template=None, email_context=None):
    """
    Returns {channel: 'sent' | 'skipped' | 'failed'} for 'in_app' plus every
    channel in `channels` ('telegram', 'sms', 'email'). In-app always runs.
    """
    from .attachment_reminders import email_delivery_configured
    from .email_utils import send_notification_email
    from .push_utils import send_push_notification
    from .sms_utils import send_sms_notification
    from .telegram_utils import send_telegram_message

    result = {}
    profile = getattr(user, 'profile', None)
    path = path or (letter.get_absolute_url() if letter else '/notifications/')

    try:
        Notification.objects.create(
            recipient=user, notification_type=notification_type, title=title[:200],
            message=message, related_letter=letter,
        )
        result['in_app'] = 'sent'
        try:
            send_push_notification(user, title, message, path)
        except Exception as e:
            logger.error(f'Push to {user.pk} failed: {e}')
    except Exception as e:
        logger.error(f'In-app notification to {user.pk} failed: {e}')
        result['in_app'] = 'failed'

    if 'telegram' in channels:
        if not (telegram_html and profile and profile.telegram_chat_id and profile.telegram_notifications):
            result['telegram'] = 'skipped'
        else:
            try:
                result['telegram'] = 'sent' if send_telegram_message(profile.telegram_chat_id, telegram_html) else 'failed'
            except Exception as e:
                logger.error(f'Telegram to {user.pk} failed: {e}')
                result['telegram'] = 'failed'

    if 'sms' in channels:
        if not (sms_text and profile and profile.phone_number and profile.sms_notifications):
            result['sms'] = 'skipped'
        else:
            try:
                result['sms'] = 'sent' if send_sms_notification(user, f'AE LMS: {title}', sms_text,
                                                                 site_url() + path) else 'failed'
            except Exception as e:
                logger.error(f'SMS to {user.pk} failed: {e}')
                result['sms'] = 'failed'

    if 'email' in channels:
        wants = not profile or profile.email_notifications
        if not (email_template and user.email and wants and email_delivery_configured()):
            result['email'] = 'skipped'
        else:
            context = {'user': user, 'site_url': site_url(), **(email_context or {})}
            result['email'] = 'sent' if send_notification_email(
                f'AE LMS: {title}', email_template, context, user.email) else 'failed'

    return result


def count_sent(results):
    """Sum per-channel 'sent' results over many deliver() calls."""
    counts = {}
    for result in results:
        for channel, status in result.items():
            counts[channel] = counts.get(channel, 0) + (status == 'sent')
    return counts
