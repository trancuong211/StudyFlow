from django.core.cache import cache
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.scheduler.models import ScheduleBlock
from apps.scheduler.progress import refresh_scheduled
from apps.tasks.models import Task

UNDO_KEY = "scheduler:undo:%s"
UNDO_TIMEOUT = 3600


def save_snapshot(user, timeout=UNDO_TIMEOUT):
    """Lưu các block tự động trong tương lai để có thể hoàn tác lần xếp lịch."""
    now = timezone.now()
    blocks = (
        ScheduleBlock.objects.filter(
            user=user, is_auto_generated=True, is_locked=False, start_time__gte=now
        )
        .order_by("start_time")
        .values("task_id", "title", "start_time", "end_time", "notes")
    )
    data = [
        {
            "task_id": item["task_id"],
            "title": item["title"],
            "start_time": item["start_time"].isoformat(),
            "end_time": item["end_time"].isoformat(),
            "notes": item["notes"],
        }
        for item in blocks
    ]
    cache.set(UNDO_KEY % user.pk, data, timeout)
    return len(data)


def has_snapshot(user):
    return cache.get(UNDO_KEY % user.pk) is not None


def restore_snapshot(user):
    """Hoàn tác lần xếp lịch gần nhất. Trả về số block đã khôi phục, None nếu không có."""
    data = cache.get(UNDO_KEY % user.pk)
    if data is None:
        return None
    now = timezone.now()
    task_ids = set()
    with transaction.atomic():
        ScheduleBlock.objects.filter(
            user=user, is_auto_generated=True, is_locked=False, start_time__gte=now
        ).delete()
        blocks = []
        for item in data:
            start = parse_datetime(item["start_time"])
            end = parse_datetime(item["end_time"])
            if not start or not end:
                continue
            blocks.append(
                ScheduleBlock(
                    user=user,
                    task_id=item["task_id"],
                    title=item["title"],
                    start_time=start,
                    end_time=end,
                    notes=item.get("notes", ""),
                    is_auto_generated=True,
                )
            )
            if item["task_id"]:
                task_ids.add(item["task_id"])
        if blocks:
            ScheduleBlock.objects.bulk_create(blocks)
    cache.delete(UNDO_KEY % user.pk)
    for task in Task.objects.filter(pk__in=task_ids):
        refresh_scheduled(task)
    return len(blocks)
