from django import forms
from django.core.paginator import Paginator
from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_POST
import logging
import unicodedata
from .models import Task
from apps.courses.models import Course
from apps.scheduler.engine.optimizer import ScheduleOptimizer
from apps.scheduler.progress import focus_minutes_map, planned_minutes_map, remaining_minutes

logger = logging.getLogger(__name__)


def _parse_int(value, max_digits=12):
    """Chuyển filter số an toàn; chuỗi quá dài hay không phải số trả None."""
    value = (value or '').strip()
    if value.isascii() and value.isdigit() and len(value) <= max_digits:
        return int(value)
    return None


def _auto_schedule(user):
    """Chạy lại thuật toán lập lịch; trả về (thành_công, số_block_tạo_mới)."""
    try:
        blocks = ScheduleOptimizer(user=user).run()
        return True, len(blocks)
    except Exception:
        logger.exception('Tự động xếp lịch thất bại cho user_id=%s', user.pk)
        return False, 0


class TaskForm(forms.ModelForm):
    deadline = forms.DateTimeField(
        widget=forms.DateTimeInput(
            attrs={'type': 'datetime-local'},
            format='%Y-%m-%dT%H:%M',
        ),
        label='Hạn chót (Deadline)'
    )
    difficulty = forms.TypedChoiceField(
        label='Độ khó',
        choices=Task.Difficulty.choices,
        coerce=int,
        empty_value=Task.Difficulty.MEDIUM,
        required=False,
        initial=Task.Difficulty.MEDIUM,
    )
    # Tự nhập tên môn học thay vì chọn từ dropdown
    course_name = forms.CharField(
        label='Môn học',
        required=False,
        max_length=150,
        widget=forms.TextInput(attrs={'placeholder': 'VD: Đại số, Xử lý tín hiệu, Tiếng Anh...'}),
        help_text='Nhập tên môn học. Nếu chưa có, hệ thống sẽ tự tạo môn mới cho bạn.',
    )

    class Meta:
        model = Task
        fields = [
            'title', 'description', 'priority',
            'estimated_duration', 'deadline', 'status', 'difficulty'
        ]
        widgets = {
            'description': forms.Textarea(attrs={'rows': 3}),
        }

    def __init__(self, *args, **kwargs):
        self.user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        # Khi sửa task, điền sẵn tên môn học hiện tại
        if not self.is_bound and self.instance and self.instance.course_id:
            self.fields['course_name'].initial = self.instance.course.name

    def clean(self):
        data = super().clean()
        deadline = data.get('deadline')
        if deadline and self.instance.pk:
            still_kept = self.instance.schedule_blocks.filter(
                end_time__gt=timezone.now()
            ).exclude(is_auto_generated=True, is_locked=False)
            if still_kept.filter(end_time__gt=deadline).exists():
                raise forms.ValidationError(
                    'Deadline mới sớm hơn khung học đã chỉnh/khóa. '
                    'Hãy dời hoặc xóa khung đó trước.'
                )
        return data

    @staticmethod
    def _normalize(name):
        """Chuẩn hóa tên môn để so khớp không phân biệt hoa/thường (hỗ trợ tiếng Việt)."""
        return unicodedata.normalize('NFC', name).strip().casefold()

    def resolve_course(self):
        """Tìm môn học theo tên vừa nhập (không phân biệt hoa thường), chưa có thì tạo mới."""
        name = (self.cleaned_data.get('course_name') or '').strip()
        if not name or self.user is None:
            return None
        target = self._normalize(name)
        course = next(
            (c for c in Course.objects.filter(user=self.user) if self._normalize(c.name) == target),
            None
        )
        if course is None:
            course = Course.objects.create(user=self.user, name=name)
        return course

@login_required
def task_list(request):
    """Danh sách task, lọc theo trạng thái & ưu tiên. Route: /tasks/"""
    status_filter = request.GET.get('status')
    priority_filter = request.GET.get('priority')
    course_filter = request.GET.get('course')
    query = request.GET.get('q', '').strip()[:200]

    tasks = Task.objects.filter(user=request.user).select_related('course')

    # Chỉ áp dụng bộ lọc khi tham số hợp lệ, giá trị sai thì bỏ qua (không lỗi 500)
    if query:
        tasks = tasks.filter(title__icontains=query)
    if status_filter in Task.Status.values:
        tasks = tasks.filter(status=status_filter)
    priority_value = _parse_int(priority_filter)
    if priority_value in Task.Priority.values:
        tasks = tasks.filter(priority=priority_value)
    course_value = _parse_int(course_filter)
    if course_value is not None:
        tasks = tasks.filter(course_id=course_value)

    page_obj = Paginator(tasks.order_by('deadline', '-priority', 'pk'), 20).get_page(request.GET.get('page'))
    page_obj.object_list = list(page_obj.object_list)
    active_tasks = [task for task in page_obj if task.status != Task.Status.COMPLETED]
    if active_tasks:
        from apps.ai_assistant.planning import current_task_risks

        risks = {risk['task_id']: risk for risk in current_task_risks(request.user)}
        focus = focus_minutes_map(request.user, active_tasks)
        planned = planned_minutes_map(request.user, active_tasks)
        for task in active_tasks:
            task.is_scheduled = planned.get(task.pk, 0) >= remaining_minutes(task, focus.get(task.pk, 0))
            task.deadline_risk = risks.get(task.pk)
    return render(request, 'tasks/task_list.html', {
        'tasks': page_obj,
        'page_obj': page_obj,
        'courses': Course.objects.filter(user=request.user),
        'query': query,
        'status_filter': status_filter,
        'priority_filter': priority_filter,
        'course_filter': course_filter,
    })

@login_required
def task_create(request):
    if request.method == 'POST':
        form = TaskForm(request.POST, user=request.user)
        if form.is_valid():
            task = form.save(commit=False)
            task.user = request.user
            task.course = form.resolve_course()
            task.save()
            scheduled, count = _auto_schedule(request.user)
            if scheduled:
                messages.success(request, f'Đã thêm công việc "{task.title}" và xếp {count} khung giờ học vào lịch!')
            else:
                messages.warning(request, f'Đã lưu công việc "{task.title}" nhưng chưa thể tự động xếp lịch. Hãy bấm "Tự động sắp lịch" trên trang Lịch.')
            return redirect('tasks:list')
    else:
        form = TaskForm(user=request.user)
    return render(request, 'tasks/task_form.html', {'form': form, 'title': 'Thêm công việc / Deadline'})

@login_required
def task_update(request, pk):
    task = get_object_or_404(Task, pk=pk, user=request.user)
    scheduling_fields = ('deadline', 'estimated_duration', 'priority', 'status')
    old_values = {field: getattr(task, field) for field in scheduling_fields}
    if request.method == 'POST':
        form = TaskForm(request.POST, instance=task, user=request.user)
        if form.is_valid():
            task = form.save(commit=False)
            task.course = form.resolve_course()
            task.save()
            schedule_changed = any(
                getattr(task, field) != old_values[field] for field in scheduling_fields
            )
            if not schedule_changed:
                messages.success(request, f'Cập nhật "{task.title}" thành công.')
                return redirect('tasks:list')
            scheduled, count = _auto_schedule(request.user)
            if scheduled:
                messages.success(request, f'Cập nhật "{task.title}" thành công và đã xếp lại {count} khung giờ học!')
            else:
                messages.warning(request, f'Đã cập nhật "{task.title}" nhưng chưa thể tự động xếp lại lịch. Hãy bấm "Tự động sắp lịch" trên trang Lịch.')
            return redirect('tasks:list')
    else:
        form = TaskForm(instance=task, user=request.user)
    return render(request, 'tasks/task_form.html', {'form': form, 'title': 'Chỉnh sửa công việc', 'task': task})

@login_required
def task_delete(request, pk):
    task = get_object_or_404(Task, pk=pk, user=request.user)
    if request.method == 'POST':
        title = task.title
        task.delete()
        messages.success(request, f'Đã xóa công việc "{title}".')
        return redirect('tasks:list')
    return render(request, 'tasks/task_confirm_delete.html', {'task': task})

@login_required
@require_POST
def task_toggle_status(request, pk):
    """Đánh dấu hoàn thành / chưa hoàn thành công việc."""
    task = get_object_or_404(Task, pk=pk, user=request.user)
    if task.status == Task.Status.COMPLETED:
        task.status = Task.Status.TODO
        task.completed_at = None
        task.save()
        _auto_schedule(request.user)
    else:
        task.mark_completed()
    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return JsonResponse({'status': 'success', 'new_status': task.status})
    return redirect('tasks:list')
