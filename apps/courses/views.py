from django import forms
from django.shortcuts import render, get_object_or_404, redirect
from django.urls import reverse
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.views.decorators.http import require_POST

from .models import Course, Exam, Grade


class CourseForm(forms.ModelForm):
    class Meta:
        model = Course
        fields = ['name', 'code', 'color', 'credits', 'instructor', 'semester', 'description', 'is_active']
        widgets = {
            'color': forms.Select(attrs={'class': 'color-picker-select'}),
            'description': forms.Textarea(attrs={'rows': 3}),
        }


class ExamForm(forms.ModelForm):
    class Meta:
        model = Exam
        fields = ['title', 'exam_type', 'exam_date', 'location', 'weight', 'notes']
        widgets = {
            'exam_date': forms.DateTimeInput(
                attrs={'type': 'datetime-local'}, format='%Y-%m-%dT%H:%M'
            ),
            'notes': forms.Textarea(attrs={'rows': 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['exam_date'].input_formats = ['%Y-%m-%dT%H:%M']


class GradeForm(forms.ModelForm):
    class Meta:
        model = Grade
        fields = ['component', 'score', 'weight']


def _gpa_summary(courses):
    graded = [c for c in courses if c.weighted_score is not None and c.credits]
    credits = sum(c.credits for c in graded)
    if not credits:
        return None
    gpa10 = sum(c.weighted_score * c.credits for c in graded) / credits
    gpa4 = sum(c.gpa4 * c.credits for c in graded) / credits
    return {'gpa10': round(gpa10, 2), 'gpa4': round(gpa4, 2), 'credits': credits}


@login_required
def course_list(request):
    """Danh sách & tạo môn học. Route: /courses/"""
    courses = Course.objects.filter(user=request.user).prefetch_related('grades')
    status = request.GET.get('status', '').strip()
    semester = request.GET.get('semester', '').strip()
    if status == 'active':
        courses = courses.filter(is_active=True)
    elif status == 'archived':
        courses = courses.filter(is_active=False)
    if semester:
        courses = courses.filter(semester=semester)
    course_list = list(courses)
    return render(request, 'courses/course_list.html', {
        'courses': course_list,
        'status': status,
        'semester': semester,
        'semesters': Course.objects.filter(user=request.user)
        .values_list('semester', flat=True)
        .distinct(),
        'gpa': _gpa_summary(course_list),
    })


@login_required
@require_POST
def course_toggle_active(request, pk):
    course = get_object_or_404(Course, pk=pk, user=request.user)
    course.is_active = not course.is_active
    course.save(update_fields=['is_active', 'updated_at'])
    messages.success(
        request,
        f'Đã {"mở lại" if course.is_active else "lưu trữ"} môn học "{course.name}".',
    )
    return redirect('courses:list')


@login_required
def course_detail(request, pk):
    course = get_object_or_404(
        Course.objects.prefetch_related('exams', 'grades'), pk=pk, user=request.user
    )
    return render(request, 'courses/course_detail.html', {
        'course': course,
        'exams': course.exams.all(),
        'grades': course.grades.all(),
        'exam_form': ExamForm(),
        'grade_form': GradeForm(),
    })


@login_required
def exam_create(request, course_pk):
    course = get_object_or_404(Course, pk=course_pk, user=request.user)
    form = ExamForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        exam = form.save(commit=False)
        exam.course = course
        exam.full_clean()
        exam.save()
        messages.success(request, f'Đã thêm kỳ thi "{exam.title}".')
        return redirect('courses:detail', pk=course.pk)
    return render(request, 'shared/form.html', {
        'form': form,
        'title': f'Thêm kỳ thi – {course.name}',
        'back_href': reverse('courses:detail', args=[course.pk]),
    })


@login_required
def exam_edit(request, pk):
    exam = get_object_or_404(Exam, pk=pk, course__user=request.user)
    form = ExamForm(request.POST or None, instance=exam)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Đã cập nhật kỳ thi.')
        return redirect('courses:detail', pk=exam.course_id)
    return render(request, 'shared/form.html', {
        'form': form,
        'title': 'Sửa kỳ thi',
        'back_href': reverse('courses:detail', args=[exam.course_id]),
    })


@login_required
def exam_delete(request, pk):
    exam = get_object_or_404(Exam, pk=pk, course__user=request.user)
    course_pk = exam.course_id
    if request.method == 'POST':
        exam.delete()
        messages.success(request, 'Đã xoá kỳ thi.')
        return redirect('courses:detail', pk=course_pk)
    return render(request, 'shared/delete.html', {
        'item': exam,
        'back_href': reverse('courses:detail', args=[course_pk]),
    })


@login_required
@require_POST
def grade_create(request, course_pk):
    course = get_object_or_404(Course, pk=course_pk, user=request.user)
    form = GradeForm(request.POST)
    if form.is_valid():
        grade = form.save(commit=False)
        grade.course = course
        grade.full_clean()
        grade.save()
        messages.success(request, 'Đã thêm điểm.')
    else:
        messages.error(request, 'Không thêm được điểm: ' + ' '.join(form.errors.get('__all__', [])))
    return redirect('courses:detail', pk=course.pk)


@login_required
@require_POST
def grade_delete(request, pk):
    grade = get_object_or_404(Grade, pk=pk, course__user=request.user)
    course_pk = grade.course_id
    grade.delete()
    messages.success(request, 'Đã xoá điểm.')
    return redirect('courses:detail', pk=course_pk)

@login_required
def course_create(request):
    if request.method == 'POST':
        form = CourseForm(request.POST)
        if form.is_valid():
            course = form.save(commit=False)
            course.user = request.user
            course.save()
            messages.success(request, f'Đã thêm môn học "{course.name}" thành công!')
            return redirect('courses:list')
    else:
        form = CourseForm()
    return render(request, 'courses/course_form.html', {'form': form, 'title': 'Thêm môn học'})

@login_required
def course_update(request, pk):
    course = get_object_or_404(Course, pk=pk, user=request.user)
    if request.method == 'POST':
        form = CourseForm(request.POST, instance=course)
        if form.is_valid():
            form.save()
            messages.success(request, f'Cập nhật môn học "{course.name}" thành công!')
            return redirect('courses:list')
    else:
        form = CourseForm(instance=course)
    return render(request, 'courses/course_form.html', {'form': form, 'title': 'Chỉnh sửa môn học', 'course': course})

@login_required
def course_delete(request, pk):
    course = get_object_or_404(Course, pk=pk, user=request.user)
    if request.method == 'POST':
        course_name = course.name
        course.delete()
        messages.success(request, f'Đã xóa môn học "{course_name}".')
        return redirect('courses:list')
    return render(request, 'courses/course_confirm_delete.html', {'course': course})
