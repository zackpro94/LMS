"""Forwarding incoming letters to other departments/people, with CC copies."""
import html
import logging

from django.conf import settings
from django.db import transaction

from .models import ActionLog, LetterForward, Notification

logger = logging.getLogger(__name__)


def _name(user):
    return (user.get_full_name() or user.username) if user else ''


def _describe(dept, person):
    parts = [str(p) for p in (dept, _name(person) if person else None) if p]
    return ' / '.join(parts)


@transaction.atomic
def forward_letter(letter, by_user, note, to_department=None, to_person=None,
                   cc_departments=(), cc_users=(), due_date=None):
    """
    Forward a letter and/or send CC copies. Returns the LetterForward record.

    - to_department and/or to_person: the letter moves to the new holder.
      A department-only forward clears the person (the department assigns
      it); a person-only forward keeps the current department.
    - cc_departments / cc_users: get read-only access and a notification.
    - Earlier holders keep read-only access through the forwarding history.
    """
    cc_departments = list(cc_departments or [])
    cc_users = list(cc_users or [])

    forward = LetterForward(
        letter=letter,
        forwarded_by=by_user,
        from_department=letter.assigned_department,
        from_person=letter.assigned_person,
        note=note,
        due_date=due_date,
    )

    changed = False
    if to_department or to_person:
        if to_department:
            letter.assigned_department = to_department
            letter.assigned_person = to_person  # may be None: department assigns it
        else:
            letter.assigned_person = to_person
        forward.to_department = to_department
        forward.to_person = to_person
        changed = True
    if due_date:
        letter.due_date = due_date
        changed = True
    if changed:
        # Full save, like the edit page: Letter.save() may also fill in
        # derived fields (reference number, short code).
        letter.save()

    forward.save()
    if cc_departments:
        forward.cc_departments.set(cc_departments)
        letter.cc_departments.add(*cc_departments)
    if cc_users:
        forward.cc_users.set(cc_users)
        letter.cc_users.add(*cc_users)

    # Audit trail entry (shows in the action timeline and exports)
    pieces = []
    if forward.reassigned:
        pieces.append(f'Forwarded to {_describe(forward.to_department, forward.to_person)}')
    cc_names = [str(d) for d in cc_departments] + [_name(u) for u in cc_users]
    if cc_names:
        pieces.append(f'CC: {", ".join(cc_names)}')
    action_text = '; '.join(pieces) or 'Forwarded'
    ActionLog.objects.create(
        letter=letter,
        action=action_text[:200],
        action_by=by_user,
        notes=note,
    )

    transaction.on_commit(lambda: notify_forward(forward.pk))
    return forward


def _recipients(forward):
    """Return (holders, cc_people, direct) user sets for a forward."""
    holders, cc_people, direct = set(), set(), set()
    if forward.to_person:
        holders.add(forward.to_person)
        direct.add(forward.to_person)
    elif forward.to_department:
        holders.update(forward.to_department.users.filter(is_active=True))

    for dept in forward.cc_departments.all():
        cc_people.update(dept.users.filter(is_active=True))
    for user in forward.cc_users.all():
        cc_people.add(user)
        direct.add(user)

    cc_people -= holders
    if forward.forwarded_by:
        holders.discard(forward.forwarded_by)
        cc_people.discard(forward.forwarded_by)
    direct &= holders | cc_people
    return holders, cc_people, direct


def notify_forward(forward_id):
    """
    Notify new holders and CC recipients: in-app (+ web push) and Telegram for
    everyone; SMS only for people named directly (not whole departments), to
    keep SMS volume and cost down. Each channel respects the user's settings.
    """
    from .push_utils import send_push_notification
    from .sms_utils import send_sms_notification
    from .telegram_utils import send_telegram_message

    try:
        forward = LetterForward.objects.select_related(
            'letter', 'forwarded_by', 'to_department', 'to_person', 'from_person',
        ).get(pk=forward_id)
    except LetterForward.DoesNotExist:
        return

    letter = forward.letter
    holders, cc_people, direct = _recipients(forward)
    by = _name(forward.forwarded_by) or 'Someone'
    ref = letter.reference_no or f'#{letter.pk}'
    path = letter.get_absolute_url()
    site_url = getattr(settings, 'SITE_URL', 'https://lms.pro.et').rstrip('/')
    full_url = f'{site_url}{path}'
    due = forward.due_date or letter.due_date

    for user in holders | cc_people:
        is_cc = user in cc_people
        if is_cc:
            ntype, title = 'letter_cc', f'Copy of letter {ref} (CC)'
            intro = f'{by} sent you a copy of "{letter.subject}" for your information.'
        else:
            ntype, title = 'letter_forwarded', f'Letter forwarded to you: {ref}'
            intro = f'{by} forwarded "{letter.subject}" to you.'
        message = f'{intro}\nNote: {forward.note}'
        if due and not is_cc:
            message += f'\nDue: {due:%Y-%m-%d}'

        try:
            Notification.objects.create(
                recipient=user, notification_type=ntype, title=title,
                message=message, related_letter=letter,
            )
            send_push_notification(user, title, message, path)
        except Exception as e:
            logger.error(f'Forward in-app/push notification failed for {user.pk}: {e}')

        try:
            profile = getattr(user, 'profile', None)
            if profile and profile.telegram_chat_id and profile.telegram_notifications:
                tg = (
                    f"{'📨' if is_cc else '➡️'} <b>{html.escape(title)}</b>\n\n"
                    f"{html.escape(intro)}\n"
                    f"<b>Note:</b> {html.escape(forward.note)}"
                )
                if due and not is_cc:
                    tg += f"\n<b>Due:</b> {due:%Y-%m-%d}"
                tg += f"\n\n<a href='{html.escape(full_url)}'>View Letter</a>"
                send_telegram_message(profile.telegram_chat_id, tg)
        except Exception as e:
            logger.error(f'Forward Telegram notification failed for {user.pk}: {e}')

        if user in direct:
            try:
                sms = f'{"CC" if is_cc else "Forwarded"}: {ref} - {letter.subject[:40]}\nBy: {by[:20]}'
                if due and not is_cc:
                    sms += f'\nDue: {due:%Y-%m-%d}'
                send_sms_notification(user, 'AE LMS', sms, full_url)
            except Exception as e:
                logger.error(f'Forward SMS notification failed for {user.pk}: {e}')

    _notify_previous_holder(forward, holders | cc_people, by, ref, path, full_url)


def _notify_previous_holder(forward, already_notified, by, ref, path, full_url):
    """
    Tell the person who held the letter that someone else moved it away from
    them (in-app, push and Telegram; no SMS). Skipped when they forwarded it
    themselves, still hold it, or are already notified as a holder or CC.
    """
    from .push_utils import send_push_notification
    from .telegram_utils import send_telegram_message

    prev = forward.from_person
    if (not forward.reassigned or not prev or not prev.is_active
            or prev == forward.forwarded_by or prev == forward.to_person
            or prev in already_notified):
        return

    letter = forward.letter
    target = _describe(forward.to_department, forward.to_person) or 'another holder'
    title = f'Letter {ref} was forwarded'
    intro = f'{by} forwarded "{letter.subject}" from you to {target}.'
    message = f'{intro}\nNote: {forward.note}\nYou can still view it.'

    try:
        Notification.objects.create(
            recipient=prev, notification_type='letter_forwarded', title=title,
            message=message, related_letter=letter,
        )
        send_push_notification(prev, title, message, path)
    except Exception as e:
        logger.error(f'Forward notice to previous holder {prev.pk} failed: {e}')

    try:
        profile = getattr(prev, 'profile', None)
        if profile and profile.telegram_chat_id and profile.telegram_notifications:
            send_telegram_message(
                profile.telegram_chat_id,
                f"↪️ <b>{html.escape(title)}</b>\n\n{html.escape(intro)}\n"
                f"<b>Note:</b> {html.escape(forward.note)}\n\n"
                f"<a href='{html.escape(full_url)}'>View Letter</a>",
            )
    except Exception as e:
        logger.error(f'Forward Telegram notice to previous holder {prev.pk} failed: {e}')
