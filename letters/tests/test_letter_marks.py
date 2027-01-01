"""Stamps and signatures on letters, and the file copy (ግልባጭ) page."""
import datetime
import io

from django.contrib.auth.models import Group, User
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from letters.letter_body import render_letter_pdf, sync_letter_pdf
from letters.models import Attachment, Department, Letter, LetterMark
from letters.tests.test_letter_editor import BODY, LetterStorageMixin, _pdf_text


def _png_bytes(width=300, height=150, color=(20, 60, 160, 255)):
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGBA', (width, height), color).save(buf, format='PNG')
    return buf.getvalue()


def _pdf_images(data):
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    return [len(page.images) for page in reader.pages]


class LetterMarkTestBase(LetterStorageMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_user('boss', password='pw')
        self.admin.groups.add(Group.objects.get_or_create(name='Admin')[0])
        self.writer = User.objects.create_user('writer', password='pw')
        self.other = User.objects.create_user('other', password='pw')
        self.dept = Department.objects.create(name='Finance', code='FIN')
        self.dept.users.add(self.writer, self.other)
        self.day = datetime.date(2027, 1, 1)
        self._mark_storage = LetterMark._meta.get_field('image').storage
        self._mark_old = self._mark_storage._storage
        self._mark_storage._storage = FileSystemStorage(location=self._media, base_url='/media/')

    def tearDown(self):
        self._mark_storage._storage = self._mark_old
        super().tearDown()

    def _mark(self, kind=LetterMark.SIGNATURE, name='CEO signature', allowed=(), **kw):
        mark = LetterMark(kind=kind, name=name, **kw)
        mark.image.save('mark.png', ContentFile(_png_bytes()), save=False)
        mark.save()
        mark.allowed_users.set(allowed)
        return mark

    def _letter(self, **kw):
        data = dict(direction=Letter.OUTGOING, date=self.day, recipient='Ethio Telecom', subject='Bid',
                    assigned_department=self.dept, created_by=self.writer, body_html='<p>Body text</p>',
                    letter_type=Letter.DIGITAL)
        data.update(kw)
        return Letter.objects.create(**data)

    def _write_post(self, **overrides):
        data = {
            'direction': Letter.OUTGOING, 'letter_type': Letter.DIGITAL,
            'date': timezone.localdate().isoformat(), 'recipient': 'Ethio Telecom', 'attention_to': '',
            'subject': 'Bid document sale', 'priority': Letter.NORMAL,
            'assigned_department': self.dept.pk, 'assigned_person': self.writer.pk,
            'status': Letter.DRAFTED, 'body_html': BODY, 'letter_language': Letter.AMHARIC,
            'attach_pdf': 'on',
        }
        data.update(overrides)
        return data


class LetterMarkAdminTest(LetterMarkTestBase):
    def _upload(self, **extra):
        self.client.login(username='boss', password='pw')
        data = {
            'name': 'Company stamp', 'kind': LetterMark.STAMP, 'width_mm': 38,
            'image': SimpleUploadedFile('stamp.png', _png_bytes()), 'is_active': 'on',
            'allowed_users': [self.writer.pk],
        }
        data.update(extra)
        return self.client.post(reverse('letters:admin_letter_marks'), data)

    def test_admin_uploads_stamp_and_chooses_who_may_use_it(self):
        response = self._upload()
        self.assertRedirects(response, reverse('letters:admin_letter_marks'), fetch_redirect_response=False)
        mark = LetterMark.objects.get()
        self.assertEqual(mark.kind, LetterMark.STAMP)
        self.assertEqual(mark.width_mm, 38)
        self.assertEqual(mark.created_by, self.admin)
        self.assertEqual(list(mark.allowed_users.all()), [self.writer])
        page = self.client.get(reverse('letters:admin_letter_marks'))
        self.assertContains(page, 'Company stamp')
        self.assertContains(page, reverse('letters:admin_letter_mark_edit', args=[mark.pk]))

    def test_rejects_bad_pictures_and_widths(self):
        self._upload(image=SimpleUploadedFile('stamp.png', b'not a picture'))
        self._upload(image=SimpleUploadedFile('stamp.pdf', b'%PDF-1.4'))
        self._upload(width_mm=200)
        self.assertEqual(LetterMark.objects.count(), 0)

    def test_regular_staff_cannot_manage_stamps(self):
        self.client.login(username='writer', password='pw')
        self.assertNotEqual(self.client.get(reverse('letters:admin_letter_marks')).status_code, 200)
        mark = self._mark()
        self.client.post(reverse('letters:admin_letter_mark_delete', args=[mark.pk]))
        self.assertTrue(LetterMark.objects.filter(pk=mark.pk).exists())

    def test_edit_and_remove(self):
        mark = self._mark()
        self.client.login(username='boss', password='pw')
        response = self.client.post(reverse('letters:admin_letter_mark_edit', args=[mark.pk]), {
            'name': 'CEO signature', 'kind': LetterMark.SIGNATURE, 'width_mm': 45,
            'signer_name': 'Yosef Anku', 'signer_title': 'CEO', 'is_active': 'on',
        })
        self.assertEqual(response.status_code, 302)
        mark.refresh_from_db()
        self.assertEqual((mark.width_mm, mark.signer_name), (45, 'Yosef Anku'))
        letter = self._letter(signature=mark)
        self.client.post(reverse('letters:admin_letter_mark_delete', args=[mark.pk]))
        self.assertFalse(LetterMark.objects.exists())
        letter.refresh_from_db()
        self.assertIsNone(letter.signature_id)

    def test_admin_dashboard_links_to_stamps(self):
        self.client.login(username='boss', password='pw')
        page = self.client.get(reverse('letters:admin_dashboard'))
        self.assertContains(page, reverse('letters:admin_letter_marks'))


class LetterMarkPermissionTest(LetterMarkTestBase):
    def test_usable_by(self):
        sig = self._mark(allowed=[self.writer])
        off = self._mark(name='Old', allowed=[self.writer], is_active=False)
        self.assertEqual(list(LetterMark.usable_by(self.writer)), [sig])
        self.assertEqual(list(LetterMark.usable_by(self.other)), [])
        self.assertIn(sig, LetterMark.usable_by(self.admin))
        self.assertNotIn(off, LetterMark.usable_by(self.admin))

    def test_write_page_offers_only_allowed_marks(self):
        self._mark(name='CEO signature', allowed=[self.writer])
        self._mark(kind=LetterMark.STAMP, name='Company stamp', allowed=[self.admin])
        self.client.login(username='writer', password='pw')
        page = self.client.get(reverse('letters:letter_write'))
        self.assertContains(page, 'name="signature"')
        self.assertContains(page, 'CEO signature')
        self.assertNotContains(page, 'name="stamp"')
        self.assertContains(page, 'name="include_file_copy"')

    def test_user_without_permission_sees_no_mark_fields(self):
        self._mark(allowed=[self.writer])
        self.client.login(username='other', password='pw')
        page = self.client.get(reverse('letters:letter_write'))
        self.assertNotContains(page, 'name="signature"')
        self.assertContains(page, 'No stamp or signature has been allowed for you')

    def test_cannot_post_a_mark_they_may_not_use(self):
        sig = self._mark(allowed=[self.writer])
        self.client.login(username='other', password='pw')
        self.client.post(reverse('letters:letter_write'), self._write_post(
            assigned_person=self.other.pk, signature=sig.pk,
        ))
        letter = Letter.objects.get()
        self.assertIsNone(letter.signature_id)

    def test_allowed_writer_saves_signature_stamp_and_copy(self):
        sig = self._mark(allowed=[self.writer], signer_name='ዮሴፍ አንኩ', signer_title='ዋና ሥራ አስፈጻሚ')
        stamp = self._mark(kind=LetterMark.STAMP, name='Company stamp', allowed=[self.writer])
        self.client.login(username='writer', password='pw')
        response = self.client.post(reverse('letters:letter_write'), self._write_post(
            signature=sig.pk, stamp=stamp.pk, include_file_copy='on',
        ))
        self.assertEqual(response.status_code, 302)
        letter = Letter.objects.get()
        self.assertEqual((letter.signature, letter.stamp, letter.include_file_copy), (sig, stamp, True))
        # The saved digital PDF has the pictures but no file copy.
        attachment = Attachment.objects.get(letter=letter, is_generated_letter=True)
        data = self._read(attachment)
        text, pages = _pdf_text(data)
        self.assertEqual(pages, 1)
        self.assertNotIn('ግልባጭ', text)
        self.assertGreaterEqual(_pdf_images(data)[0], 2)

    def test_locked_mark_stays_when_someone_else_edits(self):
        sig = self._mark(allowed=[self.writer])
        letter = self._letter(signature=sig, reference_no='AE/FIN/0001/27', assigned_person=self.other)
        self.client.login(username='other', password='pw')
        page = self.client.get(reverse('letters:letter_write_edit', args=[letter.pk]))
        self.assertContains(page, 'Only admins and the people allowed can change this.')
        post = self._write_post(assigned_person=self.other.pk, subject='Changed')
        response = self.client.post(reverse('letters:letter_write_edit', args=[letter.pk]), post)
        self.assertEqual(response.status_code, 302)
        letter.refresh_from_db()
        self.assertEqual(letter.subject, 'Changed')
        self.assertEqual(letter.signature, sig)

    def test_preview_ignores_marks_they_may_not_use(self):
        sig = self._mark(allowed=[self.writer])
        self.client.login(username='other', password='pw')
        response = self.client.post(reverse('letters:letter_pdf_preview'), {
            'body_html': '<p>Hi</p>', 'subject': 'S', 'recipient': 'R', 'signature': sig.pk,
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(_pdf_images(response.content)[0], 1)  # the built-in logo only

    def test_preview_shows_allowed_marks_and_copy(self):
        sig = self._mark(allowed=[self.writer])
        self.client.login(username='writer', password='pw')
        response = self.client.post(reverse('letters:letter_pdf_preview'), {
            'body_html': '<p>Hi</p>', 'subject': 'S', 'recipient': 'R', 'signature': sig.pk,
            'include_file_copy': 'on',
        })
        self.assertEqual(response.status_code, 200)
        text, pages = _pdf_text(response.content)
        self.assertEqual(pages, 2)
        self.assertIn('ግልባጭ', text)


class LetterMarkPdfTest(LetterMarkTestBase):
    def test_signature_name_and_title_printed(self):
        sig = self._mark(allowed=[self.writer], signer_name='Yosef Anku', signer_title='Chief Executive Officer')
        letter = self._letter(signature=sig, letter_language=Letter.ENGLISH, reference_no='AE/FIN/0002/27')
        text, pages = _pdf_text(render_letter_pdf(letter))
        self.assertIn('Yosef Anku', text)
        self.assertIn('Chief Executive Officer', text)

    def test_file_copy_page_without_letterhead(self):
        letter = self._letter(reference_no='AE/FIN/0003/27', letter_language=Letter.ENGLISH)
        data = render_letter_pdf(letter, with_copy=True)
        text, pages = _pdf_text(data)
        self.assertEqual(pages, 2)
        self.assertIn('FILE COPY', text)
        # page 1 has the built-in logo; the copy has no letterhead picture
        self.assertEqual(_pdf_images(data), [1, 0])

    def test_open_pdf_follows_letter_setting_and_query(self):
        letter = self._letter(reference_no='AE/FIN/0004/27', include_file_copy=True)
        self.client.login(username='writer', password='pw')
        url = reverse('letters:letter_pdf', args=[letter.pk])
        self.assertEqual(_pdf_text(self.client.get(url).content)[1], 2)
        self.assertEqual(_pdf_text(self.client.get(url + '?copy=0').content)[1], 1)
        letter.include_file_copy = False
        letter.save()
        self.assertEqual(_pdf_text(self.client.get(url).content)[1], 1)
        self.assertEqual(_pdf_text(self.client.get(url + '?copy=1').content)[1], 2)

    def test_switched_off_or_unreadable_mark_is_left_off(self):
        sig = self._mark(allowed=[self.writer], is_active=False)
        letter = self._letter(signature=sig, reference_no='AE/FIN/0005/27')
        self.assertEqual(_pdf_images(render_letter_pdf(letter))[0], 1)
        sig.is_active = True
        sig.save()
        self._mark_storage._storage.delete(sig.image.name)
        self.assertEqual(_pdf_images(render_letter_pdf(letter))[0], 1)

    def test_changing_signature_refreshes_saved_pdf(self):
        sig = self._mark(allowed=[self.writer])
        letter = self._letter(reference_no='AE/FIN/0006/27')
        sync_letter_pdf(letter, self.writer)
        self.client.login(username='writer', password='pw')
        post = self._write_post(signature=sig.pk)
        response = self.client.post(reverse('letters:letter_write_edit', args=[letter.pk]), post)
        self.assertEqual(response.status_code, 302)
        letter.refresh_from_db()
        self.assertEqual(letter.signature, sig)
        attachment = Attachment.objects.get(letter=letter, is_generated_letter=True)
        self.assertGreaterEqual(_pdf_images(self._read(attachment))[0], 2)

    def test_detail_page_shows_copy_link(self):
        letter = self._letter(reference_no='AE/FIN/0007/27')
        self.client.login(username='writer', password='pw')
        page = self.client.get(reverse('letters:letter_detail', args=[letter.pk]))
        self.assertContains(page, '?copy=1')
        self.assertContains(page, 'With file copy')
