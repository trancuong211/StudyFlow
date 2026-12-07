from django.db import models
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, MaxValueValidator
from apps.tasks.models import Task


class StudyLog(models.Model):
    """Thời gian học ghi tay, dùng khi người dùng không chạy Pomodoro."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='study_logs',
        verbose_name='Người dùng',
    )
    task = models.ForeignKey(
        Task,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='study_logs',
        verbose_name='Công việc',
    )
    course = models.ForeignKey(
        'courses.Course',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='study_logs',
        verbose_name='Môn học',
    )
    minutes = models.PositiveIntegerField(
        'Số phút đã học',
        validators=[MinValueValidator(1), MaxValueValidator(24 * 60)],
    )
    studied_on = models.DateField('Ngày học')
    note = models.CharField('Ghi chú', max_length=255, blank=True)
    created_at = models.DateTimeField('Ngày tạo', auto_now_add=True)

    class Meta:
        verbose_name = 'Giờ học ghi tay'
        verbose_name_plural = 'Danh sách giờ học ghi tay'
        ordering = ['-studied_on', '-created_at']

    def __str__(self):
        return f'{self.studied_on} – {self.minutes} phút'

    def clean(self):
        if self.task and self.task.user_id != self.user_id:
            raise ValidationError('Công việc không thuộc tài khoản của bạn.')
        if self.course and self.course.user_id != self.user_id:
            raise ValidationError('Môn học không thuộc tài khoản của bạn.')


class PomodoroSession(models.Model):
    """
    Ghi nhận phiên tập trung Pomodoro của người dùng, liên kết với task đang học.
    """
    class SessionType(models.TextChoices):
        WORK = 'WORK', 'Làm việc / Học tập (25m)'
        SHORT_BREAK = 'SHORT_BREAK', 'Nghỉ ngắn (5m)'
        LONG_BREAK = 'LONG_BREAK', 'Nghỉ dài (15m)'

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='pomodoro_sessions',
        verbose_name='Người dùng'
    )
    task = models.ForeignKey(
        Task,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='pomodoro_sessions',
        verbose_name='Công việc thực hiện'
    )
    session_type = models.CharField(
        'Loại phiên',
        max_length=20,
        choices=SessionType.choices,
        default=SessionType.WORK
    )
    duration_minutes = models.PositiveIntegerField('Thời lượng (phút)', default=25)
    start_time = models.DateTimeField('Bắt đầu')
    end_time = models.DateTimeField('Kết thúc', null=True, blank=True)
    completed = models.BooleanField('Hoàn thành trọn vẹn', default=True)
    notes = models.CharField('Ghi chú phiên', max_length=255, blank=True)
    created_at = models.DateTimeField('Ngày tạo', auto_now_add=True)
    target_minutes = models.PositiveSmallIntegerField(default=25)
    elapsed_seconds = models.PositiveIntegerField(default=0)
    running_since = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=False)

    class Meta:
        verbose_name = 'Phiên Pomodoro'
        verbose_name_plural = 'Danh sách phiên Pomodoro'
        ordering = ['-start_time']
        constraints = [models.UniqueConstraint(fields=['user'], condition=models.Q(is_active=True), name='one_active_pomodoro_per_user')]

    def __str__(self):
        return f"{self.user.username} - {self.get_session_type_display()} ({self.duration_minutes}m)"
