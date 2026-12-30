"""
JSON API for other company apps, such as the auction report app.

Each request carries an API key (``Authorization: Bearer <key>``). The key is
bound to one department, so a caller can only list that department's people
and register outgoing letters for that department.
"""
import json
import logging

from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from .models import ActionLog, ApiKey, Attachment, Letter

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 20_000
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024


def _error(message, status, field=None):
    payload = {'error': message}
    if field:
        payload['field'] = field
    return JsonResponse(payload, status=status)


def _key_from_request(request):
    header = request.headers.get('Authorization', '')
    if header.startswith('Bearer '):
        return header[len('Bearer '):].strip()
    return request.headers.get('X-API-Key', '').strip()


def _authenticate(request):
    api_key = ApiKey.authenticate(_key_from_request(request))
    if api_key:
        ApiKey.objects.filter(pk=api_key.pk).update(last_used_at=timezone.now())
    return api_key


def _person_name(user):
    return user.get_full_name() or user.username


def _letter_payload(letter):
    return {
        'id': letter.pk,
        'reference_no': letter.reference_no,
        'subject': letter.subject,
        'recipient': letter.recipient,
        'assigned_person_id': letter.assigned_person_id,
        'date': letter.date.isoformat(),
        'priority': letter.priority,
        'letter_type': letter.letter_type,
        'attention_to': letter.attention_to,
    }


@csrf_exempt
@require_http_methods(['GET'])
def department_people(request):
    """List the active people in the API key's department."""
    api_key = _authenticate(request)
    if not api_key:
        return _error('Invalid or missing API key', 401)

    users = api_key.department.users.filter(is_active=True).order_by(
        'first_name', 'last_name', 'username',
    )
    return JsonResponse({
        'department': {'name': api_key.department.name, 'code': api_key.department.code},
        'people': [
            {'id': user.pk, 'name': _person_name(user), 'username': user.username}
            for user in users
        ],
    })


def _choices(choices):
    return [{'value': value, 'label': str(label)} for value, label in choices]


@csrf_exempt
@require_http_methods(['GET'])
def letter_options(request):
    """
    The choices an outgoing letter takes, so the calling app shows the same
    lists as LMS. The department is fixed by the key.
    """
    api_key = _authenticate(request)
    if not api_key:
        return _error('Invalid or missing API key', 401)

    return JsonResponse({
        'department': {'name': api_key.department.name, 'code': api_key.department.code},
        'priorities': _choices(Letter.PRIORITY_CHOICES),
        'default_priority': Letter.NORMAL,
        'letter_types': _choices(Letter.LETTER_TYPE_CHOICES),
        'default_letter_type': Letter.DIGITAL,
    })


def _clean_text(data, field, max_length, required):
    value = data.get(field, '')
    if value is None:
        value = ''
    if not isinstance(value, str):
        raise ValueError(field, f'{field} must be text')
    value = value.strip()
    if required and not value:
        raise ValueError(field, f'{field} is required')
    if len(value) > max_length:
        raise ValueError(field, f'{field} must be at most {max_length} characters')
    return value


def _validate_letter(data, api_key):
    cleaned = {
        'subject': _clean_text(data, 'subject', 300, required=True),
        'recipient': _clean_text(data, 'recipient', 200, required=True),
        'attention_to': _clean_text(data, 'attention_to', 200, required=False),
        'external_id': _clean_text(data, 'external_id', 100, required=False),
    }

    person_id = data.get('assigned_person_id')
    if person_id in (None, ''):
        cleaned['assigned_person'] = None
    else:
        if isinstance(person_id, bool) or not isinstance(person_id, (int, str)):
            raise ValueError('assigned_person_id', 'assigned_person_id must be a number')
        try:
            person_id = int(person_id)
        except ValueError:
            raise ValueError('assigned_person_id', 'assigned_person_id must be a number')
        person = api_key.department.users.filter(pk=person_id, is_active=True).first()
        if not person:
            raise ValueError('assigned_person_id', 'That person is not in this department')
        cleaned['assigned_person'] = person

    # The date is always today and the status always starts at the first
    # outgoing status; the LMS team moves it on from inside LMS.
    priority = data.get('priority') or Letter.NORMAL
    if not isinstance(priority, str) or priority not in dict(Letter.PRIORITY_CHOICES):
        raise ValueError('priority', 'priority must be one of: ' + ', '.join(dict(Letter.PRIORITY_CHOICES)))
    cleaned['priority'] = priority

    letter_type = data.get('letter_type') or Letter.DIGITAL
    if not isinstance(letter_type, str) or letter_type not in dict(Letter.LETTER_TYPE_CHOICES):
        raise ValueError('letter_type', 'letter_type must be one of: ' + ', '.join(dict(Letter.LETTER_TYPE_CHOICES)))
    cleaned['letter_type'] = letter_type
    return cleaned


def _notify_assignee(letter):
    """Same notifications the LMS screens send when a letter is assigned."""
    if not letter.assigned_person:
        return
    try:
        from .email_utils import send_assignment_notification
        from .views import create_notification

        send_assignment_notification(letter)
        create_notification(
            recipient=letter.assigned_person,
            notification_type='letter_assigned',
            title=f'Letter Assigned: {letter.reference_no}',
            message=f'You have been assigned to letter "{letter.subject}"',
            related_letter=letter,
        )
    except Exception:  # A failed notice must not lose the reference number.
        logger.exception('Could not notify assignee for letter %s', letter.pk)


@csrf_exempt
@require_http_methods(['POST'])
def create_outgoing_letter(request):
    """
    Register an outgoing letter for the API key's department and return its
    reference number. Sending the same ``external_id`` again returns the
    letter that was already registered instead of using up a new number.
    """
    api_key = _authenticate(request)
    if not api_key:
        return _error('Invalid or missing API key', 401)

    if len(request.body) > MAX_BODY_BYTES:
        return _error('Request body is too large', 413)
    try:
        data = json.loads(request.body or b'{}')
    except (json.JSONDecodeError, UnicodeDecodeError):
        return _error('Body must be JSON', 400)
    if not isinstance(data, dict):
        return _error('Body must be a JSON object', 400)

    try:
        cleaned = _validate_letter(data, api_key)
    except ValueError as exc:
        field, message = exc.args
        return _error(message, 400, field=field)

    external_ref = (
        f'{api_key.pk}:{cleaned["external_id"]}' if cleaned['external_id'] else None
    )
    if external_ref:
        existing = Letter.objects.filter(external_ref=external_ref).first()
        if existing:
            return JsonResponse({**_letter_payload(existing), 'created': False})

    try:
        with transaction.atomic():
            letter = Letter.objects.create(
                direction=Letter.OUTGOING,
                letter_type=cleaned['letter_type'],
                status=Letter.DRAFTED,
                date=timezone.localdate(),
                recipient=cleaned['recipient'],
                attention_to=cleaned['attention_to'],
                subject=cleaned['subject'],
                priority=cleaned['priority'],
                assigned_department=api_key.department,
                assigned_person=cleaned['assigned_person'],
                created_by=api_key.acting_user,
                external_ref=external_ref,
            )
            ActionLog.objects.create(
                letter=letter,
                action='Letter created (Outgoing) via API',
                action_by=api_key.acting_user,
                notes=f'Registered by {api_key.name}',
            )
    except IntegrityError:
        # Two identical requests raced; the other one won. Return its letter.
        existing = external_ref and Letter.objects.filter(external_ref=external_ref).first()
        if existing:
            return JsonResponse({**_letter_payload(existing), 'created': False})
        raise

    _notify_assignee(letter)
    return JsonResponse({**_letter_payload(letter), 'created': True}, status=201)


def _safe_pdf_name(letter):
    """A file name built from the reference number, never from caller input alone."""
    import re
    base = letter.reference_no or f'letter-{letter.pk}'
    base = re.sub(r'[^A-Za-z0-9._-]+', '-', base).strip('-') or f'letter-{letter.pk}'
    return f'{base}.pdf'


@csrf_exempt
@require_http_methods(['POST'])
def attach_letter_pdf(request, letter_id):
    """
    Attach a PDF to an outgoing letter that this same API key registered.
    Send it as multipart/form-data with the file in the ``file`` field.
    Optional ``subject`` and ``recipient`` fields update the letter when they
    were changed in the calling app after the number was given.
    """
    api_key = _authenticate(request)
    if not api_key:
        return _error('Invalid or missing API key', 401)

    letter = Letter.objects.filter(
        pk=letter_id,
        direction=Letter.OUTGOING,
        assigned_department=api_key.department,
        external_ref__startswith=f'{api_key.pk}:',
    ).first()
    if not letter:
        # Same answer for "doesn't exist" and "not yours", so ids can't be probed.
        return _error('Letter not found', 404)

    upload = request.FILES.get('file')
    if not upload:
        return _error('Send the PDF in the "file" field', 400, field='file')
    if upload.size > MAX_ATTACHMENT_BYTES:
        return _error(
            f'The PDF must be at most {MAX_ATTACHMENT_BYTES // (1024 * 1024)} MB', 413, field='file',
        )
    if upload.size == 0:
        return _error('The file is empty', 400, field='file')
    head = upload.read(5)
    upload.seek(0)
    if head != b'%PDF-':
        return _error('Only PDF files are accepted', 400, field='file')

    changes = {}
    try:
        for field, max_length in (('subject', 300), ('recipient', 200)):
            if field in request.POST:
                value = _clean_text(request.POST, field, max_length, required=True)
                if value != getattr(letter, field):
                    changes[field] = value
    except ValueError as exc:
        field, message = exc.args
        return _error(message, 400, field=field)

    if changes:
        old = {field: getattr(letter, field) for field in changes}
        for field, value in changes.items():
            setattr(letter, field, value)
        letter.save(update_fields=[*changes, 'updated_at'])
        ActionLog.objects.create(
            letter=letter,
            action='Letter details updated via API',
            action_by=api_key.acting_user,
            notes='; '.join(f'{field}: "{old[field]}" -> "{changes[field]}"' for field in changes),
        )

    upload.name = _safe_pdf_name(letter)
    attachment = Attachment.objects.create(
        letter=letter, file=upload, uploaded_by=api_key.acting_user,
    )
    ActionLog.objects.create(
        letter=letter,
        action='Attachment added via API',
        action_by=api_key.acting_user,
        notes=f'{attachment.filename} from {api_key.name}',
    )
    return JsonResponse({
        'id': attachment.pk,
        'letter_id': letter.pk,
        'reference_no': letter.reference_no,
        'filename': attachment.filename,
        'size': upload.size,
        'subject': letter.subject,
        'recipient': letter.recipient,
        'updated_fields': sorted(changes),
    }, status=201)
