from datetime import timedelta

from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, MaxValueValidator
from django.db import models
from django.utils import timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

class User(AbstractUser):
    """
    Custom User Model cho StudyFlow.
    Đăng nhập bằng username hoặc email, hỗ trợ cấu hình múi giờ và mục tiêu học tập.
    """
    email = models.EmailField('Địa chỉ Email', unique=True)
    full_name = models.CharField('Họ và tên', max_length=150, blank=True)
    timezone = models.CharField('Múi giờ', max_length=64, default='Asia/Ho_Chi_Minh')
    daily_study_goal_hours = models.PositiveSmallIntegerField(
        'Mục tiêu học mỗi ngày (giờ)', default=4, validators=[MinValueValidator(1), MaxValueValidator(12)]
    )
    is_google_connected = models.BooleanField('Đã kết nối Google Calendar', default=False)
    study_start_hour = models.PositiveSmallIntegerField('Giờ bắt đầu học', default=8, validators=[MaxValueValidator(22)])
    study_end_hour = models.PositiveSmallIntegerField('Giờ kết thúc học', default=22, validators=[MinValueValidator(1), MaxValueValidator(23)])
    schedule_window_days = models.PositiveSmallIntegerField(
        'Số ngày lập lịch mỗi lần', default=7, validators=[MinValueValidator(1), MaxValueValidator(31)]
    )
    study_block_minutes = models.PositiveSmallIntegerField(
        'Độ dài tối đa một khối học (phút)', default=120,
        validators=[MinValueValidator(15), MaxValueValidator(240)]
    )
    break_minutes = models.PositiveSmallIntegerField(
        'Nghỉ giữa các khối (phút)', default=15, validators=[MaxValueValidator(60)]
    )
    auto_reschedule = models.BooleanField(
        'Tự động lập lại lịch khi dữ liệu nền thay đổi hoặc khung bị lỡ', default=True
    )
    email_reminders = models.BooleanField('Nhắc deadline qua email', default=True)
    two_factor_enabled = models.BooleanField('Bật xác thực 2 lớp', default=False)
    two_factor_secret = models.CharField(
        'Khoá TOTP', max_length=64, blank=True, default=''
    )
    created_at = models.DateTimeField('Ngày tạo', auto_now_add=True)
    updated_at = models.DateTimeField('Ngày cập nhật', auto_now=True)

    def __str__(self):
        return self.full_name or self.username or self.email

    def clean(self):
        super().clean()
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError) as err:
            raise ValidationError({'timezone': 'Múi giờ không hợp lệ.'}) from err
        if self.study_start_hour is not None and self.study_end_hour is not None and self.study_start_hour >= self.study_end_hour:
            raise ValidationError('Giờ kết thúc học phải sau giờ bắt đầu.')
        if (self.study_block_minutes is not None and self.break_minutes is not None
                and self.break_minutes >= self.study_block_minutes):
            raise ValidationError('Thời gian nghỉ phải ngắn hơn độ dài một khối học.')


class EmailVerification(models.Model):
    """Bản đăng ký tạm chờ xác nhận email; xoá khi xác nhận thành công."""

    CODE_TTL = timedelta(minutes=10)
    MAX_ATTEMPTS = 5
    RESEND_COOLDOWN = timedelta(seconds=60)

    email = models.EmailField('Email', db_index=True)
    code_hash = models.CharField('Mã xác nhận (đã hash)', max_length=128)
    pending_data = models.JSONField('Dữ liệu đăng ký tạm', default=dict)
    attempts = models.PositiveSmallIntegerField('Số lần nhập sai', default=0)
    last_sent_at = models.DateTimeField('Lần gửi gần nhất')
    expires_at = models.DateTimeField('Hết hạn')
    created_at = models.DateTimeField('Ngày tạo', auto_now_add=True)

    def __str__(self):
        return f'Xác nhận email {self.email}'

    def set_code(self, raw_code):
        self.code_hash = make_password(raw_code)

    def check_code(self, raw_code):
        return check_password(raw_code, self.code_hash)

    @property
    def is_expired(self):
        return timezone.now() >= self.expires_at

    @property
    def is_locked(self):
        return self.attempts >= self.MAX_ATTEMPTS

    def can_resend(self):
        return timezone.now() - self.last_sent_at >= self.RESEND_COOLDOWN
