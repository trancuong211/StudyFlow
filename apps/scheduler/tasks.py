import logging

from celery import shared_task
from django.utils import timezone

from apps.accounts.models import User
from apps.tasks.models import Task

from .engine.optimizer import ScheduleOptimizer
from .progress import focus_minutes_map, planned_minutes_map, remaining_minutes

logger = logging.getLogger(__name__)


@shared_task
def refresh_scheduled_flags():
    """Đồng bộ lại cờ is_scheduled để không còn trạng thái 'Đã xếp lịch' cũ."""
    now = timezone.now()
    updated = 0
    for user in User.objects.filter(is_active=True):
        tasks = list(
            Task.objects.filter(user=user).exclude(status=Task.Status.COMPLETED)
        )
        if not tasks:
            Task.objects.filter(user=user, is_scheduled=True).update(is_scheduled=False)
            continue
        planned = planned_minutes_map(user, tasks, now)
        focus = focus_minutes_map(user, tasks)
        for task in tasks:
            scheduled = planned.get(task.pk, 0) >= remaining_minutes(task, focus.get(task.pk, 0))
            if task.is_scheduled != scheduled:
                Task.objects.filter(pk=task.pk).update(is_scheduled=scheduled)
                updated += 1
    return updated


@shared_task
def nightly_reschedule():
    """Lập lại lịch hằng đêm cho người dùng bật tự động, dời các khung đã lỡ."""
    total = 0
    for user in User.objects.filter(is_active=True, auto_reschedule=True):
        if not Task.objects.filter(user=user).exclude(status=Task.Status.COMPLETED).exists():
            continue
        try:
            total += len(ScheduleOptimizer(user).run(record_undo=False))
        except Exception:
            logger.exception('Lập lại lịch đêm thất bại cho user_id=%s', user.pk)
    return total
