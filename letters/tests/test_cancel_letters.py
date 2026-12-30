import json
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import Group, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from letters.models import ActionLog, ApiKey, Department, Letter


class CancelLetterTestBase(TestCase):
    def setUp(self):
        self.dept = Department.objects.create(name='Finance', code='FIN')
        self.admin_group = Group.objects.create(name='Admin')
        self.staff_group = Group.objects.create(name='Department Staff')

        self.admin = User.objects.create_user(username='admin', password='pass')
        self.admin.groups.add(self.admin_group)
        self.superuser = User.objects.create_user(
            username='root', password='pass', is_superuser=True, is_staff=True,
        )
        self.creator = User.objects.create_user(username='creator', password='pass')
        self.assignee = User.objects.create_user(username='assignee', password='pass')
        self.colleague = User.objects.create_user(username='colleague', password='pass')
        for user in (self.creator, self.assignee, self.colleague):
            user.groups.add(self.staff_group)
            self.dept.users.add(user)

    def make_letter(self, **overrides):
        values = dict(
            direction=Letter.OUTGOING,
            date=timezone.localdate(),
            recipient='Customs Commission',
            subject='Bid documents',
            assigned_department=self.dept,
            assigned_person=self.assignee,
            created_by=self.creator,
        )
        values.update(overrides)
        return Letter.objects.create(**values)

    def cancel(self, letter, user, reason='Registered twice'):
        self.client.force_login(user)
        return self.client.post(reverse('letters:letter_cancel', args=[letter.pk]), {'reason': reason})


class CancelModelTest(CancelLetterTestBase):
    def test_cancel_keeps_letter_and_number(self):
        letter = self.make_letter()
        number = letter.reference_no
        self.assertTrue(letter.cancel(self.assignee, '  Wrong recipient  '))

        letter.refresh_from_db()
        self.assertEqual(letter.status, Letter.CANCELLED)
        self.assertEqual(letter.reference_no, number)
        self.assertEqual(letter.cancelled_by, self.assignee)
        self.assertIsNotNone(letter.cancelled_at)
        self.assertEqual(letter.cancellation_reason, 'Wrong recipient')
        self.assertEqual(letter.status_before_cancel, Letter.DRAFTED)
        log = ActionLog.objects.filter(letter=letter, action__startswith='Letter cancelled').get()
        self.assertEqual(log.notes, 'Wrong recipient')
        self.assertEqual(log.action_by, self.assignee)

    def test_cancel_twice_does_nothing(self):
        letter = self.make_letter()
        self.assertTrue(letter.cancel(self.assignee))
        self.assertFalse(letter.cancel(self.admin))
        letter.refresh_from_db()
        self.assertEqual(letter.cancelled_by, self.assignee)

    def test_numbers_never_reused_after_cancel_or_delete(self):
        year = timezone.now().year % 100
        first = self.make_letter()
        second = self.make_letter()
        self.assertEqual(second.reference_no, f'AE/FIN/0002/{year:02d}')

        second.cancel(self.assignee)
        third = self.make_letter()
        self.assertEqual(third.reference_no, f'AE/FIN/0003/{year:02d}')

        # Even a deleted last letter's number is not handed out again.
        third.delete()
        fourth = self.make_letter()
        self.assertEqual(fourth.reference_no, f'AE/FIN/0004/{year:02d}')
        self.assertEqual(first.reference_no, f'AE/FIN/0001/{year:02d}')

    def test_restore_goes_back_to_earlier_status(self):
        letter = self.make_letter(status=Letter.SUBMITTED)
        letter.cancel(self.assignee, 'oops')
        self.assertTrue(letter.restore(self.admin))
        letter.refresh_from_db()
        self.assertEqual(letter.status, Letter.SUBMITTED)
        self.assertIsNone(letter.cancelled_at)
        self.assertIsNone(letter.cancelled_by)
        self.assertEqual(letter.cancellation_reason, '')
        self.assertTrue(ActionLog.objects.filter(letter=letter, action__startswith='Cancel undone').exists())

    def test_cancelled_letter_is_not_overdue(self):
        letter = self.make_letter(due_date=timezone.localdate() - timedelta(days=3))
        self.assertTrue(letter.is_overdue)
        letter.cancel(self.assignee)
        self.assertFalse(letter.is_overdue)

    def test_incoming_letter_can_be_cancelled(self):
        letter = self.make_letter(direction=Letter.INCOMING, sender='Ministry', recipient='', status=Letter.RECEIVED)
        letter.cancel(self.assignee)
        letter.restore(self.admin)
        letter.refresh_from_db()
        self.assertEqual(letter.status, Letter.RECEIVED)


class CancelViewTest(CancelLetterTestBase):
    def test_assignee_creator_and_admin_can_cancel(self):
        for user in (self.assignee, self.creator, self.admin, self.superuser):
            letter = self.make_letter()
            response = self.cancel(letter, user)
            self.assertRedirects(response, letter.get_absolute_url(), fetch_redirect_response=False)
            letter.refresh_from_db()
            self.assertEqual(letter.status, Letter.CANCELLED, user.username)
            self.assertEqual(letter.cancelled_by, user)

    def test_other_staff_cannot_cancel(self):
        letter = self.make_letter()
        self.cancel(letter, self.colleague)
        letter.refresh_from_db()
        self.assertEqual(letter.status, Letter.DRAFTED)

    def test_cancel_needs_post(self):
        letter = self.make_letter()
        self.client.force_login(self.assignee)
        response = self.client.get(reverse('letters:letter_cancel', args=[letter.pk]))
        self.assertEqual(response.status_code, 405)

    def test_only_admin_can_undo(self):
        letter = self.make_letter()
        letter.cancel(self.assignee)
        url = reverse('letters:letter_restore', args=[letter.pk])

        self.client.force_login(self.assignee)
        self.client.post(url)
        letter.refresh_from_db()
        self.assertEqual(letter.status, Letter.CANCELLED)

        self.client.force_login(self.admin)
        self.client.post(url)
        letter.refresh_from_db()
        self.assertEqual(letter.status, Letter.DRAFTED)

    def test_detail_page_shows_cancelled_banner(self):
        letter = self.make_letter()
        letter.cancel(self.assignee, 'Duplicate of an earlier letter')
        self.client.force_login(self.admin)
        page = self.client.get(letter.get_absolute_url())
        self.assertContains(page, 'ተሰርዟል')
        self.assertContains(page, 'Duplicate of an earlier letter')
        self.assertContains(page, reverse('letters:letter_restore', args=[letter.pk]))
        self.assertNotContains(page, reverse('letters:letter_edit', args=[letter.pk]))
        self.assertNotContains(page, 'id="cancelLetterModal"')

    def test_detail_page_offers_cancel(self):
        letter = self.make_letter()
        self.client.force_login(self.assignee)
        page = self.client.get(letter.get_absolute_url())
        self.assertContains(page, 'id="cancelLetterModal"')
        self.assertContains(page, reverse('letters:letter_cancel', args=[letter.pk]))

    def test_cancelled_letter_cannot_be_edited(self):
        letter = self.make_letter()
        letter.cancel(self.assignee)
        self.client.force_login(self.admin)
        response = self.client.get(reverse('letters:letter_edit', args=[letter.pk]))
        self.assertRedirects(response, letter.get_absolute_url(), fetch_redirect_response=False)

    def test_cancelled_letter_status_cannot_change_but_notes_can(self):
        letter = self.make_letter()
        letter.cancel(self.assignee)
        self.client.force_login(self.admin)
        url = reverse('letters:add_action', args=[letter.pk])

        self.client.post(url, {'action': '', 'notes': '', 'new_status': 'SUBMITTED'})
        letter.refresh_from_db()
        self.assertEqual(letter.status, Letter.CANCELLED)

        self.client.post(url, {'action': '', 'notes': 'Called the customer', 'new_status': ''})
        self.assertTrue(ActionLog.objects.filter(letter=letter, notes='Called the customer').exists())

    def test_cancelled_letters_listed_and_filterable(self):
        open_letter = self.make_letter(subject='Still open')
        cancelled = self.make_letter(subject='Cancelled one')
        cancelled.cancel(self.assignee)
        self.client.force_login(self.admin)

        page = self.client.get(reverse('letters:letter_list'))
        self.assertContains(page, 'Cancelled one')
        self.assertContains(page, 'Still open')
        self.assertContains(page, 'badge-status--cancelled')

        page = self.client.get(reverse('letters:letter_list'), {'status': 'CANCELLED'})
        self.assertContains(page, 'Cancelled one')
        self.assertNotContains(page, 'Still open')
        self.assertTrue(open_letter.pk)

    def test_overdue_list_skips_cancelled(self):
        due = timezone.localdate() - timedelta(days=2)
        self.make_letter(subject='Late and open', due_date=due)
        late = self.make_letter(subject='Late but cancelled', due_date=due)
        late.cancel(self.assignee)
        self.client.force_login(self.admin)
        page = self.client.get(reverse('letters:overdue_letters'))
        self.assertContains(page, 'Late and open')
        self.assertNotContains(page, 'Late but cancelled')

    def test_delete_page_suggests_cancel(self):
        letter = self.make_letter()
        self.client.force_login(self.superuser)
        page = self.client.get(reverse('letters:letter_delete', args=[letter.pk]))
        self.assertContains(page, 'Cancel it instead')
        self.assertContains(page, reverse('letters:letter_cancel', args=[letter.pk]))


class BulkCancelTest(CancelLetterTestBase):
    def test_bulk_cancel_only_letters_user_may_cancel(self):
        mine = self.make_letter()
        not_mine = self.make_letter(assigned_person=self.colleague, created_by=self.colleague)
        self.client.force_login(self.assignee)
        self.client.post(reverse('letters:bulk_action'), {
            'action': 'cancel', 'letter_ids': [mine.pk, not_mine.pk],
        })
        mine.refresh_from_db()
        not_mine.refresh_from_db()
        self.assertEqual(mine.status, Letter.CANCELLED)
        self.assertEqual(not_mine.status, Letter.DRAFTED)

    def test_bulk_reopen_and_archive_skip_cancelled(self):
        letter = self.make_letter()
        letter.cancel(self.assignee)
        self.client.force_login(self.admin)
        for action in ('reopen', 'archive', 'close'):
            self.client.post(reverse('letters:bulk_action'), {
                'action': action, 'letter_ids': [letter.pk],
            })
            letter.refresh_from_db()
            self.assertEqual(letter.status, Letter.CANCELLED, action)


class ReminderSkipTest(CancelLetterTestBase):
    def test_reminder_lists_skip_cancelled(self):
        from letters import attachment_reminders, due_reminders, weekly_summary
        self.assertIn('CANCELLED', due_reminders.FINISHED_STATUSES)
        self.assertIn('CANCELLED', attachment_reminders.SKIPPED_STATUSES)
        self.assertIn('CANCELLED', weekly_summary.OPEN_EXCLUDED)


@patch('letters.api._notify_assignee')
class CancelledLetterApiTest(CancelLetterTestBase):
    PDF = b'%PDF-1.4\n%test\ntrailer<<>>\n%%EOF\n'

    def setUp(self):
        super().setUp()
        import shutil
        import tempfile

        from django.core.files.storage import FileSystemStorage

        from letters.models import Attachment

        media_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, media_dir, ignore_errors=True)
        field = Attachment._meta.get_field('file')
        original = field.storage
        field.storage = FileSystemStorage(location=media_dir)
        self.addCleanup(setattr, field, 'storage', original)

        self.bot = User.objects.create_user(username='bot')
        self.api_key = ApiKey(name='Auction report', department=self.dept, acting_user=self.bot)
        self.raw_key = self.api_key.set_new_key()
        self.api_key.save()

    def register(self, external_id='bid:batch-1'):
        return self.client.post(
            reverse('letters:api_v1_outgoing_letter'),
            data=json.dumps({
                'recipient': 'Customs', 'subject': 'Bid documents',
                'assigned_person_id': self.assignee.pk, 'external_id': external_id,
            }),
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {self.raw_key}',
        )

    def attach(self, letter_id):
        return self.client.post(
            reverse('letters:api_v1_letter_attachment', args=[letter_id]),
            data={'file': SimpleUploadedFile('l.pdf', self.PDF, content_type='application/pdf')},
            HTTP_AUTHORIZATION=f'Bearer {self.raw_key}',
        )

    def test_same_batch_after_cancel_gets_new_number(self, _notify):
        first = self.register().json()
        self.assertEqual(first['status'], Letter.DRAFTED)
        again = self.register().json()
        self.assertEqual(again['id'], first['id'])
        self.assertFalse(again['created'])

        Letter.objects.get(pk=first['id']).cancel(self.assignee, 'Wrong amount')

        response = self.register()
        self.assertEqual(response.status_code, 201)
        fresh = response.json()
        self.assertTrue(fresh['created'])
        self.assertNotEqual(fresh['id'], first['id'])
        self.assertNotEqual(fresh['reference_no'], first['reference_no'])

        old = Letter.objects.get(pk=first['id'])
        self.assertEqual(old.status, Letter.CANCELLED)
        self.assertEqual(old.reference_no, first['reference_no'])
        self.assertTrue(old.external_ref.startswith(f'{self.api_key.pk}:bid:batch-1~cancelled~'))
        self.assertEqual(
            Letter.objects.get(pk=fresh['id']).external_ref, f'{self.api_key.pk}:bid:batch-1',
        )

        # Asking a third time returns the new letter, not another one.
        third = self.register().json()
        self.assertEqual(third['id'], fresh['id'])
        self.assertFalse(third['created'])

    def test_pdf_cannot_be_attached_to_cancelled_letter(self, _notify):
        letter_id = self.register().json()['id']
        Letter.objects.get(pk=letter_id).cancel(self.assignee)
        response = self.attach(letter_id)
        self.assertEqual(response.status_code, 409)
        self.assertIn('cancelled', response.json()['error'])
        self.assertEqual(Letter.objects.get(pk=letter_id).attachments.count(), 0)

    def test_pdf_still_attaches_to_open_letter(self, _notify):
        letter_id = self.register().json()['id']
        self.assertEqual(self.attach(letter_id).status_code, 201)
