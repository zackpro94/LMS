from django import forms
from django.db import models
from django.db.models import Q
from django.contrib.auth.models import User, Group, Permission
from django.contrib.auth.forms import PasswordChangeForm as DjangoPasswordChangeForm
from crispy_forms.helper import FormHelper
from crispy_forms.layout import Layout, Row, Column, Field, Submit, Div, HTML
from .models import (
    Letter, ActionLog, Attachment, Department, Category, UserProfile, SystemSetting, Letterhead,
    LetterMark,
)


from .ethiopian_calendar import format_ethiopian_date, parse_ethiopian_date


class LetterForm(forms.ModelForm):
    """Form for creating and editing letters with dual Gregorian and Ethiopian calendar support."""

    ethiopian_date = forms.CharField(
        required=False,
        label='Date (Ethiopian / ዓ.ም.)',
        widget=forms.TextInput(attrs={
            'placeholder': 'YYYY-MM-DD (e.g. 2018-12-15)',
            'class': 'eth-date-input form-control',
            'autocomplete': 'off',
        }),
        help_text='Auto-synced with Gregorian date',
    )
    ethiopian_due_date = forms.CharField(
        required=False,
        label='Due Date (Ethiopian / ዓ.ም.)',
        widget=forms.TextInput(attrs={
            'placeholder': 'YYYY-MM-DD (e.g. 2018-12-30)',
            'class': 'eth-due-date-input form-control',
            'autocomplete': 'off',
        }),
        help_text='Auto-synced with Gregorian due date',
    )

    class Meta:
        model = Letter
        fields = [
            'reference_no', 'direction', 'letter_type', 'date', 'sender', 'recipient',
            'attention_to', 'subject',
            'category', 'priority', 'assigned_department', 'assigned_person',
            'status', 'related_letter', 'due_date',
        ]
        widgets = {
            'date': forms.DateInput(attrs={'type': 'date', 'class': 'greg-date-input form-control'}),
            'due_date': forms.DateInput(attrs={'type': 'date', 'class': 'greg-due-date-input form-control'}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

        # Make Gregorian date field not strictly required in standard field validation
        # so clean() can accept either Gregorian date or Ethiopian date input
        if 'date' in self.fields:
            self.fields['date'].required = False

        # Make sender/recipient required based on direction
        direction_val = None
        if self.instance and self.instance.pk:
            direction_val = self.instance.direction
        if self.data:
            direction_val = self.data.get('direction') or direction_val

        if 'sender' in self.fields:
            if direction_val == Letter.INCOMING or not direction_val:
                self.fields['sender'].required = True
        if 'recipient' in self.fields:
            if direction_val == Letter.OUTGOING or not direction_val:
                self.fields['recipient'].required = True

        # Make assigned_person required
        if 'assigned_person' in self.fields:
            self.fields['assigned_person'].required = True

        # Populate initial Ethiopian dates from instance if available
        if self.instance and self.instance.pk:
            if self.instance.date and not self.initial.get('ethiopian_date'):
                self.initial['ethiopian_date'] = format_ethiopian_date(self.instance.date, fmt='iso')
            if self.instance.due_date and not self.initial.get('ethiopian_due_date'):
                self.initial['ethiopian_due_date'] = format_ethiopian_date(self.instance.due_date, fmt='iso')

        # Make reference_no required for incoming letters (only if field exists)
        if 'reference_no' in self.fields:
            if self.instance and self.instance.direction == Letter.INCOMING:
                self.fields['reference_no'].required = True
                self.fields['reference_no'].help_text = 'Enter the reference number from the original letter'
            elif self.data and self.data.get('direction') == Letter.INCOMING:
                self.fields['reference_no'].required = True
                self.fields['reference_no'].help_text = 'Enter the reference number from the original letter'
            else:
                # For outgoing letters, reference_no is auto-generated
                self.fields['reference_no'].required = False
                self.fields['reference_no'].widget.attrs['readonly'] = True
                self.fields['reference_no'].help_text = 'Auto-generated for outgoing letters'

        self.helper = FormHelper()
        self.helper.form_method = 'post'
        self.helper.layout = Layout(
            Row(
                Column('direction', css_class='col-md-3'),
                Column('letter_type', css_class='col-md-3'),
                Column('priority', css_class='col-md-3'),
                Column('category', css_class='col-md-3'),
            ),
            Row(
                Column('date', css_class='col-md-6'),
                Column('ethiopian_date', css_class='col-md-6'),
            ),
            'reference_no',
            Row(
                Column('sender', css_class='col-md-6'),
                Column('recipient', css_class='col-md-6'),
            ),
            'attention_to',
            'subject',
            Row(
                Column('assigned_department', css_class='col-md-4'),
                Column('assigned_person', css_class='col-md-4'),
                Column('status', css_class='col-md-4'),
            ),
            Row(
                Column('due_date', css_class='col-md-6'),
                Column('ethiopian_due_date', css_class='col-md-6'),
            ),
            'related_letter',
            Div(
                Submit('submit', 'Save Letter', css_class='btn btn-primary btn-lg me-2'),
                HTML('<a href="{% url \'letters:letter_list\' %}" class="btn btn-outline-secondary btn-lg">Cancel</a>'),
                css_class='d-flex mt-3',
            ),
        )

        # Limit related_letter queryset to avoid loading all letters into dropdown,
        # but ensure both current instance value and POSTed value are in the queryset for validation.
        related_pks = set()
        if self.instance and self.instance.pk and self.instance.related_letter_id:
            related_pks.add(self.instance.related_letter_id)

        if self.is_bound:
            posted_val = self.data.get(self.add_prefix('related_letter')) or self.data.get('related_letter')
            if posted_val:
                try:
                    related_pks.add(int(posted_val))
                except (ValueError, TypeError):
                    pass

        if 'related_letter' in self.fields:
            if related_pks:
                self.fields['related_letter'].queryset = Letter.objects.filter(pk__in=related_pks)
            else:
                self.fields['related_letter'].queryset = Letter.objects.none()

        # If user is not admin/superuser, restrict status choices for Front Desk
        if user and not user.is_superuser:
            is_admin = user.groups.filter(name='Admin').exists()
            if not is_admin and 'status' in self.fields:
                # Front Desk users cannot set ARCHIVED or CLOSED directly
                restricted = [
                    (val, label) for val, label in Letter.STATUS_CHOICES
                    if val not in ('ARCHIVED', 'CLOSED')
                ]
                self.fields['status'].choices = restricted

    def clean(self):
        cleaned_data = super().clean()
        greg_date = cleaned_data.get('date')
        eth_date_str = cleaned_data.get('ethiopian_date')
        greg_due_date = cleaned_data.get('due_date')
        eth_due_date_str = cleaned_data.get('ethiopian_due_date')

        # Synchronize Letter Date
        if eth_date_str:
            try:
                parsed_date = parse_ethiopian_date(eth_date_str)
                if parsed_date:
                    cleaned_data['date'] = parsed_date
                    greg_date = parsed_date
            except Exception as e:
                self.add_error('ethiopian_date', f'Invalid Ethiopian date: {str(e)}')
        elif greg_date:
            cleaned_data['ethiopian_date'] = format_ethiopian_date(greg_date, fmt='iso')

        if not cleaned_data.get('date'):
            self.add_error('date', 'Date is required (enter Gregorian or Ethiopian date).')

        # Synchronize Due Date
        if eth_due_date_str:
            try:
                parsed_due = parse_ethiopian_date(eth_due_date_str)
                if parsed_due:
                    cleaned_data['due_date'] = parsed_due
            except Exception as e:
                self.add_error('ethiopian_due_date', f'Invalid Ethiopian due date: {str(e)}')
        elif greg_due_date:
            cleaned_data['ethiopian_due_date'] = format_ethiopian_date(greg_due_date, fmt='iso')

        return cleaned_data


class IncomingLetterForm(LetterForm):
    """Form specifically for incoming letters - no recipient field."""
    
    class Meta:
        model = Letter
        fields = [
            'reference_no', 'direction', 'letter_type', 'date', 'sender', 'attention_to',
            'subject',
            'category', 'priority', 'assigned_department', 'assigned_person',
            'status', 'related_letter', 'due_date',
        ]
        widgets = {
            'date': forms.DateInput(attrs={'type': 'date', 'class': 'greg-date-input form-control'}),
            'due_date': forms.DateInput(attrs={'type': 'date', 'class': 'greg-due-date-input form-control'}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, user=user, **kwargs)
        # Remove recipient field
        if 'recipient' in self.fields:
            del self.fields['recipient']
        
        # Sender is required for incoming letters
        if 'sender' in self.fields:
            self.fields['sender'].required = True
        
        # Set direction to INCOMING and hide it
        if 'direction' in self.fields:
            self.fields['direction'].initial = Letter.INCOMING
            self.fields['direction'].widget = forms.HiddenInput()
        
        # Make reference_no required and editable
        if 'reference_no' in self.fields:
            self.fields['reference_no'].required = True
            self.fields['reference_no'].help_text = 'Enter the reference number from the original letter'
            # Ensure it's not readonly
            if 'readonly' in self.fields['reference_no'].widget.attrs:
                del self.fields['reference_no'].widget.attrs['readonly']
        
        # Filter status choices for incoming letters
        if 'status' in self.fields:
            incoming_statuses = [
                (val, label) for val, label in Letter.STATUS_CHOICES
                if val in ['RECEIVED', 'IN_REVIEW', 'ACTIONED', 'RESPONDED', 'CLOSED', 'ARCHIVED']
            ]
            self.fields['status'].choices = incoming_statuses
        
        # Update layout with dual date inputs
        self.helper.layout = Layout(
            'direction',
            Row(
                Column('letter_type', css_class='col-md-4'),
                Column('priority', css_class='col-md-4'),
                Column('category', css_class='col-md-4'),
            ),
            Row(
                Column('date', css_class='col-md-6'),
                Column('ethiopian_date', css_class='col-md-6'),
            ),
            'reference_no',
            'sender',
            'attention_to',
            'subject',
            Row(
                Column('assigned_department', css_class='col-md-4'),
                Column('assigned_person', css_class='col-md-4'),
                Column('status', css_class='col-md-4'),
            ),
            Row(
                Column('due_date', css_class='col-md-6'),
                Column('ethiopian_due_date', css_class='col-md-6'),
            ),
            'related_letter',
            Div(
                Submit('submit', 'Save Incoming Letter', css_class='btn btn-primary btn-lg me-2'),
                HTML('<a href="{% url \'letters:incoming_letter_list\' %}" class="btn btn-outline-secondary btn-lg">Cancel</a>'),
                css_class='d-flex mt-3',
            ),
        )


class OutgoingLetterForm(LetterForm):
    """Form specifically for outgoing letters - no sender or reference_no field."""
    
    class Meta:
        model = Letter
        fields = [
            'direction', 'letter_type', 'date', 'recipient', 'attention_to', 'subject',
            'category', 'priority', 'assigned_department', 'assigned_person',
            'status', 'related_letter', 'due_date',
        ]
        widgets = {
            'date': forms.DateInput(attrs={'type': 'date', 'class': 'greg-date-input form-control'}),
            'due_date': forms.DateInput(attrs={'type': 'date', 'class': 'greg-due-date-input form-control'}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, user=user, **kwargs)
        # Remove sender and reference_no fields
        if 'sender' in self.fields:
            del self.fields['sender']
        if 'reference_no' in self.fields:
            del self.fields['reference_no']
        
        # Recipient is required for outgoing letters
        if 'recipient' in self.fields:
            self.fields['recipient'].required = True
        
        # Set direction to OUTGOING and hide it
        if 'direction' in self.fields:
            self.fields['direction'].initial = Letter.OUTGOING
            self.fields['direction'].widget = forms.HiddenInput()
        
        # Filter status choices for outgoing letters
        if 'status' in self.fields:
            outgoing_statuses = [
                (val, label) for val, label in Letter.STATUS_CHOICES
                if val in ['DRAFTED', 'IN_REVIEW', 'SUBMITTED', 'RESPONDED', 'ARCHIVED']
            ]
            self.fields['status'].choices = outgoing_statuses
        
        # Update layout with dual date inputs
        self.helper.layout = Layout(
            'direction',
            Row(
                Column('letter_type', css_class='col-md-4'),
                Column('priority', css_class='col-md-4'),
                Column('category', css_class='col-md-4'),
            ),
            Row(
                Column('date', css_class='col-md-6'),
                Column('ethiopian_date', css_class='col-md-6'),
            ),
            'recipient',
            'attention_to',
            'subject',
            Row(
                Column('assigned_department', css_class='col-md-4'),
                Column('assigned_person', css_class='col-md-4'),
                Column('status', css_class='col-md-4'),
            ),
            Row(
                Column('due_date', css_class='col-md-6'),
                Column('ethiopian_due_date', css_class='col-md-6'),
            ),
            'related_letter',
            Div(
                Submit('submit', 'Save Outgoing Letter', css_class='btn btn-primary btn-lg me-2'),
                HTML('<a href="{% url \'letters:outgoing_letter_list\' %}" class="btn btn-outline-secondary btn-lg">Cancel</a>'),
                css_class='d-flex mt-3',
            ),
        )


class LetterWriteForm(OutgoingLetterForm):
    """
    The "Write Letter" page: an outgoing letter written in the letter editor.
    Saving it registers the outgoing letter (reference number as usual).
    """

    class Meta(OutgoingLetterForm.Meta):
        fields = [
            'direction', 'letter_language', 'letterhead', 'letter_type', 'date', 'recipient',
            'attention_to', 'subject', 'category', 'priority', 'assigned_department',
            'assigned_person', 'status', 'due_date', 'body_html',
            'signature', 'stamp', 'include_file_copy', 'attach_pdf',
        ]
        widgets = {
            **OutgoingLetterForm.Meta.widgets,
            'body_html': forms.Textarea(attrs={'id': 'id_body_html', 'class': 'd-none', 'rows': 4}),
            'include_file_copy': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'attach_pdf': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }
        labels = {
            'body_html': 'Letter (ደብዳቤ)', 'letter_language': 'Language (ቋንቋ)',
            'signature': 'Signature (ፊርማ)', 'stamp': 'Stamp (ማኅተም)',
            'include_file_copy': 'Print with file copy (ግልባጭ)',
            'attach_pdf': 'Save the PDF in attachments',
        }


    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, user=user, **kwargs)
        self.fields['body_html'].required = False
        field = self.fields['letterhead']
        field.required = False
        qs = Letterhead.objects.filter(is_active=True)
        if self.instance and self.instance.letterhead_id:
            qs = Letterhead.objects.filter(models.Q(is_active=True) | models.Q(pk=self.instance.letterhead_id))
        field.queryset = qs
        field.empty_label = 'Default for the language'
        field.label = 'Letterhead'
        self._setup_mark_fields(user)

    def _setup_mark_fields(self, user):
        """
        Stamps and signatures: only the ones this user may use can be picked.
        One already on the letter that they may not use stays, but they cannot
        change it. With nothing to pick, the field is left off the page.
        """
        self.mark_fields_locked = []
        for name, kind in (('signature', LetterMark.SIGNATURE), ('stamp', LetterMark.STAMP)):
            field = self.fields.get(name)
            if field is None:
                continue
            usable = LetterMark.usable_by(user, kind)
            current_id = getattr(self.instance, f'{name}_id', None) if self.instance else None
            if current_id and not usable.filter(pk=current_id).exists():
                field.queryset = LetterMark.objects.filter(pk=current_id)
                field.disabled = True
                field.help_text = 'Only admins and the people allowed can change this.'
                self.mark_fields_locked.append(name)
            elif usable.exists():
                qs = usable
                if current_id:
                    qs = LetterMark.objects.filter(models.Q(pk__in=usable.values('pk')) | models.Q(pk=current_id))
                field.queryset = qs
                field.empty_label = 'None'
                field.help_text = 'Printed after the letter text.'
            else:
                del self.fields[name]
                continue
            field.required = False

    @property
    def has_mark_fields(self):
        return 'signature' in self.fields or 'stamp' in self.fields

    def clean_body_html(self):
        from .letter_body import MAX_BODY_BYTES, sanitize_letter_html
        raw = self.cleaned_data.get('body_html') or ''
        if len(raw.encode('utf-8')) > MAX_BODY_BYTES:
            raise forms.ValidationError(
                'The letter is too large (pictures take most of the space). '
                f'Keep it under {MAX_BODY_BYTES // (1024 * 1024)} MB by using fewer or smaller pictures.'
            )
        return sanitize_letter_html(raw)


class LetterMarkForm(forms.ModelForm):
    """Upload or change a stamp or signature picture (admin dashboard)."""
    MAX_BYTES = 5 * 1024 * 1024

    class Meta:
        model = LetterMark
        fields = ['name', 'kind', 'image', 'width_mm', 'signer_name', 'signer_title', 'allowed_users', 'is_active']
        widgets = {
            'image': forms.ClearableFileInput(attrs={'accept': '.png,.jpg,.jpeg'}),
            'allowed_users': forms.SelectMultiple(attrs={'size': 8}),
        }
        labels = {'width_mm': 'Printed width (mm)', 'allowed_users': 'Who may use it'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['allowed_users'].queryset = User.objects.filter(is_active=True).order_by('first_name', 'username')
        self.fields['allowed_users'].label_from_instance = (
            lambda u: f'{u.get_full_name() or u.username} ({u.username})'
        )
        self.fields['allowed_users'].help_text = 'Admins can always use it. Hold Ctrl (or Cmd) to pick more than one.'

    def clean_image(self):
        f = self.cleaned_data.get('image')
        if not f or not hasattr(f, 'read') or getattr(f, '_committed', False):
            return f
        name = (f.name or '').lower()
        if not name.endswith(('.png', '.jpg', '.jpeg')):
            raise forms.ValidationError('Upload a PNG or JPG picture.')
        if f.size > self.MAX_BYTES:
            raise forms.ValidationError('The picture must be at most 5 MB.')
        try:
            from PIL import Image
            with Image.open(f) as im:
                im.verify()
        except Exception:
            raise forms.ValidationError('This picture could not be read.')
        finally:
            f.seek(0)
        return f

    def clean_width_mm(self):
        value = self.cleaned_data.get('width_mm')
        if value is not None and not (10 <= value <= 80):
            raise forms.ValidationError('Use a width between 10 and 80 mm.')
        return value


class LetterheadForm(forms.ModelForm):
    """Upload or change a company letterhead (admin dashboard)."""
    MAX_BYTES = 10 * 1024 * 1024

    class Meta:
        model = Letterhead
        fields = [
            'name', 'language', 'file', 'margin_top_mm', 'margin_bottom_mm',
            'margin_left_mm', 'margin_right_mm', 'show_page_numbers', 'is_default', 'is_active',
        ]
        widgets = {'file': forms.ClearableFileInput(attrs={'accept': '.pdf,.png,.jpg,.jpeg'})}

    def clean_file(self):
        f = self.cleaned_data.get('file')
        if not f or not hasattr(f, 'read') or getattr(f, '_committed', False):
            return f
        name = (f.name or '').lower()
        if f.size > self.MAX_BYTES:
            raise forms.ValidationError('The letterhead must be at most 10 MB.')
        head = f.read(8)
        f.seek(0)
        if name.endswith('.pdf'):
            if not head.startswith(b'%PDF-'):
                raise forms.ValidationError('This file is not a PDF.')
            try:
                from pypdf import PdfReader
                if len(PdfReader(f).pages) < 1:
                    raise ValueError('no pages')
            except Exception:
                raise forms.ValidationError('This PDF could not be read.')
            finally:
                f.seek(0)
        elif name.endswith(('.png', '.jpg', '.jpeg')):
            try:
                from PIL import Image
                with Image.open(f) as im:
                    im.verify()
            except Exception:
                raise forms.ValidationError('This picture could not be read.')
            finally:
                f.seek(0)
        else:
            raise forms.ValidationError('Upload a PDF, PNG or JPG file.')
        return f

    def clean(self):
        cleaned = super().clean()
        for name in ('margin_top_mm', 'margin_bottom_mm', 'margin_left_mm', 'margin_right_mm'):
            value = cleaned.get(name)
            if value is not None and value > 120:
                self.add_error(name, 'Keep each margin at 120 mm or less.')
        return cleaned


class ActionLogForm(forms.ModelForm):
    """Form for adding an action to a letter's timeline."""

    new_status = forms.ChoiceField(
        choices=[('', '— Keep current status —')] + Letter.STATUS_CHOICES,
        required=False,
        label='Update Status',
    )

    class Meta:
        model = ActionLog
        fields = ['action', 'notes']
        widgets = {
            'notes': forms.Textarea(attrs={'rows': 2, 'placeholder': 'Optional notes…'}),
            'action': forms.TextInput(attrs={
                'placeholder': 'e.g. Forwarded to Finance, Signed by GM, Dispatched',
            }),
        }

    def __init__(self, *args, can_close=False, letter=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['action'].required = False
        
        # Filter status choices based on letter direction
        if letter:
            if letter.direction == Letter.INCOMING:
                restricted_statuses = [
                    (val, label) for val, label in Letter.STATUS_CHOICES
                    if val in ['RECEIVED', 'IN_REVIEW', 'ACTIONED', 'RESPONDED', 'CLOSED', 'ARCHIVED']
                ]
            elif letter.direction == Letter.OUTGOING:
                restricted_statuses = [
                    (val, label) for val, label in Letter.STATUS_CHOICES
                    if val in ['DRAFTED', 'IN_REVIEW', 'SUBMITTED', 'RESPONDED', 'ARCHIVED']
                ]
            else:
                restricted_statuses = Letter.STATUS_CHOICES
        else:
            restricted_statuses = Letter.STATUS_CHOICES
        
        if not can_close:
            # Remove ARCHIVED and CLOSED from choices if user can't close
            restricted = [
                (val, label) for val, label in restricted_statuses
                if val not in ('ARCHIVED', 'CLOSED')
            ]
            self.fields['new_status'].choices = [
                ('', '— Keep current status —'),
            ] + restricted
        else:
            self.fields['new_status'].choices = [
                ('', '— Keep current status —'),
            ] + restricted_statuses

        self.helper = FormHelper()
        self.helper.form_method = 'post'
        self.helper.layout = Layout(
            'action',
            Row(
                Column('new_status', css_class='col-md-6'),
                Column('notes', css_class='col-md-6'),
            ),
            Submit('submit', 'Log Action', css_class='btn btn-warning w-100'),
        )


class AttachmentForm(forms.ModelForm):
    """Form for uploading an attachment to a letter."""

    class Meta:
        model = Attachment
        fields = ['file']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.helper = FormHelper()
        self.helper.form_method = 'post'
        self.helper.form_enctype = 'multipart/form-data'
        self.helper.layout = Layout(
            'file',
            Submit('submit', 'Upload', css_class='btn btn-success'),
        )

    def clean_file(self):
        f = self.cleaned_data.get('file')
        if f:
            # Check file extension first
            allowed_extensions = ['.pdf', '.doc', '.docx', '.jpg', '.jpeg', '.png', '.xls', '.xlsx']
            import os
            ext = os.path.splitext(f.name)[1].lower()
            if ext not in allowed_extensions:
                raise forms.ValidationError('File type not allowed. Allowed types: PDF, DOC, DOCX, JPG, PNG, XLS, XLSX.')

            # Automatically compress files over 2 MB
            if f.size > 2 * 1024 * 1024:
                from .utils import compress_attachment_file
                f = compress_attachment_file(f, target_size_bytes=2 * 1024 * 1024)
        return f


class DepartmentForm(forms.ModelForm):
    """Form for creating and editing departments."""
    class Meta:
        model = Department
        fields = ['name', 'code', 'contact_person', 'email', 'phone', 'users']
        widgets = {
            'users': forms.CheckboxSelectMultiple(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.helper = FormHelper()
        self.helper.form_method = 'post'
        self.helper.layout = Layout(
            Row(
                Column('name', css_class='col-md-8'),
                Column('code', css_class='col-md-4'),
            ),
            Row(
                Column('contact_person', css_class='col-md-4'),
                Column('email', css_class='col-md-4'),
                Column('phone', css_class='col-md-4'),
            ),
            'users',
            Submit('submit', 'Save Department', css_class='btn btn-primary mt-3'),
        )


class CategoryForm(forms.ModelForm):
    """Form for creating and editing categories."""
    class Meta:
        model = Category
        fields = ['name', 'code']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.helper = FormHelper()
        self.helper.form_method = 'post'
        self.helper.layout = Layout(
            Row(
                Column('name', css_class='col-md-8'),
                Column('code', css_class='col-md-4'),
            ),
            Submit('submit', 'Save Category', css_class='btn btn-primary mt-3'),
        )


class StaffForm(forms.ModelForm):
    """Form for registering and customizing staff accounts, roles, and permissions."""
    password = forms.CharField(
        widget=forms.PasswordInput(),
        required=False,
        help_text="Leave blank to keep current password (only applicable for editing existing users)",
    )
    departments = forms.ModelMultipleChoiceField(
        queryset=Department.objects.all(),
        widget=forms.CheckboxSelectMultiple(),
        required=False,
        help_text="Select departments this staff member belongs to."
    )
    role = forms.ChoiceField(
        choices=[
            ('front_desk', 'Front Desk'),
            ('dept_staff', 'Department Staff'),
            ('admin', 'Admin')
        ],
        required=True,
        widget=forms.RadioSelect(),
        help_text="Primary system role."
    )
    can_view_all_letters = forms.BooleanField(
        required=False,
        help_text="Direct permission to view all letters across departments regardless of role."
    )
    can_view_outgoing_letters = forms.BooleanField(
        required=False,
        help_text="Permission to access the Outgoing Letters page."
    )
    can_view_incoming_letters = forms.BooleanField(
        required=False,
        help_text="Permission to access the Incoming Letters page."
    )
    can_view_attachment_analytics = forms.BooleanField(
        required=False,
        help_text="Permission to view staff attachment view counters and activity logs."
    )
    phone_number = forms.CharField(
        max_length=20,
        required=False,
        widget=forms.TextInput(attrs={'placeholder': '09XXXXXXXX or 07XXXXXXXX'}),
        help_text="Phone number for SMS alerts (Ethio Telecom 09... / Safaricom 07...)",
    )
    sms_notifications = forms.BooleanField(
        required=False,
        initial=True,
        help_text="Enable AfroMessage SMS notifications for letter assignments & status updates",
    )

    class Meta:
        model = User
        fields = ['username', 'first_name', 'last_name', 'email', 'is_active', 'is_superuser']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.helper = FormHelper()
        self.helper.form_method = 'post'
        
        # If editing an existing user, pre-populate values
        if self.instance and self.instance.pk:
            self.fields['departments'].initial = self.instance.departments.all()
            
            # Find their group
            groups = self.instance.groups.values_list('name', flat=True)
            if 'Admin' in groups:
                self.fields['role'].initial = 'admin'
            elif 'Front Desk' in groups:
                self.fields['role'].initial = 'front_desk'
            else:
                self.fields['role'].initial = 'dept_staff'
                
            self.fields['can_view_all_letters'].initial = self.instance.has_perm('letters.can_view_all_letters')
            self.fields['can_view_outgoing_letters'].initial = self.instance.has_perm('letters.can_view_outgoing_letters')
            self.fields['can_view_incoming_letters'].initial = self.instance.has_perm('letters.can_view_incoming_letters')
            self.fields['can_view_attachment_analytics'].initial = self.instance.has_perm('letters.can_view_attachment_analytics')
            self.fields['password'].required = False

            # Populate phone number and SMS preferences
            profile = getattr(self.instance, 'profile', None)
            if profile:
                self.fields['phone_number'].initial = profile.phone_number
                self.fields['sms_notifications'].initial = profile.sms_notifications
        else:
            self.fields['password'].required = True
            self.fields['sms_notifications'].initial = True

        self.helper.layout = Layout(
            Row(
                Column('username', css_class='col-md-6'),
                Column('password', css_class='col-md-6'),
            ),
            Row(
                Column('first_name', css_class='col-md-6'),
                Column('last_name', css_class='col-md-6'),
            ),
            Row(
                Column('email', css_class='col-md-6'),
                Column('is_active', css_class='col-md-6 pt-4'),
            ),
            Row(
                Column('phone_number', css_class='col-md-6'),
                Column('sms_notifications', css_class='col-md-6 pt-4'),
            ),
            Row(
                Column('role', css_class='col-md-6'),
                Column('can_view_all_letters', css_class='col-md-6 pt-4'),
            ),
            Row(
                Column('can_view_outgoing_letters', css_class='col-md-6 pt-2'),
                Column('can_view_incoming_letters', css_class='col-md-6 pt-2'),
            ),
            Row(
                Column('can_view_attachment_analytics', css_class='col-md-12 pt-2'),
            ),
            Row(
                Column('is_superuser', css_class='col-md-12'),
            ),
            'departments',
            Submit('submit', 'Save Staff Member', css_class='btn btn-primary mt-3'),
        )

    def clean_username(self):
        username = self.cleaned_data.get('username')
        if username:
            if len(username) < 3:
                raise forms.ValidationError('Username must be at least 3 characters long.')
            if not username.isalnum():
                raise forms.ValidationError('Username can only contain letters and numbers.')
            # Check for existing username (excluding current user)
            existing = User.objects.filter(username=username).exclude(pk=self.instance.pk if self.instance.pk else None).first()
            if existing:
                raise forms.ValidationError('This username is already taken. Please choose another.')
        return username
    
    def clean_email(self):
        email = self.cleaned_data.get('email')
        if email:
            # Check for existing email (excluding current user)
            existing = User.objects.filter(email=email).exclude(pk=self.instance.pk if self.instance.pk else None).first()
            if existing:
                raise forms.ValidationError('This email is already registered. Please use another.')
        return email

    def clean_phone_number(self):
        phone = self.cleaned_data.get('phone_number')
        if phone:
            from .sms_utils import normalize_phone_number
            normalized = normalize_phone_number(phone)
            if not normalized:
                raise forms.ValidationError(
                    'Invalid Ethiopian phone number. Please enter a valid number (e.g. 09XXXXXXXX, 07XXXXXXXX, or +2519XXXXXXXX).'
                )
            return normalized
        return ''
    
    def clean_password(self):
        password = self.cleaned_data.get('password')
        if password:
            if len(password) < 6:
                raise forms.ValidationError('Password must be at least 6 characters long.')
        return password

    def save(self, commit=True):
        user = super().save(commit=False)
        password = self.cleaned_data.get('password')
        if password:
            user.set_password(password)
        if commit:
            try:
                user.save()
                
                # Save role groups
                user.groups.clear()
                role = self.cleaned_data.get('role')
                group_name = None
                if role == 'admin':
                    group_name = 'Admin'
                elif role == 'front_desk':
                    group_name = 'Front Desk'
                elif role == 'dept_staff':
                    group_name = 'Department Staff'
                    
                if group_name:
                    group, _ = Group.objects.get_or_create(name=group_name)
                    user.groups.add(group)
                    
                # Direct permissions for view all letters
                can_view_all = self.cleaned_data.get('can_view_all_letters')
                can_view_outgoing = self.cleaned_data.get('can_view_outgoing_letters')
                can_view_incoming = self.cleaned_data.get('can_view_incoming_letters')
                can_view_analytics = self.cleaned_data.get('can_view_attachment_analytics')
                from django.contrib.contenttypes.models import ContentType
                from letters.models import Letter, AttachmentView
                content_type = ContentType.objects.get_for_model(Letter)
                att_content_type = ContentType.objects.get_for_model(AttachmentView)

                perm_map = [
                    ('can_view_all_letters', can_view_all, content_type),
                    ('can_view_outgoing_letters', can_view_outgoing, content_type),
                    ('can_view_incoming_letters', can_view_incoming, content_type),
                    ('can_view_attachment_analytics', can_view_analytics, att_content_type),
                ]
                for codename, granted, ctype in perm_map:
                    perm_obj, _ = Permission.objects.get_or_create(
                        codename=codename,
                        content_type=ctype,
                    )
                    if granted:
                        user.user_permissions.add(perm_obj)
                    else:
                        user.user_permissions.remove(perm_obj)
                    
                # Save departments
                user.departments.set(self.cleaned_data.get('departments'))

                # Save phone number and SMS notification settings to UserProfile
                phone = self.cleaned_data.get('phone_number')
                sms_enabled = self.cleaned_data.get('sms_notifications', False)
                profile, _ = UserProfile.objects.get_or_create(user=user)
                profile.phone_number = phone if phone else None
                profile.sms_notifications = bool(phone) and sms_enabled
                profile.save()
            except Exception as e:
                raise forms.ValidationError(f'Error saving user: {str(e)}')
                
        return user


class UserProfileForm(forms.ModelForm):
    """Form for editing user profile information."""
    
    class Meta:
        model = User
        fields = ['first_name', 'last_name', 'email']
    
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.helper = FormHelper()
        self.helper.form_method = 'post'
        self.helper.layout = Layout(
            Row(
                Column('first_name', css_class='col-md-6'),
                Column('last_name', css_class='col-md-6'),
            ),
            'email',
            Submit('submit', 'Update Profile', css_class='btn btn-primary'),
        )


class UserPreferencesForm(forms.ModelForm):
    """Form for editing user preferences."""
    
    class Meta:
        model = UserProfile
        fields = ['avatar', 'dark_mode', 'email_notifications']
        widgets = {
            'dark_mode': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'email_notifications': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }
    
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.helper = FormHelper()
        self.helper.form_method = 'post'
        self.helper.form_enctype = 'multipart/form-data'
        self.helper.layout = Layout(
            'avatar',
            Field('dark_mode', css_class='form-check'),
            Field('email_notifications', css_class='form-check'),
            Submit('submit', 'Save Preferences', css_class='btn btn-primary mt-3'),
        )


class CustomPasswordChangeForm(DjangoPasswordChangeForm):
    """Custom password change form with crispy forms."""
    
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.helper = FormHelper()
        self.helper.form_method = 'post'
        self.helper.layout = Layout(
            'old_password',
            'new_password1',
            'new_password2',
            Submit('submit', 'Change Password', css_class='btn btn-warning'),
        )


# ---------------------------------------------------------------------------
# Old Archive Forms (simplified for paper letter registration)
# ---------------------------------------------------------------------------
class BaseOldArchiveForm(LetterForm):
    """Base form for registering old paper letters into archive with manual DD/MM/YYYY date input."""

    date = forms.DateField(
        required=True,
        label='Original Date (Gregorian / G.C.)',
        input_formats=['%d/%m/%Y', '%d-%m-%Y', '%d.%m.%Y', '%Y-%m-%d', '%d/%m/%y'],
        widget=forms.DateInput(
            format='%d/%m/%Y',
            attrs={
                'type': 'text',
                'class': 'form-control greg-date-input manual-dmy-date',
                'placeholder': 'DD/MM/YYYY (e.g. 25/12/1998)',
                'autocomplete': 'off',
                'inputmode': 'numeric',
                'data-date-format': 'dd/mm/yyyy',
            }
        ),
        help_text='Enter original Gregorian date in DD/MM/YYYY format (e.g. 25/12/1998)',
        error_messages={
            'invalid': 'Enter a valid date in DD/MM/YYYY format (e.g. 25/12/1998).',
            'required': 'Original Date (Gregorian / G.C.) is required in DD/MM/YYYY format.',
        }
    )

    scanned_copy = forms.FileField(
        required=False,
        label='Scanned Copy (PDF / Image)',
        help_text='Optional digital scan or photo of the physical paper letter',
        widget=forms.ClearableFileInput(attrs={'class': 'form-control', 'accept': '.pdf,.png,.jpg,.jpeg,.webp,.tiff'}),
    )

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, user=user, **kwargs)
        # Ensure manual input with dd/mm/yyyy format
        if 'date' in self.fields:
            self.fields['date'].required = False  # Allows clean() to handle either Gregorian date or fallback Ethiopian date
            self.fields['date'].input_formats = ['%d/%m/%Y', '%d-%m-%Y', '%d.%m.%Y', '%Y-%m-%d', '%d/%m/%y']
            self.fields['date'].widget.format = '%d/%m/%Y'
            if self.instance and self.instance.pk and self.instance.date:
                self.initial['date'] = self.instance.date.strftime('%d/%m/%Y')

    def clean(self):
        # Capture raw date parsed by DateField.to_python before LetterForm.clean might alter it
        raw_greg_date = self.cleaned_data.get('date')
        cleaned_data = super().clean()
        eth_date_str = cleaned_data.get('ethiopian_date')

        # In old archive registration form, Gregorian date is the primary manual input (DD/MM/YYYY)
        if raw_greg_date:
            cleaned_data['date'] = raw_greg_date
            cleaned_data['ethiopian_date'] = format_ethiopian_date(raw_greg_date, fmt='iso')
        elif eth_date_str and not cleaned_data.get('date'):
            try:
                parsed_date = parse_ethiopian_date(eth_date_str)
                if parsed_date:
                    cleaned_data['date'] = parsed_date
            except Exception as e:
                self.add_error('ethiopian_date', f'Invalid Ethiopian date: {str(e)}')

        if not cleaned_data.get('date'):
            self.add_error('date', 'Original Date (Gregorian / G.C.) is required in DD/MM/YYYY format.')

        return cleaned_data


class OldArchiveIncomingForm(BaseOldArchiveForm):
    """Simplified form for registering old incoming paper letters into the archive."""

    class Meta:
        model = Letter
        fields = [
            'reference_no', 'direction', 'letter_type', 'date', 'sender',
            'attention_to', 'subject', 'category', 'priority',
            'assigned_department', 'archive_notes',
        ]
        widgets = {
            'archive_notes': forms.Textarea(attrs={
                'rows': 3,
                'class': 'form-control',
                'placeholder': 'e.g. Cabinet A, Shelf 2, Box 15, Folder 1998 — Original paper letter with seal',
            }),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, user=user, **kwargs)
        # Remove fields not needed for archive
        for field_name in ['recipient', 'assigned_person', 'status', 'related_letter', 'due_date', 'ethiopian_due_date']:
            if field_name in self.fields:
                del self.fields[field_name]

        # Direction is fixed
        if 'direction' in self.fields:
            self.fields['direction'].initial = Letter.INCOMING
            self.fields['direction'].widget = forms.HiddenInput()

        # Letter type defaults to HARDCOPY for paper archives
        if 'letter_type' in self.fields:
            self.fields['letter_type'].initial = 'HARDCOPY'

        # Reference is optional for paper archive
        if 'reference_no' in self.fields:
            self.fields['reference_no'].required = False
            self.fields['reference_no'].help_text = 'Original reference number from the physical paper letter (leave blank to auto-generate)'
            if 'readonly' in self.fields['reference_no'].widget.attrs:
                del self.fields['reference_no'].widget.attrs['readonly']

        # Sender required
        if 'sender' in self.fields:
            self.fields['sender'].required = True

        # Archive notes label
        if 'archive_notes' in self.fields:
            self.fields['archive_notes'].label = 'Physical Location & Notes'


class OldArchiveOutgoingForm(BaseOldArchiveForm):
    """Simplified form for registering old outgoing paper letters into the archive."""

    class Meta:
        model = Letter
        fields = [
            'reference_no', 'direction', 'letter_type', 'date', 'recipient',
            'attention_to', 'subject', 'category', 'priority',
            'assigned_department', 'archive_notes',
        ]
        widgets = {
            'archive_notes': forms.Textarea(attrs={
                'rows': 3,
                'class': 'form-control',
                'placeholder': 'e.g. Cabinet B, Shelf 1, Outgoing Binder 1999 — Original copy with stamp',
            }),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, user=user, **kwargs)
        # Remove fields not needed for archive
        for field_name in ['sender', 'assigned_person', 'status', 'related_letter', 'due_date', 'ethiopian_due_date']:
            if field_name in self.fields:
                del self.fields[field_name]

        # Direction is fixed
        if 'direction' in self.fields:
            self.fields['direction'].initial = Letter.OUTGOING
            self.fields['direction'].widget = forms.HiddenInput()

        # Letter type defaults to HARDCOPY for paper archives
        if 'letter_type' in self.fields:
            self.fields['letter_type'].initial = 'HARDCOPY'

        # Reference is optional
        if 'reference_no' in self.fields:
            self.fields['reference_no'].required = False
            self.fields['reference_no'].help_text = 'Original reference number from the physical paper letter (leave blank to auto-generate)'
            if 'readonly' in self.fields['reference_no'].widget.attrs:
                del self.fields['reference_no'].widget.attrs['readonly']

        # Recipient required
        if 'recipient' in self.fields:
            self.fields['recipient'].required = True

        # Archive notes label
        if 'archive_notes' in self.fields:
            self.fields['archive_notes'].label = 'Physical Location & Notes'


class OldArchiveExcelImportForm(forms.Form):
    """Form for uploading an Excel spreadsheet to bulk-import historical paper letters."""

    excel_file = forms.FileField(
        label='Excel Spreadsheet (.xlsx, .xls)',
        help_text='Upload the spreadsheet containing Ref. No., Organizations, Subject, Date',
        widget=forms.ClearableFileInput(attrs={'class': 'form-control', 'accept': '.xlsx,.xls'}),
    )
    date_mode = forms.ChoiceField(
        choices=[
            ('AUTO', 'Auto-Detect (Smart Detection)'),
            ('GREGORIAN', 'Gregorian Calendar (G.C.)'),
            ('ETHIOPIAN', 'Ethiopian Calendar (E.C. / ዓ.ም.)'),
        ],
        initial='AUTO',
        label='Date Format in Spreadsheet',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    assigned_department = forms.ModelChoiceField(
        queryset=Department.objects.all(),
        required=False,
        empty_label='— Auto from file or none —',
        label='Default Department (Optional)',
        help_text='Applied if the row does not specify a department',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    category = forms.ModelChoiceField(
        queryset=Category.objects.all(),
        required=False,
        empty_label='— Auto from file or none —',
        label='Default Category (Optional)',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    archive_notes = forms.CharField(
        required=False,
        label='Default Physical Location & Notes (Optional)',
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'e.g. Batch Import: Cabinet A, Shelf 2',
        }),
    )





class UserChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return obj.get_full_name() or obj.username


class UserMultipleChoiceField(forms.ModelMultipleChoiceField):
    def label_from_instance(self, obj):
        return obj.get_full_name() or obj.username


class ForwardLetterForm(forms.Form):
    """
    Forward an incoming letter to another department and/or person, and/or
    send copies (CC). Leaving both "forward to" fields empty only sends copies.
    """
    to_department = forms.ModelChoiceField(
        queryset=Department.objects.all(), required=False,
        label='Forward to department', empty_label='— Keep current department —',
    )
    to_person = UserChoiceField(
        queryset=User.objects.none(), required=False,
        label='Forward to person', empty_label='— No specific person —',
    )
    cc_departments = forms.ModelMultipleChoiceField(
        queryset=Department.objects.all(), required=False,
        label='CC departments (copy, read-only)',
        widget=forms.SelectMultiple(attrs={'size': 4}),
    )
    cc_users = UserMultipleChoiceField(
        queryset=User.objects.none(), required=False,
        label='CC people (copy, read-only)',
        widget=forms.SelectMultiple(attrs={'size': 4}),
    )
    note = forms.CharField(
        label='Note / instruction',
        widget=forms.Textarea(attrs={'rows': 3, 'placeholder': 'e.g. Please review the pricing and reply by Friday.'}),
        max_length=2000,
    )
    due_date = forms.DateField(
        required=False, label='New due date (optional)',
        widget=forms.DateInput(attrs={'type': 'date'}),
    )

    def __init__(self, *args, letter=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.letter = letter
        active_users = User.objects.filter(is_active=True).order_by('first_name', 'last_name', 'username')
        self.fields['to_person'].queryset = active_users
        self.fields['cc_users'].queryset = active_users
        for name, field in self.fields.items():
            css = 'form-select' if isinstance(field.widget, (forms.Select, forms.SelectMultiple)) else 'form-control'
            field.widget.attrs.setdefault('class', css)

    def clean(self):
        cleaned = super().clean()
        to_dept = cleaned.get('to_department')
        to_person = cleaned.get('to_person')
        cc_depts = cleaned.get('cc_departments')
        cc_users = cleaned.get('cc_users')
        letter = self.letter

        if not (to_dept or to_person or cc_depts or cc_users):
            raise forms.ValidationError(
                'Choose a department or person to forward to, or at least one CC recipient.'
            )

        if letter is not None and (to_dept or to_person):
            new_dept = to_dept or letter.assigned_department
            # Department-only forward hands it to the department; no person yet
            new_person = to_person if to_person else (letter.assigned_person if not to_dept else None)
            if new_dept == letter.assigned_department and new_person == letter.assigned_person:
                raise forms.ValidationError(
                    'The letter is already with this department and person. '
                    'Choose someone else, or use CC to send a copy.'
                )
        return cleaned


class AttachmentReminderSettingsForm(forms.ModelForm):
    """Admin dashboard settings for the daily missing-attachment reminder."""
    attachment_reminder_hour = forms.TypedChoiceField(
        label='Send at', coerce=int,
        choices=[(h, f'{h:02d}:00') for h in range(24)],
        widget=forms.Select(attrs={'class': 'form-select form-select-sm'}),
    )
    attachment_reminder_grace_days = forms.IntegerField(
        label='Start after (days)', min_value=1, max_value=30,
        widget=forms.NumberInput(attrs={'class': 'form-control form-control-sm', 'min': 1, 'max': 30}),
    )

    class Meta:
        model = SystemSetting
        fields = [
            'attachment_reminders_enabled', 'attachment_reminder_hour',
            'attachment_reminder_grace_days', 'attachment_reminder_telegram',
            'attachment_reminder_sms', 'attachment_reminder_email',
        ]
        labels = {
            'attachment_reminders_enabled': 'Send daily reminders',
            'attachment_reminder_telegram': 'Telegram',
            'attachment_reminder_sms': 'SMS',
            'attachment_reminder_email': 'Email',
        }
        widgets = {
            name: forms.CheckboxInput(attrs={'class': 'form-check-input', 'role': 'switch'})
            for name in ('attachment_reminders_enabled', 'attachment_reminder_telegram',
                         'attachment_reminder_sms', 'attachment_reminder_email')
        }


def _switch(name):
    return forms.CheckboxInput(attrs={'class': 'form-check-input', 'role': 'switch'})


_HOUR_CHOICES = [(h, f'{h:02d}:00') for h in range(24)]


class DueReminderSettingsForm(forms.ModelForm):
    """Admin dashboard settings for the daily overdue / due-soon reminder."""
    due_reminder_hour = forms.TypedChoiceField(
        label='Send at', coerce=int, choices=_HOUR_CHOICES,
        widget=forms.Select(attrs={'class': 'form-select form-select-sm'}),
    )
    due_reminder_days_before = forms.IntegerField(
        label='Remind before due date (days)', min_value=0, max_value=14,
        widget=forms.NumberInput(attrs={'class': 'form-control form-control-sm', 'min': 0, 'max': 14}),
    )

    class Meta:
        model = SystemSetting
        fields = ['due_reminders_enabled', 'due_reminder_hour', 'due_reminder_days_before',
                  'due_reminder_telegram', 'due_reminder_sms', 'due_reminder_email']
        labels = {'due_reminders_enabled': 'Send daily due-date reminders', 'due_reminder_telegram': 'Telegram',
                  'due_reminder_sms': 'SMS', 'due_reminder_email': 'Email'}
        widgets = {n: _switch(n) for n in ('due_reminders_enabled', 'due_reminder_telegram',
                                            'due_reminder_sms', 'due_reminder_email')}


class WeeklySummarySettingsForm(forms.ModelForm):
    """Admin dashboard settings for the weekly summary sent to admins."""
    weekly_summary_weekday = forms.TypedChoiceField(
        label='Day', coerce=int, choices=SystemSetting.WEEKDAY_CHOICES,
        widget=forms.Select(attrs={'class': 'form-select form-select-sm'}),
    )
    weekly_summary_hour = forms.TypedChoiceField(
        label='Send at', coerce=int, choices=_HOUR_CHOICES,
        widget=forms.Select(attrs={'class': 'form-select form-select-sm'}),
    )

    class Meta:
        model = SystemSetting
        fields = ['weekly_summary_enabled', 'weekly_summary_weekday', 'weekly_summary_hour',
                  'weekly_summary_telegram', 'weekly_summary_email']
        labels = {'weekly_summary_enabled': 'Send the weekly summary to admins',
                  'weekly_summary_telegram': 'Telegram', 'weekly_summary_email': 'Email'}
        widgets = {n: _switch(n) for n in ('weekly_summary_enabled', 'weekly_summary_telegram',
                                            'weekly_summary_email')}
