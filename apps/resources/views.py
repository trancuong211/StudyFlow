from pathlib import Path

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render

from apps.courses.models import Course
from apps.tasks.models import Task

from .forms import ResourceForm
from .models import MAX_STORAGE_BYTES, StudyResource, storage_used


@login_required
def resource_list(request):
    items = StudyResource.objects.filter(user=request.user).select_related(
        "course", "task"
    )
    query = request.GET.get("q", "").strip()[:200]
    course_id = request.GET.get("course", "").strip()
    task_id = request.GET.get("task", "").strip()
    kind = request.GET.get("kind", "").strip()
    if query:
        items = items.filter(title__icontains=query)
    if course_id.isdigit():
        items = items.filter(course_id=int(course_id))
    if task_id.isdigit():
        items = items.filter(task_id=int(task_id))
    if kind == "file":
        items = items.exclude(file="")
    elif kind == "link":
        items = items.filter(file="")
    page_obj = Paginator(items, 20).get_page(request.GET.get("page"))
    used = storage_used(request.user)
    return render(
        request,
        "resources/list.html",
        {
            "resources": page_obj,
            "page_obj": page_obj,
            "query": query,
            "courses": Course.objects.filter(user=request.user),
            "tasks": Task.objects.filter(user=request.user),
            "course_id": course_id,
            "task_id": task_id,
            "kind": kind,
            "storage_used": used,
            "storage_percent": min(100, round(used * 100 / MAX_STORAGE_BYTES)),
        },
    )


@login_required
@transaction.atomic
def resource_edit(request, pk=None):
    item = get_object_or_404(StudyResource, pk=pk, user=request.user) if pk else None
    old_name = item.file.name if item and item.file else None
    form = ResourceForm(
        request.POST if request.method == "POST" else None,
        request.FILES or None,
        instance=item,
        user=request.user,
    )
    if request.method == "POST" and form.is_valid():
        saved = form.save()
        if old_name and saved.file.name != old_name:
            storage = saved.file.storage
            transaction.on_commit(lambda: storage.delete(old_name))
        messages.success(request, "Đã lưu tài liệu ôn tập.")
        return redirect("resources:list")
    return render(
        request,
        "shared/form.html",
        {
            "form": form,
            "title": "Chỉnh sửa tài liệu" if pk else "Thêm tài liệu ôn tập",
            "back_url": "resources:list",
            "multipart": True,
        },
    )


@login_required
def resource_download(request, pk):
    item = get_object_or_404(StudyResource, pk=pk, user=request.user)
    if not item.file:
        raise Http404
    try:
        return FileResponse(
            item.file.open("rb"),
            as_attachment=True,
            filename=item.title + Path(item.file.name).suffix,
        )
    except FileNotFoundError as err:
        raise Http404("Tệp không còn tồn tại.") from err


@login_required
def resource_delete(request, pk):
    item = get_object_or_404(StudyResource, pk=pk, user=request.user)
    if request.method == "POST":
        item.delete()
        messages.success(request, "Đã xóa tài liệu.")
        return redirect("resources:list")
    return render(
        request, "shared/delete.html", {"item": item, "back_url": "resources:list"}
    )
