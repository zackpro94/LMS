"""Bell menu API, opening notifications, bulk actions and the notifications page."""
import datetime
import json
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from letters.models import Letter, Notification
from letters.notification_styles import day_label, is_digest, time_ago


def _letter(user, ref):
    return Letter.objects.create(direction='INCOMING', date=timezone.localdate(), sender='MoF',
                                 subject=f'Subject {ref}', reference_no=ref, created_by=user, status='RECEIVED')


@patch('letters.signals.send_notification_to_user')
class NotificationCenterTests(TestCase):
    def setUp(self):
        self.hana = User.objects.create_user('hana', 'hana@example.com', 'pass')
        self.abel = User.objects.create_user('abel', '', 'pass')
        self.client.force_login(self.hana)

    def _note(self, user=None, **kwargs):
        fields = dict(recipient=user or self.hana, notification_type='letter_assigned',
                      title='New letter', message='Please review')
        fields.update(kwargs)
        return Notification.objects.create(**fields)

    # --- opening -----------------------------------------------------------
    def test_open_marks_read_and_goes_to_letter(self, ws):
        letter = _letter(self.hana, 'IN/1')
        n = self._note(related_letter=letter)
        r = self.client.get(reverse('letters:notification_open', args=[n.pk]))
        self.assertRedirects(r, letter.get_absolute_url(), fetch_redirect_response=False)
        n.refresh_from_db()
        self.assertTrue(n.is_read)
        self.assertIsNotNone(n.read_at)

    def test_open_targets_for_reminders_and_summaries(self, ws):
        letter = _letter(self.hana, 'IN/1')
        digest = 'Please upload the scanned letter:\n- IN/1 "A"\n- IN/2 "B"'
        cases = [
            (self._note(notification_type='missing_attachment', message=digest, related_letter=letter),
             f"{reverse('letters:letter_list')}?attachments=without&created_by={self.hana.pk}"),
            (self._note(notification_type='missing_attachment', message='- IN/1 "A"', related_letter=letter),
             letter.get_absolute_url()),
            (self._note(notification_type='due_reminder', message='Please follow up on:\n- a\n- b',
                        related_letter=letter), reverse('letters:overdue_letters')),
            (self._note(notification_type='weekly_summary', message='numbers'), reverse('letters:reports')),
        ]
        for note, target in cases:
            self.assertEqual(note.get_target_url(), target, note.notification_type)
        announcement = self._note(notification_type='announcement', message='Office closed Friday')
        self.assertEqual(announcement.get_target_url(),
                         reverse('letters:notification_detail', args=[announcement.pk]))

    def test_cannot_open_someone_elses(self, ws):
        n = self._note(user=self.abel)
        self.assertEqual(self.client.get(reverse('letters:notification_open', args=[n.pk])).status_code, 404)
        n.refresh_from_db()
        self.assertFalse(n.is_read)

    # --- bell menu API -------------------------------------------------------
    def test_api(self, ws):
        letter = _letter(self.hana, 'IN/7')
        read = self._note(title='Old', is_read=True)
        unread = self._note(title='Due', notification_type='due_reminder', related_letter=letter)
        self._note(user=self.abel)

        data = self.client.get(reverse('letters:notification_api')).json()
        self.assertEqual((data['unread_count'], data['total_count']), (1, 2))
        first = data['notifications'][0]
        self.assertEqual(first['id'], unread.pk)
        self.assertEqual(first['url'], reverse('letters:notification_open', args=[unread.pk]))
        self.assertEqual((first['icon'], first['color']), ('bi-alarm', 'danger'))
        self.assertEqual(first['type_label'], 'Due Date Reminder')
        self.assertEqual(first['letter_ref'], 'IN/7')
        self.assertEqual(first['day'], 'Today')
        self.assertEqual(first['time_ago'], 'Just now')

        unread_only = self.client.get(reverse('letters:notification_api'), {'filter': 'unread'}).json()
        self.assertEqual([n['id'] for n in unread_only['notifications']], [unread.pk])
        self.assertNotIn(read.pk, [n['id'] for n in unread_only['notifications']])

    # --- bulk actions --------------------------------------------------------
    def _bulk(self, action, ids=()):
        return self.client.post(reverse('letters:notification_bulk'),
                                json.dumps({'action': action, 'ids': list(ids)}),
                                content_type='application/json').json()

    def test_bulk_read_unread_delete(self, ws):
        a, b = self._note(), self._note()
        other = self._note(user=self.abel)
        self.assertEqual(self._bulk('read', [a.pk, b.pk, other.pk]), {'success': True, 'count': 2, 'unread_count': 0})
        other.refresh_from_db()
        self.assertFalse(other.is_read)  # someone else's stays untouched

        self.assertEqual(self._bulk('unread', [a.pk])['unread_count'], 1)
        a.refresh_from_db()
        self.assertIsNone(a.read_at)

        self.assertEqual(self._bulk('delete', [a.pk, other.pk])['count'], 1)
        self.assertTrue(Notification.objects.filter(pk=other.pk).exists())

        self.assertEqual(self._bulk('delete_read')['count'], 1)   # b was read
        self.assertFalse(Notification.objects.filter(recipient=self.hana).exists())

    def test_bulk_rejects_bad_input(self, ws):
        self.assertEqual(self.client.post(reverse('letters:notification_bulk'), json.dumps({'action': 'nuke'}),
                                          content_type='application/json').status_code, 400)
        self.assertEqual(self.client.post(reverse('letters:notification_bulk'),
                                          json.dumps({'action': 'read', 'ids': ['x']}),
                                          content_type='application/json').status_code, 400)

    # --- notifications page --------------------------------------------------
    def test_page(self, ws):
        self._note(title='Fresh <b>one</b>')
        old = self._note(title='Older', is_read=True)
        Notification.objects.filter(pk=old.pk).update(created_at=timezone.now() - datetime.timedelta(days=1))
        page = self.client.get(reverse('letters:notification_list'))
        self.assertContains(page, 'Fresh &lt;b&gt;one&lt;/b&gt;')
        self.assertContains(page, '<div class="notif-day">Today</div>', html=True)
        self.assertContains(page, '<div class="notif-day">Yesterday</div>', html=True)
        self.assertContains(page, '1 unread of 2')
        self.assertContains(page, 'Delete read (1)')
        self.assertContains(page, reverse('letters:notification_open', args=[old.pk]))

    def test_page_filters_survive_paging(self, ws):
        for i in range(25):
            self._note(title=f'N{i}', notification_type='announcement')
        page = self.client.get(reverse('letters:notification_list'), {'type': 'announcement', 'read': 'unread'})
        import re
        links = re.findall(r'href="\?([^"]*page=2)"', page.content.decode())
        self.assertTrue(links)
        self.assertIn('type=announcement', links[0])
        self.assertIn('read=unread', links[0])

    def test_detail_open_button(self, ws):
        n = self._note(notification_type='weekly_summary', message='Line one\nLine two')
        page = self.client.get(reverse('letters:notification_detail', args=[n.pk]))
        self.assertContains(page, f'href="{reverse("letters:reports")}"')


class NotificationHelperTests(TestCase):
    def test_time_ago(self):
        now = timezone.make_aware(datetime.datetime(2026, 12, 18, 15, 0))
        self.assertEqual(time_ago(now - datetime.timedelta(seconds=20), now), 'Just now')
        self.assertEqual(time_ago(now - datetime.timedelta(minutes=5), now), '5 min ago')
        self.assertEqual(time_ago(now - datetime.timedelta(hours=1), now), '1 hour ago')
        self.assertEqual(time_ago(now - datetime.timedelta(hours=3), now), '3 hours ago')
        self.assertEqual(time_ago(now - datetime.timedelta(hours=8), now), 'Today 07:00')
        self.assertEqual(time_ago(now - datetime.timedelta(days=1), now), 'Yesterday 15:00')
        self.assertEqual(time_ago(now - datetime.timedelta(days=4), now), 'Dec 14, 15:00')
        self.assertEqual(time_ago(now - datetime.timedelta(days=400), now), 'Nov 13, 2025')

    def test_day_label(self):
        now = timezone.make_aware(datetime.datetime(2026, 12, 18, 15, 0))  # Friday
        self.assertEqual(day_label(now, now), 'Today')
        self.assertEqual(day_label(now - datetime.timedelta(days=1), now), 'Yesterday')
        self.assertEqual(day_label(now - datetime.timedelta(days=3), now), 'Tuesday')
        self.assertEqual(day_label(now - datetime.timedelta(days=10), now), 'Dec 08, 2026')

    def test_is_digest(self):
        self.assertTrue(is_digest('Head:\n- a\n- b'))
        self.assertFalse(is_digest('Head:\n- a'))
        self.assertFalse(is_digest(''))
