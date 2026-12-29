import re

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse

from letters.models import ApiKey, Department


class ApiKeySettingsPageTest(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('root', 'root@example.com', 'pass')
        self.service = User.objects.create_user('auction-bot', first_name='Auction', last_name='Bot')
        self.finance = Department.objects.create(name='Finance', code='FIN')
        self.url = reverse('letters:admin_api_keys')
        self.client.force_login(self.admin)

    def _create(self, name='Auction report'):
        return self.client.post(self.url, {
            'name': name, 'department': self.finance.pk, 'acting_user': self.service.pk,
        })

    def _shown_key(self, response):
        match = re.search(r'id="newKeyValue" value="(lms_[^"]+)"', response.content.decode())
        self.assertIsNotNone(match, 'new key not shown on the page')
        return match.group(1)

    def _action(self, key, action):
        return self.client.post(reverse('letters:admin_api_key_action', args=[key.pk, action]))

    def test_page_lists_keys_without_secrets(self):
        key = ApiKey(name='Auction report', department=self.finance, acting_user=self.service)
        raw = key.set_new_key()
        key.save()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Auction report')
        self.assertContains(response, key.prefix)
        self.assertNotContains(response, raw)
        self.assertNotContains(response, key.key_hash)
        self.assertNotContains(response, 'newKeyValue')

    def test_create_shows_working_key_once(self):
        response = self._create()
        self.assertEqual(response.status_code, 200)
        raw = self._shown_key(response)
        key = ApiKey.objects.get()
        self.assertEqual((key.name, key.department, key.acting_user), ('Auction report', self.finance, self.service))
        self.assertEqual(ApiKey.authenticate(raw), key)
        self.assertNotEqual(key.key_hash, raw)
        self.assertContains(response, 'LMS_API_KEY=' + raw)
        # Not shown again on the next visit, and not kept in the session.
        again = self.client.get(self.url)
        self.assertNotContains(again, raw)
        self.assertNotIn(raw, str(dict(self.client.session)))

    def test_create_requires_fields(self):
        response = self.client.post(self.url, {'name': ' '})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(ApiKey.objects.exists())

    def test_turn_off_and_on(self):
        raw = self._shown_key(self._create())
        key = ApiKey.objects.get()
        self._action(key, 'deactivate')
        self.assertIsNone(ApiKey.authenticate(raw))
        people = self.client.get(reverse('letters:api_v1_people'), HTTP_AUTHORIZATION=f'Bearer {raw}')
        self.assertEqual(people.status_code, 401)
        self._action(key, 'activate')
        self.assertEqual(ApiKey.authenticate(raw), key)

    def test_regenerate_replaces_key(self):
        old = self._shown_key(self._create())
        key = ApiKey.objects.get()
        response = self._action(key, 'regenerate')
        new = self._shown_key(response)
        self.assertNotEqual(old, new)
        self.assertIsNone(ApiKey.authenticate(old))
        self.assertEqual(ApiKey.authenticate(new), key)

    def test_delete(self):
        self._create()
        key = ApiKey.objects.get()
        response = self._action(key, 'delete')
        self.assertRedirects(response, self.url)
        self.assertFalse(ApiKey.objects.exists())

    def test_unknown_action_changes_nothing(self):
        self._create()
        key = ApiKey.objects.get()
        self._action(key, 'explode')
        self.assertTrue(ApiKey.objects.get().is_active)

    def test_actions_need_post(self):
        self._create()
        key = ApiKey.objects.get()
        response = self.client.get(reverse('letters:admin_api_key_action', args=[key.pk, 'delete']))
        self.assertEqual(response.status_code, 405)
        self.assertTrue(ApiKey.objects.exists())

    def test_only_superusers(self):
        admin_group_user = User.objects.create_user('helper', password='pass')
        admin_group_user.groups.add(Group.objects.get_or_create(name='Admin')[0])
        staff = User.objects.create_user('staff', password='pass')
        key = ApiKey(name='X', department=self.finance, acting_user=self.service)
        key.set_new_key()
        key.save()
        for user in (admin_group_user, staff):
            self.client.force_login(user)
            self.assertNotEqual(self.client.get(self.url).status_code, 200)
            self._create(name='Sneaky')
            self._action(key, 'delete')
        self.assertEqual(list(ApiKey.objects.values_list('name', flat=True)), ['X'])

    def test_dashboard_links_to_page(self):
        response = self.client.get(reverse('letters:admin_dashboard'))
        self.assertContains(response, self.url)
