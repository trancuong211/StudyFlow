from django import forms
from django.core.paginator import Paginator
from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import JsonResponse
from django.db.models import Case, F, Value, When
from django.utils import timezone
from django.views.decorators.http import require_POST
import logging
import unicodedata
from .models import Subtask, Task
from .nl import parse_task_text
from apps.courses.models import Course
from apps.scheduler.engine.optimizer import ScheduleOptimizer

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

    recurrence_until = forms.DateField(
        label='Lặp đến ngày',
        required=False,
        widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
        help_text='Chỉ áp dụng khi chọn kiểu lặp. Để trống = lặp không giới hạn.',
    )

    class Meta:
        model = Task
        fields = [
            'title', 'description', 'priority',
            'estimated_duration', 'deadline', 'status', 'difficulty',
            'recurrence', 'reminder_lead_minutes',
        ]
        widgets = {
            'description': forms.Textarea(attrs={'rows': 3}),
        }

    def __init__(self, *args, **kwargs):
        self.user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        self.fields['recurrence'].required = False
        # Khi s?a task, di?n s?n t�n m�n h?c hi?n t?i
        if not self.is_bound and self.instance and self.instance.course_id:
            self.fields['course_name'].initial = self.instance.course.name

    def clean(self):
        data = super().clean()
        if not data.get('recurrence'):
            data['recurrence'] = getattr(
                self.instance, 'recurrence', None
            ) or Task.Recurrence.NONE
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

class QuickTaskForm(forms.Form):
    text = forms.CharField(
        label='Mô tả công việc',
        widget=forms.Textarea(attrs={
            'rows': 3,
            'placeholder': 'VD: Nộp báo cáo môn Toán trước 20h ngày 10/12, ưu tiên gấp, 2 giờ',
        }),
        help_text='Hệ thống nhận diện thời hạn, mức ưu tiên và thời lượng ước tính.',
    )


@login_required
def task_quick_add(request):
    form = QuickTaskForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        parsed = parse_task_text(form.cleaned_data['text'])
        task = Task.objects.create(
            user=request.user,
            title=parsed['title'],
            deadline=parsed['deadline'],
            priority=parsed['priority'],
            estimated_duration=parsed['estimated_duration'],
            status=Task.Status.TODO,
        )
        messages.success(
            request,
            f'Đã thêm "{task.title}" – hạn {timezone.localtime(task.deadline):%H:%M %d/%m}.',
        )
        return redirect('tasks:list')
    return render(request, 'shared/form.html', {
        'form': form,
        'title': 'Thêm công việc bằng ngôn ngữ tự nhiên',
        'back_url': 'tasks:list',
    })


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

    if status_filter == Task.Status.COMPLETED:
        tasks = tasks.order_by(F('completed_at').desc(nulls_last=True), '-updated_at')
    else:
        tasks = tasks.order_by(
            Case(When(status=Task.Status.COMPLETED, then=Value(1)), default=Value(0)),
            'deadline',
            '-priority',
        )

    page_obj = Paginator(tasks, 20).get_page(request.GET.get('page'))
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
    return render(request, 'tasks/task_form.html', {
        'form': form,
        'title': 'Chỉnh sửa công việc',
        'task': task,
        'subtasks': task.subtasks.all(),
    })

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


@login_required
@require_POST
def task_breakdown(request, pk):
    from apps.ai_assistant.services import AIServiceBridge

    task = get_object_or_404(Task, pk=pk, user=request.user)
    suggestions = AIServiceBridge.suggest_subtasks(request.user, task)
    existing = set(task.subtasks.values_list('title', flat=True))
    created = [
        Subtask(task=task, title=title)
        for title in suggestions
        if title not in existing
    ]
    if created:
        Subtask.objects.bulk_create(created)
    messages.success(request, f'Đã thêm {len(created)} việc con gợi ý.')
    return redirect('tasks:edit', pk=task.pk)


@login_required
@require_POST
def subtask_create(request, pk):
    task = get_object_or_404(Task, pk=pk, user=request.user)
    title = (request.POST.get('title') or '').strip()[:200]
    if title:
        Subtask.objects.create(task=task, title=title, order=task.subtasks.count())
        messages.success(request, 'Đã thêm việc con.')
    else:
        messages.error(request, 'Tên việc con không được để trống.')
    return redirect('tasks:edit', pk=pk)


@login_required
@require_POST
def subtask_toggle(request, pk):
    item = get_object_or_404(Subtask, pk=pk, task__user=request.user)
    item.is_done = not item.is_done
    item.save(update_fields=['is_done'])
    return redirect('tasks:edit', pk=item.task_id)


@login_required
@require_POST
def subtask_delete(request, pk):
    item = get_object_or_404(Subtask, pk=pk, task__user=request.user)
    task_id = item.task_id
    item.delete()
    messages.success(request, 'Đã xóa việc con.')
    return redirect('tasks:edit', pk=task_id)
