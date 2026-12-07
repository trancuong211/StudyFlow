from django import forms
from django.utils import timezone

from apps.courses.models import Course
from apps.tasks.models import Task

from .models import StudyLog


class StudyLogForm(forms.ModelForm):
    class Meta:
        model = StudyLog
        fields = ['studied_on', 'minutes', 'task', 'course', 'note']
        widgets = {
            'studied_on': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
            'note': forms.TextInput(attrs={'placeholder': 'VD: Ôn chương 3, làm bài tập nhóm...'}),
        }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.user = user
        self.fields['task'].queryset = Task.objects.filter(user=user).exclude(
            status=Task.Status.COMPLETED
        )
        self.fields['task'].required = False
        self.fields['course'].queryset = Course.objects.filter(user=user)
        self.fields['course'].required = False
        if not self.is_bound and not self.instance.pk:
            self.fields['studied_on'].initial = timezone.localdate()

    def clean(self):
        data = super().clean()
        task, course = data.get('task'), data.get('course')
        if task and not course:
            data['course'] = task.course
        if task and task.user_id != self.instance.user_id:
            raise forms.ValidationError('Công việc không thuộc tài khoản của bạn.')
        if course and course.user_id != self.instance.user_id:
            raise forms.ValidationError('Môn học không thuộc tài khoản của bạn.')
        return data
