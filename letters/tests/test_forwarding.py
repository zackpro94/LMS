"""Tests for forwarding incoming letters and CC copies."""
import datetime
from unittest.mock import patch

from django.contrib.auth.models import Group, Permission, User
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from letters.forwarding import forward_letter
from letters.models import ActionLog, Department, Letter, LetterForward, Notification, UserProfile
from letters.permissions import user_can_edit_letter, user_can_view_letter
from letters.views import get_user_letter_queryset


class ForwardingTestBase(TestCase):
    def setUp(self):
        self.hr = Department.objects.create(name='Human Resources', code='HR')
        self.fin = Department.objects.create(name='Finance', code='FIN')
        self.legal = Department.objects.create(name='Legal', code='LEG')

        front_desk = Group.objects.create(name='Front Desk')
        perm = Permission.objects.get(
            codename='can_view_all_letters',
            content_type=ContentType.objects.get_for_model(Letter),
        )
        front_desk.permissions.add(perm)

        self.frontdesk = User.objects.create_user(username='frontdesk', password='pass')
        self.frontdesk.groups.add(front_desk)

        self.hr_staff = User.objects.create_user(username='hr_staff', password='pass', first_name='Hana')
        self.hr.users.add(self.hr_staff)
        self.hr_other = User.objects.create_user(username='hr_other', password='pass')
        self.hr.users.add(self.hr_other)
        self.fin_staff = User.objects.create_user(username='fin_staff', password='pass', first_name='Fitsum')
        self.fin.users.add(self.fin_staff)
        self.fin_other = User.objects.create_user(username='fin_other', password='pass')
        self.fin.users.add(self.fin_other)
        self.legal_staff = User.objects.create_user(username='legal_staff', password='pass')
        self.legal.users.add(self.legal_staff)
        self.outsider = User.objects.create_user(username='outsider', password='pass')

        self.letter = Letter.objects.create(
            direction='INCOMING',
            date=timezone.now().date(),
            sender='Ministry',
            subject='Tender clarification',
            reference_no='IN/2026/0100',
            assigned_department=self.hr,
            assigned_person=self.hr_staff,
            created_by=self.frontdesk,
            status='RECEIVED',
        )


class ForwardLetterServiceTests(ForwardingTestBase):
    def test_forward_to_department_moves_letter_and_records_history(self):
        due = datetime.date(2027, 1, 15)
        fw = forward_letter(self.letter, self.hr_staff, 'Please handle pricing',
                            to_department=self.fin, due_date=due)
        self.letter.refresh_from_db()
        self.assertEqual(self.letter.assigned_department, self.fin)
        self.assertIsNone(self.letter.assigned_person)  # department assigns it
        self.assertEqual(self.letter.due_date, due)
        self.assertEqual(fw.from_department, self.hr)
        self.assertEqual(fw.from_person, self.hr_staff)
        self.assertEqual(fw.to_department, self.fin)
        self.assertTrue(fw.reassigned)
        log = ActionLog.objects.filter(letter=self.letter).latest('action_date')
        self.assertIn('Forwarded to Finance', log.action)
        self.assertEqual(log.notes, 'Please handle pricing')

    def test_forward_to_person_only_keeps_department(self):
        forward_letter(self.letter, self.hr_staff, 'Over to you', to_person=self.hr_other)
        self.letter.refresh_from_db()
        self.assertEqual(self.letter.assigned_department, self.hr)
        self.assertEqual(self.letter.assigned_person, self.hr_other)

    def test_cc_only_keeps_assignment(self):
        fw = forward_letter(self.letter, self.hr_staff, 'FYI',
                            cc_departments=[self.legal], cc_users=[self.fin_staff])
        self.letter.refresh_from_db()
        self.assertEqual(self.letter.assigned_department, self.hr)
        self.assertEqual(self.letter.assigned_person, self.hr_staff)
        self.assertFalse(fw.reassigned)
        self.assertEqual(list(self.letter.cc_departments.all()), [self.legal])
        self.assertEqual(list(self.letter.cc_users.all()), [self.fin_staff])
        log = ActionLog.objects.filter(letter=self.letter).latest('action_date')
        self.assertTrue(log.action.startswith('CC: Legal'))


class ForwardingPermissionTests(ForwardingTestBase):
    def test_cc_recipients_can_view_but_not_edit(self):
        forward_letter(self.letter, self.hr_staff, 'FYI',
                       cc_departments=[self.legal], cc_users=[self.fin_staff])
        for user in (self.legal_staff, self.fin_staff):
            self.assertTrue(user_can_view_letter(user, self.letter))
            self.assertFalse(user_can_edit_letter(user, self.letter))
        # Other Finance staff were not copied
        self.assertFalse(user_can_view_letter(self.fin_other, self.letter))
        self.assertFalse(user_can_view_letter(self.outsider, self.letter))

    def test_earlier_holders_keep_read_only_access(self):
        forward_letter(self.letter, self.hr_staff, 'Finance should take this', to_department=self.fin)
        self.letter.refresh_from_db()
        for user in (self.hr_staff, self.hr_other):
            self.assertTrue(user_can_view_letter(user, self.letter))
            self.assertFalse(user_can_edit_letter(user, self.letter))
        self.assertTrue(user_can_edit_letter(self.fin_staff, self.letter))

    def test_shared_letters_in_list_queryset_without_duplicates(self):
        forward_letter(self.letter, self.hr_staff, 'FYI', cc_departments=[self.legal])
        forward_letter(self.letter, self.hr_staff, 'FYI again', cc_users=[self.legal_staff])
        work = get_user_letter_queryset(self.legal_staff)
        shared = get_user_letter_queryset(self.legal_staff, include_shared=True)
        self.assertNotIn(self.letter, work)
        self.assertEqual(list(shared), [self.letter])

    def test_cc_viewer_pages(self):
        forward_letter(self.letter, self.hr_staff, 'FYI', cc_users=[self.fin_staff])
        self.client.login(username='fin_staff', password='pass')
        detail = self.client.get(reverse('letters:letter_detail', args=[self.letter.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, 'Read-only copy')
        self.assertNotContains(detail, reverse('letters:add_action', args=[self.letter.pk]))
        self.assertNotContains(detail, 'id="attachment-form"')
        self.assertNotContains(detail, 'id="forwardModal"')
        self.assertContains(detail, 'Forwarding History')

        edit = self.client.get(reverse('letters:letter_edit', args=[self.letter.pk]))
        self.assertEqual(edit.status_code, 403)

        action = self.client.post(reverse('letters:add_action', args=[self.letter.pk]),
                                  {'action': 'Tried', 'notes': ''})
        self.assertEqual(action.status_code, 404)
        self.assertFalse(ActionLog.objects.filter(action='Tried').exists())

        listing = self.client.get(reverse('letters:incoming_letter_list'))
        self.assertContains(listing, 'Tender clarification')


class ForwardLetterViewTests(ForwardingTestBase):
    def url(self, letter=None):
        return reverse('letters:letter_forward', args=[(letter or self.letter).pk])

    def test_holder_sees_forward_button(self):
        self.client.login(username='hr_staff', password='pass')
        detail = self.client.get(reverse('letters:letter_detail', args=[self.letter.pk]))
        self.assertContains(detail, 'id="forwardModal"')
        self.assertNotContains(detail, 'Read-only copy')

    def test_forward_via_view(self):
        self.client.login(username='hr_staff', password='pass')
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client.post(self.url(), {
                'to_department': self.fin.pk, 'to_person': self.fin_staff.pk,
                'cc_departments': [self.legal.pk], 'note': 'Please reply by Friday',
            })
        self.assertRedirects(resp, self.letter.get_absolute_url(), fetch_redirect_response=False)
        self.letter.refresh_from_db()
        self.assertEqual(self.letter.assigned_department, self.fin)
        self.assertEqual(self.letter.assigned_person, self.fin_staff)
        self.assertEqual(LetterForward.objects.filter(letter=self.letter).count(), 1)

    def test_note_required_and_recipient_required(self):
        self.client.login(username='hr_staff', password='pass')
        self.client.post(self.url(), {'to_department': self.fin.pk, 'note': ''})
        self.client.post(self.url(), {'note': 'Nobody chosen'})
        self.assertFalse(LetterForward.objects.exists())

    def test_cannot_forward_to_current_holder(self):
        self.client.login(username='hr_staff', password='pass')
        self.client.post(self.url(), {'to_person': self.hr_staff.pk, 'note': 'Same'})
        self.assertFalse(LetterForward.objects.exists())

    def test_read_only_viewer_cannot_forward(self):
        forward_letter(self.letter, self.hr_staff, 'FYI', cc_users=[self.fin_staff])
        self.client.login(username='fin_staff', password='pass')
        resp = self.client.post(self.url(), {'to_department': self.legal.pk, 'note': 'Sneaky'})
        self.assertEqual(resp.status_code, 403)
        self.letter.refresh_from_db()
        self.assertEqual(self.letter.assigned_department, self.hr)

    def test_outgoing_letters_cannot_be_forwarded(self):
        outgoing = Letter.objects.create(
            direction='OUTGOING', date=timezone.now().date(), recipient='Bank',
            subject='Statement request', assigned_department=self.hr,
            assigned_person=self.hr_staff, created_by=self.hr_staff,
        )
        self.client.login(username='hr_staff', password='pass')
        resp = self.client.post(self.url(outgoing), {'to_department': self.fin.pk, 'note': 'x'})
        self.assertEqual(resp.status_code, 403)

    def test_closed_letters_cannot_be_forwarded(self):
        Letter.objects.filter(pk=self.letter.pk).update(status='CLOSED')
        self.client.login(username='hr_staff', password='pass')
        resp = self.client.post(self.url(), {'to_department': self.fin.pk, 'note': 'x'})
        self.assertEqual(resp.status_code, 403)


@patch('letters.sms_utils.send_sms_notification')
@patch('letters.telegram_utils.send_telegram_message')
@patch('letters.push_utils.send_push_notification')
class ForwardNotificationTests(ForwardingTestBase):
    def _forward(self, **kwargs):
        with self.captureOnCommitCallbacks(execute=True):
            return forward_letter(self.letter, self.hr_staff, kwargs.pop('note', 'Please act'), **kwargs)

    def test_department_forward_notifies_members_in_app_not_sms(self, push, tg, sms):
        self._forward(to_department=self.fin)
        recipients = set(Notification.objects.filter(
            notification_type='letter_forwarded').values_list('recipient__username', flat=True))
        self.assertEqual(recipients, {'fin_staff', 'fin_other'})
        sms.assert_not_called()  # whole department: no SMS

    def test_named_people_get_sms_and_forwarder_is_skipped(self, push, tg, sms):
        self._forward(to_person=self.hr_other, cc_users=[self.fin_staff, self.hr_staff])
        notified = {n.recipient.username: n.notification_type for n in Notification.objects.all()}
        self.assertEqual(notified, {'hr_other': 'letter_forwarded', 'fin_staff': 'letter_cc'})
        sms_users = {c.args[0].username for c in sms.call_args_list}
        self.assertEqual(sms_users, {'hr_other', 'fin_staff'})

    def test_telegram_message_escapes_note(self, push, tg, sms):
        profile, _ = UserProfile.objects.get_or_create(user=self.fin_staff)
        profile.telegram_chat_id = '12345'
        profile.telegram_notifications = True
        profile.save()
        self._forward(to_person=self.fin_staff, note='Check <b>prices</b> & terms')
        text = tg.call_args.args[1]
        self.assertIn('Check &lt;b&gt;prices&lt;/b&gt; &amp; terms', text)
        self.assertIn('/letters/', text)

    def test_previous_holder_told_when_someone_else_forwards(self, push, tg, sms):
        with self.captureOnCommitCallbacks(execute=True):
            forward_letter(self.letter, self.frontdesk, 'Finance handles this', to_department=self.fin)
        notice = Notification.objects.get(recipient=self.hr_staff)
        self.assertEqual(notice.notification_type, 'letter_forwarded')
        self.assertEqual(notice.title, 'Letter IN/2026/0100 was forwarded')
        self.assertIn('from you to Finance', notice.message)
        self.assertIn('Finance handles this', notice.message)
        self.assertNotIn('hr_staff', {c.args[0].username for c in sms.call_args_list})

    def test_previous_holder_not_told_when_they_forward_or_only_cc(self, push, tg, sms):
        self._forward(to_department=self.fin)  # holder forwards it themselves
        with self.captureOnCommitCallbacks(execute=True):
            forward_letter(self.letter, self.frontdesk, 'FYI', cc_users=[self.legal_staff])  # CC only
        self.assertFalse(Notification.objects.filter(recipient=self.hr_staff).exists())

    def test_previous_holder_cc_gets_single_notice(self, push, tg, sms):
        with self.captureOnCommitCallbacks(execute=True):
            forward_letter(self.letter, self.frontdesk, 'Move', to_person=self.fin_staff,
                           cc_users=[self.hr_staff])
        notices = Notification.objects.filter(recipient=self.hr_staff)
        self.assertEqual([n.notification_type for n in notices], ['letter_cc'])

    def test_forward_notifications_show_their_icons(self, push, tg, sms):
        self._forward(to_person=self.fin_staff, cc_users=[self.legal_staff])
        self.client.login(username='fin_staff', password='pass')
        data = self.client.get(reverse('letters:notification_api')).json()
        self.assertEqual(data['notifications'][0]['icon'], 'bi-forward-fill')
        page = self.client.get(reverse('letters:notification_list'))
        self.assertContains(page, 'bi-forward-fill')
        self.client.login(username='legal_staff', password='pass')
        data = self.client.get(reverse('letters:notification_api')).json()
        self.assertEqual(data['notifications'][0]['icon'], 'bi-people')
