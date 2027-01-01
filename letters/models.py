from django.db import models, transaction
import os
from django.conf import settings
from django.core.files.storage import default_storage
from django.urls import reverse
from django.utils import timezone
from django.contrib.auth.models import User
from .storage import R2Storage


class Category(models.Model):
    """Dynamic letter categories managed by superadmins."""
    name = models.CharField(max_length=100, unique=True)
    code = models.CharField(
        max_length=50,
        unique=True,
        help_text='Short uppercase code, e.g. LEGAL, FINANCIAL, HR',
    )

    class Meta:
        verbose_name_plural = 'Categories'
        ordering = ['name']

    def __str__(self):
        return self.name


class Department(models.Model):
    """Company department that handles correspondence."""
    name = models.CharField(max_length=100)
    code = models.CharField(
        max_length=10,
        unique=True,
        help_text='Short abbreviation used in reference numbers, e.g. HR, FIN, LEG',
    )
    contact_person = models.CharField(max_length=100, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=20, blank=True)
    users = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        blank=True,
        related_name='departments',
        help_text='Staff members belonging to this department',
    )

    class Meta:
        ordering = ['name']

    def __str__(self):
        return f'{self.name} ({self.code})'


class ReferenceCounter(models.Model):
    """
    Tracks the last sequential number used per department per year.
    Uses select_for_update() to prevent race conditions.
    """
    department = models.ForeignKey(
        Department, on_delete=models.CASCADE, related_name='counters'
    )
    year = models.IntegerField()
    last_number = models.IntegerField(default=0)

    class Meta:
        unique_together = ['department', 'year']

    def __str__(self):
        return f'{self.department.code}/{self.year}: {self.last_number:04d}'


class Letterhead(models.Model):
    """
    A company letterhead that letters written in the letter editor are printed on.
    The file (PDF or image, A4) is drawn behind every page; the margins say where
    the letter text may go so it stays clear of the printed header and footer.
    """
    AMHARIC = 'AM'
    ENGLISH = 'EN'
    ANY = 'ANY'
    LANGUAGE_CHOICES = [
        (ANY, 'Amharic and English'),
        (AMHARIC, 'Amharic letters'),
        (ENGLISH, 'English letters'),
    ]

    name = models.CharField(max_length=100)
    language = models.CharField(max_length=3, choices=LANGUAGE_CHOICES, default=ANY)
    file = models.FileField(
        upload_to='letterheads/%Y/',
        storage=R2Storage(),
        help_text='A4 PDF or image (PNG/JPG) of the letterhead. For a PDF, the first page is used on every page.',
    )
    margin_top_mm = models.PositiveSmallIntegerField(default=45, help_text='Space kept free at the top (header), in mm.')
    margin_bottom_mm = models.PositiveSmallIntegerField(default=30, help_text='Space kept free at the bottom (footer), in mm.')
    margin_left_mm = models.PositiveSmallIntegerField(default=20)
    margin_right_mm = models.PositiveSmallIntegerField(default=20)
    show_page_numbers = models.BooleanField(
        default=False, help_text='Print the reference number and page number at the bottom of each page.',
    )
    is_default = models.BooleanField(
        default=False, help_text='Used for letters of its language unless the writer picks another.',
    )
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-is_default', 'name']

    def __str__(self):
        return f'{self.name} ({self.get_language_display()})'

    @property
    def is_pdf(self):
        return (self.file.name or '').lower().endswith('.pdf')

    def fits(self, language):
        return self.language in (self.ANY, language)

    @classmethod
    def default_for(cls, language):
        """The active default letterhead for a language (a language-specific one wins)."""
        qs = cls.objects.filter(is_active=True, is_default=True)
        return (qs.filter(language=language).first()
                or qs.filter(language=cls.ANY).first())


class LetterMark(models.Model):
    """
    A company stamp (ማኅተም) or a signature (ፊርማ) picture that can be printed
    on letters written in the letter editor. Admins upload them; only admins
    and the people listed in allowed_users can put one on a letter.
    """
    STAMP = 'STAMP'
    SIGNATURE = 'SIGNATURE'
    KIND_CHOICES = [
        (STAMP, 'Stamp (ማኅተም)'),
        (SIGNATURE, 'Signature (ፊርማ)'),
    ]

    name = models.CharField(max_length=100, help_text='For example "Company stamp" or "CEO signature".')
    kind = models.CharField(max_length=10, choices=KIND_CHOICES, default=SIGNATURE)
    image = models.FileField(
        upload_to='letter-marks/%Y/',
        storage=R2Storage(),
        help_text='PNG (best with a see-through background) or JPG.',
    )
    width_mm = models.PositiveSmallIntegerField(
        default=40, help_text='How wide it is printed on the letter, in mm.',
    )
    signer_name = models.CharField(
        max_length=150, blank=True, help_text='Signatures only: printed under the signature.',
    )
    signer_title = models.CharField(
        max_length=150, blank=True, help_text='Signatures only: job title printed under the name.',
    )
    allowed_users = models.ManyToManyField(
        settings.AUTH_USER_MODEL, blank=True, related_name='usable_letter_marks',
        help_text='Who may put this on a letter. Admins always can.',
    )
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['kind', 'name']

    def __str__(self):
        return self.name

    @staticmethod
    def user_is_admin(user):
        return bool(user and user.is_authenticated and (
            user.is_superuser or user.groups.filter(name='Admin').exists()
        ))

    @classmethod
    def usable_by(cls, user, kind=None):
        """Active stamps/signatures this user may put on a letter."""
        qs = cls.objects.filter(is_active=True)
        if kind:
            qs = qs.filter(kind=kind)
        if not (user and user.is_authenticated):
            return qs.none()
        if cls.user_is_admin(user):
            return qs
        return qs.filter(allowed_users=user).distinct()

    def can_be_used_by(self, user):
        return self.is_active and self.usable_by(user, self.kind).filter(pk=self.pk).exists()


class Letter(models.Model):
    """Core model representing an incoming or outgoing letter."""

    # Direction choices
    INCOMING = 'INCOMING'
    OUTGOING = 'OUTGOING'
    DIRECTION_CHOICES = [
        (INCOMING, 'Incoming'),
        (OUTGOING, 'Outgoing'),
    ]

    # Letter type choices
    HARDCOPY = 'HARDCOPY'
    DIGITAL = 'DIGITAL'
    LETTER_TYPE_CHOICES = [
        (HARDCOPY, 'Hardcopy'),
        (DIGITAL, 'Digital'),
    ]

    # Priority choices
    NORMAL = 'NORMAL'
    URGENT = 'URGENT'
    CONFIDENTIAL = 'CONFIDENTIAL'
    PRIORITY_CHOICES = [
        (NORMAL, 'Normal'),
        (URGENT, 'Urgent'),
        (CONFIDENTIAL, 'Confidential'),
    ]

    # Status choices
    # Incoming: RECEIVED, IN_REVIEW, ACTIONED, RESPONDED, CLOSED, ARCHIVED
    # Outgoing: DRAFTED, IN_REVIEW, SUBMITTED, RESPONDED, ARCHIVED
    RECEIVED = 'RECEIVED'
    DRAFTED = 'DRAFTED'
    IN_REVIEW = 'IN_REVIEW'
    ACTIONED = 'ACTIONED'
    SUBMITTED = 'SUBMITTED'
    RESPONDED = 'RESPONDED'
    CLOSED = 'CLOSED'
    ARCHIVED = 'ARCHIVED'
    # A cancelled letter keeps its record and its reference number, so every
    # number stays accounted for. Numbers are never handed out again.
    CANCELLED = 'CANCELLED'
    STATUS_CHOICES = [
        (RECEIVED, 'Received'),
        (DRAFTED, 'Drafted'),
        (IN_REVIEW, 'In Review'),
        (ACTIONED, 'Actioned'),
        (SUBMITTED, 'Submitted'),
        (RESPONDED, 'Responded'),
        (CLOSED, 'Closed'),
        (ARCHIVED, 'Archived'),
        (CANCELLED, 'Cancelled (ተሰርዟል)'),
    ]
    # Statuses that need no more work: no overdue warnings or reminders.
    FINISHED_STATUSES = (CLOSED, ARCHIVED, CANCELLED)

    reference_no = models.CharField(
        max_length=50, unique=True, null=True, blank=True,
        help_text='For incoming letters: enter manually. For outgoing letters: auto-generated as AE/{DEPT}/{SEQ}/{YY}',
    )
    direction = models.CharField(max_length=10, choices=DIRECTION_CHOICES)
    letter_type = models.CharField(
        max_length=10,
        choices=LETTER_TYPE_CHOICES,
        default=DIGITAL,
        help_text='Format of the letter (Hardcopy or Digital)',
    )
    date = models.DateField(help_text='Date received or sent')
    sender = models.CharField(
        max_length=200, blank=True,
        help_text='For incoming letters',
    )
    recipient = models.CharField(
        max_length=200, blank=True,
        help_text='For outgoing letters',
    )
    attention_to = models.CharField(
        max_length=200, blank=True,
        help_text='Attention to (specific person or office)',
    )
    subject = models.CharField(max_length=300)
    category = models.ForeignKey(
        Category, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='letters',
    )
    priority = models.CharField(
        max_length=20, choices=PRIORITY_CHOICES, default=NORMAL,
    )
    assigned_department = models.ForeignKey(
        Department, on_delete=models.SET_NULL,
        null=True, related_name='letters',
    )
    assigned_person = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='assigned_letters',
    )
    cc_departments = models.ManyToManyField(
        Department, blank=True, related_name='cc_letters',
        help_text='Departments that received a copy (read-only access)',
    )
    cc_users = models.ManyToManyField(
        settings.AUTH_USER_MODEL, blank=True, related_name='cc_letters',
        help_text='People who received a copy (read-only access)',
    )
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default=DRAFTED,
    )
    related_letter = models.ForeignKey(
        'self', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='replies',
        help_text='Link to original letter (for replies)',
    )
    due_date = models.DateField(null=True, blank=True)
    short_code = models.CharField(
        max_length=10,
        unique=True,
        blank=True,
        null=True,
        help_text='Short code for sharing letter via short URL'
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='created_letters',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    is_old_archive = models.BooleanField(
        default=False,
        help_text='Marks letters registered from old paper archives',
    )
    archive_notes = models.TextField(
        blank=True,
        help_text='Notes about the original paper letter (e.g. file location, condition)',
    )
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='cancelled_letters',
    )
    cancellation_reason = models.TextField(blank=True)
    status_before_cancel = models.CharField(
        max_length=20, blank=True,
        help_text='The status the letter had when it was cancelled, used if it is restored.',
    )
    AMHARIC = 'AM'
    ENGLISH = 'EN'
    LETTER_LANGUAGE_CHOICES = [
        (AMHARIC, 'Amharic (አማርኛ)'),
        (ENGLISH, 'English'),
    ]
    letter_language = models.CharField(
        max_length=2, choices=LETTER_LANGUAGE_CHOICES, default=AMHARIC,
        help_text='Language of a letter written in the letter editor. Amharic letters print '
                  'Amharic labels and the Ethiopian date; English letters print English labels '
                  'and the Gregorian date.',
    )
    letterhead = models.ForeignKey(
        'Letterhead', on_delete=models.SET_NULL, null=True, blank=True, related_name='letters',
        help_text='Letterhead for the PDF. Empty: the default letterhead for the letter\'s language, '
                  'or the built-in LMS header if there is none.',
    )
    stamp = models.ForeignKey(
        'LetterMark', on_delete=models.SET_NULL, null=True, blank=True, related_name='stamped_letters',
        limit_choices_to={'kind': 'STAMP'},
        help_text='Company stamp printed on the letter PDF.',
    )
    signature = models.ForeignKey(
        'LetterMark', on_delete=models.SET_NULL, null=True, blank=True, related_name='signed_letters',
        limit_choices_to={'kind': 'SIGNATURE'},
        help_text='Signature printed on the letter PDF.',
    )
    attach_pdf = models.BooleanField(
        default=True,
        help_text='Digital letters written in the letter editor: save the letter PDF in the '
                  'attachments when it is saved. Untick to keep the letter without that attachment.',
    )
    include_file_copy = models.BooleanField(
        default=False,
        help_text='When printing, add a copy of the letter without the letterhead for the file (ግልባጭ).',
    )
    body_html = models.TextField(
        blank=True,
        help_text='The letter itself, written in the LMS letter editor (cleaned HTML). '
                  'Digital letters with a body get a PDF of it as an attachment.',
    )
    external_ref = models.CharField(
        max_length=150, unique=True, null=True, blank=True,
        help_text='Set when another app registered this letter through the API '
                  '("<api key id>:<that app\'s letter id>"). Lets a repeated '
                  'request return the same reference number.',
    )

    class Meta:
        ordering = ['-created_at']
        permissions = [
            ('can_view_all_letters', 'Can view all letters across all departments'),
            ('can_view_outgoing_letters', 'Can view outgoing letters'),
            ('can_view_incoming_letters', 'Can view incoming letters'),
        ]

    def __str__(self):
        ref = self.reference_no or 'DRAFT'
        return f'{ref} — {self.subject[:60]}'

    def get_absolute_url(self):
        return reverse('letters:letter_detail', kwargs={'pk': self.pk})

    def get_short_url(self):
        """Return the short URL path for sharing the letter."""
        return f'/l/{self.short_code}/'

    # ------------------------------------------------------------------
    # Computed properties
    # ------------------------------------------------------------------
    @property
    def has_body(self):
        """True if the letter was written in the LMS letter editor."""
        from .letter_body import body_is_empty
        return not body_is_empty(self.body_html)

    @property
    def safe_body_html(self):
        """The letter text, cleaned again before it is shown in a page."""
        from .letter_body import sanitize_letter_html
        return sanitize_letter_html(self.body_html)

    @property
    def is_cancelled(self):
        return self.status == self.CANCELLED

    @property
    def is_overdue(self):
        """Return True if past due_date and not archived or cancelled."""
        if self.due_date and self.status not in (self.ARCHIVED, self.CANCELLED):
            return self.due_date < timezone.now().date()
        return False

    @property
    def days_until_due(self):
        """Return days until due (negative = overdue)."""
        if self.due_date:
            return (self.due_date - timezone.now().date()).days
        return None

    @property
    def ethiopian_date(self):
        """Return formatted Ethiopian date string (English)."""
        if not self.date:
            return ""
        from .ethiopian_calendar import format_ethiopian_date
        return format_ethiopian_date(self.date, fmt='full', amharic=False)

    @property
    def ethiopian_date_amharic(self):
        """Return formatted Ethiopian date string in Amharic."""
        if not self.date:
            return ""
        from .ethiopian_calendar import format_ethiopian_date
        return format_ethiopian_date(self.date, fmt='full', amharic=True)

    @property
    def ethiopian_due_date(self):
        """Return formatted Ethiopian due date string (English)."""
        if not self.due_date:
            return ""
        from .ethiopian_calendar import format_ethiopian_date
        return format_ethiopian_date(self.due_date, fmt='full', amharic=False)

    @property
    def ethiopian_due_date_amharic(self):
        """Return formatted Ethiopian due date string in Amharic."""
        if not self.due_date:
            return ""
        from .ethiopian_calendar import format_ethiopian_date
        return format_ethiopian_date(self.due_date, fmt='full', amharic=True)

    # ------------------------------------------------------------------
    # Reference number generation
    # ------------------------------------------------------------------
    def generate_reference_number(self):
        """
        Generate a reference number using the ReferenceCounter table.
        Pattern: AE/{DEPT_CODE}/{0001-9999}/{YY}
        Uses select_for_update() inside a transaction for concurrency safety.
        """
        if not self.assigned_department:
            return ''

        current_year = timezone.now().year
        year_short = current_year % 100

        with transaction.atomic():
            counter, _created = ReferenceCounter.objects.select_for_update().get_or_create(
                department=self.assigned_department,
                year=current_year,
                defaults={'last_number': 0},
            )
            counter.last_number += 1
            counter.save()

            return f'AE/{self.assigned_department.code}/{counter.last_number:04d}/{year_short:02d}'

    # ------------------------------------------------------------------
    # Cancelling
    # ------------------------------------------------------------------
    def cancel(self, user, reason=''):
        """
        Mark the letter cancelled (ተሰርዟል). The letter, its attachments and
        its reference number stay; the number is never given to another letter.
        """
        if self.is_cancelled:
            return False
        self.status_before_cancel = self.status
        self.status = self.CANCELLED
        self.cancelled_at = timezone.now()
        self.cancelled_by = user
        self.cancellation_reason = (reason or '').strip()
        self.save(update_fields=[
            'status', 'status_before_cancel', 'cancelled_at', 'cancelled_by',
            'cancellation_reason', 'updated_at',
        ])
        ActionLog.objects.create(
            letter=self,
            action=f'Letter cancelled (ተሰርዟል): {self.status_before_cancel} → {self.CANCELLED}',
            action_by=user,
            notes=self.cancellation_reason,
        )
        return True

    def restore(self, user):
        """Undo a cancel: the letter goes back to the status it had before."""
        if not self.is_cancelled:
            return False
        default = self.RECEIVED if self.direction == self.INCOMING else self.DRAFTED
        restored = self.status_before_cancel or default
        if restored == self.CANCELLED:
            restored = default
        self.status = restored
        self.status_before_cancel = ''
        self.cancelled_at = None
        self.cancelled_by = None
        self.cancellation_reason = ''
        self.save(update_fields=[
            'status', 'status_before_cancel', 'cancelled_at', 'cancelled_by',
            'cancellation_reason', 'updated_at',
        ])
        ActionLog.objects.create(
            letter=self,
            action=f'Cancel undone: {self.CANCELLED} → {restored}',
            action_by=user,
        )
        return True

    def save(self, *args, **kwargs):
        # Set default status based on direction if not set
        if not self.pk and not self.status:
            if self.direction == self.INCOMING:
                self.status = self.RECEIVED
            elif self.direction == self.OUTGOING:
                self.status = self.DRAFTED

        # Auto-generate reference number if not provided and department is assigned
        if not self.reference_no and self.assigned_department:
            self.reference_no = self.generate_reference_number()

        # Convert empty string to None to ensure database unique constraint works cleanly
        if self.reference_no == '':
            self.reference_no = None

        # Generate short code if not exists
        if not self.short_code:
            import secrets
            self.short_code = secrets.token_urlsafe(8)[:10]
            # Ensure uniqueness
            while Letter.objects.filter(short_code=self.short_code).exists():
                self.short_code = secrets.token_urlsafe(8)[:10]

        super().save(*args, **kwargs)


class LetterForward(models.Model):
    """
    One forwarding step of a letter: who passed it on, from which holder to
    which, the instruction note, and any departments or people copied (CC).
    A forward with no to_department/to_person only shares copies.
    """
    letter = models.ForeignKey(
        Letter, on_delete=models.CASCADE, related_name='forwards',
    )
    forwarded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        related_name='letter_forwards_sent',
    )
    forwarded_at = models.DateTimeField(auto_now_add=True)
    from_department = models.ForeignKey(
        Department, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    from_person = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    to_department = models.ForeignKey(
        Department, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    to_person = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='letter_forwards_received',
    )
    cc_departments = models.ManyToManyField(Department, blank=True, related_name='+')
    cc_users = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name='+')
    note = models.TextField(help_text='Instruction or message for the recipients')
    due_date = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ['-forwarded_at', '-id']
        indexes = [models.Index(fields=['letter', 'forwarded_at'])]

    def __str__(self):
        return f'Forward of {self.letter} at {self.forwarded_at:%Y-%m-%d %H:%M}'

    @property
    def reassigned(self):
        """True if this step moved the letter (not just CC copies)."""
        return bool(self.to_department_id or self.to_person_id)


class Attachment(models.Model):
    """File attachment linked to a letter."""
    letter = models.ForeignKey(
        Letter, on_delete=models.CASCADE, related_name='attachments',
    )
    file = models.FileField(
        upload_to='letters/attachments/%Y/%m/',
        storage=R2Storage()
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)
    short_code = models.CharField(max_length=10, unique=True, blank=True, null=True)
    custom_short_code = models.CharField(max_length=20, unique=True, blank=True, null=True, help_text='Custom short code for sharing (optional)')
    access_count = models.IntegerField(default=0, help_text='Number of times the shared link has been accessed')
    last_accessed = models.DateTimeField(null=True, blank=True, help_text='Last time the shared link was accessed')
    expires_at = models.DateTimeField(null=True, blank=True, help_text='Expiration date for the shared link (optional)')
    is_generated_letter = models.BooleanField(
        default=False,
        help_text='PDF that LMS made from the letter written in the letter editor. '
                  'It is replaced when the letter text changes.',
    )

    def __str__(self):
        return f'Attachment: {self.filename} → {self.letter}'

    @property
    def filename(self):
        """Return just the filename portion of the upload path."""
        import os
        return os.path.basename(self.file.name)

    IMAGE_EXTENSIONS = ('.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp')

    @property
    def is_image(self):
        """True if the file is an image the browser can show (used for thumbnails/viewer)."""
        return self.file.name.lower().endswith(self.IMAGE_EXTENSIONS)

    def save(self, *args, **kwargs):
        # Generate short code if not exists
        if not self.short_code:
            import secrets
            self.short_code = secrets.token_urlsafe(8)[:10]
            # Ensure uniqueness
            while Attachment.objects.filter(short_code=self.short_code).exists():
                self.short_code = secrets.token_urlsafe(8)[:10]
        super().save(*args, **kwargs)
    
    def get_short_url(self):
        """Return the short URL path for sharing"""
        code = self.custom_short_code if self.custom_short_code else self.short_code
        return f'/share/{code}/'
    
    def is_expired(self):
        """Check if the shared link has expired"""
        if self.expires_at:
            from django.utils import timezone
            return timezone.now() > self.expires_at
        return False
    
    def generate_qr_code(self):
        """Generate QR code for the short URL"""
        import qrcode
        from io import BytesIO
        import base64
        
        from django.conf import settings
        
        # Get the full URL
        full_url = f"{settings.SITE_URL if hasattr(settings, 'SITE_URL') else 'https://lms.pro.et'}{self.get_short_url()}"
        
        # Generate QR code
        qr = qrcode.QRCode(
            version=1,
            error_correction=qrcode.constants.ERROR_CORRECT_L,
            box_size=10,
            border=4,
        )
        qr.add_data(full_url)
        qr.make(fit=True)
        
        img = qr.make_image(fill_color="black", back_color="white")
        
        # Convert to base64
        buffer = BytesIO()
        img.save(buffer, format='PNG')
        img_str = base64.b64encode(buffer.getvalue()).decode()
        
        return f"data:image/png;base64,{img_str}"

    @property
    def file_size_display(self):
        """Return human-readable file size."""
        try:
            size = self.file.size
        except (FileNotFoundError, ValueError):
            return '—'
        for unit in ('B', 'KB', 'MB', 'GB'):
            if size < 1024:
                return f'{size:.1f} {unit}'
            size /= 1024
        return f'{size:.1f} TB'


class AttachmentView(models.Model):
    """Tracks which staff member viewed or shared an attachment."""
    VIEW = 'view'
    DOWNLOAD = 'download'
    SHARE = 'share'
    ACTION_CHOICES = [
        (VIEW, 'Viewed'),
        (DOWNLOAD, 'Downloaded'),
        (SHARE, 'Shared'),
    ]

    attachment = models.ForeignKey(
        Attachment, on_delete=models.CASCADE, related_name='views',
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='attachment_views',
    )
    action = models.CharField(max_length=10, choices=ACTION_CHOICES, default=VIEW)
    viewed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-viewed_at']
        indexes = [
            models.Index(fields=['attachment', 'user']),
        ]
        permissions = [
            ('can_view_attachment_analytics', 'Can view staff attachment interaction logs'),
        ]

    def __str__(self):
        return f'{self.user.username} {self.get_action_display()} {self.attachment.filename}'


class ActionLog(models.Model):
    """Audit trail of actions taken on a letter."""
    letter = models.ForeignKey(
        Letter, on_delete=models.CASCADE, related_name='actions',
    )
    action = models.CharField(max_length=200, blank=True)
    action_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
    )
    action_date = models.DateTimeField(auto_now_add=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ['-action_date']

    def __str__(self):
        return f'{self.action} — {self.letter}'


class UserProfile(models.Model):
    """User preferences and settings."""
    user = models.OneToOneField(
        User, on_delete=models.CASCADE, related_name='profile'
    )
    avatar = models.ImageField(
        upload_to='avatars/%Y/%m/',
        blank=True,
        null=True,
        help_text='Profile picture'
    )
    dark_mode = models.BooleanField(default=False)
    email_notifications = models.BooleanField(default=True, help_text='Receive email notifications')
    telegram_chat_id = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        help_text='Telegram chat ID for notifications'
    )
    telegram_notifications = models.BooleanField(
        default=False,
        help_text='Receive Telegram notifications'
    )
    telegram_connected_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text='When Telegram account was connected'
    )
    telegram_connection_code = models.CharField(
        max_length=20,
        blank=True,
        null=True,
        unique=True,
        help_text='Code for connecting Telegram account (deprecated, use TelegramLinkToken)'
    )
    phone_number = models.CharField(
        max_length=20,
        blank=True,
        null=True,
        help_text='Phone number for SMS notifications (Ethiopian format: 09XXXXXXXX)'
    )
    sms_notifications = models.BooleanField(
        default=False,
        help_text='Receive SMS notifications via AfroMessage'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'User Profile'
        verbose_name_plural = 'User Profiles'

    def __str__(self):
        return f'{self.user.username} Profile'


class TelegramLinkToken(models.Model):
    """Token for connecting Telegram accounts via deep links."""
    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name='telegram_link_tokens'
    )
    token = models.CharField(max_length=32, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    is_used = models.BooleanField(default=False)
    
    class Meta:
        verbose_name = 'Telegram Link Token'
        verbose_name_plural = 'Telegram Link Tokens'
        indexes = [
            models.Index(fields=['token']),
            models.Index(fields=['expires_at', 'is_used']),
        ]
    
    def __str__(self):
        return f'{self.user.username} - {self.token[:8]}...'
    
    @property
    def is_valid(self):
        """Check if token is still valid (not used and not expired)."""
        from django.utils import timezone
        return not self.is_used and timezone.now() < self.expires_at


class Notification(models.Model):
    """User notifications for letter updates and assignments."""
    
    NOTIFICATION_TYPES = [
        ('letter_assigned', 'Letter Assigned'),
        ('status_changed', 'Status Changed'),
        ('action_added', 'Action Added'),
        ('attachment_added', 'Attachment Added'),
        ('overdue_warning', 'Overdue Warning'),
        ('comment_added', 'Comment Added'),
        ('letter_forwarded', 'Letter Forwarded'),
        ('letter_cc', 'Letter Copy (CC)'),
        ('missing_attachment', 'Missing Attachment'),
        ('announcement', 'Announcement'),
        ('due_reminder', 'Due Date Reminder'),
        ('weekly_summary', 'Weekly Summary'),
    ]
    
    recipient = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name='notifications'
    )
    notification_type = models.CharField(
        max_length=50, choices=NOTIFICATION_TYPES, default='letter_assigned'
    )
    title = models.CharField(max_length=200)
    message = models.TextField()
    related_letter = models.ForeignKey(
        'Letter', on_delete=models.CASCADE, related_name='notifications',
        null=True, blank=True
    )
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Notification'
        verbose_name_plural = 'Notifications'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.title} - {self.recipient.username}'
    
    @property
    def icon(self):
        from .notification_styles import style_for
        return style_for(self.notification_type)[0]

    @property
    def color(self):
        from .notification_styles import style_for
        return style_for(self.notification_type)[1]

    def get_target_url(self):
        """Where opening this notification should take the person."""
        from django.urls import reverse
        from .notification_styles import is_digest

        digest = is_digest(self.message)
        if self.notification_type == 'missing_attachment' and (digest or not self.related_letter_id):
            return f"{reverse('letters:letter_list')}?attachments=without&created_by={self.recipient_id}"
        if self.notification_type == 'due_reminder' and (digest or not self.related_letter_id):
            return reverse('letters:overdue_letters')
        if self.notification_type == 'weekly_summary':
            return reverse('letters:reports')
        if self.related_letter_id:
            return reverse('letters:letter_detail', args=[self.related_letter_id])
        return reverse('letters:notification_detail', args=[self.pk])

    def mark_as_read(self):
        """Mark notification as read."""
        if not self.is_read:
            self.is_read = True
            self.read_at = timezone.now()
            self.save(update_fields=['is_read', 'read_at'])


class PushSubscription(models.Model):
    """Web push notification subscriptions for users."""
    
    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name='push_subscriptions'
    )
    endpoint = models.URLField(max_length=500)
    p256dh = models.CharField(max_length=255)
    auth = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)
    is_active = models.BooleanField(default=True)
    
    class Meta:
        verbose_name = 'Push Subscription'
        verbose_name_plural = 'Push Subscriptions'
        unique_together = ['user', 'endpoint']
    
    def __str__(self):
        return f'{self.user.username} - {self.endpoint[:50]}...'


class SavedSearch(models.Model):
    """User-saved search queries for quick access."""
    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name='saved_searches'
    )
    name = models.CharField(max_length=100)
    query_string = models.TextField(help_text='URL query parameters')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Saved Search'
        verbose_name_plural = 'Saved Searches'
        ordering = ['-created_at']
        unique_together = ['user', 'name']

    def __str__(self):
        return f'{self.name} ({self.user.username})'


class SystemSetting(models.Model):
    """Global system configuration flags managed by administrators."""
    ai_assistant_enabled = models.BooleanField(
        default=True,
        help_text='Enable or disable the AI Platform Assistant chatbot & guide'
    )
    ai_ocr_enabled = models.BooleanField(
        default=True,
        help_text='Enable or disable OCR auto-fill document scanning'
    )
    attachment_reminders_enabled = models.BooleanField(
        default=True,
        help_text='Send a daily reminder about letters that have no attachment'
    )
    attachment_reminder_hour = models.PositiveSmallIntegerField(
        default=9,
        help_text='Hour of the day (Addis Ababa time, 0-23) to send the reminder'
    )
    attachment_reminder_grace_days = models.PositiveSmallIntegerField(
        default=1,
        help_text='Days after a letter is registered before reminders start'
    )
    attachment_reminder_telegram = models.BooleanField(default=True, help_text='Send the reminder by Telegram')
    attachment_reminder_sms = models.BooleanField(default=True, help_text='Send the reminder by SMS')
    attachment_reminder_email = models.BooleanField(default=True, help_text='Send the reminder by email')
    attachment_reminder_last_run = models.DateTimeField(
        null=True, blank=True, help_text='When the daily reminder last ran'
    )
    due_reminders_enabled = models.BooleanField(
        default=True, help_text='Send a daily reminder about overdue letters and letters due soon'
    )
    due_reminder_hour = models.PositiveSmallIntegerField(
        default=8, help_text='Hour of the day (Addis Ababa time, 0-23) to send the due-date reminder'
    )
    due_reminder_days_before = models.PositiveSmallIntegerField(
        default=1, help_text='Remind this many days before the due date (0 = only on the day)'
    )
    due_reminder_telegram = models.BooleanField(default=True, help_text='Send due-date reminders by Telegram')
    due_reminder_sms = models.BooleanField(default=True, help_text='Send due-date reminders by SMS')
    due_reminder_email = models.BooleanField(default=True, help_text='Send due-date reminders by email')
    due_reminder_last_run = models.DateTimeField(null=True, blank=True)

    WEEKDAY_CHOICES = [(0, 'Monday'), (1, 'Tuesday'), (2, 'Wednesday'), (3, 'Thursday'),
                       (4, 'Friday'), (5, 'Saturday'), (6, 'Sunday')]
    weekly_summary_enabled = models.BooleanField(
        default=True, help_text='Send admins a weekly summary of letter activity'
    )
    weekly_summary_weekday = models.PositiveSmallIntegerField(default=0, choices=WEEKDAY_CHOICES)
    weekly_summary_hour = models.PositiveSmallIntegerField(
        default=8, help_text='Hour of the day (Addis Ababa time, 0-23) to send the weekly summary'
    )
    weekly_summary_telegram = models.BooleanField(default=True, help_text='Send the weekly summary by Telegram')
    weekly_summary_email = models.BooleanField(default=True, help_text='Send the weekly summary by email')
    weekly_summary_last_run = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='system_settings_updates'
    )

    class Meta:
        verbose_name = 'System Setting'
        verbose_name_plural = 'System Settings'

    def __str__(self):
        return f'System Settings (AI: {"ON" if self.ai_assistant_enabled else "OFF"}, OCR: {"ON" if self.ai_ocr_enabled else "OFF"})'

    @classmethod
    def get_settings(cls):
        """Return the singleton SystemSetting instance (creates default if none exists)."""
        setting, _ = cls.objects.get_or_create(pk=1)
        return setting


class SMSVerificationCode(models.Model):
    """Stores OTP codes for SMS-based password reset."""
    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name='sms_verification_codes'
    )
    code = models.CharField(max_length=6)
    phone_number = models.CharField(max_length=20)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    is_used = models.BooleanField(default=False)
    attempts = models.IntegerField(default=0, help_text='Number of failed verification attempts')
    telegram_chat_id = models.CharField(
        max_length=64, blank=True, default='', db_index=True,
        help_text='Telegram chat that requested this code (used for rate limiting)'
    )

    class Meta:
        verbose_name = 'SMS Verification Code'
        verbose_name_plural = 'SMS Verification Codes'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', 'is_used']),
            models.Index(fields=['expires_at']),
        ]

    def __str__(self):
        return f'OTP for {self.user.username} - {"Used" if self.is_used else "Active"}'

    @property
    def is_valid(self):
        """Check if code is still valid (not used, not expired, attempts < 5)."""
        return not self.is_used and timezone.now() < self.expires_at and self.attempts < 5

    @classmethod
    def generate_code(cls, user, phone_number, telegram_chat_id=''):
        """
        Generate a new 6-digit OTP code for the given user.
        Invalidates any existing unused codes for this user.
        """
        import secrets
        # Invalidate previous unused codes
        cls.objects.filter(user=user, is_used=False).update(is_used=True)
        # Generate 6-digit code with a cryptographically secure generator
        code = f'{secrets.randbelow(900000) + 100000}'
        # Code expires in 5 minutes
        expires = timezone.now() + timezone.timedelta(minutes=5)
        return cls.objects.create(
            user=user,
            code=code,
            phone_number=phone_number,
            expires_at=expires,
            telegram_chat_id=telegram_chat_id or '',
        )


class TelegramBotSession(models.Model):
    """
    Conversation state for the Telegram bot (/attach login, current step,
    messages to clean up). Kept in the database so it survives restarts and
    is shared by every server process.
    """
    chat_id = models.CharField(max_length=64, unique=True)
    data = models.JSONField(default=dict, blank=True)
    last_activity = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        verbose_name = 'Telegram Bot Session'
        verbose_name_plural = 'Telegram Bot Sessions'

    def __str__(self):
        return f'Telegram session {self.chat_id}'


class CustomSMSLog(models.Model):
    """Audit log of custom SMS messages sent by super admins to staff and others."""
    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='custom_sms_broadcasts',
        help_text='Super admin who initiated the broadcast'
    )
    message = models.TextField(help_text='Message content sent via SMS')
    target_type = models.CharField(
        max_length=50,
        default='custom',
        help_text='all_staff, department, selected_staff, external, or mixed'
    )
    total_recipients = models.PositiveIntegerField(default=0)
    success_count = models.PositiveIntegerField(default=0)
    failed_count = models.PositiveIntegerField(default=0)
    delivery_details = models.JSONField(
        default=list,
        blank=True,
        help_text='List of individual recipient records: [{phone, name, type, status, error}]'
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Custom SMS Log'
        verbose_name_plural = 'Custom SMS Logs'
        ordering = ['-created_at']

    def __str__(self):
        sender_name = self.sender.username if self.sender else 'System'
        return f"Custom SMS by {sender_name} ({self.success_count}/{self.total_recipients}) on {self.created_at.strftime('%Y-%m-%d %H:%M')}"


class CustomNotificationLog(models.Model):
    """Audit log of custom notifications broadcast by super admins to staff."""
    CHANNEL_CHOICES = [
        ('in_app', 'In-app & push'),
        ('telegram', 'Telegram'),
        ('email', 'Email'),
        ('sms', 'SMS'),
    ]

    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='custom_notification_broadcasts',
        help_text='Super admin who sent the broadcast',
    )
    title = models.CharField(max_length=200)
    message = models.TextField()
    related_letter = models.ForeignKey(
        'Letter', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='custom_notification_broadcasts',
    )
    channels = models.JSONField(default=list, help_text='Channels used, e.g. ["in_app", "telegram"]')
    target_type = models.CharField(max_length=50, default='All Staff')
    total_recipients = models.PositiveIntegerField(default=0)
    channel_counts = models.JSONField(
        default=dict, blank=True,
        help_text='Delivered count per channel, e.g. {"in_app": 12, "telegram": 5}',
    )
    delivery_details = models.JSONField(
        default=list, blank=True,
        help_text='Per recipient: [{name, username, channels: {channel: "sent"|"skipped"|"failed"}}]',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Custom Notification Log'
        verbose_name_plural = 'Custom Notification Logs'
        ordering = ['-created_at']

    def __str__(self):
        sender_name = self.sender.username if self.sender else 'System'
        return f'"{self.title}" by {sender_name} to {self.total_recipients} on {self.created_at:%Y-%m-%d %H:%M}'

    def channel_labels(self):
        labels = dict(self.CHANNEL_CHOICES)
        return [labels.get(c, c) for c in self.channels]


class ApiKey(models.Model):
    """
    Key that lets another company app (e.g. the auction report app) register
    outgoing letters for one department. Only a SHA-256 hash is stored; the
    plain key is shown once when it is created (System Settings → API Keys, or Django admin).
    """
    KEY_PREFIX = 'lms_'

    name = models.CharField(max_length=100, help_text='Which app uses this key')
    department = models.ForeignKey(
        Department, on_delete=models.CASCADE, related_name='api_keys',
        help_text='Letters registered with this key go to this department',
    )
    acting_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='api_keys',
        help_text='Recorded as "created by" on letters registered with this key',
    )
    prefix = models.CharField(max_length=16, unique=True, editable=False)
    key_hash = models.CharField(max_length=64, unique=True, editable=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ['name']
        verbose_name = 'API key'

    def __str__(self):
        return f'{self.name} ({self.department.code}, {self.prefix}…)'

    @staticmethod
    def hash_key(raw_key):
        import hashlib
        return hashlib.sha256(raw_key.encode('utf-8')).hexdigest()

    def set_new_key(self):
        """Generate a new key, store its hash, and return the plain key once."""
        import secrets
        raw_key = self.KEY_PREFIX + secrets.token_urlsafe(32)
        self.prefix = raw_key[:12]
        self.key_hash = self.hash_key(raw_key)
        return raw_key

    @classmethod
    def authenticate(cls, raw_key):
        """Return the active key matching raw_key, or None."""
        if not raw_key or not raw_key.startswith(cls.KEY_PREFIX):
            return None
        return (
            cls.objects.select_related('department', 'acting_user')
            .filter(key_hash=cls.hash_key(raw_key), is_active=True)
            .first()
        )
