"""Tests for attachment image thumbnails and the image viewer markup."""
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from letters.models import Attachment, Department, Letter


class AttachmentPreviewTests(TestCase):
    def setUp(self):
        dept = Department.objects.create(name='Human Resources', code='HR')
        self.user = User.objects.create_user(username='viewer', password='pass')
        dept.users.add(self.user)
        self.letter = Letter.objects.create(
            direction='INCOMING', date=timezone.now().date(), sender='Ministry',
            subject='Scans', reference_no='IN/2026/0300', assigned_department=dept,
            assigned_person=self.user, created_by=self.user,
        )
        # File names only; the files are not read when rendering the page.
        self.photo = Attachment.objects.create(letter=self.letter, file='letters/attachments/page1.JPG')
        self.scan = Attachment.objects.create(letter=self.letter, file='letters/attachments/page2.webp')
        self.pdf = Attachment.objects.create(letter=self.letter, file='letters/attachments/terms.pdf')

    def test_is_image(self):
        self.assertTrue(self.photo.is_image)  # case-insensitive
        self.assertTrue(self.scan.is_image)
        self.assertFalse(self.pdf.is_image)
        self.assertFalse(Attachment(file='letters/attachments/photo.jpg.exe').is_image)

    def test_detail_page_shows_thumbnails_and_viewer(self):
        self.client.login(username='viewer', password='pass')
        resp = self.client.get(reverse('letters:letter_detail', args=[self.letter.pk]))
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode()
        # One thumbnail per image attachment, none for the PDF
        self.assertEqual(content.count('class="attachment-thumb"'), 2)
        self.assertIn('attachment-icon--pdf', content)
        # Viewer markup and script are on the page
        self.assertIn('id="imageViewer"', content)
        self.assertIn('data-iv="zoom-in"', content)
        self.assertIn('js/image_viewer.js', content)
