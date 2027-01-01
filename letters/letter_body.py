"""
Letters written in the LMS letter editor (CKEditor 5).

- ``sanitize_letter_html`` cleans what the editor sends before it is stored,
  so the letter can be shown on the letter page and printed safely.
- ``render_letter_pdf`` turns a letter into an A4 PDF with the letterhead,
  reference number (ቁጥር፦), Ethiopian date (ቀን፦), recipient (ለ) and subject
  (ጉዳዩ፦), using fonts that cover both Ethiopic and Latin text.
- ``sync_letter_pdf`` keeps a Digital letter's PDF attachment up to date.
"""
import base64
import binascii
import io
import logging
import re

from bs4 import BeautifulSoup, Comment, Doctype, NavigableString, ProcessingInstruction
from django.conf import settings
from django.contrib.staticfiles import finders
from django.core.files.base import ContentFile
from django.template.loader import render_to_string
from django.utils import timezone

logger = logging.getLogger(__name__)

# Largest letter body we accept (images are stored inside it as base64).
MAX_BODY_BYTES = 8 * 1024 * 1024

# ---------------------------------------------------------------------------
# Cleaning editor HTML
# ---------------------------------------------------------------------------
ALLOWED_TAGS = {
    'p', 'br', 'strong', 'b', 'em', 'i', 'u', 's', 'del', 'ins', 'sub', 'sup',
    'span', 'div', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'ul', 'ol', 'li',
    'blockquote', 'hr', 'a', 'img', 'figure', 'figcaption', 'table', 'thead',
    'tbody', 'tfoot', 'tr', 'th', 'td', 'caption', 'colgroup', 'col', 'mark',
}
# Removed together with everything inside them.
DROPPED_TAGS = {
    'script', 'style', 'iframe', 'object', 'embed', 'noscript', 'template',
    'svg', 'math', 'form', 'input', 'button', 'textarea', 'select', 'option',
    'link', 'meta', 'base', 'frame', 'frameset', 'applet', 'audio', 'video',
    'source', 'track', 'canvas', 'head', 'title', 'picture', 'portal', 'dialog',
}
ALLOWED_ATTRS = {
    '*': {'style', 'class', 'dir', 'lang', 'title'},
    'a': {'href', 'target', 'rel'},
    'img': {'src', 'alt', 'width', 'height'},
    'td': {'colspan', 'rowspan'},
    'th': {'colspan', 'rowspan', 'scope'},
    'ol': {'start', 'reversed', 'type'},
    'col': {'span'},
    'colgroup': {'span'},
}
ALLOWED_CLASS_RE = re.compile(
    r'^(table|image|image_resized|image-inline|image-style-[a-z-]+|page-break|'
    r'text-(tiny|small|big|huge)|ck-table-resized|marker-[a-z-]+|layout-table|content-table)$'
)
ALLOWED_STYLE_PROPS = {
    'text-align', 'font-family', 'font-size', 'font-weight', 'font-style',
    'text-decoration', 'text-decoration-line', 'text-indent', 'color',
    'background-color', 'background', 'margin-left', 'margin-right',
    'padding', 'padding-left', 'padding-right', 'padding-top', 'padding-bottom',
    'width', 'height', 'min-width', 'max-width', 'vertical-align', 'float',
    'list-style-type', 'line-height', 'aspect-ratio', 'border', 'border-top',
    'border-right', 'border-bottom', 'border-left', 'border-color',
    'border-style', 'border-width', 'border-collapse', 'border-spacing',
    'white-space', 'letter-spacing', 'page-break-after', 'page-break-before',
    'break-after', 'break-before',
}
BAD_STYLE_VALUE_RE = re.compile(r'url\s*\(|expression|javascript:|vbscript:|@import|\\|<|>|/\*|behavior', re.I)
DATA_IMAGE_RE = re.compile(r'^data:image/(png|jpe?g|gif|webp);base64,[A-Za-z0-9+/=\s]+$', re.I)
SAFE_HREF_RE = re.compile(r'^(https?:|mailto:|tel:)', re.I)


def _clean_style(value):
    kept = []
    for declaration in (value or '').split(';'):
        if ':' not in declaration:
            continue
        prop, val = declaration.split(':', 1)
        prop = prop.strip().lower()
        val = val.strip()
        if prop not in ALLOWED_STYLE_PROPS or not val or BAD_STYLE_VALUE_RE.search(val):
            continue
        if prop == 'background' and not re.fullmatch(r'[#a-zA-Z0-9(),.%\s-]+', val):
            continue
        kept.append(f'{prop}:{val}')
    return ';'.join(kept)


def sanitize_letter_html(html):
    """Return editor HTML reduced to safe formatting. Empty letters return ''."""
    if not html or not html.strip():
        return ''
    soup = BeautifulSoup(html, 'html.parser')

    for node in soup.find_all(string=lambda s: isinstance(s, (Comment, Doctype, ProcessingInstruction))):
        node.extract()

    for tag in list(soup.find_all(True)):
        if tag.decomposed:
            continue
        name = (tag.name or '').lower()
        if name in DROPPED_TAGS:
            tag.decompose()
            continue
        if name not in ALLOWED_TAGS:
            tag.unwrap()
            continue
        allowed = ALLOWED_ATTRS['*'] | ALLOWED_ATTRS.get(name, set())
        for attr in list(tag.attrs):
            if attr.lower() not in allowed:
                del tag.attrs[attr]
        if 'style' in tag.attrs:
            style = _clean_style(tag['style'])
            if style:
                tag['style'] = style
            else:
                del tag['style']
        if 'class' in tag.attrs:
            classes = [c for c in tag.get('class', []) if ALLOWED_CLASS_RE.match(c)]
            if classes:
                tag['class'] = classes
            else:
                del tag['class']
        if name == 'a':
            href = (tag.get('href') or '').strip()
            if href and SAFE_HREF_RE.match(href):
                tag['href'] = href
                if tag.get('target'):
                    tag['target'] = '_blank'
                    tag['rel'] = 'noopener noreferrer'
            else:
                tag.attrs.pop('href', None)
                tag.attrs.pop('target', None)
                tag.attrs.pop('rel', None)
        elif name == 'img':
            src = (tag.get('src') or '').strip()
            if not DATA_IMAGE_RE.match(src):
                tag.decompose()
                continue
            for dim in ('width', 'height'):
                if dim in tag.attrs and not re.fullmatch(r'\d{1,5}', str(tag[dim])):
                    del tag.attrs[dim]

    cleaned = str(soup).strip()
    return '' if body_is_empty(cleaned) else cleaned


def body_is_empty(html):
    """True if the letter has no visible text, image, table or line."""
    if not html or not html.strip():
        return True
    soup = BeautifulSoup(html, 'html.parser')
    if soup.find(['img', 'table', 'hr']):
        return False
    text = soup.get_text().replace('\xa0', ' ').strip()
    return not text


# ---------------------------------------------------------------------------
# Letterhead text
# ---------------------------------------------------------------------------
COMPANY_NAME_AM = 'ኦክሽን ኢትዮጵያ'
COMPANY_NAME_EN = 'Auction Ethiopia'

_RECIPIENT_PREFIX_RE = re.compile(r'^ለ\s*[:፦፡]?\s+|^ለ\s*[:፦፡]\s*')
_SUBJECT_PREFIX_RE = re.compile(r'^ጉዳዩ\s*[:፦፡\-–]*\s*')


def recipient_lines(recipient):
    """
    ("ለ", "Ethio Telecom") when the ለ still has to be printed, or
    ("", "ለኢትዮ ቴሌኮም") when the recipient already starts with it.
    """
    text = (recipient or '').strip()
    stripped = _RECIPIENT_PREFIX_RE.sub('', text, count=1)
    if stripped != text:
        return 'ለ', stripped.strip()
    if text.startswith('ለ'):
        return '', text
    return 'ለ', text


def subject_text(subject):
    """Subject without a ጉዳዩ፦ the user may have typed; the PDF adds its own."""
    return _SUBJECT_PREFIX_RE.sub('', (subject or '').strip(), count=1).strip()


_EN_RECIPIENT_PREFIX_RE = re.compile(r'^to\s*[:\-]\s*', re.I)
_EN_SUBJECT_PREFIX_RE = re.compile(r'^(subject|re|subj)\s*[:\-]\s*', re.I)

LABELS = {
    'AM': {
        'ref': 'ቁጥር፦', 'date': 'ቀን፦', 'to': 'ለ', 'attention': 'ትኩረት፦', 'subject': 'ጉዳዩ፦',
        'pending': 'ሲቀመጥ ይሰጣል', 'page': 'ገጽ', 'copy': 'ግልባጭ',
    },
    'EN': {
        'ref': 'Ref. No.:', 'date': 'Date:', 'to': 'To:', 'attention': 'Attn:', 'subject': 'Subject:',
        'pending': 'Given on saving', 'page': 'Page', 'copy': 'FILE COPY',
    },
}


def letter_language(letter):
    return 'EN' if getattr(letter, 'letter_language', 'AM') == 'EN' else 'AM'


def english_recipient(recipient):
    """Recipient without a To: or ለ the user may have typed; the PDF prints "To:"."""
    text = (recipient or '').strip()
    text = _EN_RECIPIENT_PREFIX_RE.sub('', text, count=1)
    return _RECIPIENT_PREFIX_RE.sub('', text, count=1).strip()


def english_subject(subject):
    text = _EN_SUBJECT_PREFIX_RE.sub('', (subject or '').strip(), count=1)
    return _SUBJECT_PREFIX_RE.sub('', text, count=1).strip()


def gregorian_letter_date(value):
    """Date as English letters write it: 1 January 2027"""
    if not value:
        return ''
    return f'{value.day} {value.strftime("%B %Y")}'


def ethiopian_letter_date(value):
    """Date as Ethiopian letters write it: 23/04/2019 ዓ.ም"""
    if not value:
        return ''
    from .ethiopian_calendar import gregorian_to_ethiopian
    ey, em, ed = gregorian_to_ethiopian(value)
    return f'{ed:02d}/{em:02d}/{ey} ዓ.ም'


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------
PAGE_CONTENT_WIDTH_PT = 481.9  # A4 (595.3pt) minus 2cm margins on each side
PX_TO_PT = 0.75
FONT_FILES = {
    ('lmssans', 'normal', 'normal'): 'fonts/LMSLetterSans-Regular.ttf',
    ('lmssans', 'bold', 'normal'): 'fonts/LMSLetterSans-Bold.ttf',
    ('lmssans', 'normal', 'italic'): 'fonts/LMSLetterSans-Italic.ttf',
    ('lmssans', 'bold', 'italic'): 'fonts/LMSLetterSans-BoldItalic.ttf',
    ('lmsserif', 'normal', 'normal'): 'fonts/LMSLetterSerif-Regular.ttf',
    ('lmsserif', 'bold', 'normal'): 'fonts/LMSLetterSerif-Bold.ttf',
    ('lmsserif', 'normal', 'italic'): 'fonts/LMSLetterSerif-Italic.ttf',
    ('lmsserif', 'bold', 'italic'): 'fonts/LMSLetterSerif-BoldItalic.ttf',
}
NAMED_SIZES_PT = {'text-tiny': 8, 'text-small': 10, 'text-big': 16, 'text-huge': 22}


def static_path(relative):
    """Absolute path of a file in static/, in development and after collectstatic."""
    found = finders.find(relative)
    if found:
        return found
    import os
    candidate = os.path.join(str(settings.STATIC_ROOT), relative)
    return candidate if os.path.exists(candidate) else None


def _pdf_font_family(value):
    low = value.lower()
    if 'serif' in low and 'sans' not in low:
        return 'lmsserif'
    if any(name in low for name in ('times', 'georgia', 'garamond', 'cambria', 'power geez', 'visual geez')):
        return 'lmsserif'
    return 'lmssans'


def _pdf_length(value):
    """px -> pt (xhtml2pdf and Word use points); other units stay as they are."""
    m = re.fullmatch(r'\s*([\d.]+)\s*px\s*', value)
    if m:
        return f'{float(m.group(1)) * PX_TO_PT:.1f}pt'
    return value.strip()


def _pdf_style(style):
    out = []
    for declaration in (style or '').split(';'):
        if ':' not in declaration:
            continue
        prop, val = [part.strip() for part in declaration.split(':', 1)]
        if prop == 'font-family':
            val = _pdf_font_family(val)
        elif prop in ('font-size', 'margin-left', 'padding-left', 'text-indent', 'border-width'):
            val = _pdf_length(val)
        elif prop in ('float', 'aspect-ratio', 'min-width', 'max-width', 'white-space'):
            continue
        out.append(f'{prop}:{val}')
    return ';'.join(out)


def _image_size_pt(src):
    """Natural size of a base64 image in points, or None."""
    try:
        from PIL import Image
        data = base64.b64decode(src.split(',', 1)[1], validate=False)
        with Image.open(io.BytesIO(data)) as im:
            return im.width * PX_TO_PT, im.height * PX_TO_PT
    except (binascii.Error, ValueError, OSError, IndexError):
        return None


def _percent(style):
    m = re.search(r'(?:^|;)\s*width\s*:\s*([\d.]+)\s*%', style or '')
    return float(m.group(1)) if m else None


def _px_width(style):
    m = re.search(r'(?:^|;)\s*width\s*:\s*([\d.]+)\s*px', style or '')
    return float(m.group(1)) * PX_TO_PT if m else None


def _size_image(img, box_style=''):
    natural = _image_size_pt(img.get('src', ''))
    width = None
    pct = _percent(box_style) or _percent(img.get('style'))
    if pct:
        width = PAGE_CONTENT_WIDTH_PT * min(pct, 100) / 100
    width = width or _px_width(img.get('style')) or _px_width(box_style)
    if not width and img.get('width'):
        width = float(img['width']) * PX_TO_PT
    if not width and natural:
        width = natural[0]
    width = min(width or PAGE_CONTENT_WIDTH_PT, PAGE_CONTENT_WIDTH_PT)
    height = width * natural[1] / natural[0] if natural and natural[0] else None
    img.attrs.pop('style', None)
    img.attrs.pop('width', None)
    img.attrs.pop('height', None)
    img['style'] = f'width:{width:.1f}pt;' + (f'height:{height:.1f}pt;' if height else '')


def prepare_body_for_pdf(body_html):
    """Turn stored editor HTML into HTML that xhtml2pdf lays out like the editor."""
    soup = BeautifulSoup(body_html or '', 'html.parser')

    for div in soup.select('div.page-break'):
        div.replace_with(soup.new_tag('pdf:nextpage'))

    for figure in soup.select('figure.table'):
        table = figure.find('table')
        if table is None:
            figure.decompose()
            continue
        fig_style = figure.get('style', '')
        table_style = table.get('style', '')
        if 'width' not in table_style:
            pct = _percent(fig_style)
            table_style = f'width:{pct if pct else 100}%;' + table_style
        table['style'] = table_style
        caption = figure.find('figcaption')
        if caption:
            caption.name = 'div'
            caption['class'] = ['pdf-caption']
            table.insert_after(caption)
        figure.unwrap()

    for figure in soup.select('figure.image'):
        img = figure.find('img')
        if img is None:
            figure.decompose()
            continue
        classes = ' '.join(figure.get('class', []))
        align = 'center'
        if 'align-left' in classes:
            align = 'left'
        elif 'align-right' in classes or 'image-style-side' in classes:
            align = 'right'
        _size_image(img, figure.get('style', ''))
        figure.name = 'div'
        figure.attrs = {'class': ['pdf-image'], 'style': f'text-align:{align}'}
        caption = figure.find('figcaption')
        if caption:
            caption.name = 'div'
            caption.attrs = {'class': ['pdf-caption']}

    for img in soup.find_all('img'):
        if not (img.get('style') or '').startswith('width:') or 'pt' not in img.get('style', ''):
            _size_image(img)

    for tag in soup.find_all(True):
        for cls in tag.get('class', []) or []:
            if cls in NAMED_SIZES_PT:
                tag['style'] = f'font-size:{NAMED_SIZES_PT[cls]}pt;' + tag.get('style', '')
        if tag.get('style'):
            style = _pdf_style(tag['style'])
            if style:
                tag['style'] = style
            else:
                del tag['style']

    return str(soup)


def _make_link_callback(extra=()):
    """Only our own font and image files, the letterhead file, or inline images; never the network."""
    allowed = {static_path(path) for path in FONT_FILES.values()}
    allowed.add(static_path('img/letterhead-logo.png'))
    allowed.update(p for p in extra if p)
    allowed.discard(None)

    def callback(uri, rel):
        if uri.startswith('data:'):
            return uri
        if uri and uri in allowed:
            return uri
        return ''
    return callback


_link_callback = _make_link_callback()


def _resource_policy_kwargs(tmpdir):
    """
    Local reads only (fonts, logo, the letterhead copy); nothing from the network.
    Newer xhtml2pdf confines local reads to one directory, so name ours.
    """
    import os
    from pathlib import Path
    try:
        from xhtml2pdf.config.resources import ResourceAccessPolicy
    except ImportError:  # older xhtml2pdf: link_callback alone decides
        return {}
    roots = {Path(tmpdir)}
    for rel in list(FONT_FILES.values()) + ['img/letterhead-logo.png']:
        found = static_path(rel)
        if found:
            roots.add(Path(os.path.dirname(found)))
    return {'resource_policy': ResourceAccessPolicy(
        allow_remote=False, base_dir=Path(str(settings.BASE_DIR)), extra_roots=tuple(roots),
    )}


def resolve_letterhead(letter):
    """The letterhead the letter is printed on, or None for the built-in header."""
    from .models import Letterhead
    lang = letter_language(letter)
    chosen = getattr(letter, 'letterhead', None) if getattr(letter, 'letterhead_id', None) else None
    if chosen and chosen.is_active:
        return chosen
    return Letterhead.default_for(lang)


def _letterhead_file(letterhead, tmpdir):
    """Copy the letterhead from storage (local disk or R2) to a local file xhtml2pdf can read."""
    import os
    suffix = os.path.splitext(letterhead.file.name or '')[1].lower() or '.pdf'
    if suffix not in ('.pdf', '.png', '.jpg', '.jpeg'):
        return None
    path = os.path.join(tmpdir, f'letterhead{suffix}')
    with letterhead.file.storage.open(letterhead.file.name, 'rb') as src, open(path, 'wb') as dst:
        dst.write(src.read())
    return path


def letter_pdf_context(letter, draft=False, letterhead=None, letterhead_path=None, marks=None, copy=False):
    lang = letter_language(letter)
    if lang == 'EN':
        ref_label, recipient = LABELS['EN']['to'], english_recipient(letter.recipient)
        subject = english_subject(letter.subject)
        date_text = gregorian_letter_date(letter.date)
    else:
        ref_label, recipient = recipient_lines(letter.recipient)
        subject = subject_text(letter.subject)
        date_text = ethiopian_letter_date(letter.date)
    fonts = [
        {'family': family, 'weight': weight, 'style': style, 'path': static_path(path)}
        for (family, weight, style), path in FONT_FILES.items()
    ]
    return {
        'letter': letter,
        'fonts': fonts,
        'logo_path': static_path('img/letterhead-logo.png'),
        'company_am': COMPANY_NAME_AM,
        'company_en': COMPANY_NAME_EN,
        'reference_no': letter.reference_no or '',
        'draft': draft or not letter.reference_no,
        'lang': lang,
        'labels': LABELS[lang],
        'date_text': date_text,
        'recipient_prefix': ref_label,
        'recipient': recipient,
        'attention_to': (letter.attention_to or '').strip(),
        'subject': subject,
        'body': prepare_body_for_pdf(letter.body_html),
        'letterhead': letterhead if letterhead_path else None,
        'letterhead_path': letterhead_path,
        'stamp_mark': (marks or {}).get('stamp'),
        'signature_mark': (marks or {}).get('signature'),
        'copy': copy,
    }


MARK_MAX_WIDTH_MM = 80
MM_TO_PT = 72 / 25.4


def _mark_file(mark, tmpdir, tag):
    """
    Copy a stamp or signature picture to a local file and work out its printed
    size. Returns a dict for the template, or None if it cannot be used.
    """
    import os
    from PIL import Image
    suffix = os.path.splitext(mark.image.name or '')[1].lower()
    if suffix not in ('.png', '.jpg', '.jpeg'):
        return None
    path = os.path.join(tmpdir, f'{tag}{suffix}')
    with mark.image.storage.open(mark.image.name, 'rb') as src, open(path, 'wb') as dst:
        dst.write(src.read())
    with Image.open(path) as im:
        w_px, h_px = im.size
    if not w_px or not h_px:
        return None
    width = min(max(int(mark.width_mm or 40), 10), MARK_MAX_WIDTH_MM) * MM_TO_PT
    return {
        'path': path,
        'width': f'{width:.1f}',
        'height': f'{width * h_px / w_px:.1f}',
        'cell_width': f'{max(width, 180):.1f}',
        'name': (getattr(mark, 'signer_name', '') or '').strip(),
        'title': (getattr(mark, 'signer_title', '') or '').strip(),
    }


def _letter_marks(letter, tmpdir):
    """The letter's stamp and signature pictures, ready for the PDF."""
    marks = {}
    for field in ('stamp', 'signature'):
        if not getattr(letter, f'{field}_id', None):
            continue
        mark = getattr(letter, field, None)
        if not mark or not mark.is_active:
            continue
        try:
            info = _mark_file(mark, tmpdir, field)
        except Exception:
            logger.warning('%s %s could not be read; left off the PDF', field, mark.pk, exc_info=True)
            info = None
        if info:
            marks[field] = info
    return marks


class LetterPdfError(Exception):
    pass


def _merge_pdfs(parts):
    from pypdf import PdfWriter
    writer = PdfWriter()
    for part in parts:
        writer.append(io.BytesIO(part))
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def render_letter_pdf(letter, draft=False, with_copy=False):
    """
    Return the letter as PDF bytes. Raises LetterPdfError if it cannot be made.

    with_copy adds the same letter again after it, without the letterhead and
    marked as the file copy (ግልባጭ), for printing.
    """
    import tempfile
    from xhtml2pdf import pisa

    letterhead = resolve_letterhead(letter)
    parts = []
    with tempfile.TemporaryDirectory(prefix='lms-letter-') as tmpdir:
        lh_path = None
        if letterhead:
            try:
                lh_path = _letterhead_file(letterhead, tmpdir)
            except Exception:
                logger.warning('Letterhead %s could not be read; using the built-in header', letterhead.pk, exc_info=True)
        marks = _letter_marks(letter, tmpdir)
        extra = [lh_path] + [m['path'] for m in marks.values()]
        for copy in ((False, True) if with_copy else (False,)):
            html = render_to_string(
                'letters/letter_pdf.html',
                letter_pdf_context(
                    letter, draft=draft, letterhead=letterhead, letterhead_path=lh_path,
                    marks=marks, copy=copy,
                ),
            )
            out = io.BytesIO()
            result = pisa.CreatePDF(
                src=html, dest=out, link_callback=_make_link_callback(extra), encoding='utf-8',
                **_resource_policy_kwargs(tmpdir),
            )
            data = out.getvalue()
            if result.err or not data.startswith(b'%PDF-'):
                raise LetterPdfError(f'xhtml2pdf reported {result.err} error(s)')
            parts.append(data)
    if len(parts) == 1:
        return parts[0]
    try:
        return _merge_pdfs(parts)
    except Exception as exc:
        raise LetterPdfError(f'Could not add the file copy: {exc}') from exc


def pdf_filename(letter):
    base = letter.reference_no or f'letter-{letter.pk}'
    base = re.sub(r'[^A-Za-z0-9._-]+', '-', base).strip('-') or f'letter-{letter.pk}'
    return f'{base}.pdf'


def letter_wants_pdf(letter):
    """Digital letters written in the editor that keep their PDF, once they have a reference number."""
    from .models import Letter
    return (
        letter.letter_type == Letter.DIGITAL
        and getattr(letter, 'attach_pdf', True)
        and letter.status != Letter.CANCELLED
        and bool(letter.reference_no)
        and letter.has_body
    )


def sync_letter_pdf(letter, user, force=False):
    """
    Make or refresh the letter's PDF attachment.

    Returns the Attachment, or None when the letter needs no PDF. The same
    attachment row is reused, so its share link and view history stay; the
    old PDF file is removed from storage after the new one is saved.
    """
    from .models import ActionLog, Attachment

    if not force and not letter_wants_pdf(letter):
        return None
    if not letter.reference_no or not letter.has_body:
        return None

    pdf = render_letter_pdf(letter)
    name = pdf_filename(letter)
    existing = letter.attachments.filter(is_generated_letter=True).order_by('-pk').first()
    if existing:
        old_name = existing.file.name
        existing.file.save(name, ContentFile(pdf), save=False)
        existing.uploaded_by = user
        existing.uploaded_at = timezone.now()
        existing.save()
        if old_name and old_name != existing.file.name:
            try:
                existing.file.storage.delete(old_name)
            except Exception:  # storage hiccups must not undo the new PDF
                logger.warning('Could not delete old letter PDF %s', old_name, exc_info=True)
        attachment, action = existing, 'Letter PDF updated'
    else:
        attachment = Attachment(letter=letter, uploaded_by=user, is_generated_letter=True)
        attachment.file.save(name, ContentFile(pdf), save=False)
        attachment.save()
        action = 'Letter PDF attached'
    ActionLog.objects.create(
        letter=letter, action=action, action_by=user,
        notes=f'{attachment.filename} made from the letter text',
    )
    return attachment


LETTER_PDF_FIELDS = (
    'body_html', 'subject', 'recipient', 'attention_to', 'date', 'reference_no', 'letter_type',
    'letter_language', 'letterhead_id', 'stamp_id', 'signature_id', 'attach_pdf',
)
