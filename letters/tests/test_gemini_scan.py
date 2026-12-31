import io
import json
from datetime import date
from unittest import mock

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from PIL import Image

from letters import gemini_scan
from letters.ethiopian_calendar import ethiopian_to_gregorian
from letters.models import Department, SystemSetting, UserProfile

FAKE_KEY = "test-gemini-key-not-real"


def _png_bytes():
    buf = io.BytesIO()
    Image.new("RGB", (60, 40), "white").save(buf, format="PNG")
    return buf.getvalue()


def _gemini_response(payload, status=200):
    resp = mock.Mock()
    resp.status_code = status
    resp.json.return_value = {
        "candidates": [{"content": {"parts": [{"text": json.dumps(payload, ensure_ascii=False)}]}}]
    }
    return resp


AMHARIC_LETTER = {
    "reference_no": "ቁጥር፦ AE/FIN/0012/26",
    "sender": "ኦክሽን ኢትዮጵያ",
    "recipient": "ለ ኢትዮ ቴሌኮም",
    "attention_to": "",
    "subject": "ጉዳዩ፦ የጨረታ ሰነድ ሽያጭን ይመለከታል",
    "date_day": 22,
    "date_month": 4,
    "date_year": 2019,
    "date_calendar": "ethiopian",
    "header_text": "ኦክሽን ኢትዮጵያ\n\nቁጥር፦ AE/FIN/0012/26\nለ\nኢትዮ ቴሌኮም\nጉዳዩ፦ የጨረታ ሰነድ ሽያጭን ይመለከታል",
}


class CleaningTests(TestCase):
    def test_recipient_drops_standalone_le(self):
        self.assertEqual(gemini_scan.clean_recipient("ለ ኢትዮ ቴሌኮም"), "ኢትዮ ቴሌኮም")
        self.assertEqual(gemini_scan.clean_recipient("ለ\nየጉምሩክ ኮሚሽን"), "የጉምሩክ ኮሚሽን")

    def test_recipient_keeps_names_that_start_with_le(self):
        self.assertEqual(gemini_scan.clean_recipient("ለማ ገመቹ"), "ለማ ገመቹ")

    def test_subject_drops_label(self):
        self.assertEqual(gemini_scan.clean_subject("ጉዳዩ፦ የጨረታ ሰነድ"), "የጨረታ ሰነድ")
        self.assertEqual(gemini_scan.clean_subject("ጉዳዩ: ክፍያ"), "ክፍያ")
        self.assertEqual(gemini_scan.clean_subject("Payment request"), "Payment request")

    def test_reference_drops_label(self):
        self.assertEqual(gemini_scan.clean_reference("ቁጥር፦ AE/FIN/0012/26"), "AE/FIN/0012/26")
        self.assertEqual(gemini_scan.clean_reference("Ref No: ET/123/2026"), "ET/123/2026")
        self.assertEqual(gemini_scan.clean_reference("AE/HR/0001/26"), "AE/HR/0001/26")


class DateTests(TestCase):
    def test_ethiopian_date_is_converted(self):
        expected = ethiopian_to_gregorian(2019, 4, 22).isoformat()
        self.assertEqual(gemini_scan.letter_date_to_iso(22, 4, 2019, "ethiopian"), expected)

    def test_gregorian_date(self):
        self.assertEqual(gemini_scan.letter_date_to_iso(31, 12, 2026, "gregorian"), "2026-12-31")

    def test_unknown_calendar_guessed_from_year(self):
        eth_year = date.today().year - 8
        self.assertEqual(
            gemini_scan.letter_date_to_iso(1, 1, eth_year, "unknown"),
            ethiopian_to_gregorian(eth_year, 1, 1).isoformat(),
        )
        self.assertEqual(gemini_scan.letter_date_to_iso(5, 8, date.today().year, "unknown"),
                         date(date.today().year, 8, 5).isoformat())

    def test_missing_or_invalid_date(self):
        self.assertEqual(gemini_scan.letter_date_to_iso(None, 4, 2019, "ethiopian"), "")
        self.assertEqual(gemini_scan.letter_date_to_iso(31, 2, 2026, "gregorian"), "")


@override_settings(GEMINI_API_KEY=FAKE_KEY)
class ExtractTests(TestCase):
    def _file(self):
        return SimpleUploadedFile("letter.png", _png_bytes(), content_type="image/png")

    @mock.patch("letters.gemini_scan.requests.post")
    def test_fields_from_amharic_letter(self, post):
        post.return_value = _gemini_response(AMHARIC_LETTER)
        fields, header, model = gemini_scan.extract_letter_fields_with_gemini(self._file(), "letter.png", "OUTGOING")

        self.assertEqual(fields["reference_no"], "AE/FIN/0012/26")
        self.assertEqual(fields["recipient"], "ኢትዮ ቴሌኮም")
        self.assertEqual(fields["subject"], "የጨረታ ሰነድ ሽያጭን ይመለከታል")
        self.assertEqual(fields["sender"], "ኦክሽን ኢትዮጵያ")
        self.assertEqual(fields["date"], ethiopian_to_gregorian(2019, 4, 22).isoformat())
        self.assertIn("ጉዳዩ", header)
        self.assertEqual(model, gemini_scan.DEFAULT_MODELS[0])

        # Key goes in a header, never in the URL; the image is sent inline as JPEG.
        url = post.call_args.args[0]
        kwargs = post.call_args.kwargs
        self.assertNotIn(FAKE_KEY, url)
        self.assertEqual(kwargs["headers"]["x-goog-api-key"], FAKE_KEY)
        part = kwargs["json"]["contents"][0]["parts"][0]["inline_data"]
        self.assertEqual(part["mime_type"], "image/jpeg")
        self.assertEqual(kwargs["json"]["generationConfig"]["responseMimeType"], "application/json")

    @mock.patch("letters.gemini_scan.requests.post")
    def test_pdf_is_sent_as_pdf(self, post):
        post.return_value = _gemini_response(AMHARIC_LETTER)
        pdf = SimpleUploadedFile("letter.pdf", b"%PDF-1.4 fake", content_type="application/pdf")
        gemini_scan.extract_letter_fields_with_gemini(pdf, "letter.pdf")
        part = post.call_args.kwargs["json"]["contents"][0]["parts"][0]["inline_data"]
        self.assertEqual(part["mime_type"], "application/pdf")

    @mock.patch("letters.gemini_scan.requests.post")
    def test_next_model_is_tried_on_error(self, post):
        post.side_effect = [_gemini_response({}, status=503), _gemini_response(AMHARIC_LETTER)]
        _, _, model = gemini_scan.extract_letter_fields_with_gemini(self._file(), "letter.png")
        self.assertEqual(model, gemini_scan.DEFAULT_MODELS[1])
        self.assertEqual(post.call_count, 2)

    @mock.patch("letters.gemini_scan.requests.post")
    def test_all_models_fail_raises_without_leaking_key(self, post):
        import requests as real_requests
        post.side_effect = real_requests.ConnectionError(f"boom key={FAKE_KEY}")
        with self.assertLogs("letters.gemini_scan", level="WARNING") as logs:
            with self.assertRaises(gemini_scan.GeminiScanError) as ctx:
                gemini_scan.extract_letter_fields_with_gemini(self._file(), "letter.png")
        self.assertNotIn(FAKE_KEY, str(ctx.exception))
        self.assertNotIn(FAKE_KEY, "\n".join(logs.output))

    @mock.patch("letters.gemini_scan.requests.post")
    def test_unreadable_json_tries_next_model(self, post):
        bad = mock.Mock(status_code=200)
        bad.json.return_value = {"candidates": [{"content": {"parts": [{"text": "not json"}]}}]}
        post.side_effect = [bad, _gemini_response(AMHARIC_LETTER)]
        fields, _, _ = gemini_scan.extract_letter_fields_with_gemini(self._file(), "letter.png")
        self.assertEqual(fields["reference_no"], "AE/FIN/0012/26")

    @override_settings(GEMINI_API_KEY="")
    def test_no_key(self):
        self.assertFalse(gemini_scan.gemini_scan_available())
        with self.assertRaises(gemini_scan.GeminiScanError):
            gemini_scan.extract_letter_fields_with_gemini(self._file(), "letter.png")

    @override_settings(GEMINI_API_KEY="your_free_gemini_api_key_here")
    def test_placeholder_key_counts_as_missing(self):
        self.assertFalse(gemini_scan.gemini_scan_available())


class OcrExtractViewTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(username="scanner", password="pw12345!")
        dept = Department.objects.create(name="Finance", code="FIN")
        dept.users.add(self.user)
        UserProfile.objects.create(user=self.user)
        self.client.login(username="scanner", password="pw12345!")
        self.url = reverse("letters:ocr_extract")

    def _post(self, direction="INCOMING"):
        upload = SimpleUploadedFile("letter.png", _png_bytes(), content_type="image/png")
        return self.client.post(self.url, {"file": upload, "direction": direction})

    @override_settings(GEMINI_API_KEY=FAKE_KEY)
    @mock.patch("letters.gemini_scan.requests.post")
    def test_uses_gemini_when_key_is_set(self, post):
        post.return_value = _gemini_response(AMHARIC_LETTER)
        res = self._post("OUTGOING")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(data["success"])
        self.assertEqual(data["engine"], "gemini")
        self.assertEqual(data["fields"]["recipient"], "ኢትዮ ቴሌኮም")
        self.assertEqual(data["fields"]["subject"], "የጨረታ ሰነድ ሽያጭን ይመለከታል")
        self.assertEqual(data["fields"]["reference_no"], "AE/FIN/0012/26")
        self.assertNotIn(FAKE_KEY, res.content.decode())

    @override_settings(GEMINI_API_KEY=FAKE_KEY)
    @mock.patch("letters.ocr_utils.extract_text_from_file", return_value=("To: Ethio Telecom\nSubject: Bid", None))
    @mock.patch("letters.gemini_scan.requests.post")
    def test_falls_back_to_ocr_when_gemini_fails(self, post, _ocr):
        post.return_value = _gemini_response({}, status=500)
        res = self._post()
        data = res.json()
        self.assertTrue(data["success"])
        self.assertEqual(data["engine"], "ocr")
        self.assertEqual(data["fields"]["recipient"], "Ethio Telecom")
        self.assertIn("basic OCR", data["warning"])

    @override_settings(GEMINI_API_KEY="")
    @mock.patch("letters.ocr_utils.extract_text_from_file", return_value=("Subject: Bid", None))
    @mock.patch("letters.gemini_scan.requests.post")
    def test_no_key_uses_ocr_without_calling_gemini(self, post, _ocr):
        res = self._post()
        self.assertEqual(res.json()["engine"], "ocr")
        post.assert_not_called()

    @override_settings(GEMINI_API_KEY=FAKE_KEY)
    @mock.patch("letters.ocr_utils.extract_text_from_file", return_value=("", "OCR could not extract text"))
    @mock.patch("letters.gemini_scan.requests.post")
    def test_both_fail_gives_clear_error(self, post, _ocr):
        post.return_value = _gemini_response({}, status=500)
        res = self._post()
        self.assertEqual(res.status_code, 400)
        self.assertFalse(res.json()["success"])
        self.assertIn("fill the fields by hand", res.json()["error"])

    @mock.patch("letters.gemini_scan.requests.post")
    def test_disabled_by_admin(self, post):
        setting = SystemSetting.get_settings()
        setting.ai_ocr_enabled = False
        setting.save()
        res = self._post()
        self.assertEqual(res.status_code, 403)
        post.assert_not_called()

    def test_form_page_wires_scan_button(self):
        res = self.client.get(reverse("letters:incoming_letter_create"))
        self.assertEqual(res.status_code, 200)
        html = res.content.decode()
        self.assertIn('id="btn-ocr-scan"', html)
        self.assertIn(self.url, html)
        self.assertNotIn("OCR Auto-Fill feature is currently not available", html)
