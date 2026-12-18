"""
How notifications look and where they lead: one icon and colour per type (used
by the bell menu, the notifications page and the live pop-up), friendly times,
and day group labels.
"""
import datetime

from django.urls import reverse
from django.utils import timezone

# type -> (Bootstrap icon, Bootstrap colour)
STYLES = {
    'letter_assigned': ('bi-envelope-paper', 'primary'),
    'letter_forwarded': ('bi-forward-fill', 'primary'),
    'letter_cc': ('bi-people', 'info'),
    'status_changed': ('bi-arrow-repeat', 'info'),
    'action_added': ('bi-list-check', 'success'),
    'attachment_added': ('bi-paperclip', 'success'),
    'comment_added': ('bi-chat-left-text', 'secondary'),
    'overdue_warning': ('bi-exclamation-triangle', 'danger'),
    'due_reminder': ('bi-alarm', 'danger'),
    'missing_attachment': ('bi-file-earmark-x', 'warning'),
    'announcement': ('bi-megaphone-fill', 'warning'),
    'weekly_summary': ('bi-graph-up-arrow', 'primary'),
}
DEFAULT_STYLE = ('bi-bell', 'secondary')


def style_for(notification_type):
    return STYLES.get(notification_type, DEFAULT_STYLE)


def time_ago(moment, now=None):
    """'Just now', '5 min ago', '3 hours ago', 'Yesterday 14:05', 'Dec 12, 09:30'."""
    now = now or timezone.now()
    seconds = (now - moment).total_seconds()
    if seconds < 60:
        return 'Just now'
    if seconds < 3600:
        return f'{int(seconds // 60)} min ago'
    local, today = timezone.localtime(moment), timezone.localtime(now).date()
    if seconds < 6 * 3600 and local.date() == today:
        hours = int(seconds // 3600)
        return f'{hours} hour{"s" if hours != 1 else ""} ago'
    if local.date() == today:
        return f'Today {local:%H:%M}'
    if local.date() == today - datetime.timedelta(days=1):
        return f'Yesterday {local:%H:%M}'
    if local.year == today.year:
        return f'{local:%b %d, %H:%M}'
    return f'{local:%b %d, %Y}'


def day_label(moment, now=None):
    """Group heading: 'Today', 'Yesterday', 'Monday' (this week) or 'Dec 12, 2026'."""
    day = timezone.localtime(moment).date()
    today = timezone.localtime(now or timezone.now()).date()
    if day == today:
        return 'Today'
    if day == today - datetime.timedelta(days=1):
        return 'Yesterday'
    if today - day < datetime.timedelta(days=7):
        return f'{day:%A}'
    return f'{day:%b %d, %Y}'


def is_digest(message):
    """Daily reminders list one letter per '- ' line; more than one means a digest."""
    return sum(1 for line in (message or '').splitlines() if line.startswith('- ')) > 1


def notification_payload(notification, now=None):
    """What the bell menu and the live pop-up need to show one notification."""
    now = now or timezone.now()
    letter = notification.related_letter
    return {
        'id': notification.id,
        'type': notification.notification_type,
        'type_label': notification.get_notification_type_display(),
        'title': notification.title,
        'message': notification.message,
        'is_read': notification.is_read,
        'created_at': notification.created_at.isoformat(),
        'time_ago': time_ago(notification.created_at, now),
        'day': day_label(notification.created_at, now),
        'icon': notification.icon,
        'color': notification.color,
        'url': reverse('letters:notification_open', args=[notification.id]),
        'detail_url': reverse('letters:notification_detail', args=[notification.id]),
        'letter_ref': (letter.reference_no or '') if letter else '',
    }
