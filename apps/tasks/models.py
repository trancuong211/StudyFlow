from datetime import timedelta

from django.db import models
from django.core.validators import MinValueValidator, MaxValueValidator
from django.conf import settings
from django.utils import timezone
from apps.courses.models import Course

class Task(models.Model):
    """
    Quản lý công việc, bài tập, kỳ thi và deadline của sinh viên.
    Trọng tâm chứa dữ liệu ưu tiên và thời lượng ước tính để thuật toán lập lịch sử dụng.
    """
    class Priority(models.IntegerChoices):
        LOW = 1, 'Thấp'
        MEDIUM = 2, 'Trung bình'
        HIGH = 3, 'Cao'
        URGENT = 4, 'Khẩn cấp'

    class Status(models.TextChoices):
        TODO = 'TODO', 'Cần làm'
        IN_PROGRESS = 'IN_PROGRESS', 'Đang làm'
        COMPLETED = 'COMPLETED', 'Đã hoàn thành'

    class Difficulty(models.IntegerChoices):
        EASY = 1, 'Dễ'
        MEDIUM = 2, 'Trung bình'
        HARD = 3, 'Khó / Nặng não'

    class Recurrence(models.TextChoices):
        NONE = 'NONE', 'Không lặp'
        DAILY = 'DAILY', 'Hằng ngày'
        WEEKLY = 'WEEKLY', 'Hằng tuần'
        MONTHLY = 'MONTHLY', 'Hằng tháng'

    RECURRENCE_DAYS = {'DAILY': 1, 'WEEKLY': 7, 'MONTHLY': 30}

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='tasks',
        verbose_name='Người dùng'
    )
    course = models.ForeignKey(
        Course,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='tasks',
        verbose_name='Môn học'
    )
    title = models.CharField('Tiêu đề công việc', max_length=200)
    description = models.TextField('Chi tiết công việc', blank=True)
    priority = models.IntegerField('Độ ưu tiên', choices=Priority.choices, default=Priority.MEDIUM)
    estimated_duration = models.PositiveIntegerField(
        'Thời lượng ước tính (phút)', default=60, validators=[MinValueValidator(1), MaxValueValidator(100000)], help_text='Ước tính số phút cần để hoàn thành'
    )
    deadline = models.DateTimeField('Thời hạn (Deadline)')
    status = models.CharField('Trạng thái', max_length=20, choices=Status.choices, default=Status.TODO)
    difficulty = models.IntegerField('Độ khó', choices=Difficulty.choices, default=Difficulty.MEDIUM)
    recurrence = models.CharField(
        'Lặp lại', max_length=10, choices=Recurrence.choices, default=Recurrence.NONE
    )
    recurrence_until = models.DateField('Lặp đến ngày', null=True, blank=True)
    reminder_lead_minutes = models.PositiveIntegerField(
        'Nhắc trước deadline (phút)',
        null=True,
        blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(60 * 24 * 7)],
        help_text='Để trống để dùng nhắc mặc định 24 giờ / 1 giờ / 30 phút.',
    )

    # Tracking fields
    is_scheduled = models.BooleanField('Đã xếp vào lịch', default=False)
    completed_at = models.DateTimeField('Thời điểm hoàn thành', null=True, blank=True)
    created_at = models.DateTimeField('Ngày tạo', auto_now_add=True)
    updated_at = models.DateTimeField('Ngày cập nhật', auto_now=True)

    class Meta:
        verbose_name = 'Công việc / Deadline'
        verbose_name_plural = 'Danh sách công việc & Deadline'
        ordering = ['deadline', '-priority']

    def __str__(self):
        return f"[{self.get_priority_display()}] {self.title}"

    @property
    def is_overdue(self):
        return self.status != self.Status.COMPLETED and self.deadline < timezone.now()

    @property
    def progress_percent(self):
        subtasks = list(self.subtasks.all())
        if subtasks:
            return round(sum(1 for item in subtasks if item.is_done) * 100 / len(subtasks))
        if self.status == self.Status.COMPLETED:
            return 100
        if self.status == self.Status.IN_PROGRESS:
            return 50
        return 0

    def mark_completed(self):
        recurrence = self.recurrence
        self.status = self.Status.COMPLETED
        self.completed_at = timezone.now()
        self.save()
        if recurrence != self.Recurrence.NONE:
            self._spawn_next_occurrence(recurrence)

    def _spawn_next_occurrence(self, recurrence):
        days = self.RECURRENCE_DAYS.get(recurrence)
        if not days:
            return None
        next_deadline = self.deadline + timedelta(days=days)
        if self.recurrence_until and next_deadline.date() > self.recurrence_until:
            type(self).objects.filter(pk=self.pk).update(recurrence=self.Recurrence.NONE)
            self.recurrence = self.Recurrence.NONE
            return None
        next_task = type(self).objects.create(
            user=self.user,
            course=self.course,
            title=self.title,
            description=self.description,
            priority=self.priority,
            estimated_duration=self.estimated_duration,
            deadline=next_deadline,
            status=self.Status.TODO,
            difficulty=self.difficulty,
            recurrence=recurrence,
            recurrence_until=self.recurrence_until,
            reminder_lead_minutes=self.reminder_lead_minutes,
        )
        type(self).objects.filter(pk=self.pk).update(recurrence=self.Recurrence.NONE)
        self.recurrence = self.Recurrence.NONE
        return next_task

    def save(self, *args, **kwargs):
        """Đồng bộ completed_at theo trạng thái: COMPLETED -> có timestamp, ngược lại -> None."""
        if self.status == self.Status.COMPLETED:
            if not self.completed_at:
                self.completed_at = timezone.now()
        else:
            self.completed_at = None
        super().save(*args, **kwargs)
        if self.status == self.Status.COMPLETED:
            self.schedule_blocks.filter(start_time__gte=timezone.now()).delete()
            type(self).objects.filter(pk=self.pk).update(is_scheduled=False)
            self.is_scheduled = False


class Subtask(models.Model):
    task = models.ForeignKey(
        Task,
        on_delete=models.CASCADE,
        related_name='subtasks',
        verbose_name='Công việc',
    )
    title = models.CharField('Việc con', max_length=200)
    is_done = models.BooleanField('Đã xong', default=False)
    order = models.PositiveSmallIntegerField('Thứ tự', default=0)
    created_at = models.DateTimeField('Ngày tạo', auto_now_add=True)

    class Meta:
        verbose_name = 'Việc con'
        verbose_name_plural = 'Danh sách việc con'
        ordering = ['order', 'id']

    def __str__(self):
        return self.title
