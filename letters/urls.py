from django.urls import path
from . import views
from . import api
from . import api_key_views

app_name = 'letters'

urlpatterns = [
    # Dashboard (homepage)
    path('', views.DashboardView.as_view(), name='dashboard'),

    # Letters CRUD
    path('letters/', views.LetterListView.as_view(), name='letter_list'),
    path('letters/outgoing/', views.OutgoingLetterListView.as_view(), name='outgoing_letter_list'),
    path('letters/incoming/', views.IncomingLetterListView.as_view(), name='incoming_letter_list'),
    path('letters/create/', views.LetterCreateView.as_view(), name='letter_create'),
    path('letters/create/incoming/', views.IncomingLetterCreateView.as_view(), name='incoming_letter_create'),
    path('letters/create/outgoing/', views.OutgoingLetterCreateView.as_view(), name='outgoing_letter_create'),
    path('letters/write/', views.LetterWriteView.as_view(), name='letter_write'),
    path('letters/<int:pk>/write/', views.LetterWriteEditView.as_view(), name='letter_write_edit'),
    path('letters/<int:pk>/', views.LetterDetailView.as_view(), name='letter_detail'),
    path('letters/<int:pk>/edit/', views.LetterUpdateView.as_view(), name='letter_edit'),
    path('letters/<int:pk>/delete/', views.LetterDeleteView.as_view(), name='letter_delete'),
    path('letters/<int:pk>/cancel/', views.LetterCancelView.as_view(), name='letter_cancel'),
    path('letters/<int:pk>/restore/', views.LetterRestoreView.as_view(), name='letter_restore'),
    path('letters/<int:pk>/letter-pdf/', views.LetterPdfView.as_view(), name='letter_pdf'),
    path('letters/<int:pk>/letter-pdf/attach/', views.LetterPdfAttachView.as_view(), name='letter_pdf_attach'),
    path('letters/letter-pdf/preview/', views.LetterDraftPdfPreviewView.as_view(), name='letter_pdf_preview'),
    path('letters/bulk-action/', views.BulkActionView.as_view(), name='bulk_action'),
    
    # Letter search & OCR API
    path('api/letters/search/', views.LetterSearchView.as_view(), name='letter_search'),
    path('api/letters/related-search/', views.LetterSearchView.as_view(), name='related_letter_search'),
    path('api/letters/ocr-extract/', views.OcrExtractView.as_view(), name='ocr_extract'),

    # Old Archive
    path('archive/incoming/', views.OldArchiveIncomingListView.as_view(), name='old_archive_incoming_list'),
    path('archive/outgoing/', views.OldArchiveOutgoingListView.as_view(), name='old_archive_outgoing_list'),
    path('archive/incoming/create/', views.OldArchiveIncomingCreateView.as_view(), name='old_archive_incoming_create'),
    path('archive/outgoing/create/', views.OldArchiveOutgoingCreateView.as_view(), name='old_archive_outgoing_create'),
    path('archive/incoming/import/', views.OldArchiveImportView.as_view(direction='INCOMING'), name='old_archive_incoming_import'),
    path('archive/outgoing/import/', views.OldArchiveImportView.as_view(direction='OUTGOING'), name='old_archive_outgoing_import'),
    path('archive/template/download/', views.OldArchiveTemplateDownloadView.as_view(), name='old_archive_template_download'),
    
    # Saved searches
    path('letters/search/save/', views.SaveSearchView.as_view(), name='save_search'),
    path('letters/search/<int:pk>/delete/', views.DeleteSearchView.as_view(), name='delete_search'),

    # Action log & attachments
    path('letters/<int:pk>/action/', views.AddActionView.as_view(), name='add_action'),
    path('letters/<int:pk>/forward/', views.ForwardLetterView.as_view(), name='letter_forward'),
    path('letters/<int:pk>/attach/', views.AddAttachmentView.as_view(), name='add_attachment'),
    path('letters/<int:letter_pk>/attachments/<int:attachment_pk>/delete/', views.AttachmentDeleteView.as_view(), name='delete_attachment'),
    path('letters/attachments/<int:pk>/track/', views.TrackAttachmentView.as_view(), name='track_attachment'),
    path('letters/attachments/<int:pk>/viewers/', views.AttachmentViewersListView.as_view(), name='attachment_viewers'),
    path('letters/<int:pk>/actions/export/', views.ExportActionsView.as_view(), name='export_actions'),
    
    # Short URL for file sharing
    path('share/<str:short_code>/', views.ShortUrlRedirectView.as_view(), name='short_url_redirect'),

    # Short URL for letter sharing
    path('l/<str:short_code>/', views.LetterShortUrlRedirectView.as_view(), name='letter_short_url_redirect'),

    # Overdue
    path('letters/overdue/', views.OverdueLettersView.as_view(), name='overdue_letters'),

    # Reports
    path('reports/', views.ReportsView.as_view(), name='reports'),
    path('reports/data/', views.ReportsDataView.as_view(), name='reports_data'),

    # Admin settings panel
    path('admin-dashboard/', views.AdminDashboardView.as_view(), name='admin_dashboard'),
    path('admin-dashboard/settings/toggle-ai/', views.AdminToggleAISettingView.as_view(), name='admin_toggle_ai'),
    path('admin-dashboard/settings/attachment-reminders/', views.AdminAttachmentReminderSettingsView.as_view(), name='admin_attachment_reminders'),
    path('admin-dashboard/settings/schedule/<str:kind>/', views.AdminScheduleSettingsView.as_view(), name='admin_schedule_settings'),
    path('admin-dashboard/settings/schedule/<str:kind>/send/', views.AdminSendScheduledNowView.as_view(), name='admin_send_scheduled_now'),
    path('admin-dashboard/settings/test-email/', views.AdminSendTestEmailView.as_view(), name='admin_send_test_email'),
    path('admin-dashboard/settings/attachment-reminders/send/', views.AdminSendAttachmentRemindersView.as_view(), name='admin_send_attachment_reminders'),

    # Admin department CRUD
    path('admin-dashboard/departments/', views.DepartmentListView.as_view(), name='admin_department_list'),
    path('admin-dashboard/departments/create/', views.DepartmentCreateView.as_view(), name='admin_department_create'),
    path('admin-dashboard/departments/<int:pk>/edit/', views.DepartmentUpdateView.as_view(), name='admin_department_edit'),
    path('admin-dashboard/departments/<int:pk>/delete/', views.DepartmentDeleteView.as_view(), name='admin_department_delete'),

    # Admin category CRUD
    path('admin-dashboard/categories/', views.CategoryListView.as_view(), name='admin_category_list'),
    path('admin-dashboard/categories/create/', views.CategoryCreateView.as_view(), name='admin_category_create'),
    path('admin-dashboard/categories/<int:pk>/edit/', views.CategoryUpdateView.as_view(), name='admin_category_edit'),
    path('admin-dashboard/categories/<int:pk>/delete/', views.CategoryDeleteView.as_view(), name='admin_category_delete'),

    # Admin staff CRUD
    path('admin-dashboard/staff/', views.StaffListView.as_view(), name='admin_staff_list'),
    path('admin-dashboard/staff/create/', views.StaffCreateView.as_view(), name='admin_staff_create'),
    path('admin-dashboard/staff/<int:pk>/edit/', views.StaffUpdateView.as_view(), name='admin_staff_edit'),
    path('admin-dashboard/staff/<int:pk>/delete/', views.StaffDeleteView.as_view(), name='admin_staff_delete'),

    # Super Admin Custom SMS Broadcast
    path('admin-dashboard/custom-sms/', views.CustomSMSView.as_view(), name='custom_sms'),
    path('admin-dashboard/custom-sms/log/<int:pk>/', views.CustomSMSLogDetailView.as_view(), name='custom_sms_log_detail'),
    path('admin-dashboard/api-keys/', api_key_views.ApiKeyListView.as_view(), name='admin_api_keys'),
    path('admin-dashboard/letterheads/', views.LetterheadListView.as_view(), name='admin_letterheads'),
    path('admin-dashboard/letterheads/<int:pk>/edit/', views.LetterheadUpdateView.as_view(), name='admin_letterhead_edit'),
    path('admin-dashboard/letterheads/<int:pk>/delete/', views.LetterheadDeleteView.as_view(), name='admin_letterhead_delete'),
    path('admin-dashboard/letterheads/<int:pk>/sample/', views.LetterheadSampleView.as_view(), name='admin_letterhead_sample'),
    path('admin-dashboard/stamps-signatures/', views.LetterMarkListView.as_view(), name='admin_letter_marks'),
    path('admin-dashboard/stamps-signatures/<int:pk>/edit/', views.LetterMarkUpdateView.as_view(), name='admin_letter_mark_edit'),
    path('admin-dashboard/stamps-signatures/<int:pk>/delete/', views.LetterMarkDeleteView.as_view(), name='admin_letter_mark_delete'),
    path('admin-dashboard/api-keys/<int:pk>/<str:action>/', api_key_views.ApiKeyActionView.as_view(), name='admin_api_key_action'),
    path('admin-dashboard/custom-notification/', views.CustomNotificationView.as_view(), name='custom_notification'),
    path('admin-dashboard/custom-notification/log/<int:pk>/', views.CustomNotificationLogDetailView.as_view(), name='custom_notification_log_detail'),

    # User profile
    path('profile/', views.UserProfileView.as_view(), name='user_profile'),

    # Notifications
    path('notifications/', views.NotificationListView.as_view(), name='notification_list'),
    path('notifications/<int:pk>/', views.NotificationDetailView.as_view(), name='notification_detail'),
    path('notifications/<int:pk>/mark-read/', views.MarkAsReadView.as_view(), name='mark_notification_read'),
    path('notifications/<int:pk>/delete/', views.NotificationDeleteView.as_view(), name='notification_delete'),
    path('notifications/mark-all-read/', views.MarkAllAsReadView.as_view(), name='mark_all_notifications_read'),
    path('notifications/<int:pk>/open/', views.NotificationOpenView.as_view(), name='notification_open'),
    path('notifications/bulk/', views.NotificationBulkView.as_view(), name='notification_bulk'),
    path('api/notifications/', views.NotificationAPIView.as_view(), name='notification_api'),
    
    # Push Notifications
    path('push/subscribe/', views.PushSubscriptionView.as_view(), name='push_subscribe'),
    path('push/unsubscribe/', views.PushUnsubscribeView.as_view(), name='push_unsubscribe'),
    
    # Telegram Notifications
    path('profile/telegram-settings/', views.TelegramSettingsView.as_view(), name='telegram_settings'),
    path('profile/test-telegram/', views.TestTelegramView.as_view(), name='test_telegram'),
    path('profile/generate-telegram-code/', views.GenerateTelegramCodeView.as_view(), name='generate_telegram_code'),
    path('profile/disconnect-telegram/', views.DisconnectTelegramView.as_view(), name='disconnect_telegram'),
    path('telegram/webhook/', views.TelegramWebhookView.as_view(), name='telegram_webhook'),

    # SMS Notifications (AfroMessage)
    path('profile/sms-settings/', views.SmsSettingsView.as_view(), name='sms_settings'),
    path('profile/test-sms/', views.TestSmsView.as_view(), name='test_sms'),
    path('profile/disconnect-sms/', views.DisconnectSmsView.as_view(), name='disconnect_sms'),

    # AI Platform Assistant
    path('ai-assistant/', views.AIAssistantPageView.as_view(), name='ai_assistant_page'),
    path('api/ai-assistant/chat/', views.AIAssistantChatView.as_view(), name='ai_assistant_chat'),
    path('api/ai-assistant/status/', views.AIAssistantStatusView.as_view(), name='ai_assistant_status'),

    # Calendar conversion API
    path('api/calendar/convert/', views.CalendarConvertAPIView.as_view(), name='calendar_convert'),

    # API for other company apps (API key auth)
    path('api/v1/people/', api.department_people, name='api_v1_people'),
    path('api/v1/options/', api.letter_options, name='api_v1_options'),
    path('api/v1/letters/outgoing/', api.create_outgoing_letter, name='api_v1_outgoing_letter'),
    path('api/v1/letters/<int:letter_id>/attachments/', api.attach_letter_pdf, name='api_v1_letter_attachment'),
]


