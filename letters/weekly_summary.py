"""
Weekly summary of letter activity for admins (superusers and the Admin group):
organisation-wide numbers for the past 7 days plus a breakdown per department.
Day, hour and channels come from System Settings.
"""
import datetime
import html
import logging

from django.contrib.auth import get_user_model
from django.db.models import Count, Q
from django.urls import reverse
from django.utils import timezone

from .models import Department, Letter, Notification, SystemSetting
from .notify import count_sent, deliver, site_url

logger = logging.getLogger(__name__)

NOTIFICATION_TYPE = 'weekly_summary'
OPEN_EXCLUDED = ['CLOSED', 'ARCHIVED', 'CANCELLED']


def summary_recipients():
    User = get_user_model()
    return (User.objects.filter(is_active=True)
            .filter(Q(is_superuser=True) | Q(groups__name='Admin'))
            .select_related('profile').distinct())


def build_summary(today=None):
    """Numbers for the 7 days before `today` (today not included)."""
    today = today or timezone.localdate()
    start = today - datetime.timedelta(days=7)
    start_dt = timezone.make_aware(datetime.datetime.combine(start, datetime.time.min))
    end_dt = timezone.make_aware(datetime.datetime.combine(today, datetime.time.min))
    week = Q(created_at__gte=start_dt, created_at__lt=end_dt)

    letters = Letter.objects.filter(is_old_archive=False)
    open_letters = letters.exclude(status__in=OPEN_EXCLUDED)
    totals = {
        'new_incoming': letters.filter(week, direction='INCOMING').count(),
        'new_outgoing': letters.filter(week, direction='OUTGOING').count(),
        'closed': letters.filter(status='CLOSED', updated_at__gte=start_dt, updated_at__lt=end_dt).count(),
        'open': open_letters.count(),
        'overdue': open_letters.filter(due_date__lt=today).count(),
        'due_next_week': open_letters.filter(due_date__gte=today,
                                             due_date__lt=today + datetime.timedelta(days=7)).count(),
        'no_attachment': open_letters.filter(attachments__isnull=True).count(),
    }

    dept_rows = []
    depts = Department.objects.annotate(
        new=Count('letters', filter=Q(letters__is_old_archive=False,
                                      letters__created_at__gte=start_dt, letters__created_at__lt=end_dt),
                  distinct=True),
        open=Count('letters', filter=Q(letters__is_old_archive=False) & ~Q(letters__status__in=OPEN_EXCLUDED),
                   distinct=True),
        overdue=Count('letters', filter=Q(letters__is_old_archive=False, letters__due_date__lt=today)
                      & ~Q(letters__status__in=OPEN_EXCLUDED), distinct=True),
    ).order_by('-overdue', '-open', 'name')
    for d in depts:
        if d.new or d.open or d.overdue:
            dept_rows.append({'name': d.name, 'new': d.new, 'open': d.open, 'overdue': d.overdue})

    return {'start': start, 'end': today - datetime.timedelta(days=1), 'totals': totals, 'departments': dept_rows}


def _content(summary):
    t = summary['totals']
    period = f"{summary['start']:%b %d} – {summary['end']:%b %d, %Y}"
    title = f'Weekly summary: {period}'
    lines = [
        f"New letters: {t['new_incoming']} incoming, {t['new_outgoing']} outgoing",
        f"Closed: {t['closed']}",
        f"Open now: {t['open']} ({t['overdue']} overdue, {t['due_next_week']} due in the next 7 days)",
        f"Without attachment: {t['no_attachment']}",
    ]
    if summary['departments']:
        lines.append('')
        lines.append('By department (new / open / overdue):')
        lines += [f"- {d['name']}: {d['new']} / {d['open']} / {d['overdue']}" for d in summary['departments'][:15]]
    message = '\n'.join(lines)

    tg = [f"📊 <b>{html.escape(title)}</b>", '',
          f"📥 New incoming: <b>{t['new_incoming']}</b>",
          f"📤 New outgoing: <b>{t['new_outgoing']}</b>",
          f"✅ Closed: <b>{t['closed']}</b>",
          f"📂 Open now: <b>{t['open']}</b>",
          f"🔴 Overdue: <b>{t['overdue']}</b>",
          f"🟡 Due in the next 7 days: <b>{t['due_next_week']}</b>",
          f"📎 Without attachment: <b>{t['no_attachment']}</b>"]
    if summary['departments']:
        tg += ['', '<b>By department</b> (new / open / overdue)']
        tg += [f"• {html.escape(d['name'])}: {d['new']} / {d['open']} / {d['overdue']}"
               for d in summary['departments'][:15]]
    tg += ['', f"<a href='{html.escape(site_url() + reverse('letters:reports'))}'>Open reports</a>"]
    return title, message, '\n'.join(tg)


def send_weekly_summary(today=None, log=None):
    log = log or logger.info
    config = SystemSetting.get_settings()
    channels = {c for c, on in (('telegram', config.weekly_summary_telegram),
                                ('email', config.weekly_summary_email)) if on}
    summary = build_summary(today)
    title, message, telegram = _content(summary)

    results = []
    for user in summary_recipients():
        results.append(deliver(
            user, notification_type=NOTIFICATION_TYPE, title=title, message=message, channels=channels,
            path=reverse('letters:reports'), telegram_html=telegram,
            email_template='weekly_summary', email_context={'summary': summary, 'title': title},
        ))
    log(f'Weekly summary sent to {len(results)} admin(s)')
    SystemSetting.objects.filter(pk=config.pk).update(weekly_summary_last_run=timezone.now())
    counts = count_sent(results)
    return {'users': len(results), 'telegram': counts.get('telegram', 0), 'email': counts.get('email', 0)}


def _scheduled_this_week(now, config):
    monday = now.date() - datetime.timedelta(days=now.weekday())
    day = monday + datetime.timedelta(days=config.weekly_summary_weekday)
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time(hour=config.weekly_summary_hour)))


def weekly_summary_due(now=None):
    """True once this week's day and hour have come and it has not been sent since."""
    now = timezone.localtime(now)
    config = SystemSetting.get_settings()
    if not config.weekly_summary_enabled:
        return False
    scheduled = _scheduled_this_week(now, config)
    if now < scheduled:
        return False
    last = config.weekly_summary_last_run
    return last is None or last < scheduled
