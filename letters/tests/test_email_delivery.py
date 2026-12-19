"""Email delivery: Resend and Brevo API backends, fail-soft sending, admin test email."""
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.test import TestCase, override_settings
from django.urls import reverse

from letters.attachment_reminders import email_delivery_configured
from letters.email_utils import send_notification_email

BREVO = 'letters.email_backends.BrevoEmailBackend'
RESEND = 'letters.email_backends.ResendEmailBackend'


@override_settings(EMAIL_BACKEND=BREVO, BREVO_API_KEY='test-key',
                   DEFAULT_FROM_EMAIL='AE LMS <noreply@auctionethiopia.com>')
class BrevoBackendTests(TestCase):
    @patch('letters.email_backends.requests.post')
    def test_sends_html_and_text_through_api(self, post):
        post.return_value = MagicMock(status_code=201)
        msg = EmailMultiAlternatives('Hello', 'plain body', to=['Hana <hana@example.com>'],
                                     cc=['cc@example.com'])
        msg.attach_alternative('<p>html body</p>', 'text/html')
        self.assertEqual(msg.send(), 1)

        payload = post.call_args.kwargs['json']
        self.assertEqual(post.call_args.args[0], 'https://api.brevo.com/v3/smtp/email')
        self.assertEqual(post.call_args.kwargs['headers']['api-key'], 'test-key')
        self.assertEqual(payload['sender'], {'email': 'noreply@auctionethiopia.com', 'name': 'AE LMS'})
        self.assertEqual(payload['to'], [{'email': 'hana@example.com', 'name': 'Hana'}])
        self.assertEqual(payload['cc'], [{'email': 'cc@example.com'}])
        self.assertEqual(payload['textContent'], 'plain body')
        self.assertEqual(payload['htmlContent'], '<p>html body</p>')
        self.assertEqual(post.call_args.kwargs['timeout'], 10)

    @patch('letters.email_backends.requests.post')
    def test_api_error_is_logged_not_raised_by_notifications(self, post):
        post.return_value = MagicMock(status_code=401, text='unauthorized')
        with self.assertLogs('letters', level='ERROR'):
            ok = send_notification_email('Subject', 'test_email', {'user': User(username='x')},
                                         'hana@example.com')
        self.assertFalse(ok)

    def test_counts_as_configured(self):
        self.assertTrue(email_delivery_configured())


@override_settings(EMAIL_BACKEND=RESEND, RESEND_API_KEY='re_test',
                   DEFAULT_FROM_EMAIL='AE LMS <noreply@lms.com.et>')
class ResendBackendTests(TestCase):
    @patch('letters.email_backends.requests.post')
    def test_sends_html_and_text_through_api(self, post):
        post.return_value = MagicMock(status_code=200)
        msg = EmailMultiAlternatives('Hello', 'plain body', to=['Hana <hana@example.com>'],
                                     cc=['cc@example.com'], reply_to=['help@example.com'])
        msg.attach_alternative('<p>html body</p>', 'text/html')
        self.assertEqual(msg.send(), 1)

        payload = post.call_args.kwargs['json']
        self.assertEqual(post.call_args.args[0], 'https://api.resend.com/emails')
        self.assertEqual(post.call_args.kwargs['headers']['Authorization'], 'Bearer re_test')
        self.assertEqual(payload['from'], 'AE LMS <noreply@lms.com.et>')
        self.assertEqual(payload['to'], ['Hana <hana@example.com>'])
        self.assertEqual(payload['cc'], ['cc@example.com'])
        self.assertEqual(payload['reply_to'], ['help@example.com'])
        self.assertEqual(payload['text'], 'plain body')
        self.assertEqual(payload['html'], '<p>html body</p>')
        self.assertEqual(post.call_args.kwargs['timeout'], 10)

    @patch('letters.email_backends.requests.post')
    def test_api_error_is_logged_not_raised_by_notifications(self, post):
        post.return_value = MagicMock(status_code=403, text='domain not verified')
        with self.assertLogs('letters', level='ERROR'):
            ok = send_notification_email('Subject', 'test_email', {'user': User(username='x')},
                                         'hana@example.com')
        self.assertFalse(ok)

    def test_counts_as_configured(self):
        self.assertTrue(email_delivery_configured())


class TestEmailButtonTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('boss', 'boss@example.com', 'pass')
        self.client.force_login(self.admin)

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_sends_test_email_to_admin(self):
        page = self.client.get(reverse('letters:admin_dashboard'))
        self.assertContains(page, 'Send me a test email')
        resp = self.client.post(reverse('letters:admin_send_test_email'))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['boss@example.com'])
        self.assertIn('Email delivery works', mail.outbox[0].alternatives[0][0])

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.console.EmailBackend')
    def test_button_hidden_without_mail_server(self):
        page = self.client.get(reverse('letters:admin_dashboard'))
        self.assertNotContains(page, 'Send me a test email')
        self.assertContains(page, 'Email is paused')

    def test_staff_cannot_send(self):
        staff = User.objects.create_user('abel', 'abel@example.com', 'pass')
        self.client.force_login(staff)
        resp = self.client.post(reverse('letters:admin_send_test_email'))
        self.assertIn(resp.status_code, (302, 403))
