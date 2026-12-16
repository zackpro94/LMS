"""Unit tests for the Telegram bot /attach archive attachment flow."""
from unittest.mock import patch
from django.test import TestCase
from django.contrib.auth import get_user_model
from django.utils import timezone
from letters.models import Letter, UserProfile, SMSVerificationCode, Attachment
from letters.telegram_utils import (
    handle_telegram_webhook,
    _clear_session,
    STATE_AWAITING_PHONE,
    STATE_AWAITING_OTP,
    STATE_AWAITING_REF,
    STATE_AWAITING_ATTACHMENT,
    _get_session,
)

User = get_user_model()


class TelegramAttachFlowTestCase(TestCase):
    def setUp(self):
        self.chat_id = '123456789'
        _clear_session(self.chat_id)

        # Create user with profile & phone number
        self.user = User.objects.create_user(
            username='teststaff',
            password='Password123!',
            first_name='Abebe',
            last_name='Bikila'
        )
        self.profile, _ = UserProfile.objects.get_or_create(user=self.user)
        self.profile.phone_number = '0911223344'
        self.profile.save()

        # Create an old archive letter
        self.archive_letter = Letter.objects.create(
            subject='Old Contract Archive 1998',
            direction=Letter.INCOMING,
            date=timezone.now().date(),
            sender='Ministry of Construction',
            reference_no='AE/OLD/0042/98',
            is_old_archive=True,
            created_by=self.user
        )

    def tearDown(self):
        _clear_session(self.chat_id)

    @patch('letters.telegram_utils.delete_telegram_messages')
    @patch('letters.telegram_utils.send_telegram_message')
    @patch('letters.sms_utils.send_sms', return_value=True)
    def test_complete_attach_flow(self, mock_sms, mock_tg, mock_delete_msgs):
        """Test the entire conversational flow from /attach to upload to /done with message cleanup."""
        # 1. User sends /attach
        update1 = {
            'update_id': 1,
            'message': {
                'message_id': 101,
                'chat': {'id': int(self.chat_id)},
                'text': '/attach'
            }
        }
        res1 = handle_telegram_webhook(update1)
        self.assertTrue(res1.get('ok'))
        session = _get_session(self.chat_id)
        self.assertEqual(session.get('state'), STATE_AWAITING_PHONE)

        # 2. User enters registered phone number
        update2 = {
            'update_id': 2,
            'message': {
                'message_id': 102,
                'chat': {'id': int(self.chat_id)},
                'text': '0911223344'
            }
        }
        res2 = handle_telegram_webhook(update2)
        self.assertTrue(res2.get('ok'))
        session = _get_session(self.chat_id)
        self.assertEqual(session.get('state'), STATE_AWAITING_OTP)

        # Verify OTP was generated in DB
        otp_record = SMSVerificationCode.objects.filter(user=self.user, is_used=False).first()
        self.assertIsNotNone(otp_record)
        otp_code = otp_record.code

        # 3. User submits incorrect OTP
        update3_wrong = {
            'update_id': 3,
            'message': {
                'message_id': 103,
                'chat': {'id': int(self.chat_id)},
                'text': '000000'
            }
        }
        handle_telegram_webhook(update3_wrong)
        otp_record.refresh_from_db()
        self.assertEqual(otp_record.attempts, 1)

        # 4. User submits correct OTP -> Should trigger sensitive message cleanup
        update3_correct = {
            'update_id': 4,
            'message': {
                'message_id': 104,
                'chat': {'id': int(self.chat_id)},
                'text': otp_code
            }
        }
        res3 = handle_telegram_webhook(update3_correct)
        self.assertTrue(res3.get('ok'))
        self.assertTrue(mock_delete_msgs.called)
        session = _get_session(self.chat_id)
        self.assertEqual(session.get('state'), STATE_AWAITING_REF)
        self.assertEqual(session.get('authenticated_user_id'), self.user.id)

        # 5. User enters letter reference number
        update4 = {
            'update_id': 5,
            'message': {
                'message_id': 105,
                'chat': {'id': int(self.chat_id)},
                'text': 'AE/OLD/0042/98'
            }
        }
        res4 = handle_telegram_webhook(update4)
        self.assertTrue(res4.get('ok'))
        session = _get_session(self.chat_id)
        self.assertEqual(session.get('state'), STATE_AWAITING_ATTACHMENT)
        self.assertEqual(session.get('letter_id'), self.archive_letter.id)

        # 6. User sends a photo
        fake_photo_bytes = b'fake_jpeg_image_data_here'
        with patch('letters.telegram_utils._download_telegram_file', return_value=(fake_photo_bytes, 'photo.jpg')):
            update5 = {
                'update_id': 6,
                'message': {
                    'message_id': 106,
                    'chat': {'id': int(self.chat_id)},
                    'photo': [
                        {'file_id': 'small_photo', 'file_size': 100},
                        {'file_id': 'large_photo', 'file_size': 5000},
                    ]
                }
            }
            res5 = handle_telegram_webhook(update5)
            self.assertTrue(res5.get('ok'))

        # Check Attachment was created in DB
        attachments = Attachment.objects.filter(letter=self.archive_letter)
        self.assertEqual(attachments.count(), 1)
        self.assertEqual(attachments.first().uploaded_by, self.user)

        # 7. User sends /done -> Should trigger automatic session message cleanup
        mock_delete_msgs.reset_mock()
        update6 = {
            'update_id': 7,
            'message': {
                'message_id': 107,
                'chat': {'id': int(self.chat_id)},
                'text': '/done'
            }
        }
        res6 = handle_telegram_webhook(update6)
        self.assertTrue(res6.get('ok'))
        self.assertTrue(mock_delete_msgs.called)
        session = _get_session(self.chat_id)
        self.assertIsNone(session.get('state'))
        # User remains authenticated for 15 mins
        self.assertEqual(session.get('authenticated_user_id'), self.user.id)

    @patch('letters.telegram_utils.delete_telegram_messages')
    @patch('letters.telegram_utils.send_telegram_message')
    def test_clear_command(self, mock_tg, mock_delete_msgs):
        """Test /clear command deletes chat history."""
        update = {
            'update_id': 10,
            'message': {
                'message_id': 999,
                'chat': {'id': int(self.chat_id)},
                'text': '/clear'
            }
        }
        res = handle_telegram_webhook(update)
        self.assertTrue(res.get('ok'))
        self.assertTrue(mock_delete_msgs.called)

    @patch('letters.telegram_utils.send_telegram_message')
    def test_unregistered_phone(self, mock_tg):
        """Test submitting a phone number not registered in LMS."""
        update1 = {
            'update_id': 1,
            'message': {
                'chat': {'id': int(self.chat_id)},
                'text': '/attach'
            }
        }
        handle_telegram_webhook(update1)

        update2 = {
            'update_id': 2,
            'message': {
                'chat': {'id': int(self.chat_id)},
                'text': '0999999999'
            }
        }
        res = handle_telegram_webhook(update2)
        self.assertTrue(res.get('ok'))
        session = _get_session(self.chat_id)
        # Should stay on awaiting_phone
        self.assertEqual(session.get('state'), STATE_AWAITING_PHONE)


class TelegramRefLookupSecurityTests(TestCase):
    """Reference lookup: exact match only, department check, HTML escaping."""

    def setUp(self):
        from letters.telegram_utils import _set_session
        self.chat_id = '555000111'
        _clear_session(self.chat_id)
        self.owner = User.objects.create_user(username='owner', password='Password123!')
        self.other = User.objects.create_user(username='other', password='Password123!')
        self.letter = Letter.objects.create(
            subject='Contract <b>& annex</b>',
            direction=Letter.INCOMING,
            date=timezone.now().date(),
            sender='Ministry <of> Construction',
            reference_no='AE/OLD/0077/99',
            is_old_archive=True,
            created_by=self.owner,
        )
        self._set_session = _set_session

    def tearDown(self):
        _clear_session(self.chat_id)

    def _send_ref(self, user, text):
        self._set_session(self.chat_id, state=STATE_AWAITING_REF, user_id=user.id,
                          authenticated_user_id=user.id)
        handle_telegram_webhook({'message': {'chat': {'id': int(self.chat_id)}, 'text': text}})
        return _get_session(self.chat_id)

    @patch('letters.telegram_utils.send_telegram_message')
    def test_partial_reference_is_rejected(self, mock_tg):
        session = self._send_ref(self.owner, 'OLD/0077')
        self.assertEqual(session.get('state'), STATE_AWAITING_REF)
        self.assertIsNone(session.get('letter_id'))

    @patch('letters.telegram_utils.send_telegram_message')
    def test_user_without_access_cannot_attach(self, mock_tg):
        session = self._send_ref(self.other, 'AE/OLD/0077/99')
        self.assertEqual(session.get('state'), STATE_AWAITING_REF)
        self.assertIsNone(session.get('letter_id'))

    @patch('letters.telegram_utils.send_telegram_message')
    def test_letter_details_are_html_escaped(self, mock_tg):
        session = self._send_ref(self.owner, 'ae/old/0077/99')
        self.assertEqual(session.get('state'), STATE_AWAITING_ATTACHMENT)
        sent = mock_tg.call_args[0][1]
        self.assertIn('Contract &lt;b&gt;&amp; annex&lt;/b&gt;', sent)
        self.assertIn('Ministry &lt;of&gt; Construction', sent)
        self.assertNotIn('<of>', sent)

    @patch('letters.telegram_utils.send_telegram_message')
    def test_unknown_reference_is_escaped_in_reply(self, mock_tg):
        self._send_ref(self.owner, '<script>')
        self.assertIn('&lt;script&gt;', mock_tg.call_args[0][1])


class TelegramWebhookSecretTests(TestCase):
    url = '/telegram/webhook/'

    def _post(self, **kwargs):
        return self.client.post(self.url, data='{"update_id": 1}',
                                content_type='application/json', **kwargs)

    def test_header_secret_accepted(self):
        with self.settings(TELEGRAM_WEBHOOK_SECRET='s3cret'):
            resp = self._post(HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN='s3cret')
        self.assertEqual(resp.status_code, 200)

    def test_legacy_query_secret_accepted(self):
        with self.settings(TELEGRAM_WEBHOOK_SECRET='s3cret'):
            resp = self.client.post(self.url + '?secret=s3cret', data='{"update_id": 1}',
                                    content_type='application/json')
        self.assertEqual(resp.status_code, 200)

    def test_wrong_or_missing_secret_rejected(self):
        with self.settings(TELEGRAM_WEBHOOK_SECRET='s3cret'):
            self.assertEqual(self._post(HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN='nope').status_code, 403)
            self.assertEqual(self._post().status_code, 403)

    def test_error_details_not_returned(self):
        with self.settings(TELEGRAM_WEBHOOK_SECRET=''):
            resp = self.client.post(self.url, data='not json', content_type='application/json')
        self.assertEqual(resp.status_code, 500)
        self.assertNotIn('error', resp.json())


class TelegramSessionStorageTests(TestCase):
    """Bot logins are stored in the database and expire after inactivity."""

    def test_session_is_stored_in_database(self):
        from letters.models import TelegramBotSession
        from letters.telegram_utils import _set_session
        _set_session('42', state=STATE_AWAITING_REF, authenticated_user_id=7)
        row = TelegramBotSession.objects.get(chat_id='42')
        self.assertEqual(row.data['authenticated_user_id'], 7)
        self.assertEqual(_get_session('42')['state'], STATE_AWAITING_REF)

    def test_expired_session_is_dropped(self):
        from letters.models import TelegramBotSession
        from letters.telegram_utils import _set_session, SESSION_TIMEOUT_MINUTES
        _set_session('43', authenticated_user_id=7)
        TelegramBotSession.objects.filter(chat_id='43').update(
            last_activity=timezone.now() - timezone.timedelta(minutes=SESSION_TIMEOUT_MINUTES + 1))
        self.assertIsNone(_get_session('43'))
        self.assertFalse(TelegramBotSession.objects.filter(chat_id='43').exists())

    def test_expired_session_is_not_resumed_by_set(self):
        from letters.models import TelegramBotSession
        from letters.telegram_utils import _set_session, SESSION_TIMEOUT_MINUTES
        _set_session('44', authenticated_user_id=7)
        TelegramBotSession.objects.filter(chat_id='44').update(
            last_activity=timezone.now() - timezone.timedelta(minutes=SESSION_TIMEOUT_MINUTES + 1))
        _set_session('44', state=STATE_AWAITING_PHONE)
        self.assertNotIn('authenticated_user_id', _get_session('44'))

    def test_tracking_messages_does_not_extend_login(self):
        from letters.models import TelegramBotSession
        from letters.telegram_utils import _set_session, _track_message
        _set_session('45', authenticated_user_id=7)
        old = timezone.now() - timezone.timedelta(minutes=5)
        TelegramBotSession.objects.filter(chat_id='45').update(last_activity=old)
        _track_message('45', 900)
        row = TelegramBotSession.objects.get(chat_id='45')
        self.assertEqual(row.last_activity, old)
        self.assertEqual(row.data['tracked_message_ids'], [900])


@patch('letters.telegram_utils.send_telegram_message')
@patch('letters.sms_utils.send_sms', return_value=True)
class TelegramOTPRateLimitTests(TestCase):
    def setUp(self):
        self.chat_id = '777'
        self.user = User.objects.create_user(username='ratelimited', password='Password123!')
        profile, _ = UserProfile.objects.get_or_create(user=self.user)
        profile.phone_number = '0911000111'
        profile.save()

    def _request_code(self, chat_id=None):
        chat_id = chat_id or self.chat_id
        handle_telegram_webhook({'message': {'chat': {'id': int(chat_id)}, 'text': '/attach'}})
        handle_telegram_webhook({'message': {'chat': {'id': int(chat_id)}, 'text': '0911000111'}})

    def _age_codes(self, seconds):
        SMSVerificationCode.objects.update(
            created_at=timezone.now() - timezone.timedelta(seconds=seconds))

    def test_cooldown_blocks_immediate_resend(self, mock_sms, mock_tg):
        self._request_code()
        self._request_code()
        self.assertEqual(mock_sms.call_count, 1)
        self.assertIn('Please wait', mock_tg.call_args[0][1])
        self.assertEqual(_get_session(self.chat_id).get('state'), STATE_AWAITING_PHONE)

    def test_resend_allowed_after_cooldown(self, mock_sms, mock_tg):
        self._request_code()
        self._age_codes(61)
        self._request_code()
        self.assertEqual(mock_sms.call_count, 2)

    def test_hourly_limit_per_user(self, mock_sms, mock_tg):
        from letters.telegram_utils import SMS_MAX_PER_USER_PER_HOUR
        for i in range(SMS_MAX_PER_USER_PER_HOUR):
            self._request_code(chat_id=str(1000 + i))  # different chats
            self._age_codes(61)
        self._request_code(chat_id='2000')
        self.assertEqual(mock_sms.call_count, SMS_MAX_PER_USER_PER_HOUR)
        self.assertIn('this account', mock_tg.call_args[0][1])

    def test_hourly_limit_per_chat(self, mock_sms, mock_tg):
        from letters.telegram_utils import SMS_MAX_PER_CHAT_PER_HOUR
        for i in range(SMS_MAX_PER_CHAT_PER_HOUR):
            user = User.objects.create_user(username=f'u{i}', password='x')
            p, _ = UserProfile.objects.get_or_create(user=user)
            p.phone_number = f'09110002{i:02d}'
            p.save()
            handle_telegram_webhook({'message': {'chat': {'id': 777}, 'text': '/attach'}})
            handle_telegram_webhook({'message': {'chat': {'id': 777}, 'text': p.phone_number}})
        self._request_code()
        self.assertEqual(mock_sms.call_count, SMS_MAX_PER_CHAT_PER_HOUR)
        self.assertIn('this chat', mock_tg.call_args[0][1])


class TelegramAttachNewLetterTests(TestCase):
    """/attach works for regular letters, not only old archive letters."""

    def setUp(self):
        from letters.telegram_utils import _set_session
        self.chat_id = '888222'
        self.user = User.objects.create_user(username='newletteruser', password='Password123!')
        self.letter = Letter.objects.create(
            subject='New supplier contract',
            direction=Letter.INCOMING,
            date=timezone.now().date(),
            sender='Supplier PLC',
            reference_no='IN/2026/0510',
            is_old_archive=False,
            created_by=self.user,
        )
        _set_session(self.chat_id, state=STATE_AWAITING_REF, user_id=self.user.id,
                     authenticated_user_id=self.user.id)

    def tearDown(self):
        _clear_session(self.chat_id)

    @patch('letters.telegram_utils.send_telegram_message')
    def test_attach_to_new_letter(self, mock_tg):
        handle_telegram_webhook({'message': {'chat': {'id': int(self.chat_id)}, 'text': 'IN/2026/0510'}})
        session = _get_session(self.chat_id)
        self.assertEqual(session.get('state'), STATE_AWAITING_ATTACHMENT)
        self.assertEqual(session.get('letter_id'), self.letter.id)
        self.assertNotIn('Old paper archive', mock_tg.call_args[0][1])

        with patch('letters.telegram_utils._download_telegram_file', return_value=(b'%PDF-1.4 data', 'scan.pdf')):
            handle_telegram_webhook({'message': {
                'chat': {'id': int(self.chat_id)},
                'document': {'file_id': 'doc1', 'file_name': 'scan.pdf', 'file_size': 100},
            }})
        att = Attachment.objects.get(letter=self.letter)
        self.assertEqual(att.uploaded_by, self.user)

    @patch('letters.telegram_utils.send_telegram_message')
    def test_archive_letter_is_labelled(self, mock_tg):
        self.letter.is_old_archive = True
        self.letter.save()
        handle_telegram_webhook({'message': {'chat': {'id': int(self.chat_id)}, 'text': 'IN/2026/0510'}})
        self.assertIn('Old paper archive', mock_tg.call_args[0][1])


class TelegramCommandButtonTests(TestCase):
    """Reply-keyboard buttons: right buttons per step, labels act as commands."""

    def setUp(self):
        self.chat_id = '999333'
        self.user = User.objects.create_user(username='buttonuser', password='Password123!')
        profile, _ = UserProfile.objects.get_or_create(user=self.user)
        profile.phone_number = '0911555666'
        profile.save()

    def tearDown(self):
        _clear_session(self.chat_id)

    def _send(self, **message):
        message.setdefault('chat', {'id': int(self.chat_id)})
        message.setdefault('from', {'id': 4242})
        return handle_telegram_webhook({'message': message})

    @staticmethod
    def _labels(mock_tg):
        markup = mock_tg.call_args.kwargs.get('reply_markup') or {}
        return [btn['text'] for row in markup.get('keyboard', []) for btn in row]

    @patch('letters.telegram_utils.send_telegram_message')
    def test_main_menu_on_help(self, mock_tg):
        from letters.telegram_utils import BTN_ATTACH, BTN_HELP, BTN_LOGOUT
        self._send(text='/help')
        labels = self._labels(mock_tg)
        self.assertIn(BTN_ATTACH, labels)
        self.assertIn(BTN_HELP, labels)
        self.assertNotIn(BTN_LOGOUT, labels)  # not logged in

    @patch('letters.telegram_utils.send_telegram_message')
    def test_attach_button_starts_flow_and_offers_contact_share(self, mock_tg):
        from letters.telegram_utils import BTN_ATTACH, BTN_SHARE_PHONE, BTN_CANCEL
        self._send(text=BTN_ATTACH)
        self.assertEqual(_get_session(self.chat_id).get('state'), STATE_AWAITING_PHONE)
        markup = mock_tg.call_args.kwargs['reply_markup']
        share = markup['keyboard'][0][0]
        self.assertEqual(share['text'], BTN_SHARE_PHONE)
        self.assertTrue(share['request_contact'])
        self.assertIn(BTN_CANCEL, self._labels(mock_tg))

    @patch('letters.sms_utils.send_sms', return_value=True)
    @patch('letters.telegram_utils.send_telegram_message')
    def test_shared_own_contact_sends_otp(self, mock_tg, mock_sms):
        self._send(text='/attach')
        self._send(contact={'phone_number': '251911555666', 'user_id': 4242})
        self.assertEqual(_get_session(self.chat_id).get('state'), STATE_AWAITING_OTP)
        self.assertEqual(mock_sms.call_count, 1)

    @patch('letters.sms_utils.send_sms', return_value=True)
    @patch('letters.telegram_utils.send_telegram_message')
    def test_forwarded_contact_is_rejected(self, mock_tg, mock_sms):
        self._send(text='/attach')
        self._send(contact={'phone_number': '251911555666', 'user_id': 1111})
        self.assertEqual(_get_session(self.chat_id).get('state'), STATE_AWAITING_PHONE)
        mock_sms.assert_not_called()

    @patch('letters.telegram_utils.delete_telegram_messages')
    @patch('letters.telegram_utils.send_telegram_message')
    def test_done_and_cancel_buttons(self, mock_tg, mock_del):
        from letters.telegram_utils import (_set_session, BTN_DONE, BTN_CANCEL,
                                            BTN_ATTACH, BTN_LOGOUT)
        _set_session(self.chat_id, state=STATE_AWAITING_ATTACHMENT, user_id=self.user.id,
                     authenticated_user_id=self.user.id, letter_id=1, upload_count=0)
        self._send(text='hello')  # text while waiting for a file
        self.assertEqual(self._labels(mock_tg), [BTN_DONE, BTN_CANCEL])

        self._send(text=BTN_DONE)
        session = _get_session(self.chat_id)
        self.assertIsNone(session.get('state'))
        # Reply after Done shows the logged-in main menu, not the upload buttons
        labels = self._labels(mock_tg)
        self.assertIn(BTN_ATTACH, labels)
        self.assertIn(BTN_LOGOUT, labels)

    @patch('letters.telegram_utils.send_telegram_message')
    def test_notifications_have_no_keyboard(self, mock_tg):
        from letters.telegram_utils import send_telegram_notification
        profile = self.user.profile
        profile.telegram_chat_id = self.chat_id
        profile.telegram_notifications = True
        profile.save()
        send_telegram_notification(self.user, 'Title', 'Body')
        if mock_tg.called:
            self.assertIsNone(mock_tg.call_args.kwargs.get('reply_markup'))
