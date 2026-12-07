from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import EmailVerification, User

@admin.register(User)
class CustomUserAdmin(UserAdmin):
    list_display = ('username', 'email', 'full_name', 'timezone', 'is_staff')
    fieldsets = UserAdmin.fieldsets + (
        ('Thông tin StudyFlow', {
            'fields': ('full_name', 'timezone', 'daily_study_goal_hours', 'study_start_hour', 'study_end_hour',
                       'schedule_window_days', 'study_block_minutes', 'break_minutes', 'auto_reschedule',
                       'email_reminders', 'is_google_connected')
        }),
    )


@admin.register(EmailVerification)
class EmailVerificationAdmin(admin.ModelAdmin):
    list_display = ('email', 'attempts', 'last_sent_at', 'expires_at', 'created_at')
    readonly_fields = ('code_hash', 'pending_data', 'created_at')
    search_fields = ('email',)
