from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.ai_assistant.services import clean_ai_text

from .models import Notification


@login_required
def notification_list(request):
    page_obj = Paginator(
        Notification.objects.filter(user=request.user), 20
    ).get_page(request.GET.get("page"))
    for item in page_obj:
        item.content = clean_ai_text(
            item.content,
            fallback="Nội dung thông báo cũ không đọc được.",
        )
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
