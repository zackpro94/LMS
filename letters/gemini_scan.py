"""
Read a scanned letter (image or PDF) with Google Gemini Flash and return the
letter's fields (reference number, subject, recipient, sender, attention,
date) as structured data.

Plain OCR (EasyOCR/Tesseract in ocr_utils) reads Amharic poorly and then has
to guess the fields from raw text. Gemini reads the page itself, so it copes
with Amharic script and letter layout. It uses the same GEMINI_API_KEY as the
AI assistant. The key is sent in a request header, never in the URL, so it
can't end up in logs or error messages.
"""
import base64
import io
import json
import logging
import os
import re
from datetime import date

import requests
from django.conf import settings
from PIL import Image, ImageOps

from .ethiopian_calendar import ethiopian_to_gregorian

logger = logging.getLogger(__name__)

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

# Same model family as the AI assistant (ai_assistant._call_gemini_api), with
# the full Flash model first because reading the page is the hard part.
DEFAULT_MODELS = ["gemini-flash-latest", "gemini-3.5-flash", "gemini-3.1-flash-lite"]

# Gemini takes inline files up to about 20 MB per request (after base64).
MAX_INLINE_BYTES = 14 * 1024 * 1024
MAX_IMAGE_SIDE = 2400
REQUEST_TIMEOUT = 45

PLACEHOLDER_KEYS = {"", "your_free_gemini_api_key_here"}

FIELD_NAMES = ("sender", "recipient", "attention_to", "subject", "date", "reference_no")

# Same lead-ins the auction report app strips before it sends a letter to LMS
# (packages/api/src/letter-template.ts), so both paths store the same text.
RECIPIENT_LEAD_IN = re.compile(r"^\s*ለ(?:\s+|$)")
SUBJECT_LEAD_IN = re.compile(r"^\s*ጉዳዩ\s*[፦፡:：\-–—]+\s*")
REFERENCE_LEAD_IN = re.compile(
    r"^\s*(?:ቁጥር|ቁ\.|Ref(?:erence)?\.?\s*(?:No\.?|Number|#)?|Our\s+Ref\.?|Your\s+Ref\.?|No\.)\s*[:፡፦.\-]*\s*",
    re.IGNORECASE,
)

PROMPT = """You are reading one official business letter for Auction Ethiopia's Letter Management System.
The letter may be in Amharic, English or both. It is a {direction} letter.

Read the page and return these fields exactly as written on the letter, in the letter's own language and script:
- reference_no: the letter's reference number (often labelled "ቁጥር", "Ref", "Ref No"), e.g. "AE/FIN/0012/26". Value only, no label.
- date: the date written on the letter. Give day, month and year as numbers, and say which calendar it is.
  Amharic letters usually use the Ethiopian calendar (often followed by "ዓ.ም"), whose year is 7 or 8 behind the Gregorian year.
- sender: the organization (or person) the letter is from, usually the letterhead.
- recipient: who the letter is addressed to. Leave out the leading "ለ" that Amharic letters put before the addressee, and leave out addresses and P.O. boxes.
- attention_to: the person or office in an "Attention"/"Attn" line, if any.
- subject: the subject line. Leave out the label ("ጉዳዩ፦", "Subject:", "Re:").
- header_text: a plain transcription of the top of the letter, from the letterhead down to and including the subject line.

Use an empty string (or null for date numbers) when a field is not on the page. Do not guess or invent values."""

RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "reference_no": {"type": "STRING"},
        "sender": {"type": "STRING"},
        "recipient": {"type": "STRING"},
        "attention_to": {"type": "STRING"},
        "subject": {"type": "STRING"},
        "date_day": {"type": "INTEGER", "nullable": True},
        "date_month": {"type": "INTEGER", "nullable": True},
        "date_year": {"type": "INTEGER", "nullable": True},
        "date_calendar": {"type": "STRING", "enum": ["ethiopian", "gregorian", "unknown"]},
        "header_text": {"type": "STRING"},
    },
    "required": ["reference_no", "sender", "recipient", "attention_to", "subject", "date_calendar", "header_text"],
}


class GeminiScanError(Exception):
    """Gemini could not read the letter (no key, file too large, API failure)."""


def gemini_api_key():
    """The AI assistant's Gemini key from settings, or '' when it isn't set."""
    key = (getattr(settings, "GEMINI_API_KEY", "") or "").strip()
    return "" if key in PLACEHOLDER_KEYS else key


def gemini_scan_available():
    return bool(gemini_api_key())


def _models():
    override = (os.environ.get("GEMINI_SCAN_MODEL") or "").strip()
    if override:
        return [override] + [m for m in DEFAULT_MODELS if m != override]
    return list(DEFAULT_MODELS)


def _prepare_inline_file(file_obj, filename=""):
    """Return (mime_type, bytes) for Gemini; images are shrunk and sent as JPEG."""
    ext = os.path.splitext(filename or "")[1].lower()
    content_type = getattr(file_obj, "content_type", "") or ""
    file_obj.seek(0)
    data = file_obj.read()
    file_obj.seek(0)

    if ext == ".pdf" or content_type == "application/pdf":
        if len(data) > MAX_INLINE_BYTES:
            raise GeminiScanError("PDF is too large for AI reading.")
        return "application/pdf", data

    if ext in (".jpg", ".jpeg", ".png", ".webp", ".tiff", ".tif", ".bmp") or content_type.startswith("image/"):
        try:
            img = Image.open(io.BytesIO(data))
            img = ImageOps.exif_transpose(img)
            if img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            img.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
            out = io.BytesIO()
            img.save(out, format="JPEG", quality=88)
            return "image/jpeg", out.getvalue()
        except Exception as exc:
            raise GeminiScanError(f"Could not open the image: {exc}") from exc

    raise GeminiScanError(f"Unsupported file format '{ext}'.")


def _clean(value):
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip(" \t\r\n:;,")


def clean_recipient(value):
    return _clean(RECIPIENT_LEAD_IN.sub("", _clean(value)))


def clean_subject(value):
    return _clean(SUBJECT_LEAD_IN.sub("", _clean(value)))[:280]


def clean_reference(value):
    return _clean(REFERENCE_LEAD_IN.sub("", _clean(value)))


def _to_int(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def letter_date_to_iso(day, month, year, calendar):
    """Turn the date numbers Gemini read into YYYY-MM-DD (Gregorian), or ''."""
    day, month, year = _to_int(day), _to_int(month), _to_int(year)
    if not (day and month and year):
        return ""
    if year < 100:
        year += 2000
    calendar = (calendar or "unknown").lower()
    if calendar == "unknown":
        # An Ethiopian year is 7-8 behind the Gregorian one; a month of 13 is Ethiopian too.
        calendar = "ethiopian" if (month == 13 or year < date.today().year - 3) else "gregorian"
    try:
        if calendar == "ethiopian":
            return ethiopian_to_gregorian(year, month, day).isoformat()
        return date(year, month, day).isoformat()
    except ValueError:
        return ""


def _fields_from_response(parsed):
    fields = {
        "sender": _clean(parsed.get("sender")),
        "recipient": clean_recipient(parsed.get("recipient")),
        "attention_to": _clean(parsed.get("attention_to")),
        "subject": clean_subject(parsed.get("subject")),
        "date": letter_date_to_iso(
            parsed.get("date_day"), parsed.get("date_month"), parsed.get("date_year"), parsed.get("date_calendar")
        ),
        "reference_no": clean_reference(parsed.get("reference_no")),
    }
    return fields


def _parse_json_text(text):
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    return json.loads(text)


def extract_letter_fields_with_gemini(file_obj, filename="", direction="INCOMING"):
    """
    Read a scanned letter with Gemini Flash.
    Returns (fields, header_text, model_name). Raises GeminiScanError on failure.
    """
    api_key = gemini_api_key()
    if not api_key:
        raise GeminiScanError("GEMINI_API_KEY is not set.")

    mime_type, data = _prepare_inline_file(file_obj, filename)
    direction_word = "outgoing" if (direction or "").upper() == "OUTGOING" else "incoming"
    payload = {
        "contents": [{
            "role": "user",
            "parts": [
                {"inline_data": {"mime_type": mime_type, "data": base64.b64encode(data).decode("ascii")}},
                {"text": PROMPT.format(direction=direction_word)},
            ],
        }],
        "generationConfig": {
            "temperature": 0,
            "maxOutputTokens": 2048,
            "responseMimeType": "application/json",
            "responseSchema": RESPONSE_SCHEMA,
        },
    }
    headers = {"Content-Type": "application/json", "x-goog-api-key": api_key}

    last_problem = "no model answered"
    for model_name in _models():
        try:
            resp = requests.post(
                GEMINI_URL.format(model=model_name), json=payload, headers=headers, timeout=REQUEST_TIMEOUT
            )
        except requests.RequestException as exc:
            # Only the exception type: the message could carry request details.
            last_problem = f"{model_name}: {type(exc).__name__}"
            logger.warning("Gemini scan request failed for %s: %s", model_name, type(exc).__name__)
            continue

        if resp.status_code != 200:
            last_problem = f"{model_name}: HTTP {resp.status_code}"
            logger.warning("Gemini scan (%s) returned status %s", model_name, resp.status_code)
            continue

        try:
            body = resp.json()
            parts = body["candidates"][0]["content"]["parts"]
            text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
            parsed = _parse_json_text(text)
            if not isinstance(parsed, dict):
                raise ValueError("response is not an object")
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            last_problem = f"{model_name}: unreadable response"
            logger.warning("Gemini scan (%s) gave an unreadable response: %s", model_name, type(exc).__name__)
            continue

        return _fields_from_response(parsed), _clean_block(parsed.get("header_text")), model_name

    raise GeminiScanError(f"Gemini could not read the letter ({last_problem}).")


def _clean_block(value):
    if not value:
        return ""
    lines = [line.strip() for line in str(value).splitlines()]
    return "\n".join(line for line in lines if line)
