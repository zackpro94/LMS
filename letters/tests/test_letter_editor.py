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
from letters.models import ActionLog, Attachment, Department, Letter, Letterhead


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
            'letter_language': Letter.AMHARIC,
            'attach_pdf': 'on',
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

    def test_write_page_has_word_like_tools(self):
        page = self.client.get(reverse('letters:letter_write'))
        for expected in ('shouldNotGroupWhenFull: true', "'alignment:justify'", 'Autosave', 'ShowBlocks',
                         'id="lw-focus"', 'id="lw-zoom"', 'id="lw-toggle-details"', 'id="lw-draft-banner"',
                         "lms-letter-draft:' + ('new')", 'Noto Serif (ሰሪፍ)'):
            self.assertContains(page, expected)
        self.assertNotContains(page, 'licenseKey: \'GPL\'x')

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
            'letter_language': letter.letter_language, 'attach_pdf': 'on',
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


class LetterLanguageTest(LetterStorageMixin, TestCase):
    """Amharic letters: Amharic labels + Ethiopian date. English: English labels + Gregorian date."""

    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user('writer', password='pw')
        self.dept = Department.objects.create(name='Finance', code='FIN')
        self.dept.users.add(self.user)
        self.client.login(username='writer', password='pw')
        import datetime
        self.day = datetime.date(2027, 1, 1)  # 23/04/2019 in the Ethiopian calendar

    def _letter(self, lang, **kw):
        data = dict(
            direction=Letter.OUTGOING, date=self.day, recipient='Ethio Telecom', attention_to='Procurement',
            subject='Bid document sale', assigned_department=self.dept, created_by=self.user,
            body_html='<p>Dear Sir/Madam,</p>', letter_language=lang,
        )
        data.update(kw)
        return Letter.objects.create(**data)

    def test_default_is_amharic(self):
        letter = Letter.objects.create(direction=Letter.OUTGOING, date=self.day, subject='S',
                                       assigned_department=self.dept, created_by=self.user)
        self.assertEqual(letter.letter_language, Letter.AMHARIC)

    def test_amharic_letter_has_amharic_labels_and_ethiopian_date(self):
        text, _pages = _pdf_text(render_letter_pdf(self._letter(Letter.AMHARIC)))
        for expected in ('ቁጥር', 'ቀን', '23/04/2019 ዓ.ም', 'ለ', 'ጉዳዩ', 'ትኩረት'):
            self.assertIn(expected, text)
        for unexpected in ('Subject:', 'Ref. No.', 'January'):
            self.assertNotIn(unexpected, text)

    def test_english_letter_has_english_labels_and_gregorian_date(self):
        letter = self._letter(Letter.ENGLISH, recipient='To: Ethio Telecom', subject='Subject: Bid document sale')
        text, _pages = _pdf_text(render_letter_pdf(letter))
        for expected in ('Ref. No.', letter.reference_no, 'Date:', '1 January 2027', 'To:', 'Ethio Telecom',
                         'Attn: Procurement', 'Subject: Bid document sale', 'Page 1 / 1'):
            self.assertIn(expected, text)
        for unexpected in ('ቁጥር', 'ቀን', 'ዓ.ም', 'ጉዳዩ', 'ትኩረት'):
            self.assertNotIn(unexpected, text)
        self.assertEqual(text.count('Subject:'), 1)
        self.assertEqual(text.count('To:'), 1)

    def test_english_letter_strips_amharic_prefixes_too(self):
        letter = self._letter(Letter.ENGLISH, recipient='ለ Ethio Telecom', subject='ጉዳዩ፦ Bid')
        text, _pages = _pdf_text(render_letter_pdf(letter))
        self.assertIn('Subject: Bid', text)
        self.assertNotIn('ለ', text)

    def test_write_page_has_language_choice(self):
        page = self.client.get(reverse('letters:letter_write'))
        self.assertContains(page, 'name="letter_language"')
        self.assertContains(page, 'Amharic (አማርኛ)')
        self.assertContains(page, "id_letter_language")

    def test_write_english_letter_attaches_english_pdf(self):
        self.client.post(reverse('letters:letter_write'), {
            'direction': Letter.OUTGOING, 'attach_pdf': 'on', 'letter_language': Letter.ENGLISH, 'letter_type': Letter.DIGITAL,
            'date': self.day.isoformat(), 'recipient': 'Ethio Telecom', 'subject': 'Bid',
            'priority': Letter.NORMAL, 'assigned_department': self.dept.pk, 'assigned_person': self.user.pk,
            'status': Letter.DRAFTED, 'body_html': '<p>Dear Sir/Madam,</p>',
        })
        letter = Letter.objects.get()
        self.assertEqual(letter.letter_language, Letter.ENGLISH)
        text, _pages = _pdf_text(self._read(letter.attachments.get(is_generated_letter=True)))
        self.assertIn('1 January 2027', text)
        self.assertIn('Subject: Bid', text)

    def test_changing_language_redoes_pdf(self):
        letter = self._letter(Letter.AMHARIC)
        letter.assigned_person = self.user
        letter.save()
        sync_letter_pdf(letter, self.user)
        data = {
            'direction': Letter.OUTGOING, 'attach_pdf': 'on', 'letter_language': Letter.ENGLISH, 'letter_type': Letter.DIGITAL,
            'date': self.day.isoformat(), 'recipient': letter.recipient, 'attention_to': letter.attention_to,
            'subject': letter.subject, 'priority': letter.priority, 'assigned_department': self.dept.pk,
            'assigned_person': self.user.pk, 'status': letter.status, 'body_html': letter.body_html,
        }
        self.client.post(reverse('letters:letter_write_edit', args=[letter.pk]), data)
        text, _pages = _pdf_text(self._read(letter.attachments.get(is_generated_letter=True)))
        self.assertIn('1 January 2027', text)
        self.assertNotIn('ዓ.ም', text)

    def test_preview_follows_language(self):
        response = self.client.post(reverse('letters:letter_pdf_preview'), {
            'body_html': '<p>x</p>', 'subject': 'Bid', 'recipient': 'R',
            'date': self.day.isoformat(), 'letter_language': 'EN',
        })
        text, _pages = _pdf_text(response.content)
        self.assertIn('Given on saving', text)
        self.assertIn('1 January 2027', text)


def _letterhead_pdf_bytes(label='COMPANY LETTERHEAD'):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setFillColorRGB(0.1, 0.3, 0.7)
    c.rect(0, 770, 595, 72, fill=1, stroke=0)
    c.setFillColorRGB(1, 1, 1)
    c.drawString(40, 800, label)
    c.showPage()
    c.save()
    return buf.getvalue()


def _letterhead_png_bytes():
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGB', (620, 877), (20, 120, 60)).save(buf, format='PNG')
    return buf.getvalue()


class LetterheadTest(LetterStorageMixin, TestCase):
    def setUp(self):
        super().setUp()
        from django.contrib.auth.models import Group
        self.admin = User.objects.create_user('boss', password='pw')
        self.admin.groups.add(Group.objects.get_or_create(name='Admin')[0])
        self.user = User.objects.create_user('writer', password='pw')
        self.dept = Department.objects.create(name='Finance', code='FIN')
        self.dept.users.add(self.user)
        import datetime
        self.day = datetime.date(2027, 1, 1)
        self._lh_storage = Letterhead._meta.get_field('file').storage
        self._lh_old = self._lh_storage._storage
        self._lh_storage._storage = FileSystemStorage(location=self._media, base_url='/media/')

    def tearDown(self):
        self._lh_storage._storage = self._lh_old
        super().tearDown()

    def _upload(self, name='AE Amharic', language='AM', filename='lh.pdf', content=None, default=True, **extra):
        from django.core.files.uploadedfile import SimpleUploadedFile
        self.client.login(username='boss', password='pw')
        data = {
            'name': name, 'language': language,
            'file': SimpleUploadedFile(filename, content if content is not None else _letterhead_pdf_bytes()),
            'margin_top_mm': 40, 'margin_bottom_mm': 25, 'margin_left_mm': 20, 'margin_right_mm': 20,
            'is_active': 'on',
        }
        if default:
            data['is_default'] = 'on'
        data.update(extra)
        return self.client.post(reverse('letters:admin_letterheads'), data)

    def _letter(self, **kw):
        data = dict(direction=Letter.OUTGOING, date=self.day, recipient='Ethio Telecom', subject='Bid',
                    assigned_department=self.dept, created_by=self.user, body_html='<p>Body text</p>')
        data.update(kw)
        return Letter.objects.create(**data)

    def test_admin_uploads_pdf_letterhead(self):
        response = self._upload()
        self.assertRedirects(response, reverse('letters:admin_letterheads'), fetch_redirect_response=False)
        lh = Letterhead.objects.get()
        self.assertTrue(lh.is_pdf)
        self.assertTrue(lh.is_default)
        self.assertEqual(lh.created_by, self.admin)
        page = self.client.get(reverse('letters:admin_letterheads'))
        self.assertContains(page, 'AE Amharic')
        self.assertContains(page, reverse('letters:admin_letterhead_sample', args=[lh.pk]))

    def test_regular_staff_cannot_manage_letterheads(self):
        self.client.login(username='writer', password='pw')
        response = self.client.get(reverse('letters:admin_letterheads'))
        self.assertNotEqual(response.status_code, 200)

    def test_rejects_files_that_are_not_pdf_or_picture(self):
        self._upload(filename='lh.pdf', content=b'not a pdf')
        self._upload(filename='lh.exe', content=b'MZ...')
        self._upload(filename='lh.png', content=b'not a png')
        self.assertEqual(Letterhead.objects.count(), 0)

    def test_pdf_uses_default_letterhead_of_the_language(self):
        self._upload()
        text, _pages = _pdf_text(render_letter_pdf(self._letter()))
        self.assertIn('COMPANY LETTERHEAD', text)  # drawn behind the page
        self.assertNotIn('ኦክሽን ኢትዮጵያ', text)  # built-in header is replaced
        self.assertIn('ቁጥር', text)
        self.assertIn('Body text', text)

    def test_english_letter_ignores_amharic_only_letterhead(self):
        self._upload(language='AM')
        text, _pages = _pdf_text(render_letter_pdf(self._letter(letter_language=Letter.ENGLISH)))
        self.assertNotIn('COMPANY LETTERHEAD', text)
        self.assertIn('AUCTION ETHIOPIA', text)

    def test_language_specific_default_wins_over_any(self):
        self._upload(name='Both', language='ANY', content=_letterhead_pdf_bytes('BOTH LETTERHEAD'))
        self._upload(name='English', language='EN', content=_letterhead_pdf_bytes('ENGLISH LETTERHEAD'))
        en, _ = _pdf_text(render_letter_pdf(self._letter(letter_language=Letter.ENGLISH)))
        am, _ = _pdf_text(render_letter_pdf(self._letter()))
        self.assertIn('ENGLISH LETTERHEAD', en)
        self.assertIn('BOTH LETTERHEAD', am)

    def test_one_default_per_language(self):
        self._upload(name='First')
        self._upload(name='Second')
        self.assertEqual(list(Letterhead.objects.filter(is_default=True).values_list('name', flat=True)), ['Second'])

    def test_letter_can_pick_a_letterhead(self):
        self._upload(name='Default', content=_letterhead_pdf_bytes('DEFAULT ONE'))
        self._upload(name='Tender', default=False, content=_letterhead_pdf_bytes('TENDER ONE'))
        tender = Letterhead.objects.get(name='Tender')
        text, _ = _pdf_text(render_letter_pdf(self._letter(letterhead=tender)))
        self.assertIn('TENDER ONE', text)
        self.assertNotIn('DEFAULT ONE', text)

    def test_switched_off_letterhead_falls_back(self):
        self._upload(name='Old', content=_letterhead_pdf_bytes('OLD ONE'))
        old = Letterhead.objects.get()
        letter = self._letter(letterhead=old)
        old.is_active = False
        old.is_default = False
        old.save()
        letter.refresh_from_db()
        text, _ = _pdf_text(render_letter_pdf(letter))
        self.assertNotIn('OLD ONE', text)
        self.assertIn('AUCTION ETHIOPIA', text)

    def test_picture_letterhead_renders(self):
        self._upload(filename='lh.png', content=_letterhead_png_bytes())
        data = render_letter_pdf(self._letter())
        self.assertTrue(data.startswith(b'%PDF-'))
        self.assertIn(b'/Image', data)

    def test_unreadable_letterhead_file_falls_back_to_builtin(self):
        self._upload()
        lh = Letterhead.objects.get()
        lh.file.storage.delete(lh.file.name)
        text, _ = _pdf_text(render_letter_pdf(self._letter()))
        self.assertIn('AUCTION ETHIOPIA', text)

    def test_sample_pdf(self):
        self._upload()
        lh = Letterhead.objects.get()
        response = self.client.get(reverse('letters:admin_letterhead_sample', args=[lh.pk]))
        self.assertEqual(response['Content-Type'], 'application/pdf')
        text, _ = _pdf_text(response.content)
        self.assertIn('COMPANY LETTERHEAD', text)

    def test_edit_and_delete(self):
        self._upload()
        lh = Letterhead.objects.get()
        self.client.post(reverse('letters:admin_letterhead_edit', args=[lh.pk]), {
            'name': 'Renamed', 'language': 'ANY', 'margin_top_mm': 50, 'margin_bottom_mm': 20,
            'margin_left_mm': 25, 'margin_right_mm': 25, 'is_active': 'on',
        })
        lh.refresh_from_db()
        self.assertEqual((lh.name, lh.margin_top_mm, lh.is_default), ('Renamed', 50, False))
        letter = self._letter(letterhead=lh)
        self.client.post(reverse('letters:admin_letterhead_delete', args=[lh.pk]))
        self.assertEqual(Letterhead.objects.count(), 0)
        letter.refresh_from_db()
        self.assertIsNone(letter.letterhead)

    def test_margin_limit(self):
        self._upload(margin_top_mm=300)
        self.assertEqual(Letterhead.objects.count(), 0)

    def test_write_page_lists_letterheads(self):
        self._upload()
        self.client.login(username='writer', password='pw')
        page = self.client.get(reverse('letters:letter_write'))
        self.assertContains(page, 'name="letterhead"')
        self.assertContains(page, 'id="lw-letterheads"')
        self.assertContains(page, 'AE Amharic')

    def test_write_with_letterhead_attaches_pdf_on_it(self):
        self._upload(content=_letterhead_pdf_bytes('ON LETTERHEAD'))
        lh = Letterhead.objects.get()
        self.client.login(username='writer', password='pw')
        self.client.post(reverse('letters:letter_write'), {
            'direction': Letter.OUTGOING, 'attach_pdf': 'on', 'letter_language': 'AM', 'letterhead': lh.pk,
            'letter_type': Letter.DIGITAL, 'date': self.day.isoformat(), 'recipient': 'R', 'subject': 'S',
            'priority': Letter.NORMAL, 'assigned_department': self.dept.pk, 'assigned_person': self.user.pk,
            'status': Letter.DRAFTED, 'body_html': '<p>x</p>',
        })
        letter = Letter.objects.get()
        self.assertEqual(letter.letterhead, lh)
        text, _ = _pdf_text(self._read(letter.attachments.get(is_generated_letter=True)))
        self.assertIn('ON LETTERHEAD', text)

    def test_admin_dashboard_links_letterheads(self):
        self.client.login(username='boss', password='pw')
        page = self.client.get(reverse('letters:admin_dashboard'))
        self.assertContains(page, reverse('letters:admin_letterheads'))
