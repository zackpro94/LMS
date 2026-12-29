from django.contrib import admin, messages
from .models import (
    Department, ReferenceCounter, Letter, Attachment, ActionLog, Category, UserProfile, SavedSearch,
    SystemSetting, CustomSMSLog, LetterForward, CustomNotificationLog, ApiKey,
)


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'code')
    search_fields = ('name', 'code')
    ordering = ('name',)


# ---------------------------------------------------------------------------
# Inlines
# ---------------------------------------------------------------------------
class AttachmentInline(admin.TabularInline):
    model = Attachment
    extra = 0
    readonly_fields = ('uploaded_at',)


class LetterForwardInline(admin.TabularInline):
    model = LetterForward
    extra = 0
    fields = ('forwarded_at', 'forwarded_by', 'from_department', 'from_person',
              'to_department', 'to_person', 'note', 'due_date')
    readonly_fields = fields
    can_delete = False
    show_change_link = False


class ActionLogInline(admin.TabularInline):
    model = ActionLog
    extra = 0
    readonly_fields = ('action_date',)


# ---------------------------------------------------------------------------
# Model admins
# ---------------------------------------------------------------------------
@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'contact_person', 'email', 'phone')
    search_fields = ('name', 'code', 'contact_person')
    ordering = ('name',)
    filter_horizontal = ('users',)


@admin.register(ReferenceCounter)
class ReferenceCounterAdmin(admin.ModelAdmin):
    list_display = ('department', 'year', 'last_number')
    list_filter = ('year', 'department')


@admin.register(Letter)
class LetterAdmin(admin.ModelAdmin):
    list_display = (
        'reference_no', 'direction', 'subject', 'category',
        'priority', 'status', 'assigned_department',
        'assigned_person', 'date', 'due_date',
    )
    list_filter = (
        'direction', 'status', 'category', 'priority',
        'assigned_department', 'date',
    )
    search_fields = (
        'reference_no', 'subject', 'sender', 'recipient', 'remarks',
    )
    readonly_fields = ('reference_no', 'short_code', 'created_at', 'updated_at')
    date_hierarchy = 'date'
    inlines = [AttachmentInline, LetterForwardInline, ActionLogInline]
    filter_horizontal = ('cc_departments', 'cc_users')
    raw_id_fields = ('assigned_person', 'created_by', 'related_letter')


@admin.register(Attachment)
class AttachmentAdmin(admin.ModelAdmin):
    list_display = ('letter', 'filename', 'uploaded_by', 'uploaded_at', 'access_count', 'last_accessed', 'expires_at')
    list_filter = ('uploaded_at', 'expires_at')
    search_fields = ('file', 'letter__reference_no', 'custom_short_code', 'short_code')
    readonly_fields = ('uploaded_at', 'short_code', 'access_count', 'last_accessed')
    fieldsets = (
        (None, {
            'fields': ('letter', 'file', 'uploaded_by')
        }),
        ('Sharing Options', {
            'fields': ('custom_short_code', 'expires_at'),
            'description': 'Set custom short code or expiration date for shared links'
        }),
        ('Analytics', {
            'fields': ('short_code', 'access_count', 'last_accessed'),
            'classes': ('collapse',)
        }),
        ('Metadata', {
            'fields': ('uploaded_at',),
            'classes': ('collapse',)
        }),
    )


@admin.register(ActionLog)
class ActionLogAdmin(admin.ModelAdmin):
    list_display = ('letter', 'action', 'action_by', 'action_date')
    list_filter = ('action_date',)
    search_fields = ('action', 'notes', 'letter__reference_no')
    readonly_fields = ('action_date',)


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ('user', 'phone_number', 'sms_notifications', 'telegram_notifications', 'dark_mode', 'created_at')
    list_filter = ('sms_notifications', 'telegram_notifications', 'dark_mode', 'created_at')
    search_fields = ('user__username', 'user__email', 'phone_number')


@admin.register(SavedSearch)
class SavedSearchAdmin(admin.ModelAdmin):
    list_display = ('name', 'user', 'created_at')
    list_filter = ('created_at',)
    search_fields = ('name', 'user__username')


@admin.register(SystemSetting)
class SystemSettingAdmin(admin.ModelAdmin):
    list_display = ('__str__', 'ai_assistant_enabled', 'ai_ocr_enabled', 'updated_at', 'updated_by')
    readonly_fields = ('updated_at',)


@admin.register(CustomSMSLog)
class CustomSMSLogAdmin(admin.ModelAdmin):
    list_display = ('id', 'sender', 'target_type', 'total_recipients', 'success_count', 'failed_count', 'created_at')
    list_filter = ('target_type', 'created_at', 'sender')
    search_fields = ('message', 'sender__username')
    readonly_fields = ('sender', 'message', 'target_type', 'total_recipients', 'success_count', 'failed_count', 'delivery_details', 'created_at')


@admin.register(CustomNotificationLog)
class CustomNotificationLogAdmin(admin.ModelAdmin):
    list_display = ('title', 'sender', 'target_type', 'total_recipients', 'created_at')
    list_filter = ('created_at',)
    search_fields = ('title', 'message', 'sender__username')
    readonly_fields = ('sender', 'title', 'message', 'related_letter', 'channels', 'target_type',
                       'total_recipients', 'channel_counts', 'delivery_details', 'created_at')


@admin.register(ApiKey)
class ApiKeyAdmin(admin.ModelAdmin):
    list_display = ('name', 'department', 'acting_user', 'prefix', 'is_active', 'last_used_at')
    list_filter = ('is_active', 'department')
    fields = ('name', 'department', 'acting_user', 'is_active', 'prefix', 'created_at', 'last_used_at')
    readonly_fields = ('prefix', 'created_at', 'last_used_at')

    def save_model(self, request, obj, form, change):
        raw_key = obj.set_new_key() if not change else None
        super().save_model(request, obj, form, change)
        if raw_key:
            messages.warning(
                request,
                f'Copy this API key now. It will not be shown again: {raw_key}',
            )
