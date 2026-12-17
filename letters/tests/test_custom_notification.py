"""Custom notification broadcasts from super admins."""
import datetime
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from letters.models import CustomNotificationLog, Department, Letter, Notification, UserProfile


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
                   AFROMESSAGE_API_TOKEN='token')
@patch('letters.sms_utils.send_sms', return_value=True)
@patch('letters.telegram_utils.send_telegram_message', return_value=True)
@patch('letters.push_utils.send_push_notification')
class CustomNotificationTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('boss', 'boss@example.com', 'pass')
        self.fin = Department.objects.create(name='Finance', code='FIN')
        self.hana = User.objects.create_user('hana', 'hana@example.com', 'pass', first_name='Hana')
        self.fin.users.add(self.hana)
        profile, _ = UserProfile.objects.get_or_create(user=self.hana)
        profile.telegram_chat_id = '111'
        profile.telegram_notifications = True
        profile.phone_number = '+251911000000'
        profile.sms_notifications = True
        profile.email_notifications = True
        profile.save()
        self.abel = User.objects.create_user('abel', '', 'pass')
        self.gone = User.objects.create_user('gone', 'gone@example.com', 'pass', is_active=False)
        self.url = reverse('letters:custom_notification')
        self.client.force_login(self.admin)

    def post(self, **data):
        base = {'title': 'Office closed', 'message': 'Closed on <b>Friday</b>.', 'recipient_mode': 'all_staff',
                'channels': ['in_app']}
        base.update(data)
        return self.client.post(self.url, base)

    def test_page_and_sidebar_link(self, push, tg, sms):
        page = self.client.get(self.url)
        self.assertContains(page, 'Notification Broadcast')
        self.assertContains(page, 'Custom Notification')  # sidebar

    def test_all_staff_in_app_only(self, push, tg, sms):
        resp = self.post()
        self.assertRedirects(resp, self.url, fetch_redirect_response=False)
        recipients = set(Notification.objects.filter(notification_type='announcement')
                         .values_list('recipient__username', flat=True))
        self.assertEqual(recipients, {'boss', 'hana', 'abel'})  # active staff only, sender included
        tg.assert_not_called()
        sms.assert_not_called()
        self.assertEqual(mail.outbox, [])
        log = CustomNotificationLog.objects.get()
        self.assertEqual((log.total_recipients, log.channel_counts), (3, {'in_app': 3}))
        self.assertEqual(log.sender, self.admin)

    def test_every_channel_respects_preferences(self, push, tg, sms):
        self.post(channels=['in_app', 'telegram', 'email', 'sms'], recipient_mode='selected_staff',
                  staff_ids=[self.hana.pk, self.abel.pk])
        log = CustomNotificationLog.objects.get()
        self.assertEqual(log.channel_counts, {'in_app': 2, 'telegram': 1, 'email': 1, 'sms': 1})
        by_user = {d['username']: d['channels'] for d in log.delivery_details}
        self.assertEqual(by_user['abel'], {'in_app': 'sent', 'telegram': 'skipped', 'email': 'skipped', 'sms': 'skipped'})
        # Telegram text is escaped; SMS goes to Hana's number; email to Hana.
        self.assertIn('Closed on &lt;b&gt;Friday&lt;/b&gt;.', tg.call_args.args[1])
        self.assertEqual(sms.call_args.args[0], '+251911000000')
        self.assertEqual(mail.outbox[0].to, ['hana@example.com'])
        self.assertEqual(mail.outbox[0].subject, 'AE LMS: Office closed')

    def test_by_department_and_letter_link(self, push, tg, sms):
        letter = Letter.objects.create(direction='INCOMING', date=timezone.localdate(), sender='Ministry',
                                       subject='Tender', reference_no='IN/2026/0100', created_by=self.admin)
        self.post(recipient_mode='by_department', departments=[self.fin.pk], letter_reference='in/2026/0100')
        note = Notification.objects.get(notification_type='announcement')
        self.assertEqual((note.recipient, note.related_letter), (self.hana, letter))
        self.assertEqual(CustomNotificationLog.objects.get().target_type, 'Departments: Finance')

    def test_validation_errors_keep_the_form(self, push, tg, sms):
        resp = self.post(title='', message='')
        self.assertEqual(resp.status_code, 400)
        self.assertContains(resp, 'Please enter a title.', status_code=400)
        resp = self.post(recipient_mode='selected_staff', message='Keep me')
        self.assertContains(resp, 'Please select at least one person.', status_code=400)
        self.assertContains(resp, 'Keep me', status_code=400)
        resp = self.post(letter_reference='NOPE/1')
        self.assertContains(resp, 'No letter found', status_code=400)
        self.assertFalse(Notification.objects.exists())

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.console.EmailBackend')
    def test_email_skipped_without_mail_service(self, push, tg, sms):
        self.post(channels=['in_app', 'email'], recipient_mode='selected_staff', staff_ids=[self.hana.pk])
        self.assertEqual(CustomNotificationLog.objects.get().channel_counts['email'], 0)

    def test_log_detail_json(self, push, tg, sms):
        self.post()
        log = CustomNotificationLog.objects.get()
        data = self.client.get(reverse('letters:custom_notification_log_detail', args=[log.pk])).json()
        self.assertEqual(data['title'], 'Office closed')
        self.assertEqual(data['total_recipients'], 3)

    def test_only_superusers(self, push, tg, sms):
        staff_admin = User.objects.create_user('staffadmin', password='pass', is_staff=True)
        self.client.force_login(staff_admin)
        self.assertIn(self.client.get(self.url).status_code, (302, 403))
        self.assertIn(self.post().status_code, (302, 403))
        self.assertFalse(Notification.objects.exists())

    def test_announcement_icon(self, push, tg, sms):
        self.post()
        self.client.force_login(self.hana)
        data = self.client.get(reverse('letters:notification_api')).json()
        self.assertEqual(data['notifications'][0]['icon'], 'bi-megaphone-fill')
