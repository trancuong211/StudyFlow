from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q

from .availability import recurring_intervals
from .models import BusyPeriod, ScheduleBlock


class IcsImportForm(forms.Form):
    file = forms.FileField(
        label='Tệp .ics',
        help_text='Chỉ nhập các sự kiện đơn (không có lặp phức tạp) làm lịch bận.',
    )

    def clean_file(self):
        upload = self.cleaned_data['file']
        if upload.size > 2 * 1024 * 1024:
            raise ValidationError('Tệp ICS tối đa 2 MB.')
        if not upload.name.lower().endswith('.ics'):
            raise ValidationError('Hãy chọn tệp có đuôi .ics.')
        return upload


class BusyPeriodForm(forms.ModelForm):
    WEEKDAY_CHOICES = [
        (0, 'Thứ 2'),
        (1, 'Thứ 3'),
        (2, 'Thứ 4'),
        (3, 'Thứ 5'),
        (4, 'Thứ 6'),
        (5, 'Thứ 7'),
        (6, 'Chủ nhật'),
    ]
    repeat_weekdays = forms.TypedMultipleChoiceField(
        label='Các thứ lặp',
        choices=WEEKDAY_CHOICES,
        coerce=int,
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text='Chỉ áp dụng khi bật lặp hằng tuần. Để trống = lặp đúng thứ của ngày bắt đầu.',
    )

    class Meta:
        model = BusyPeriod
        fields = [
            "title",
            "start_time",
            "end_time",
            "repeats_weekly",
            "repeat_weekdays",
            "repeat_until",
            "notes",
        ]
        widgets = {
            "start_time": forms.DateTimeInput(
                attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"
            ),
            "end_time": forms.DateTimeInput(
                attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"
            ),
            "repeat_until": forms.DateInput(attrs={"type": "date"}),
            "notes": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.user = user
        if not self.is_bound and self.instance.pk:
            self.initial["repeat_weekdays"] = self.instance.repeat_weekdays or []

    def clean(self):
        data = super().clean()
        if data.get("start_time") and data.get("end_time"):
            for field in (
                "start_time",
                "end_time",
                "repeats_weekly",
                "repeat_weekdays",
                "repeat_until",
            ):
                setattr(self.instance, field, data.get(field))
            if self.instance.end_time > self.instance.start_time:
                for block in ScheduleBlock.objects.filter(
                    user=self.instance.user, end_time__gt=self.instance.start_time
                ):
                    if recurring_intervals(
                        self.instance, block.start_time, block.end_time
                    ):
                        raise ValidationError(
                            f'Lịch bận trùng "{block.title}". Hãy chỉnh hoặc xóa khung học đó trước.'
                        )
        return data


class BlockForm(forms.ModelForm):
    class Meta:
        model = ScheduleBlock
        fields = ["title", "task", "start_time", "end_time", "notes", "is_locked"]
        widgets = {
            "start_time": forms.DateTimeInput(
                attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"
            ),
            "end_time": forms.DateTimeInput(
                attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"
            ),
            "notes": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, user, **kwargs):
        from apps.tasks.models import Task

        super().__init__(*args, **kwargs)
        self.instance.user = user
        queryset = Task.objects.filter(user=user)
        if self.instance.pk and self.instance.task_id:
            queryset = queryset.filter(
                Q(status__in=[Task.Status.TODO, Task.Status.IN_PROGRESS])
                | Q(pk=self.instance.task_id)
            )
        else:
            queryset = queryset.exclude(status=Task.Status.COMPLETED)
        self.fields["task"].queryset = queryset
        if not self.instance.pk:
            self.fields["is_locked"].initial = True
