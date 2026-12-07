from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.hashers import check_password

from .models import User


class StudyPreferencesMixin:
    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        if User.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError('Email đã được sử dụng.')
        return email

    def clean_timezone(self):
        value = self.cleaned_data['timezone']
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as err:
            raise forms.ValidationError(
                'Múi giờ không hợp lệ. Ví dụ: Asia/Ho_Chi_Minh.'
            ) from err
        return value

    def clean_daily_study_goal_hours(self):
        value = self.cleaned_data['daily_study_goal_hours']
        if not 1 <= value <= 12:
            raise forms.ValidationError('Mục tiêu học cần từ 1 đến 12 giờ/ngày.')
        return value


class CustomUserCreationForm(StudyPreferencesMixin, UserCreationForm):
    class Meta:
        model = User
        fields = ('username', 'email', 'full_name', 'timezone', 'daily_study_goal_hours')


class CustomUserChangeForm(StudyPreferencesMixin, forms.ModelForm):
    OPTIONAL_DEFAULTS = {
        'schedule_window_days': 7,
        'study_block_minutes': 120,
        'break_minutes': 15,
    }

    class Meta:
        model = User
        fields = ('username', 'email', 'full_name', 'timezone', 'daily_study_goal_hours',
                  'study_start_hour', 'study_end_hour', 'schedule_window_days',
                  'study_block_minutes', 'break_minutes', 'auto_reschedule', 'email_reminders')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.OPTIONAL_DEFAULTS:
            self.fields[field].required = False

    def clean(self):
        data = super().clean()
        for field, fallback in self.OPTIONAL_DEFAULTS.items():
            if data.get(field) in (None, ''):
                data[field] = getattr(self.instance, field, None) or fallback
        start, end = data.get('study_start_hour'), data.get('study_end_hour')
        if start is not None and end is not None and not 0 <= start < end <= 23:
            raise forms.ValidationError('Giờ học cần nằm trong 0–23 và giờ kết thúc phải sau giờ bắt đầu.')
        block, rest = data.get('study_block_minutes'), data.get('break_minutes')
        if block is not None and rest is not None and rest >= block:
            raise forms.ValidationError('Thời gian nghỉ phải ngắn hơn độ dài một khối học.')
        return data


class AccountDeleteForm(forms.Form):
    password = forms.CharField(
        label='Mật khẩu hiện tại',
        widget=forms.PasswordInput(attrs={'autocomplete': 'current-password'}),
    )
    confirm = forms.BooleanField(
        label='Tôi hiểu toàn bộ dữ liệu sẽ bị xoá vĩnh viễn và không thể khôi phục.'
    )

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def clean_password(self):
        password = self.cleaned_data['password']
        if not check_password(password, self.user.password):
            raise forms.ValidationError('Mật khẩu không đúng.')
        return password


class TwoFactorForm(forms.Form):
    code = forms.RegexField(
        label='Mã 6 số',
        regex=r'^\d{6}$',
        max_length=6,
        widget=forms.TextInput(attrs={'inputmode': 'numeric', 'autocomplete': 'one-time-code'}),
        error_messages={'invalid': 'Mã xác thực gồm đúng 6 chữ số.'},
    )


class EmailVerificationForm(forms.Form):
    code = forms.RegexField(
        label='Mã xác nhận',
        regex=r'^\d{6}$',
        max_length=6,
        error_messages={
            'invalid': 'Mã xác nhận phải gồm đúng 6 chữ số.',
            'required': 'Vui lòng nhập mã xác nhận.',
        },
        widget=forms.TextInput(attrs={
            'class': 'input',
            'inputmode': 'numeric',
            'autocomplete': 'one-time-code',
            'placeholder': 'Nhập mã 6 số',
            'maxlength': '6',
        }),
    )
