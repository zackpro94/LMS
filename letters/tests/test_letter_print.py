"""Print buttons for letters written in the letter editor."""
import datetime
from unittest.mock import patch

from django.contrib.auth.models import User
from django.contrib.staticfiles import finders
from django.test import TestCase
from django.urls import reverse

from letters.models import Department, Letter
from letters.tests.test_letter_editor import LetterStorageMixin


class LetterPrintButtonTest(LetterStorageMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user('writer', password='pw')
        self.dept = Department.objects.create(name='Finance', code='FIN')
        self.dept.users.add(self.user)
        self.client.login(username='writer', password='pw')
        self.letter = Letter.objects.create(
            direction=Letter.OUTGOING, date=datetime.date(2027, 1, 1), recipient='Ethio Telecom',
            subject='Bid', assigned_department=self.dept, created_by=self.user,
            body_html='<p>Body text</p>', reference_no='AE/FIN/0009/27', letter_type=Letter.HARDCOPY,
        )

    def test_script_is_served(self):
        self.assertTrue(finders.find('js/letter_print.js'))

    def test_letter_page_has_print_button(self):
        page = self.client.get(reverse('letters:letter_detail', args=[self.letter.pk]))
        self.assertContains(page, 'id="letter-print"')
        self.assertContains(page, f'data-print-pdf="{reverse("letters:letter_pdf", args=[self.letter.pk])}"')
        self.assertContains(page, 'js/letter_print.js')

    def test_no_print_button_without_letter_text(self):
        self.letter.body_html = ''
        self.letter.save()
        page = self.client.get(reverse('letters:letter_detail', args=[self.letter.pk]))
        self.assertNotContains(page, 'id="letter-print"')

    def test_write_page_print_needs_a_saved_letter(self):
        page = self.client.get(reverse('letters:letter_write'))
        self.assertContains(page, 'id="lw-print" disabled')
        self.assertContains(page, 'Save the letter first')
        page = self.client.get(reverse('letters:letter_write_edit', args=[self.letter.pk]))
        self.assertContains(page, 'data-print-form="letter-write-form"')
        self.assertContains(page, reverse('letters:letter_pdf_preview') + '?print=1')
        self.assertContains(page, 'js/letter_print.js')

    def _preview(self, url):
        with patch('letters.letter_body.render_letter_pdf', return_value=b'%PDF-1.4 test') as render:
            response = self.client.post(url, {
                'body_html': '<p>Hi</p>', 'subject': 'S', 'recipient': 'R', 'letter_pk': self.letter.pk,
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        return render.call_args

    def test_print_of_saved_letter_is_not_marked_draft(self):
        call = self._preview(reverse('letters:letter_pdf_preview') + '?print=1')
        self.assertFalse(call.kwargs['draft'])
        self.assertEqual(call.args[0].reference_no, 'AE/FIN/0009/27')

    def test_preview_stays_a_draft(self):
        call = self._preview(reverse('letters:letter_pdf_preview'))
        self.assertTrue(call.kwargs['draft'])

    def test_print_without_number_stays_a_draft(self):
        with patch('letters.letter_body.render_letter_pdf', return_value=b'%PDF-1.4 test') as render:
            self.client.post(reverse('letters:letter_pdf_preview') + '?print=1', {'body_html': '<p>Hi</p>'})
        self.assertTrue(render.call_args.kwargs['draft'])
