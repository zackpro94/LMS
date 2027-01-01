"""Recipient on the To / ለ line, tight Attn spacing, and the optional PDF attachment."""
import datetime

from django.contrib.auth.models import User
from django.template.loader import render_to_string
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from letters.letter_body import letter_pdf_context, render_letter_pdf, sync_letter_pdf
from letters.models import Attachment, Department, Letter
from letters.tests.test_letter_editor import BODY, LetterStorageMixin, _pdf_text


class RecipientLineTest(TestCase):
    def _html(self, **kw):
        data = dict(direction=Letter.OUTGOING, date=datetime.date(2027, 1, 1), subject='Bid',
                    reference_no='AE/FIN/0001/27', body_html='<p>x</p>')
        data.update(kw)
        return render_to_string('letters/letter_pdf.html', letter_pdf_context(Letter(**data)))

    def test_english_recipient_on_the_to_line(self):
        html = self._html(letter_language=Letter.ENGLISH, recipient='Ethio Telecom', attention_to='CEO')
        self.assertIn('<p class="to-line tight">To: <b>Ethio Telecom</b></p>', html)
        self.assertIn('<p class="attn">Attn: CEO</p>', html)

    def test_amharic_recipient_after_le(self):
        html = self._html(letter_language=Letter.AMHARIC, recipient='ኢትዮ ቴሌኮም')
        self.assertIn('<p class="to-line">ለ <b>ኢትዮ ቴሌኮም</b></p>', html)
        self.assertNotIn('class="attn"', html)
        html = self._html(letter_language=Letter.AMHARIC, recipient='ለኢትዮ ቴሌኮም')
        self.assertIn('<p class="to-line"><b>ለኢትዮ ቴሌኮም</b></p>', html)

    def test_pdf_text_has_recipient_on_one_line(self):
        letter = Letter(direction=Letter.OUTGOING, date=datetime.date(2027, 1, 1), subject='Bid',
                        reference_no='AE/FIN/0001/27', body_html='<p>x</p>', letter_language=Letter.ENGLISH,
                        recipient='Ethio Telecom', attention_to='Chief Executive Officer')
        text, _ = _pdf_text(render_letter_pdf(letter))
        self.assertIn('To: Ethio Telecom\nAttn: Chief Executive Officer', text)

    def test_write_page_preview_uses_one_line(self):
        user = User.objects.create_user('w', password='pw')
        self.client.login(username='w', password='pw')
        page = self.client.get(reverse('letters:letter_write'))
        self.assertContains(page, '<p class="lw-to-line" id="lw-to-line"><span id="lw-to-prefix">ለ</span> <span class="lw-to-name" id="lw-to"></span></p>', html=False)
        self.assertContains(page, "toLine.classList.toggle('lw-tight', !!attn)")


class OptionalPdfAttachmentTest(LetterStorageMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user('writer', password='pw')
        self.dept = Department.objects.create(name='Finance', code='FIN')
        self.dept.users.add(self.user)
        self.client.login(username='writer', password='pw')

    def _post(self, **overrides):
        data = {
            'direction': Letter.OUTGOING, 'letter_type': Letter.DIGITAL,
            'date': timezone.localdate().isoformat(), 'recipient': 'Ethio Telecom', 'attention_to': '',
            'subject': 'Bid', 'priority': Letter.NORMAL, 'assigned_department': self.dept.pk,
            'assigned_person': self.user.pk, 'status': Letter.DRAFTED, 'body_html': BODY,
            'letter_language': Letter.AMHARIC,
        }
        data.update(overrides)
        return self.client.post(reverse('letters:letter_write'), data)

    def test_checkbox_shown_and_ticked_for_new_letters(self):
        page = self.client.get(reverse('letters:letter_write'))
        self.assertContains(page, 'name="attach_pdf"')
        self.assertContains(page, 'Save the PDF in attachments')
        self.assertTrue(page.context['form']['attach_pdf'].value())

    def test_unticked_saves_without_pdf(self):
        response = self._post()
        self.assertEqual(response.status_code, 302)
        letter = Letter.objects.get()
        self.assertFalse(letter.attach_pdf)
        self.assertTrue(letter.reference_no)
        self.assertFalse(Attachment.objects.filter(letter=letter).exists())
        page = self.client.get(reverse('letters:letter_detail', args=[letter.pk]))
        self.assertContains(page, 'saved without the PDF attachment')
        # still printable and attachable by hand
        self.assertEqual(self.client.get(reverse('letters:letter_pdf', args=[letter.pk])).status_code, 200)
        self.client.post(reverse('letters:letter_pdf_attach', args=[letter.pk]))
        self.assertTrue(Attachment.objects.filter(letter=letter, is_generated_letter=True).exists())

    def test_ticked_attaches_pdf(self):
        self._post(attach_pdf='on')
        letter = Letter.objects.get()
        self.assertTrue(letter.attach_pdf)
        self.assertTrue(Attachment.objects.filter(letter=letter, is_generated_letter=True).exists())

    def test_ticking_later_adds_the_pdf(self):
        self._post()
        letter = Letter.objects.get()
        post = {
            'direction': Letter.OUTGOING, 'letter_type': Letter.DIGITAL, 'date': letter.date.isoformat(),
            'recipient': 'Ethio Telecom', 'subject': 'Bid', 'priority': Letter.NORMAL,
            'assigned_department': self.dept.pk, 'assigned_person': self.user.pk, 'status': Letter.DRAFTED,
            'body_html': BODY, 'letter_language': Letter.AMHARIC, 'attach_pdf': 'on',
        }
        self.client.post(reverse('letters:letter_write_edit', args=[letter.pk]), post)
        self.assertTrue(Attachment.objects.filter(letter=letter, is_generated_letter=True).exists())

    def test_letters_made_elsewhere_keep_the_pdf(self):
        letter = Letter.objects.create(
            direction=Letter.OUTGOING, date=datetime.date(2027, 1, 1), recipient='R', subject='S',
            assigned_department=self.dept, created_by=self.user, body_html='<p>x</p>',
            letter_type=Letter.DIGITAL, reference_no='AE/FIN/0100/27',
        )
        self.assertTrue(letter.attach_pdf)
        self.assertIsNotNone(sync_letter_pdf(letter, self.user))
