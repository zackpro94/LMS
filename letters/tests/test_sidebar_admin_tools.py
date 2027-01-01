"""The admin-only sidebar tools sit under one "Admin Tools" dropdown."""
from bs4 import BeautifulSoup
from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse

from letters.models import UserProfile

ADMIN_GROUP_TOOLS = ['System Settings', 'Admin Panel']
SUPERUSER_ONLY_TOOLS = ['Custom SMS', 'Custom Notification', 'API Keys']
ALL_ADMIN_TOOLS = ADMIN_GROUP_TOOLS + SUPERUSER_ONLY_TOOLS
EVERYONE_ITEMS = ['Dashboard', 'Incoming', 'Outgoing', 'Write Letter', 'All Letters', 'Old Archive', 'Overdue', 'Reports']


class SidebarAdminToolsTests(TestCase):
    def setUp(self):
        self.regular = User.objects.create_user('regular', password='pass')
        self.admin_member = User.objects.create_user('helper', password='pass')
        self.admin_member.groups.add(Group.objects.get_or_create(name='Admin')[0])
        self.superuser = User.objects.create_superuser('boss', 'boss@example.com', 'pass')
        for i, user in enumerate([self.regular, self.admin_member, self.superuser]):
            UserProfile.objects.get_or_create(user=user, defaults={'phone_number': f'+25191000000{i}'})

    def sidebar(self, user, url_name='letters:dashboard'):
        self.client.force_login(user)
        response = self.client.get(reverse(url_name))
        self.assertEqual(response.status_code, 200)
        soup = BeautifulSoup(response.content, 'html.parser')
        return soup.select_one('#sidebar .sidebar-nav')

    @staticmethod
    def labels(links):
        return [link.get('data-tooltip') for link in links]

    def top_level_labels(self, nav):
        return self.labels(nav.select(':scope > li > a.sidebar-nav-link'))

    def menu(self, nav):
        return nav.select_one('#adminToolsMenu')

    def test_regular_user_sees_no_admin_tools(self):
        nav = self.sidebar(self.regular)
        self.assertIsNone(self.menu(nav))
        self.assertIsNone(nav.select_one('[data-admin-tools]'))
        tooltips = self.labels(nav.select('a[data-tooltip]'))
        for tool in ALL_ADMIN_TOOLS + ['Admin Tools']:
            self.assertNotIn(tool, tooltips)
        for item in EVERYONE_ITEMS:
            self.assertIn(item, tooltips)

    def test_admin_group_member_gets_dropdown_without_superuser_tools(self):
        nav = self.sidebar(self.admin_member)
        menu = self.menu(nav)
        self.assertIsNotNone(menu)
        self.assertEqual(self.labels(menu.select('a.sidebar-submenu-link')), ADMIN_GROUP_TOOLS)
        for tool in SUPERUSER_ONLY_TOOLS:
            self.assertNotIn(tool, self.labels(nav.select('a[data-tooltip]')))

    def test_superuser_gets_all_tools_in_one_dropdown(self):
        nav = self.sidebar(self.superuser)
        menu = self.menu(nav)
        self.assertEqual(
            self.labels(menu.select('a.sidebar-submenu-link')),
            ['System Settings', 'Custom SMS', 'Custom Notification', 'API Keys', 'Admin Panel'],
        )
        # AI Assistant depends on a system setting, so leave it out here.
        top = [label for label in self.top_level_labels(nav) if label != 'AI Assistant']
        # Only one top-level entry for the admin tools, the rest unchanged.
        self.assertEqual(top, EVERYONE_ITEMS + ['Admin Tools'])
        admin_panel = menu.select_one('a[data-tooltip="Admin Panel"]')
        self.assertEqual(admin_panel['href'], reverse('admin:index'))
        self.assertEqual(admin_panel.get('target'), '_blank')

    def test_dropdown_is_closed_on_other_pages(self):
        nav = self.sidebar(self.superuser)
        toggle = nav.select_one('a[aria-controls="adminToolsMenu"]')
        self.assertEqual(toggle['aria-expanded'], 'false')
        self.assertNotIn('active', toggle['class'])
        self.assertNotIn('show', self.menu(nav)['class'])

    def test_dropdown_opens_and_marks_current_tool(self):
        nav = self.sidebar(self.superuser, 'letters:custom_sms')
        toggle = nav.select_one('a[aria-controls="adminToolsMenu"]')
        menu = self.menu(nav)
        self.assertEqual(toggle['aria-expanded'], 'true')
        self.assertIn('active', toggle['class'])
        self.assertIn('show', menu['class'])
        active = self.labels(menu.select('a.sidebar-submenu-link.active'))
        self.assertEqual(active, ['Custom SMS'])

    def test_system_settings_marked_on_admin_dashboard(self):
        nav = self.sidebar(self.admin_member, 'letters:admin_dashboard')
        menu = self.menu(nav)
        self.assertIn('show', menu['class'])
        self.assertEqual(self.labels(menu.select('a.sidebar-submenu-link.active')), ['System Settings'])

    def test_api_keys_marked_on_api_keys_page(self):
        nav = self.sidebar(self.superuser, 'letters:admin_api_keys')
        active = self.labels(self.menu(nav).select('a.sidebar-submenu-link.active'))
        self.assertEqual(active, ['API Keys'])
