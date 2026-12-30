import json
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from letters.models import ActionLog, ApiKey, Department, Letter


@patch('letters.api._notify_assignee')
class ExternalLetterApiTest(TestCase):
    def setUp(self):
        self.service_user = User.objects.create_user(username='auction-report-bot')
        self.finance = Department.objects.create(name='Finance', code='FIN')
        self.legal = Department.objects.create(name='Legal', code='LEG')

        self.alice = User.objects.create_user(
            username='alice', first_name='Alice', last_name='Abebe',
        )
        self.bob = User.objects.create_user(username='bob')
        self.inactive = User.objects.create_user(username='gone', is_active=False)
        self.outsider = User.objects.create_user(username='outsider')
        self.finance.users.add(self.alice, self.bob, self.inactive)
        self.legal.users.add(self.outsider)

        self.api_key = ApiKey(
            name='Auction report', department=self.finance, acting_user=self.service_user,
        )
        self.raw_key = self.api_key.set_new_key()
        self.api_key.save()

        self.people_url = reverse('letters:api_v1_people')
        self.letter_url = reverse('letters:api_v1_outgoing_letter')
        self.year = timezone.now().year % 100

    def _auth(self, key=None):
        return {'HTTP_AUTHORIZATION': f'Bearer {key or self.raw_key}'}

    def _post(self, payload, key=None):
        return self.client.post(
            self.letter_url, data=json.dumps(payload),
            content_type='application/json', **self._auth(key),
        )

    def _valid(self, **overrides):
        payload = {
            'recipient': 'Customs Commission, Bole Branch',
            'subject': 'Bid document sales',
            'assigned_person_id': self.alice.pk,
        }
        payload.update(overrides)
        return payload

    # Keys -----------------------------------------------------------------
    def test_only_hash_is_stored(self, _notify):
        self.api_key.refresh_from_db()
        self.assertTrue(self.raw_key.startswith('lms_'))
        self.assertNotEqual(self.api_key.key_hash, self.raw_key)
        self.assertNotIn(self.raw_key, self.api_key.key_hash)
        self.assertEqual(self.api_key.key_hash, ApiKey.hash_key(self.raw_key))

    def test_missing_key_rejected(self, _notify):
        self.assertEqual(self.client.get(self.people_url).status_code, 401)
        response = self.client.post(
            self.letter_url, data=json.dumps(self._valid()), content_type='application/json',
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(Letter.objects.count(), 0)

    def test_wrong_key_rejected(self, _notify):
        response = self.client.get(self.people_url, **self._auth('lms_not-a-real-key'))
        self.assertEqual(response.status_code, 401)

    def test_inactive_key_rejected(self, _notify):
        self.api_key.is_active = False
        self.api_key.save()
        self.assertEqual(self.client.get(self.people_url, **self._auth()).status_code, 401)

    def test_x_api_key_header_accepted(self, _notify):
        response = self.client.get(self.people_url, HTTP_X_API_KEY=self.raw_key)
        self.assertEqual(response.status_code, 200)

    def test_last_used_is_recorded(self, _notify):
        self.client.get(self.people_url, **self._auth())
        self.api_key.refresh_from_db()
        self.assertIsNotNone(self.api_key.last_used_at)

    # People ---------------------------------------------------------------
    def test_people_lists_only_active_department_members(self, _notify):
        response = self.client.get(self.people_url, **self._auth())
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body['department'], {'name': 'Finance', 'code': 'FIN'})
        self.assertEqual(
            body['people'],
            [
                {'id': self.bob.pk, 'name': 'bob', 'username': 'bob'},
                {'id': self.alice.pk, 'name': 'Alice Abebe', 'username': 'alice'},
            ],
        )

    def test_people_rejects_post(self, _notify):
        response = self.client.post(self.people_url, **self._auth())
        self.assertEqual(response.status_code, 405)

    # Outgoing letters -----------------------------------------------------
    def test_creates_outgoing_letter_with_reference(self, notify):
        response = self._post(self._valid())
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertTrue(body['created'])
        self.assertEqual(body['reference_no'], f'AE/FIN/0001/{self.year:02d}')

        letter = Letter.objects.get(pk=body['id'])
        self.assertEqual(letter.direction, Letter.OUTGOING)
        self.assertEqual(letter.status, Letter.DRAFTED)
        self.assertEqual(letter.assigned_department, self.finance)
        self.assertEqual(letter.assigned_person, self.alice)
        self.assertEqual(letter.created_by, self.service_user)
        self.assertEqual(letter.recipient, 'Customs Commission, Bole Branch')
        self.assertEqual(letter.date, timezone.localdate())
        self.assertTrue(
            ActionLog.objects.filter(letter=letter, action__contains='via API').exists()
        )
        notify.assert_called_once_with(letter)

    def test_department_comes_from_key_not_request(self, _notify):
        response = self._post(self._valid(assigned_department='LEG', department_id=self.legal.pk))
        self.assertEqual(response.status_code, 201)
        letter = Letter.objects.get(pk=response.json()['id'])
        self.assertEqual(letter.assigned_department, self.finance)

    def test_numbers_are_sequential(self, _notify):
        first = self._post(self._valid()).json()['reference_no']
        second = self._post(self._valid()).json()['reference_no']
        self.assertEqual(first, f'AE/FIN/0001/{self.year:02d}')
        self.assertEqual(second, f'AE/FIN/0002/{self.year:02d}')

    def test_same_external_id_returns_same_letter(self, notify):
        first = self._post(self._valid(external_id='batch-1,batch-2'))
        second = self._post(self._valid(external_id='batch-1,batch-2'))
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertFalse(second.json()['created'])
        self.assertEqual(first.json()['reference_no'], second.json()['reference_no'])
        self.assertEqual(Letter.objects.count(), 1)
        self.assertEqual(notify.call_count, 1)

    def test_external_id_is_scoped_per_key(self, _notify):
        other_key = ApiKey(name='Other app', department=self.legal, acting_user=self.service_user)
        other_raw = other_key.set_new_key()
        other_key.save()
        self._post(self._valid(external_id='42'))
        response = self._post(
            self._valid(external_id='42', assigned_person_id=self.outsider.pk), key=other_raw,
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['reference_no'], f'AE/LEG/0001/{self.year:02d}')

    def test_assignee_must_be_in_department(self, _notify):
        response = self._post(self._valid(assigned_person_id=self.outsider.pk))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['field'], 'assigned_person_id')
        self.assertEqual(Letter.objects.count(), 0)

    def test_inactive_assignee_rejected(self, _notify):
        response = self._post(self._valid(assigned_person_id=self.inactive.pk))
        self.assertEqual(response.status_code, 400)

    def test_assignee_is_optional(self, notify):
        payload = self._valid()
        del payload['assigned_person_id']
        response = self._post(payload)
        self.assertEqual(response.status_code, 201)
        self.assertIsNone(Letter.objects.get().assigned_person)

    def test_required_fields(self, _notify):
        for field in ('subject', 'recipient'):
            with self.subTest(field=field):
                response = self._post(self._valid(**{field: '   '}))
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()['field'], field)
        self.assertEqual(Letter.objects.count(), 0)

    def test_bad_values_rejected(self, _notify):
        cases = [
            {'subject': 'x' * 301},
            {'subject': 123},
            {'priority': 'HIGH'},
            {'priority': ['NORMAL']},
            {'letter_type': 'EMAIL'},
            {'assigned_person_id': 'abc'},
            {'assigned_person_id': True},
            {'external_id': 'x' * 101},
        ]
        for case in cases:
            with self.subTest(case=case):
                self.assertEqual(self._post(self._valid(**case)).status_code, 400)
        self.assertEqual(Letter.objects.count(), 0)

    def test_priority_letter_type_and_attention(self, _notify):
        response = self._post(self._valid(
            priority='URGENT', letter_type='HARDCOPY', attention_to='Branch manager',
        ))
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body['priority'], 'URGENT')
        self.assertEqual(body['letter_type'], 'HARDCOPY')
        letter = Letter.objects.get(pk=body['id'])
        self.assertEqual(letter.priority, Letter.URGENT)
        self.assertEqual(letter.letter_type, Letter.HARDCOPY)
        self.assertEqual(letter.attention_to, 'Branch manager')

    def test_defaults_are_normal_and_digital(self, _notify):
        letter = Letter.objects.get(pk=self._post(self._valid()).json()['id'])
        self.assertEqual(letter.priority, Letter.NORMAL)
        self.assertEqual(letter.letter_type, Letter.DIGITAL)

    def test_date_and_status_are_set_by_lms(self, _notify):
        response = self._post(self._valid(date='2020-01-01', status='ARCHIVED'))
        letter = Letter.objects.get(pk=response.json()['id'])
        self.assertEqual(letter.date, timezone.localdate())
        self.assertEqual(letter.status, Letter.DRAFTED)

    # Options --------------------------------------------------------------
    def test_options_list_lms_choices(self, _notify):
        response = self.client.get(reverse('letters:api_v1_options'), **self._auth())
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body['department'], {'name': 'Finance', 'code': 'FIN'})
        self.assertEqual(
            [choice['value'] for choice in body['priorities']],
            [value for value, _label in Letter.PRIORITY_CHOICES],
        )
        self.assertEqual(
            body['letter_types'],
            [{'value': 'HARDCOPY', 'label': 'Hardcopy'}, {'value': 'DIGITAL', 'label': 'Digital'}],
        )
        self.assertEqual(body['default_priority'], 'NORMAL')
        self.assertEqual(body['default_letter_type'], 'DIGITAL')

    def test_options_need_a_key(self, _notify):
        self.assertEqual(self.client.get(reverse('letters:api_v1_options')).status_code, 401)

    def test_invalid_json_rejected(self, _notify):
        response = self.client.post(
            self.letter_url, data='not json', content_type='application/json', **self._auth(),
        )
        self.assertEqual(response.status_code, 400)
        response = self.client.post(
            self.letter_url, data='[1, 2]', content_type='application/json', **self._auth(),
        )
        self.assertEqual(response.status_code, 400)

    def test_letter_rejects_get(self, _notify):
        self.assertEqual(self.client.get(self.letter_url, **self._auth()).status_code, 405)


class ExternalLetterApiNotificationTest(TestCase):
    """Runs the real notification path, which must never block the number."""

    def test_assignee_notification_path_runs(self):
        service_user = User.objects.create_user(username='bot')
        department = Department.objects.create(name='Finance', code='FIN')
        alice = User.objects.create_user(username='alice', email='alice@example.com')
        department.users.add(alice)
        api_key = ApiKey(name='Auction report', department=department, acting_user=service_user)
        raw_key = api_key.set_new_key()
        api_key.save()

        response = self.client.post(
            reverse('letters:api_v1_outgoing_letter'),
            data=json.dumps({
                'recipient': 'Customs', 'subject': 'Bid documents',
                'assigned_person_id': alice.pk,
            }),
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {raw_key}',
        )
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.json()['reference_no'].startswith('AE/FIN/0001/'))

    @patch('letters.email_utils.send_assignment_notification', side_effect=RuntimeError('mail down'))
    def test_failed_notification_still_returns_number(self, _send):
        service_user = User.objects.create_user(username='bot')
        department = Department.objects.create(name='Finance', code='FIN')
        alice = User.objects.create_user(username='alice')
        department.users.add(alice)
        api_key = ApiKey(name='Auction report', department=department, acting_user=service_user)
        raw_key = api_key.set_new_key()
        api_key.save()

        response = self.client.post(
            reverse('letters:api_v1_outgoing_letter'),
            data=json.dumps({'recipient': 'Customs', 'subject': 'Bid', 'assigned_person_id': alice.pk}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {raw_key}',
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(Letter.objects.count(), 1)


class ExternalLetterAttachmentApiTest(TestCase):
    PDF = b'%PDF-1.4\n%test letter\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n'

    def setUp(self):
        import shutil
        import tempfile

        from django.core.files.storage import FileSystemStorage

        from letters.models import Attachment

        self.media_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media_dir, ignore_errors=True)
        field = Attachment._meta.get_field('file')
        original_storage = field.storage
        field.storage = FileSystemStorage(location=self.media_dir)
        self.addCleanup(setattr, field, 'storage', original_storage)

        self.bot = User.objects.create_user(username='bot')
        self.finance = Department.objects.create(name='Finance', code='FIN')
        self.legal = Department.objects.create(name='Legal', code='LEG')
        self.alice = User.objects.create_user(username='alice')
        self.finance.users.add(self.alice)

        self.api_key = ApiKey(name='Auction report', department=self.finance, acting_user=self.bot)
        self.raw_key = self.api_key.set_new_key()
        self.api_key.save()

        with patch('letters.api._notify_assignee'):
            response = self.client.post(
                reverse('letters:api_v1_outgoing_letter'),
                data=json.dumps({
                    'recipient': 'Customs, Adama branch', 'subject': 'Bid documents',
                    'assigned_person_id': self.alice.pk, 'external_id': 'batch-1',
                }),
                content_type='application/json',
                HTTP_AUTHORIZATION=f'Bearer {self.raw_key}',
            )
        self.letter = Letter.objects.get(pk=response.json()['id'])

    def _url(self, letter_id=None):
        return reverse('letters:api_v1_letter_attachment', args=[letter_id or self.letter.pk])

    def _upload(self, content=None, name='letter.pdf', key=None, letter_id=None, **fields):
        from django.core.files.uploadedfile import SimpleUploadedFile

        data = dict(fields)
        if content is not False:
            data['file'] = SimpleUploadedFile(name, self.PDF if content is None else content,
                                              content_type='application/pdf')
        return self.client.post(
            self._url(letter_id), data=data,
            HTTP_AUTHORIZATION=f'Bearer {key or self.raw_key}',
        )

    def test_attaches_pdf_named_after_reference(self):
        response = self._upload()
        self.assertEqual(response.status_code, 201)
        body = response.json()
        attachment = self.letter.attachments.get()
        self.assertEqual(body['id'], attachment.pk)
        expected = self.letter.reference_no.replace('/', '-') + '.pdf'
        self.assertTrue(attachment.filename.startswith(expected[:-4]))
        self.assertTrue(attachment.filename.endswith('.pdf'))
        self.assertEqual(attachment.uploaded_by, self.bot)
        with attachment.file.open('rb') as handle:
            self.assertEqual(handle.read(), self.PDF)
        self.assertTrue(
            ActionLog.objects.filter(letter=self.letter, action='Attachment added via API').exists()
        )
        self.assertEqual(body['updated_fields'], [])

    def test_caller_file_name_is_not_used(self):
        self._upload(name='../../evil.exe.pdf')
        self.assertNotIn('evil', self.letter.attachments.get().filename)

    def test_needs_key(self):
        response = self.client.post(self._url(), data={})
        self.assertEqual(response.status_code, 401)

    def test_only_letters_from_this_key(self):
        other_key = ApiKey(name='Other', department=self.legal, acting_user=self.bot)
        other_raw = other_key.set_new_key()
        other_key.save()
        self.assertEqual(self._upload(key=other_raw).status_code, 404)

        hand_made = Letter.objects.create(
            direction=Letter.OUTGOING, date=timezone.localdate(), recipient='x', subject='y',
            assigned_department=self.finance, created_by=self.bot,
        )
        self.assertEqual(self._upload(letter_id=hand_made.pk).status_code, 404)
        self.assertEqual(self._upload(letter_id=999999).status_code, 404)
        self.assertEqual(self.letter.attachments.count(), 0)

    def test_rejects_non_pdf(self):
        response = self._upload(content=b'MZ\x90\x00 not a pdf', name='letter.pdf')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.letter.attachments.count(), 0)

    def test_rejects_missing_or_empty_file(self):
        self.assertEqual(self._upload(content=False).status_code, 400)
        self.assertEqual(self._upload(content=b'').status_code, 400)

    def test_rejects_too_large(self):
        with patch('letters.api.MAX_ATTACHMENT_BYTES', 10):
            response = self._upload()
        self.assertEqual(response.status_code, 413)
        self.assertEqual(self.letter.attachments.count(), 0)

    def test_get_not_allowed(self):
        response = self.client.get(self._url(), HTTP_AUTHORIZATION=f'Bearer {self.raw_key}')
        self.assertEqual(response.status_code, 405)

    def test_updates_changed_subject_and_recipient(self):
        response = self._upload(subject='Bid documents, corrected', recipient='Customs, Bole branch')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['updated_fields'], ['recipient', 'subject'])
        self.letter.refresh_from_db()
        self.assertEqual(self.letter.subject, 'Bid documents, corrected')
        self.assertEqual(self.letter.recipient, 'Customs, Bole branch')
        self.assertTrue(self.letter.reference_no.startswith('AE/FIN/0001/'))
        log = ActionLog.objects.get(letter=self.letter, action='Letter details updated via API')
        self.assertIn('Customs, Adama branch', log.notes)

    def test_same_subject_and_recipient_change_nothing(self):
        response = self._upload(subject='Bid documents', recipient='Customs, Adama branch')
        self.assertEqual(response.json()['updated_fields'], [])
        self.assertFalse(
            ActionLog.objects.filter(letter=self.letter, action='Letter details updated via API').exists()
        )

    def test_bad_subject_rejected_before_saving(self):
        response = self._upload(subject='   ')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['field'], 'subject')
        response = self._upload(recipient='x' * 201)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.letter.attachments.count(), 0)
        self.letter.refresh_from_db()
        self.assertEqual(self.letter.subject, 'Bid documents')
