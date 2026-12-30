"""
Daily reminders for letters that were registered without any attachment.

Each user who registered such letters gets one digest a day, on every channel
they have turned on: in-app (with web push and the live pop-up), Telegram,
SMS and email. One digest per user, not one message per letter, keeps SMS
volume and cost down when several letters are missing their scans.
"""
import datetime
import html
import logging

from django.conf import settings
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from .models import Letter, Notification, SystemSetting

logger = logging.getLogger(__name__)

NOTIFICATION_TYPE = 'missing_attachment'
SKIPPED_STATUSES = ['ARCHIVED', 'CANCELLED']
MAX_LISTED = 10  # letters spelled out per digest; the rest are counted


def _site_url():
    return getattr(settings, 'SITE_URL', 'https://lms.pro.et').rstrip('/')


# Backends that print or discard mail instead of delivering it.
NON_DELIVERING_EMAIL_BACKENDS = {
    'django.core.mail.backends.console.EmailBackend',
    'django.core.mail.backends.dummy.EmailBackend',
}


def email_delivery_configured():
    """False until a real mail server (SMTP) is set up; email reminders wait until then."""
    return getattr(settings, 'EMAIL_BACKEND', '') not in NON_DELIVERING_EMAIL_BACKENDS


def _start_of_day(day):
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time.min))


def letters_missing_attachments(today=None, grace_days=None):
    """
    Letters with no attachment, registered at least `grace_days` days ago
    (default from System Settings; 1 = registered before today, so a letter
    gets the rest of its first day to be scanned). Old paper archive records
    and archived letters are left out.
    """
    today = today or timezone.localdate()
    if grace_days is None:
        grace_days = SystemSetting.get_settings().attachment_reminder_grace_days
    cutoff = _start_of_day(today - datetime.timedelta(days=max(grace_days, 1) - 1))
    return (
        Letter.objects
        .filter(attachments__isnull=True, is_old_archive=False, created_at__lt=cutoff)
        .exclude(status__in=SKIPPED_STATUSES)
        .select_related('created_by')
        .order_by('created_at')
    )


def _party(letter):
    if letter.direction == 'INCOMING':
        return f'From: {letter.sender}' if letter.sender else ''
    return f'To: {letter.recipient}' if letter.recipient else ''


def _ref(letter):
    return letter.reference_no or f'#{letter.pk}'


def _days_waiting(letter, today):
    return (today - timezone.localtime(letter.created_at).date()).days


def _letter_line(letter, today):
    direction = 'Incoming' if letter.direction == 'INCOMING' else 'Outgoing'
    parts = [f'{_ref(letter)} ({direction})', f'"{letter.subject}"']
    party = _party(letter)
    if party:
        parts.append(party)
    parts.append(f'Date: {letter.date:%Y-%m-%d}')
    parts.append(f'{_days_waiting(letter, today)} day(s) without attachment')
    return ' - '.join(parts)


def _title(letters):
    count = len(letters)
    if count == 1:
        return f'Attachment missing: {_ref(letters[0])}'
    return f'{count} letters are missing attachments'


def _send_in_app(user, letters, today):
    from .push_utils import send_push_notification

    title = _title(letters)
    lines = [_letter_line(l, today) for l in letters[:MAX_LISTED]]
    more = len(letters) - MAX_LISTED
    if more > 0:
        lines.append(f'...and {more} more.')
    message = 'Please upload the scanned letter:\n' + '\n'.join(f'- {line}' for line in lines)

    Notification.objects.create(
        recipient=user, notification_type=NOTIFICATION_TYPE, title=title,
        message=message, related_letter=letters[0],
    )
    path = letters[0].get_absolute_url() if len(letters) == 1 else reverse('letters:letter_list') + '?attachments=without'
    try:
        send_push_notification(user, title, message, path)
    except Exception as e:
        logger.error(f'Attachment reminder push failed for {user.pk}: {e}')


def _send_telegram(user, letters, today):
    from .telegram_utils import send_telegram_message

    profile = getattr(user, 'profile', None)
    if not (profile and profile.telegram_chat_id and profile.telegram_notifications):
        return False

    site = _site_url()
    blocks = []
    for letter in letters[:MAX_LISTED]:
        emoji = '📥' if letter.direction == 'INCOMING' else '📤'
        block = f"{emoji} <b>{html.escape(_ref(letter))}</b>\n{html.escape(letter.subject)}"
        party = _party(letter)
        if party:
            block += f"\n{html.escape(party)}"
        block += (
            f"\nDate: {letter.date:%Y-%m-%d} · {_days_waiting(letter, today)} day(s) without attachment"
            f"\n<a href='{html.escape(site + letter.get_absolute_url())}'>Open letter</a>"
        )
        blocks.append(block)
    more = len(letters) - MAX_LISTED
    if more > 0:
        blocks.append(f'…and {more} more.')

    text = (
        f"📎 <b>{html.escape(_title(letters))}</b>\n\n"
        "These letters you registered have no attachment yet:\n\n"
        + '\n\n'.join(blocks)
        + "\n\nTap <b>📎 Attach files</b> or send /attach to upload from here."
    )
    return bool(send_telegram_message(profile.telegram_chat_id, text))


def _send_sms(user, letters):
    from .sms_utils import send_sms_notification

    refs = ', '.join(_ref(l) for l in letters[:5])
    if len(letters) > 5:
        refs += f' +{len(letters) - 5} more'
    if len(letters) == 1:
        body = f'{refs} - {letters[0].subject[:50]}\nPlease upload the scanned letter.'
        url = _site_url() + letters[0].get_absolute_url()
    else:
        body = f'{refs}\nPlease upload the scanned letters.'
        url = _site_url() + reverse('letters:letter_list') + '?attachments=without'
    return bool(send_sms_notification(user, f'AE LMS: {_title(letters)}', body, url))


def _send_email(user, letters, today):
    from .email_utils import send_notification_email

    profile = getattr(user, 'profile', None)
    if not user.email or (profile and not profile.email_notifications):
        return False
    return send_notification_email(
        subject=f'AE LMS: {_title(letters)}',
        template_name='missing_attachment_reminder',
        context={
            'user': user,
            'rows': [(l, _days_waiting(l, today)) for l in letters[:MAX_LISTED]],
            'more': max(len(letters) - MAX_LISTED, 0),
            'site_url': _site_url(),
        },
        recipient_email=user.email,
    )


def send_missing_attachment_reminders(today=None, log=None, force=False):
    """
    Send today's digests. Safe to run more than once a day: users who already
    got today's reminder are skipped, unless `force` (the dashboard's
    "Send now" button) asks to send to everyone again. Returns a dict of
    counts per channel.
    """
    today = today or timezone.localdate()
    log = log or logger.info
    counts = {'users': 0, 'letters': 0, 'telegram': 0, 'sms': 0, 'email': 0}
    config = SystemSetting.get_settings()
    channels = [
        (name, send) for name, send, on in (
            ('telegram', lambda u, ls: _send_telegram(u, ls, today), config.attachment_reminder_telegram),
            ('sms', lambda u, ls: _send_sms(u, ls), config.attachment_reminder_sms),
            ('email', lambda u, ls: _send_email(u, ls, today),
             config.attachment_reminder_email and email_delivery_configured()),
        ) if on
    ]

    by_user = {}
    for letter in letters_missing_attachments(today, config.attachment_reminder_grace_days):
        by_user.setdefault(letter.created_by_id, []).append(letter)

    already = set() if force else set(Notification.objects.filter(
        notification_type=NOTIFICATION_TYPE,
        created_at__gte=_start_of_day(today),
    ).values_list('recipient_id', flat=True))

    users = get_user_model().objects.filter(pk__in=by_user, is_active=True)
    for user in users:
        if user.pk in already:
            continue
        letters = by_user[user.pk]
        try:
            _send_in_app(user, letters, today)
        except Exception as e:
            logger.error(f'Attachment reminder failed for {user.pk}: {e}')
            continue
        counts['users'] += 1
        counts['letters'] += len(letters)
        for channel, send in channels:
            try:
                if send(user, letters):
                    counts[channel] += 1
            except Exception as e:
                logger.error(f'Attachment reminder {channel} failed for {user.pk}: {e}')
        log(f'Attachment reminder sent to {user.username}: {len(letters)} letter(s)')
    SystemSetting.objects.filter(pk=config.pk).update(attachment_reminder_last_run=timezone.now())
    return counts


def reminder_due(now=None):
    """True when the daily reminder is switched on, its hour has come today and it has not run today."""
    now = timezone.localtime(now)
    config = SystemSetting.get_settings()
    if not config.attachment_reminders_enabled or now.hour < config.attachment_reminder_hour:
        return False
    last = config.attachment_reminder_last_run
    return last is None or timezone.localtime(last).date() < now.date()


def reminder_preview():
    """Counts for the admin dashboard: letters waiting and people who would be reminded."""
    letters = letters_missing_attachments()
    return {
        'letters': letters.count(),
        'users': letters.filter(created_by__is_active=True).values('created_by').distinct().count(),
    }
