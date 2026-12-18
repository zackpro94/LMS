from django import template

register = template.Library()

@register.filter
def in_group(user, group_name):
    """Return True if the user belongs to the given auth group."""
    if not user.is_authenticated:
        return False
    return user.groups.filter(name=group_name).exists()


@register.filter
def in_any_group(user, group_names):
    """Return True if the user belongs to any of the comma-separated groups."""
    if not user.is_authenticated:
        return False
    names = [name.strip() for name in group_names.split(',') if name.strip()]
    return user.groups.filter(name__in=names).exists()


@register.filter
def notification_day(moment):
    """'Today', 'Yesterday', a weekday or a date, for grouping notifications."""
    from letters.notification_styles import day_label
    return day_label(moment) if moment else ''


@register.filter
def notification_time(moment):
    """Friendly time for a notification: 'Just now', '5 min ago', 'Yesterday 14:05'."""
    from letters.notification_styles import time_ago
    return time_ago(moment) if moment else ''
