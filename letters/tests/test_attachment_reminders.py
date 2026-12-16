"""Daily reminders for letters registered without an attachment."""
import datetime
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from letters.attachment_reminders import (
    letters_missing_attachments, send_missing_attachment_reminders,
)
from letters.models import Attachment, Letter, Notification, UserProfile


def _letter(user, ref, days_ago=2, **kwargs):
    fields = dict(direction='INCOMING', date=timezone.localdate(), sender='Ministry of Finance',
                  subject=f'Subject {ref}', reference_no=ref, created_by=user, status='RECEIVED')
    fields.update(kwargs)
    letter = Letter.objects.create(**fields)
    Letter.objects.filter(pk=letter.pk).update(
        created_at=timezone.now() - datetime.timedelta(days=days_ago))
    return letter


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
@patch('letters.sms_utils.send_sms', return_value=True)
@patch('letters.telegram_utils.send_telegram_message', return_value=True)
@patch('letters.push_utils.send_push_notification')
class AttachmentReminderTests(TestCase):
    def setUp(self):
        self.hana = User.objects.create_user('hana', 'hana@example.com', 'pass', first_name='Hana')
        profile, _ = UserProfile.objects.get_or_create(user=self.hana)
        profile.telegram_chat_id = '111'
        profile.telegram_notifications = True
        profile.phone_number = '+251911000000'
        profile.sms_notifications = True
        profile.email_notifications = True
        profile.save()
        self.abel = User.objects.create_user('abel', '', 'pass')

    def test_selects_only_letters_without_attachments(self, push, tg, sms):
        missing = _letter(self.hana, 'IN/1')
        with_file = _letter(self.hana, 'IN/2')
        Attachment.objects.create(letter=with_file, file='letters/attachments/x.pdf', uploaded_by=self.hana)
        _letter(self.hana, 'IN/3', days_ago=0)  # registered today: still has today to scan it
        _letter(self.hana, 'IN/4', is_old_archive=True)
        _letter(self.hana, 'IN/5', status='ARCHIVED')
        self.assertEqual(list(letters_missing_attachments()), [missing])

    def test_one_digest_per_user_on_every_channel(self, push, tg, sms):
        _letter(self.hana, 'IN/1', subject='Tender <b>clarification</b>')
        _letter(self.hana, 'OUT/2', direction='OUTGOING', recipient='Ethio Telecom', sender='')
        _letter(self.abel, 'IN/3')

        counts = send_missing_attachment_reminders()

        self.assertEqual(counts['users'], 2)
        hana_note = Notification.objects.get(recipient=self.hana)
        self.assertEqual(hana_note.notification_type, 'missing_attachment')
        self.assertEqual(hana_note.title, '2 letters are missing attachments')
        self.assertIn('IN/1 (Incoming)', hana_note.message)
        self.assertIn('From: Ministry of Finance', hana_note.message)
        self.assertIn('To: Ethio Telecom', hana_note.message)
        self.assertIn('2 day(s) without attachment', hana_note.message)
        self.assertTrue(Notification.objects.filter(recipient=self.abel).exists())

        # Telegram: only Hana has it linked; subject is escaped, link and /attach tip present.
        self.assertEqual(tg.call_count, 1)
        text = tg.call_args.args[1]
        self.assertIn('Tender &lt;b&gt;clarification&lt;/b&gt;', text)
        self.assertIn('/letters/', text)
        self.assertIn('/attach', text)

        # SMS: one message to Hana listing both references.
        self.assertEqual(sms.call_count, 1)
        self.assertEqual(sms.call_args.args[0], '+251911000000')
        self.assertIn('IN/1, OUT/2', sms.call_args.args[1])

        # Email: Hana only (Abel has no address).
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['hana@example.com'])
        self.assertIn('Ethio Telecom', mail.outbox[0].alternatives[0][0])
        self.assertEqual(push.call_count, 2)

    def test_runs_once_a_day(self, push, tg, sms):
        _letter(self.hana, 'IN/1')
        send_missing_attachment_reminders()
        send_missing_attachment_reminders()
        self.assertEqual(Notification.objects.filter(recipient=self.hana).count(), 1)
        self.assertEqual(sms.call_count, 1)
        # Next day it is sent again.
        send_missing_attachment_reminders(today=timezone.localdate() + datetime.timedelta(days=1))
        self.assertEqual(Notification.objects.filter(recipient=self.hana).count(), 2)

    def test_respects_channel_settings_and_inactive_users(self, push, tg, sms):
        profile = self.hana.profile
        profile.telegram_notifications = False
        profile.sms_notifications = False
        profile.email_notifications = False
        profile.save()
        _letter(self.hana, 'IN/1')
        self.abel.is_active = False
        self.abel.save()
        _letter(self.abel, 'IN/2')

        send_missing_attachment_reminders()

        self.assertEqual(list(Notification.objects.values_list('recipient__username', flat=True)), ['hana'])
        tg.assert_not_called()
        sms.assert_not_called()
        self.assertEqual(mail.outbox, [])

    def test_management_command_and_icon(self, push, tg, sms):
        _letter(self.hana, 'IN/1')
        call_command('send_attachment_reminders', stdout=open('/dev/null', 'w'))
        self.client.login(username='hana', password='pass')
        data = self.client.get(reverse('letters:notification_api')).json()
        self.assertEqual(data['notifications'][0]['icon'], 'bi-file-earmark-x')
        self.assertEqual(data['notifications'][0]['title'], 'Attachment missing: IN/1')
