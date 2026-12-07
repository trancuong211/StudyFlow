from django.contrib import admin
from .models import PomodoroSession, StudyLog

@admin.register(PomodoroSession)
class PomodoroSessionAdmin(admin.ModelAdmin):
    list_display = ('user', 'task', 'session_type', 'duration_minutes', 'completed', 'start_time')
    list_filter = ('session_type', 'completed', 'start_time')


@admin.register(StudyLog)
class StudyLogAdmin(admin.ModelAdmin):
    list_display = ('user', 'task', 'course', 'minutes', 'studied_on')
    list_filter = ('studied_on',)
    search_fields = ('note', 'task__title', 'course__name')
