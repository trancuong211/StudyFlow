from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .models import Notification


@login_required
def notification_list(request):
    page_obj = Paginator(
        Notification.objects.filter(user=request.user), 20
    ).get_page(request.GET.get("page"))
    return render(
        request,
        "notifications/list.html",
        {"notifications": page_obj, "page_obj": page_obj},
    )


@login_required
@require_POST
def mark_read(request, pk):
    item = get_object_or_404(Notification, user=request.user, pk=pk)
    item.is_read = True
    item.save(update_fields=["is_read"])
    return redirect("notifications:list")


@login_required
@require_POST
def mark_all_read(request):
    updated = Notification.objects.filter(user=request.user, is_read=False).update(
        is_read=True
    )
    messages.success(request, f"Đã đánh dấu đọc {updated} thông báo.")
    return redirect("notifications:list")


@login_required
@require_POST
def delete_notification(request, pk):
    item = get_object_or_404(Notification, user=request.user, pk=pk)
    item.delete()
    messages.success(request, "Đã xoá thông báo.")
    return redirect("notifications:list")


@login_required
@require_POST
def delete_all(request):
    deleted, _ = Notification.objects.filter(user=request.user).delete()
    messages.success(request, f"Đã xoá {deleted} thông báo.")
    return redirect("notifications:list")
