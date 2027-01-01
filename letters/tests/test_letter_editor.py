"""Letter editor: cleaned letter text, reference numbers and the PDF attachment."""
import base64
import io
import shutil
import tempfile
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.storage import FileSystemStorage
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from letters import letter_body
from letters.letter_body import (
    body_is_empty, prepare_body_for_pdf, recipient_lines, render_letter_pdf,
    sanitize_letter_html, subject_text, sync_letter_pdf,
)
from letters.models import ActionLog, Attachment, Department, Letter


def _png_data_uri(width=40, height=20):
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGB', (width, height), (11, 59, 140)).save(buf, format='PNG')
    return 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode()


def _pdf_text(data):
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    return '\n'.join(page.extract_text() or '' for page in reader.pages), len(reader.pages)


BODY = (
    '<p>ውድ ደንበኛችን፣</p>'
    '<p style="text-align:justify;"><strong>Auction Ethiopia</strong> '
    '<span style="font-size:14pt;font-family:\'LMS Letter Serif\', serif;">የጨረታ ሰነድ</span> ሽያጭን ይመለከታል።</p>'
    '<figure class="table"><table><tbody><tr><td>ሎት</td><td>ዋጋ</td></tr>'
    '<tr><td>T-123</td><td>6,100 ብር</td></tr></tbody></table></figure>'
    '<p>ከሰላምታ ጋር</p>'
)


class LetterStorageMixin:
    """Keep attachment files in a temporary folder instead of media/."""

    def setUp(self):
        super().setUp()
        self._media = tempfile.mkdtemp()
        self._storage = Attachment._meta.get_field('file').storage
        self._old_inner = self._storage._storage
        self._storage._storage = FileSystemStorage(location=self._media, base_url='/media/')

    def _read(self, attachment):
        with self._storage._storage.open(attachment.file.name, 'rb') as handle:
            return handle.read()

    def tearDown(self):
        self._storage._storage = self._old_inner
        shutil.rmtree(self._media, ignore_errors=True)
        super().tearDown()


class SanitizeLetterHtmlTest(TestCase):
    def test_keeps_editor_formatting(self):
        html = sanitize_letter_html(BODY)
        self.assertIn('<strong>Auction Ethiopia</strong>', html)
        self.assertIn('text-align:justify', html)
        self.assertIn('font-size:14pt', html)
        self.assertIn('<figure class="table">', html)
        self.assertIn('<td>6,100 ብር</td>', html)

    def test_removes_scripts_handlers_and_bad_links(self):
        html = sanitize_letter_html(
            '<p onclick="alert(1)" id="x">Hi<script>alert(2)</script></p>'
            '<a href="javascript:alert(3)">bad</a><a href="https://auction.et" target="_blank">ok</a>'
            '<iframe src="https://evil.example"></iframe><style>body{}</style>'
            '<p style="background:url(https://evil.example/x.png);color:red;position:fixed">c</p>'
            '<img src="https://evil.example/track.png"><img src="x" onerror="alert(4)">'
            '<p class="position-fixed text-big">k</p><!-- note -->'
        )
        for bad in ('onclick', 'script', 'alert', 'javascript', 'iframe', 'evil.example',
                    'position', '<style', 'id="x"', 'note', 'onerror', 'position-fixed'):
            self.assertNotIn(bad, html)
        self.assertIn('href="https://auction.et"', html)
        self.assertIn('rel="noopener noreferrer"', html)
        self.assertIn('color:red', html)
        self.assertIn('class="text-big"', html)

    def test_keeps_inline_pictures_only(self):
        uri = _png_data_uri()
        html = sanitize_letter_html(f'<figure class="image"><img src="{uri}" alt="stamp"></figure>')
        self.assertIn(uri, html)
        self.assertIn('alt="stamp"', html)

    def test_empty_letters_become_blank(self):
        self.assertEqual(sanitize_letter_html('<p>&nbsp;</p><p><br></p>'), '')
        self.assertTrue(body_is_empty('<p> </p>'))
        self.assertFalse(body_is_empty('<hr>'))
        self.assertFalse(body_is_empty('<p>ሰላም</p>'))


class LetterheadTextTest(TestCase):
    def test_recipient_prefix(self):
        self.assertEqual(recipient_lines('Ethio Telecom'), ('ለ', 'Ethio Telecom'))
        self.assertEqual(recipient_lines('ለ ኢትዮ ቴሌኮም'), ('ለ', 'ኢትዮ ቴሌኮም'))
        self.assertEqual(recipient_lines('ለ፦ ጉምሩክ ኮሚሽን'), ('ለ', 'ጉምሩክ ኮሚሽን'))
        self.assertEqual(recipient_lines('ለኢትዮ ቴሌኮም'), ('', 'ለኢትዮ ቴሌኮም'))

    def test_subject_prefix(self):
        self.assertEqual(subject_text('ጉዳዩ፦ የጨረታ ሰነድ'), 'የጨረታ ሰነድ')
        self.assertEqual(subject_text('ጉዳዩ: Bid'), 'Bid')
        self.assertEqual(subject_text('Bid documents'), 'Bid documents')


class PreparePdfHtmlTest(TestCase):
    def test_tables_pictures_fonts_and_page_breaks(self):
        uri = _png_data_uri(800, 400)
        html = prepare_body_for_pdf(
            '<figure class="table" style="width:50%"><table><tr><td>a</td></tr></table></figure>'
            f'<figure class="image image_resized" style="width:25%"><img src="{uri}"></figure>'
            f'<p><img src="{uri}"></p>'
            '<div class="page-break" style="page-break-after:always;"><span style="display:none">&nbsp;</span></div>'
            '<p style="font-size:16px;font-family:\'LMS Letter Serif\', serif">s</p>'
            '<p style="font-family:Arial">a</p>'
        )
        self.assertNotIn('<figure', html)
        self.assertIn('<table style="width:50.0%"', html)
        self.assertIn('width:120.5pt;height:60.2pt', html)  # 25% of the A4 text width
        self.assertIn('width:481.9pt;height:240.9pt', html)  # 600pt picture shrunk to the page width
        self.assertIn('<pdf:nextpage>', html)
        self.assertIn('font-size:12.0pt', html)
        self.assertIn('font-family:lmsserif', html)
        self.assertIn('font-family:lmssans', html)


class RenderLetterPdfTest(LetterStorageMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user('writer', password='pw')
        self.dept = Department.objects.create(name='Finance', code='FIN')
        self.letter = Letter.objects.create(
            direction=Letter.OUTGOING, date=timezone.localdate(), recipient='ለ ኢትዮ ቴሌኮም',
            attention_to='የግዥ ክፍል', subject='ጉዳዩ፦ የጨረታ ሰነድ ሽያጭን ይመለከታል',
            assigned_department=self.dept, assigned_person=self.user, created_by=self.user,
            body_html=sanitize_letter_html(BODY + f'<figure class="image"><img src="{_png_data_uri()}"></figure>'),
        )

    def test_pdf_has_reference_amharic_text_and_letterhead(self):
        data = render_letter_pdf(self.letter)
        self.assertTrue(data.startswith(b'%PDF-'))
        text, pages = _pdf_text(data)
        self.assertEqual(pages, 1)
        self.assertIn(self.letter.reference_no, text)
        for expected in ('ቁጥር', 'ኦክሽን ኢትዮጵያ', 'ኢትዮ ቴሌኮም', 'ጉዳዩ', 'የጨረታ ሰነድ ሽያጭን ይመለከታል',
                         'ውድ ደንበኛችን', '6,100 ብር', 'ከሰላምታ ጋር', 'ዓ.ም'):
            self.assertIn(expected, text)
        self.assertEqual(text.count('ጉዳዩ'), 1)  # the typed ጉዳዩ፦ is not printed twice

    def test_fonts_are_embedded(self):
        data = render_letter_pdf(self.letter)
        self.assertIn(b'LMSLetterSans', data)
        self.assertIn(b'FontFile2', data)

    def test_page_break_makes_second_page(self):
        self.letter.body_html = sanitize_letter_html(
            '<p>One</p><div class="page-break" style="page-break-after:always;"><span style="display:none">&nbsp;</span></div><p>Two</p>'
        )
        _text, pages = _pdf_text(render_letter_pdf(self.letter))
        self.assertEqual(pages, 2)

    def test_draft_pdf_without_number(self):
        draft = Letter(direction=Letter.OUTGOING, date=timezone.localdate(), subject='S', recipient='R',
                       body_html='<p>Draft</p>')
        text, _pages = _pdf_text(render_letter_pdf(draft, draft=True))
        self.assertIn('ሲቀመጥ ይሰጣል', text)

    def test_network_addresses_are_never_fetched(self):
        self.assertEqual(letter_body._link_callback('https://evil.example/x.png', None), '')
        self.assertEqual(letter_body._link_callback('/etc/passwd', None), '')
        self.assertTrue(letter_body._link_callback(letter_body.static_path('fonts/LMSLetterSans-Regular.ttf'), None))


class LetterEditorViewTest(LetterStorageMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user('writer', password='pw', first_name='Abebe')
        self.dept = Department.objects.create(name='Finance', code='FIN')
        self.dept.users.add(self.user)
        self.client.login(username='writer', password='pw')

    def _post(self, **overrides):
        data = {
            'direction': Letter.OUTGOING,
            'letter_type': Letter.DIGITAL,
            'date': timezone.localdate().isoformat(),
            'recipient': 'Ethio Telecom',
            'attention_to': '',
            'subject': 'Bid document sale',
            'priority': Letter.NORMAL,
            'assigned_department': self.dept.pk,
            'assigned_person': self.user.pk,
            'status': Letter.DRAFTED,
            'body_html': BODY,
        }
        data.update(overrides)
        return self.client.post(reverse('letters:letter_write'), data)

    def test_write_page_shows_editor(self):
        page = self.client.get(reverse('letters:letter_write'))
        self.assertContains(page, 'vendor/ckeditor5/ckeditor5.umd.js')
        self.assertContains(page, "licenseKey: 'GPL'")
        self.assertContains(page, 'id="letter-editor"')
        self.assertContains(page, reverse('letters:letter_pdf_preview'))

    def test_incoming_form_has_no_editor(self):
        page = self.client.get(reverse('letters:incoming_letter_create'))
        self.assertNotContains(page, 'ckeditor5.umd.js')

    def test_register_outgoing_form_has_no_editor(self):
        page = self.client.get(reverse('letters:outgoing_letter_create'))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'ckeditor5.umd.js')

    def test_sidebar_links_to_write_page(self):
        page = self.client.get(reverse('letters:dashboard'))
        self.assertContains(page, f'href="{reverse("letters:letter_write")}"')
        self.assertContains(page, 'Write Letter')

    def test_saving_goes_to_the_letter_page(self):
        response = self._post()
        letter = Letter.objects.get()
        self.assertRedirects(response, letter.get_absolute_url(), fetch_redirect_response=False)

    def test_register_form_ignores_body(self):
        data = {
            'direction': Letter.OUTGOING, 'letter_type': Letter.DIGITAL,
            'date': timezone.localdate().isoformat(), 'recipient': 'R', 'subject': 'S',
            'priority': Letter.NORMAL, 'assigned_department': self.dept.pk,
            'assigned_person': self.user.pk, 'status': Letter.DRAFTED, 'body_html': '<p>x</p>',
        }
        self.client.post(reverse('letters:outgoing_letter_create'), data)
        letter = Letter.objects.get()
        self.assertEqual(letter.body_html, '')
        self.assertEqual(letter.attachments.count(), 0)

    def test_plain_edit_keeps_text_and_refreshes_pdf(self):
        self._post()
        letter = Letter.objects.get()
        body = letter.body_html
        self._edit(letter, view='letters:letter_edit', subject='New subject')
        letter.refresh_from_db()
        self.assertEqual(letter.body_html, body)
        generated = letter.attachments.get(is_generated_letter=True)
        text, _pages = _pdf_text(self._read(generated))
        self.assertIn('New subject', text)

    def test_write_edit_is_for_outgoing_letters_only(self):
        incoming = Letter.objects.create(
            direction=Letter.INCOMING, date=timezone.localdate(), sender='X', subject='In',
            reference_no='EXT/1', assigned_department=self.dept, created_by=self.user,
        )
        response = self.client.get(reverse('letters:letter_write_edit', args=[incoming.pk]))
        self.assertRedirects(response, incoming.get_absolute_url(), fetch_redirect_response=False)

    def test_write_edit_page_keeps_number_and_text(self):
        self._post()
        letter = Letter.objects.get()
        page = self.client.get(reverse('letters:letter_write_edit', args=[letter.pk]))
        self.assertContains(page, f'data-existing="{letter.reference_no}"')
        self.assertContains(page, 'Auction Ethiopia')

    def test_outgoing_letter_without_text_offers_write(self):
        self.client.post(reverse('letters:outgoing_letter_create'), {
            'direction': Letter.OUTGOING, 'letter_type': Letter.DIGITAL,
            'date': timezone.localdate().isoformat(), 'recipient': 'R', 'subject': 'S',
            'priority': Letter.NORMAL, 'assigned_department': self.dept.pk,
            'assigned_person': self.user.pk, 'status': Letter.DRAFTED,
        })
        letter = Letter.objects.get()
        page = self.client.get(letter.get_absolute_url())
        self.assertContains(page, reverse('letters:letter_write_edit', args=[letter.pk]))
        self.assertContains(page, 'Write the letter')

    def test_digital_letter_gets_reference_and_pdf_attachment(self):
        response = self._post()
        self.assertEqual(response.status_code, 302)
        letter = Letter.objects.get()
        year = timezone.now().year % 100
        self.assertEqual(letter.reference_no, f'AE/FIN/0001/{year:02d}')
        self.assertIn('<strong>Auction Ethiopia</strong>', letter.body_html)
        attachment = letter.attachments.get()
        self.assertTrue(attachment.is_generated_letter)
        self.assertTrue(attachment.filename.startswith(f'AE-FIN-0001-{year:02d}'))
        self.assertTrue(attachment.filename.endswith('.pdf'))
        self.assertEqual(attachment.uploaded_by, self.user)
        text, _pages = _pdf_text(self._read(attachment))
        self.assertIn(letter.reference_no, text)
        self.assertTrue(ActionLog.objects.filter(letter=letter, action='Letter PDF attached').exists())

    def test_script_in_body_is_not_stored(self):
        self._post(body_html='<p>Hi</p><script>alert(1)</script><img src=x onerror=alert(2)>')
        letter = Letter.objects.get()
        self.assertEqual(letter.body_html, '<p>Hi</p>')

    def test_hardcopy_letter_gets_no_pdf(self):
        self._post(letter_type=Letter.HARDCOPY)
        letter = Letter.objects.get()
        self.assertTrue(letter.reference_no)
        self.assertEqual(letter.attachments.count(), 0)

    def test_letter_without_body_gets_no_pdf(self):
        self._post(body_html='<p>&nbsp;</p>')
        letter = Letter.objects.get()
        self.assertEqual(letter.body_html, '')
        self.assertEqual(letter.attachments.count(), 0)

    def test_pdf_failure_keeps_the_letter(self):
        with patch('letters.letter_body.render_letter_pdf', side_effect=letter_body.LetterPdfError('boom')):
            response = self._post()
        self.assertEqual(response.status_code, 302)
        letter = Letter.objects.get()
        self.assertTrue(letter.reference_no)
        self.assertEqual(letter.attachments.count(), 0)

    def _edit(self, letter, view='letters:letter_write_edit', **overrides):
        data = {
            'direction': Letter.OUTGOING, 'letter_type': letter.letter_type,
            'date': letter.date.isoformat(), 'recipient': letter.recipient,
            'attention_to': letter.attention_to, 'subject': letter.subject,
            'priority': letter.priority, 'assigned_department': self.dept.pk,
            'assigned_person': self.user.pk, 'status': letter.status, 'body_html': letter.body_html,
        }
        data.update(overrides)
        return self.client.post(reverse(view, args=[letter.pk]), data)

    def test_edit_replaces_pdf_and_keeps_other_attachments(self):
        self._post()
        letter = Letter.objects.get()
        generated = letter.attachments.get()
        old_name = generated.file.name
        old_short = generated.short_code
        from django.core.files.base import ContentFile
        other = Attachment(letter=letter, uploaded_by=self.user)
        other.file.save('scan.pdf', ContentFile(b'%PDF-1.4 scan'), save=True)

        response = self._edit(letter, body_html='<p>አዲስ ጽሑፍ</p>')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(letter.attachments.count(), 2)
        generated.refresh_from_db()
        self.assertEqual(generated.short_code, old_short)  # share link still works
        self.assertFalse(generated.file.storage.exists(old_name))
        text, _pages = _pdf_text(self._read(generated))
        self.assertIn('አዲስ ጽሑፍ', text)
        self.assertTrue(Attachment.objects.filter(pk=other.pk).exists())
        self.assertTrue(ActionLog.objects.filter(letter=letter, action='Letter PDF updated').exists())

    def test_edit_without_letter_changes_does_not_redo_pdf(self):
        self._post()
        letter = Letter.objects.get()
        with patch('letters.letter_body.render_letter_pdf') as render:
            self._edit(letter, priority=Letter.URGENT)
        render.assert_not_called()

    def test_switching_to_digital_attaches_pdf(self):
        self._post(letter_type=Letter.HARDCOPY)
        letter = Letter.objects.get()
        self._edit(letter, letter_type=Letter.DIGITAL)
        self.assertEqual(letter.attachments.filter(is_generated_letter=True).count(), 1)

    def test_detail_page_shows_letter_and_pdf_buttons(self):
        self._post()
        letter = Letter.objects.get()
        page = self.client.get(letter.get_absolute_url())
        self.assertContains(page, 'id="letter-content"')
        self.assertContains(page, '<strong>Auction Ethiopia</strong>')
        self.assertContains(page, reverse('letters:letter_pdf', args=[letter.pk]))
        self.assertContains(page, 'Update PDF attachment')
        self.assertContains(page, reverse('letters:letter_write_edit', args=[letter.pk]))
        self.assertContains(page, 'Letter PDF')

    def test_open_pdf_view(self):
        self._post()
        letter = Letter.objects.get()
        response = self.client.get(reverse('letters:letter_pdf', args=[letter.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertIn('inline', response['Content-Disposition'])
        download = self.client.get(reverse('letters:letter_pdf', args=[letter.pk]) + '?download=1')
        self.assertIn('attachment', download['Content-Disposition'])

    def test_other_department_cannot_open_or_attach(self):
        self._post()
        letter = Letter.objects.get()
        User.objects.create_user('outsider', password='pw')
        self.client.logout()
        self.client.login(username='outsider', password='pw')
        self.assertEqual(self.client.get(reverse('letters:letter_pdf', args=[letter.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('letters:letter_pdf_attach', args=[letter.pk])).status_code, 404)

    def test_attach_button_for_hardcopy(self):
        self._post(letter_type=Letter.HARDCOPY)
        letter = Letter.objects.get()
        response = self.client.post(reverse('letters:letter_pdf_attach', args=[letter.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(letter.attachments.filter(is_generated_letter=True).count(), 1)
        self.client.post(reverse('letters:letter_pdf_attach', args=[letter.pk]))
        self.assertEqual(letter.attachments.filter(is_generated_letter=True).count(), 1)

    def test_cancelled_letter_pdf_is_left_alone(self):
        self._post()
        letter = Letter.objects.get()
        letter.cancel(self.user, 'wrong')
        with patch('letters.letter_body.render_letter_pdf') as render:
            self.client.post(reverse('letters:letter_pdf_attach', args=[letter.pk]))
        render.assert_not_called()

    def test_draft_preview_returns_pdf_and_saves_nothing(self):
        response = self.client.post(reverse('letters:letter_pdf_preview'), {
            'body_html': BODY, 'subject': 'Bid', 'recipient': 'Ethio Telecom',
            'date': timezone.localdate().strftime('%d/%m/%Y'),
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        text, _pages = _pdf_text(response.content)
        self.assertIn('ሲቀመጥ ይሰጣል', text)
        self.assertEqual(Letter.objects.count(), 0)
        self.assertEqual(Attachment.objects.count(), 0)

    def test_draft_preview_of_saved_letter_shows_its_number(self):
        self._post()
        letter = Letter.objects.get()
        response = self.client.post(reverse('letters:letter_pdf_preview'), {
            'body_html': '<p>x</p>', 'subject': 'Bid', 'recipient': 'R', 'letter_pk': letter.pk,
        })
        text, _pages = _pdf_text(response.content)
        self.assertIn(letter.reference_no, text)

    def test_draft_preview_needs_login(self):
        self.client.logout()
        response = self.client.post(reverse('letters:letter_pdf_preview'), {'body_html': '<p>x</p>'})
        self.assertEqual(response.status_code, 302)

    def test_sync_reuses_one_generated_attachment(self):
        self._post()
        letter = Letter.objects.get()
        sync_letter_pdf(letter, self.user, force=True)
        sync_letter_pdf(letter, self.user, force=True)
        self.assertEqual(letter.attachments.filter(is_generated_letter=True).count(), 1)
