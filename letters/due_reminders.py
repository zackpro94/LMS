"""
Daily reminder about overdue letters and letters due soon.

Each person gets one digest a day covering the letters they are responsible
for: the assigned person, or, when a letter has no assigned person, the
active staff of its department. Channels and timing come from System Settings.
"""
import datetime
import html
import logging

from django.urls import reverse
from django.utils import timezone

from .models import Letter, Notification, SystemSetting
from .notify import count_sent, deliver, site_url

logger = logging.getLogger(__name__)

NOTIFICATION_TYPE = 'due_reminder'
FINISHED_STATUSES = ['CLOSED', 'ARCHIVED', 'CANCELLED']
MAX_LISTED = 10


def _start_of_day(day):
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time.min))


def letters_needing_reminder(today=None, days_before=None):
    """Open letters (not old archive) that are overdue or due within `days_before` days."""
    today = today or timezone.localdate()
    if days_before is None:
        days_before = SystemSetting.get_settings().due_reminder_days_before
    return (
        Letter.objects
        .filter(due_date__isnull=False, due_date__lte=today + datetime.timedelta(days=days_before),
                is_old_archive=False)
        .exclude(status__in=FINISHED_STATUSES)
        .select_related('assigned_person', 'assigned_department')
        .order_by('due_date')
    )


def _responsible(letter):
    if letter.assigned_person:
        return [letter.assigned_person] if letter.assigned_person.is_active else []
    if letter.assigned_department:
        return list(letter.assigned_department.users.filter(is_active=True).select_related('profile'))
    return []


def _ref(letter):
    return letter.reference_no or f'#{letter.pk}'


def _when(letter, today):
    days = (letter.due_date - today).days
    if days < 0:
        return f'{-days} day(s) overdue'
    if days == 0:
        return 'due today'
    if days == 1:
        return 'due tomorrow'
    return f'due in {days} days'


def _title(letters, today):
    if len(letters) == 1:
        letter = letters[0]
        if letter.due_date < today:
            return f'Overdue: {_ref(letter)}'
        return f'{_when(letter, today).capitalize()}: {_ref(letter)}'
    overdue = sum(1 for l in letters if l.due_date < today)
    soon = len(letters) - overdue
    parts = ([f'{overdue} overdue'] if overdue else []) + ([f'{soon} due soon'] if soon else [])
    return 'Letters: ' + ', '.join(parts)


def _line(letter, today):
    party = (f'From: {letter.sender}' if letter.direction == 'INCOMING' else f'To: {letter.recipient}')
    party = party if party.split(': ', 1)[1] else ''
    parts = [_ref(letter), f'"{letter.subject}"', f'Due {letter.due_date:%Y-%m-%d} ({_when(letter, today)})']
    if party:
        parts.insert(2, party)
    return ' - '.join(parts)


def _content(letters, today):
    listed = letters[:MAX_LISTED]
    more = len(letters) - len(listed)
    title = _title(letters, today)

    message = 'Please follow up on:\n' + '\n'.join(f'- {_line(l, today)}' for l in listed)
    if more > 0:
        message += f'\n...and {more} more.'

    blocks = []
    for l in listed:
        icon = '🔴' if l.due_date < today else '🟡'
        blocks.append(
            f"{icon} <b>{html.escape(_ref(l))}</b> · {html.escape(_when(l, today))}\n"
            f"{html.escape(l.subject)}\n"
            f"Due: {l.due_date:%Y-%m-%d}\n"
            f"<a href='{html.escape(site_url() + l.get_absolute_url())}'>Open letter</a>"
        )
    if more > 0:
        blocks.append(f'…and {more} more.')
    telegram = f"⏰ <b>{html.escape(title)}</b>\n\n" + '\n\n'.join(blocks)

    refs = ', '.join(f'{_ref(l)} ({_when(l, today)})' for l in letters[:3])
    if len(letters) > 3:
        refs += f' +{len(letters) - 3} more'
    return title, message, telegram, refs


def send_due_reminders(today=None, log=None, force=False):
    """Send today's digests; people already reminded today are skipped unless `force` ("Send now")."""
    today = today or timezone.localdate()
    log = log or logger.info
    config = SystemSetting.get_settings()
    channels = {c for c, on in (('telegram', config.due_reminder_telegram),
                                ('sms', config.due_reminder_sms),
                                ('email', config.due_reminder_email)) if on}

    by_user, users = {}, {}
    for letter in letters_needing_reminder(today, config.due_reminder_days_before):
        for user in _responsible(letter):
            by_user.setdefault(user.pk, []).append(letter)
            users[user.pk] = user

    already = set() if force else set(Notification.objects.filter(
        notification_type=NOTIFICATION_TYPE, created_at__gte=_start_of_day(today),
    ).values_list('recipient_id', flat=True))

    results, letter_count = [], 0
    for pk, letters in by_user.items():
        if pk in already:
            continue
        user = users[pk]
        title, message, telegram, sms = _content(letters, today)
        results.append(deliver(
            user, notification_type=NOTIFICATION_TYPE, title=title, message=message,
            channels=channels, letter=letters[0],
            path=letters[0].get_absolute_url() if len(letters) == 1 else reverse('letters:overdue_letters'),
            telegram_html=telegram, sms_text=sms,
            email_template='due_reminder',
            email_context={'rows': [(l, _when(l, today)) for l in letters[:MAX_LISTED]],
                           'more': max(len(letters) - MAX_LISTED, 0), 'title': title, 'today': today},
        ))
        letter_count += len(letters)
        log(f'Due-date reminder sent to {user.username}: {len(letters)} letter(s)')

    SystemSetting.objects.filter(pk=config.pk).update(due_reminder_last_run=timezone.now())
    counts = count_sent(results)
    return {'users': len(results), 'letters': letter_count,
            'telegram': counts.get('telegram', 0), 'sms': counts.get('sms', 0), 'email': counts.get('email', 0)}


def due_reminder_due(now=None):
    now = timezone.localtime(now)
    config = SystemSetting.get_settings()
    if not config.due_reminders_enabled or now.hour < config.due_reminder_hour:
        return False
    last = config.due_reminder_last_run
    return last is None or timezone.localtime(last).date() < now.date()


def due_reminder_preview(today=None):
    today = today or timezone.localdate()
    letters = list(letters_needing_reminder(today))
    people = {u.pk for l in letters for u in _responsible(l)}
    return {
        'overdue': sum(1 for l in letters if l.due_date < today),
        'due_soon': sum(1 for l in letters if l.due_date >= today),
        'users': len(people),
    }
