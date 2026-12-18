"""Due-date reminders, the weekly admin summary, the attachments filter and the reminder job."""
import datetime
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import Group, User
from django.core import mail
from django.template.loader import render_to_string
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from letters.due_reminders import (
    due_reminder_due, due_reminder_preview, letters_needing_reminder, send_due_reminders,
)
from letters.management.commands.run_reminders import Command as RunReminders
from letters.models import Attachment, Department, Letter, Notification, SystemSetting, UserProfile
from letters.weekly_summary import (
    build_summary, send_weekly_summary, summary_recipients, weekly_summary_due,
)

TODAY = datetime.date(2026, 12, 16)  # a Wednesday


def _letter(user, ref, due_in=None, **kwargs):
    fields = dict(direction='INCOMING', date=TODAY, sender='Ministry of Finance',
                  subject=f'Subject {ref}', reference_no=ref, created_by=user, status='RECEIVED',
                  due_date=TODAY + datetime.timedelta(days=due_in) if due_in is not None else None)
    fields.update(kwargs)
    return Letter.objects.create(**fields)


def _profile(user, **kwargs):
    profile, _ = UserProfile.objects.get_or_create(user=user)
    for k, v in kwargs.items():
        setattr(profile, k, v)
    profile.save()
    return profile


def _at(day, hour):
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time(hour=hour)))


class Base(TestCase):
    def setUp(self):
        self.hana = User.objects.create_user('hana', 'hana@example.com', 'pass')
        _profile(self.hana, telegram_chat_id='111', telegram_notifications=True,
                 phone_number='+251911000000', sms_notifications=True, email_notifications=True)
        self.abel = User.objects.create_user('abel', 'abel@example.com', 'pass')
        self.dept = Department.objects.create(name='Finance', code='FIN')
        self.dept.users.add(self.abel)


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
@patch('letters.sms_utils.send_sms', return_value=True)
@patch('letters.telegram_utils.send_telegram_message', return_value=True)
@patch('letters.push_utils.send_push_notification')
class DueReminderTests(Base):

    def test_selects_overdue_and_due_soon_open_letters(self, push, tg, sms):
        overdue = _letter(self.hana, 'IN/1', due_in=-3, assigned_person=self.hana)
        today = _letter(self.hana, 'IN/2', due_in=0, assigned_person=self.hana)
        tomorrow = _letter(self.hana, 'IN/3', due_in=1, assigned_person=self.hana)
        _letter(self.hana, 'IN/4', due_in=2, assigned_person=self.hana)            # beyond 1 day
        _letter(self.hana, 'IN/5', due_in=-1, status='CLOSED', assigned_person=self.hana)
        _letter(self.hana, 'IN/6', due_in=-1, is_old_archive=True, assigned_person=self.hana)
        _letter(self.hana, 'IN/7')                                                  # no due date
        self.assertEqual(list(letters_needing_reminder(TODAY, 1)), [overdue, today, tomorrow])
        self.assertEqual(list(letters_needing_reminder(TODAY, 0)), [overdue, today])

    def test_digest_per_person_with_department_fallback(self, push, tg, sms):
        _letter(self.hana, 'IN/1', due_in=-2, assigned_person=self.hana, subject='Tender <b>x</b>')
        _letter(self.hana, 'IN/2', due_in=1, assigned_person=self.hana)
        _letter(self.hana, 'IN/3', due_in=0, assigned_department=self.dept)  # nobody assigned -> dept
        tg.reset_mock(); sms.reset_mock(); mail.outbox.clear()  # drop the "letter assigned" messages

        counts = send_due_reminders(TODAY)

        self.assertEqual(counts['users'], 2)
        self.assertEqual(counts['letters'], 3)
        hana_note = Notification.objects.get(recipient=self.hana, notification_type='due_reminder')
        self.assertEqual(hana_note.title, 'Letters: 1 overdue, 1 due soon')
        self.assertIn('IN/1', hana_note.message)
        self.assertIn('2 day(s) overdue', hana_note.message)
        abel_note = Notification.objects.get(recipient=self.abel, notification_type='due_reminder')
        self.assertEqual(abel_note.title, 'Due today: IN/3')

        tg_text = tg.call_args[0][1]
        self.assertIn('Tender &lt;b&gt;x&lt;/b&gt;', tg_text)  # escaped for Telegram HTML
        self.assertEqual(sms.call_count, 1)                     # only hana has a phone
        self.assertEqual([m.to for m in mail.outbox], [['hana@example.com'], ['abel@example.com']])
        self.assertIn('IN/1', mail.outbox[0].body)
        self.assertIsNotNone(SystemSetting.get_settings().due_reminder_last_run)

    def test_runs_once_a_day(self, push, tg, sms):
        _letter(self.hana, 'IN/1', due_in=-1, assigned_person=self.hana)
        send_due_reminders(TODAY)
        self.assertEqual(send_due_reminders(TODAY)['users'], 0)
        self.assertEqual(Notification.objects.filter(notification_type='due_reminder').count(), 1)

    def test_channel_switches(self, push, tg, sms):
        SystemSetting.objects.filter(pk=SystemSetting.get_settings().pk).update(
            due_reminder_telegram=False, due_reminder_sms=False, due_reminder_email=False)
        _letter(self.hana, 'IN/1', due_in=-1, assigned_person=self.hana)
        tg.reset_mock(); sms.reset_mock(); mail.outbox.clear()
        counts = send_due_reminders(TODAY)
        self.assertEqual(counts['users'], 1)
        tg.assert_not_called()
        sms.assert_not_called()
        self.assertEqual(mail.outbox, [])
        self.assertTrue(Notification.objects.filter(notification_type='due_reminder').exists())

    def test_inactive_assignee_is_skipped(self, push, tg, sms):
        self.hana.is_active = False
        self.hana.save()
        _letter(self.hana, 'IN/1', due_in=-1, assigned_person=self.hana)
        self.assertEqual(send_due_reminders(TODAY)['users'], 0)

    def test_schedule(self, push, tg, sms):
        SystemSetting.objects.filter(pk=SystemSetting.get_settings().pk).update(due_reminder_hour=8)
        self.assertFalse(due_reminder_due(_at(TODAY, 7)))
        self.assertTrue(due_reminder_due(_at(TODAY, 8)))
        SystemSetting.objects.update(due_reminder_last_run=_at(TODAY, 8))
        self.assertFalse(due_reminder_due(_at(TODAY, 15)))
        self.assertTrue(due_reminder_due(_at(TODAY + datetime.timedelta(days=1), 9)))
        SystemSetting.objects.update(due_reminders_enabled=False)
        self.assertFalse(due_reminder_due(_at(TODAY + datetime.timedelta(days=1), 9)))

    def test_preview(self, push, tg, sms):
        _letter(self.hana, 'IN/1', due_in=-1, assigned_person=self.hana)
        _letter(self.hana, 'IN/2', due_in=1, assigned_department=self.dept)
        self.assertEqual(due_reminder_preview(TODAY), {'overdue': 1, 'due_soon': 1, 'users': 2})


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
@patch('letters.telegram_utils.send_telegram_message', return_value=True)
@patch('letters.push_utils.send_push_notification')
class WeeklySummaryTests(Base):

    def setUp(self):
        super().setUp()
        self.boss = User.objects.create_superuser('boss', 'boss@example.com', 'pass')
        _profile(self.boss, telegram_chat_id='999', telegram_notifications=True, email_notifications=True)
        self.admin = User.objects.create_user('meron', 'meron@example.com', 'pass')
        self.admin.groups.add(Group.objects.get_or_create(name='Admin')[0])

    def test_recipients_are_admins(self, push, tg):
        self.assertEqual({u.username for u in summary_recipients()}, {'boss', 'meron'})

    def test_numbers(self, push, tg):
        def created(letter, days_ago):
            Letter.objects.filter(pk=letter.pk).update(
                created_at=_at(TODAY - datetime.timedelta(days=days_ago), 10))
        created(_letter(self.hana, 'IN/1', due_in=-1, assigned_department=self.dept), 2)
        created(_letter(self.hana, 'IN/2', due_in=3, assigned_department=self.dept), 6)
        created(_letter(self.hana, 'OUT/1', direction='OUTGOING', recipient='Telecom'), 1)
        created(_letter(self.hana, 'IN/old', due_in=-1), 20)                    # before the week
        created(_letter(self.hana, 'IN/today', due_in=10), 0)                   # today: next week
        with_file = _letter(self.hana, 'IN/f', status='CLOSED')
        created(with_file, 30)
        Attachment.objects.create(letter=with_file, file='letters/attachments/x.pdf', uploaded_by=self.hana)
        Letter.objects.filter(pk=with_file.pk).update(updated_at=_at(TODAY - datetime.timedelta(days=1), 9))

        s = build_summary(TODAY)
        self.assertEqual(s['start'], TODAY - datetime.timedelta(days=7))
        self.assertEqual(s['end'], TODAY - datetime.timedelta(days=1))
        self.assertEqual(s['totals'], {
            'new_incoming': 2, 'new_outgoing': 1, 'closed': 1, 'open': 5, 'overdue': 2,
            'due_next_week': 1, 'no_attachment': 5,
        })
        self.assertEqual(s['departments'], [{'name': 'Finance', 'new': 2, 'open': 2, 'overdue': 1}])

    def test_send(self, push, tg):
        _letter(self.hana, 'IN/1', due_in=-1, assigned_department=self.dept)
        counts = send_weekly_summary(TODAY)
        self.assertEqual(counts, {'users': 2, 'telegram': 1, 'email': 2})
        note = Notification.objects.get(recipient=self.boss, notification_type='weekly_summary')
        self.assertIn('Weekly summary', note.title)
        self.assertIn('Finance', note.message)
        self.assertIn('Finance', mail.outbox[0].body)
        self.assertFalse(Notification.objects.filter(recipient=self.hana).exists())
        self.assertIsNotNone(SystemSetting.get_settings().weekly_summary_last_run)

    def test_schedule(self, push, tg):
        # Monday 08:00 by default; TODAY is Wednesday, so this week's slot is Mon Dec 14.
        monday = TODAY - datetime.timedelta(days=2)
        SystemSetting.objects.filter(pk=SystemSetting.get_settings().pk).update(
            weekly_summary_weekday=0, weekly_summary_hour=8)
        self.assertFalse(weekly_summary_due(_at(monday, 7)))
        self.assertTrue(weekly_summary_due(_at(monday, 8)))
        SystemSetting.objects.update(weekly_summary_last_run=_at(monday, 8))
        self.assertFalse(weekly_summary_due(_at(TODAY, 12)))
        self.assertTrue(weekly_summary_due(_at(monday + datetime.timedelta(days=7), 8)))
        SystemSetting.objects.update(weekly_summary_weekday=4)  # Friday
        self.assertFalse(weekly_summary_due(_at(TODAY + datetime.timedelta(days=1), 12)))  # Thursday
        self.assertTrue(weekly_summary_due(_at(TODAY + datetime.timedelta(days=2), 8)))    # Friday
        SystemSetting.objects.update(weekly_summary_enabled=False)
        self.assertFalse(weekly_summary_due(_at(TODAY + datetime.timedelta(days=2), 8)))


class AttachmentsFilterTests(Base):
    def test_without_and_with(self):
        bare = _letter(self.hana, 'IN/1')
        filed = _letter(self.hana, 'IN/2')
        Attachment.objects.create(letter=filed, file='letters/attachments/a.pdf', uploaded_by=self.hana)
        Attachment.objects.create(letter=filed, file='letters/attachments/b.pdf', uploaded_by=self.hana)
        boss = User.objects.create_superuser('boss', 'boss@example.com', 'pass')
        self.client.force_login(boss)
        url = reverse('letters:letter_list')

        page = self.client.get(url, {'attachments': 'without'})
        self.assertEqual(list(page.context['letters']), [bare])
        self.assertContains(page, 'Without attachments')
        page = self.client.get(url, {'attachments': 'with'})
        self.assertEqual(list(page.context['letters']), [filed])
        self.assertEqual(len(self.client.get(url).context['letters']), 2)


@patch('letters.push_utils.send_push_notification')
class DashboardTests(Base):
    def setUp(self):
        super().setUp()
        self.boss = User.objects.create_superuser('boss', 'boss@example.com', 'pass')
        self.client.force_login(self.boss)

    def test_cards_render(self, push):
        page = self.client.get(reverse('letters:admin_dashboard'))
        self.assertContains(page, 'id="due-reminders"')
        self.assertContains(page, 'id="weekly-summary"')
        self.assertContains(page, '?attachments=without')

    def test_save_settings(self, push):
        r = self.client.post(reverse('letters:admin_schedule_settings', args=['due']), {
            'due_reminders_enabled': 'on', 'due_reminder_hour': '9', 'due_reminder_days_before': '3',
            'due_reminder_telegram': 'on'})
        self.assertRedirects(r, reverse('letters:admin_dashboard') + '#due-reminders', fetch_redirect_response=False)
        s = SystemSetting.get_settings()
        self.assertEqual((s.due_reminder_hour, s.due_reminder_days_before), (9, 3))
        self.assertTrue(s.due_reminder_telegram)
        self.assertFalse(s.due_reminder_sms)

        r = self.client.post(reverse('letters:admin_schedule_settings', args=['weekly']), {
            'weekly_summary_weekday': '4', 'weekly_summary_hour': '17', 'weekly_summary_email': 'on'})
        s = SystemSetting.get_settings()
        self.assertEqual((s.weekly_summary_enabled, s.weekly_summary_weekday, s.weekly_summary_hour),
                         (False, 4, 17))

    def test_invalid_settings_show_errors(self, push):
        r = self.client.post(reverse('letters:admin_schedule_settings', args=['due']), {
            'due_reminder_hour': '9', 'due_reminder_days_before': '99'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(SystemSetting.get_settings().due_reminder_days_before, 1)

    def test_unknown_kind_404(self, push):
        self.assertEqual(self.client.post(reverse('letters:admin_schedule_settings', args=['x'])).status_code, 404)
        self.assertEqual(self.client.post(reverse('letters:admin_send_scheduled_now', args=['x'])).status_code, 404)

    @patch('letters.telegram_utils.send_telegram_message', return_value=True)
    def test_send_now(self, tg, push):
        _letter(self.hana, 'IN/1', due_in=-1, assigned_person=self.hana, date=timezone.localdate(),
                due_date=timezone.localdate() - datetime.timedelta(days=1))
        self.client.post(reverse('letters:admin_send_scheduled_now', args=['due']))
        self.assertTrue(Notification.objects.filter(recipient=self.hana, notification_type='due_reminder').exists())
        self.client.post(reverse('letters:admin_send_scheduled_now', args=['weekly']))
        self.assertTrue(Notification.objects.filter(recipient=self.boss, notification_type='weekly_summary').exists())

    def test_staff_cannot_change_settings(self, push):
        self.client.force_login(self.abel)
        self.client.post(reverse('letters:admin_schedule_settings', args=['due']), {
            'due_reminder_hour': '3', 'due_reminder_days_before': '5'})
        self.assertEqual(SystemSetting.get_settings().due_reminder_hour, 8)


class ReminderJobTests(TestCase):
    def test_runs_only_due_jobs_and_survives_errors(self):
        calls = []
        jobs = (
            ('A', lambda: True, lambda log: calls.append('A') or {'users': 1}),
            ('B', lambda: False, lambda log: calls.append('B')),
            ('C', lambda: True, lambda log: 1 / 0),
            ('D', lambda: True, lambda log: calls.append('D') or {}),
        )
        out, err = StringIO(), StringIO()
        with patch('letters.management.commands.run_reminders.JOBS', jobs):
            RunReminders(stdout=out, stderr=err).check_once()
        self.assertEqual(calls, ['A', 'D'])
        self.assertIn('C failed', err.getvalue())


class OverdueEmailTemplateTests(TestCase):
    def test_renders(self):
        user = User.objects.create_user('hana', 'hana@example.com', 'pass', first_name='Hana')
        letter = _letter(user, 'IN/9', due_in=-2, assigned_person=user)
        body = render_to_string('emails/overdue_notification.html', {
            'letter': letter, 'assigned_person': user, 'site_url': 'https://lms.example'})
        self.assertIn('IN/9', body)
        self.assertIn('https://lms.example' + letter.get_absolute_url(), body)


class PeopleFilterTests(TestCase):
    def setUp(self):
        self.boss = User.objects.create_superuser('boss', 'boss@example.com', 'pass', first_name='Boss')
        self.hana = User.objects.create_user('hana', '', 'pass', first_name='Hana', last_name='Bekele')
        self.abel = User.objects.create_user('abel', '', 'pass')
        self.by_hana_to_abel = _letter(self.hana, 'IN/1', assigned_person=self.abel)
        self.by_hana_open = _letter(self.hana, 'IN/2')
        self.by_abel_to_hana = _letter(self.abel, 'IN/3', assigned_person=self.hana)
        self.archived = _letter(self.hana, 'IN/4', is_old_archive=True)
        self.client.force_login(self.boss)

    def _list(self, **params):
        return self.client.get(reverse('letters:letter_list'), params)

    def test_registered_by(self):
        page = self._list(created_by=self.hana.pk)
        self.assertEqual(set(page.context['letters']), {self.by_hana_to_abel, self.by_hana_open})
        self.assertContains(page, 'Registered by: Hana Bekele')

    def test_assigned_to(self):
        page = self._list(assigned_person=self.hana.pk)
        self.assertEqual(list(page.context['letters']), [self.by_abel_to_hana])
        self.assertContains(page, 'Assigned to: Hana Bekele')

    def test_not_assigned(self):
        page = self._list(assigned_person='null')
        self.assertEqual(list(page.context['letters']), [self.by_hana_open])
        self.assertContains(page, '<span class="active-filter-pill">Not assigned</span>', html=True)

    def test_combined(self):
        page = self._list(created_by=self.hana.pk, assigned_person=self.abel.pk)
        self.assertEqual(list(page.context['letters']), [self.by_hana_to_abel])

    def test_dropdowns_list_active_staff(self):
        self.abel.is_active = False
        self.abel.save()
        page = self._list()
        self.assertContains(page, '>Hana Bekele</option>')
        self.assertNotContains(page, '>abel</option>')

    def test_old_archive(self):
        page = self.client.get(reverse('letters:old_archive_incoming_list'), {'created_by': self.hana.pk})
        self.assertEqual(list(page.context['letters']), [self.archived])
        self.assertContains(page, 'name="assigned_person"')


class AjaxPaginationTests(TestCase):
    def test_page_links_drop_ajax_flag_and_encode_values(self):
        boss = User.objects.create_superuser('boss', 'boss@example.com', 'pass')
        for i in range(25):
            _letter(boss, f'IN/{i}', subject='R&D budget')
        self.client.force_login(boss)
        data = self.client.get(reverse('letters:letter_list'),
                               {'search': 'R&D', 'ajax': '1'}, HTTP_X_REQUESTED_WITH='XMLHttpRequest').json()
        self.assertIn('href="?search=R%26D&amp;page=2"', data['table_html'])
        self.assertNotIn('ajax=', data['table_html'])


class CustomDomainTests(TestCase):
    def test_both_domains_are_served(self):
        from django.conf import settings
        for host in ('lms.pro.et', 'lms.com.et'):
            self.assertIn(host, settings.ALLOWED_HOSTS)
            self.assertIn(f'https://{host}', settings.CSRF_TRUSTED_ORIGINS)
            self.assertEqual(self.client.get('/accounts/login/', HTTP_HOST=host).status_code, 200)


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
@patch('letters.sms_utils.send_sms', return_value=True)
@patch('letters.telegram_utils.send_telegram_message', return_value=True)
@patch('letters.push_utils.send_push_notification')
class SendNowAlwaysSendsTests(Base):
    """The dashboard's "Send now" resends; the daily schedule still sends once a day."""

    def setUp(self):
        super().setUp()
        self.boss = User.objects.create_superuser('boss', 'boss@example.com', 'pass')
        self.client.force_login(self.boss)

    def test_attachment_send_now_resends(self, push, tg, sms):
        from letters.attachment_reminders import send_missing_attachment_reminders
        letter = _letter(self.hana, 'IN/1', date=timezone.localdate())
        Letter.objects.filter(pk=letter.pk).update(created_at=timezone.now() - datetime.timedelta(days=3))
        self.assertEqual(send_missing_attachment_reminders()['users'], 1)       # scheduled run
        self.assertEqual(send_missing_attachment_reminders()['users'], 0)       # scheduled again: skipped
        self.client.post(reverse('letters:admin_send_attachment_reminders'))   # button: sends again
        self.client.post(reverse('letters:admin_send_attachment_reminders'))
        self.assertEqual(Notification.objects.filter(
            recipient=self.hana, notification_type='missing_attachment').count(), 3)

    def test_due_send_now_resends(self, push, tg, sms):
        today = timezone.localdate()
        _letter(self.hana, 'IN/1', assigned_person=self.hana, date=today,
                due_date=today - datetime.timedelta(days=1))
        send_due_reminders()
        self.assertEqual(send_due_reminders()['users'], 0)
        self.client.post(reverse('letters:admin_send_scheduled_now', args=['due']))
        self.assertEqual(Notification.objects.filter(
            recipient=self.hana, notification_type='due_reminder').count(), 2)
