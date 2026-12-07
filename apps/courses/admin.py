from django.contrib import admin
from .models import Course, Exam, Grade

@admin.register(Course)
class CourseAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'user', 'color', 'credits', 'is_active', 'created_at')
    list_filter = ('is_active', 'semester')
    search_fields = ('name', 'code', 'instructor')


@admin.register(Exam)
class ExamAdmin(admin.ModelAdmin):
    list_display = ('title', 'course', 'exam_type', 'exam_date', 'weight')
    list_filter = ('exam_type', 'exam_date')
    search_fields = ('title', 'course__name', 'location')


@admin.register(Grade)
class GradeAdmin(admin.ModelAdmin):
    list_display = ('component', 'course', 'score', 'weight')
    search_fields = ('component', 'course__name')
