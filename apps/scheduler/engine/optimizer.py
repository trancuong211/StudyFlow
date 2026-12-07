from collections import defaultdict
from datetime import datetime, time, timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from apps.accounts.timezones import user_zone
from apps.scheduler.availability import busy_intervals
from apps.scheduler.models import ScheduleBlock
from apps.scheduler.progress import (
    focus_minutes_map,
    planned_minutes_map,
    refresh_scheduled,
    remaining_minutes,
)
from apps.tasks.models import Task

# Minimum usable chunk so the algorithm never books a sliver of time.
MIN_CHUNK_MINUTES = 15


class ScheduleOptimizer:
    """Weighted-EDF greedy scheduler with configurable availability and caps.

    Priority and difficulty bias which work wins when several tasks compete
    for the same scarce study time; deadline still dominates the ordering.
    """

    def __init__(self, user, start_date=None, days_ahead=None, study_hours=None,
                 block_minutes=None, break_minutes=None):
        self.user = user
        self.zone = user_zone(user)
        self.start_date = start_date or timezone.localdate(timezone=user_zone(user))
        window_days = days_ahead if days_ahead is not None else user.schedule_window_days
        self.days_ahead = min(max(int(window_days), 1), 31)
        self.study_start_hour, self.study_end_hour = study_hours or (
            user.study_start_hour, user.study_end_hour
        )
        max_block = block_minutes if block_minutes is not None else user.study_block_minutes
        rest = break_minutes if break_minutes is not None else user.break_minutes
        self.block_minutes = min(max(int(max_block), MIN_CHUNK_MINUTES), 24 * 60)
        self.break_minutes = min(max(int(rest), 0), 24 * 60)
        self.window_start = datetime.combine(self.start_date, time.min, self.zone)
        self.window_end = datetime.combine(
            self.start_date + timedelta(days=self.days_ahead), time.min, self.zone
        )
        self.report = []

    # ── Availability ──

    def get_existing_busy_intervals(self, busy=None):
        blocks = ScheduleBlock.objects.filter(
            user=self.user, start_time__lt=self.window_end, end_time__gt=self.window_start
        )
        pad = max(self.break_minutes, MIN_CHUNK_MINUTES)
        intervals = [(b.start_time - timedelta(minutes=pad), b.end_time + timedelta(minutes=pad)) for b in blocks]
        if busy is None:
            busy = busy_intervals(self.user, self.window_start, self.window_end)
        return intervals + busy

    def find_free_slots(self, intervals):
        slots = []
        earliest = timezone.now() + timedelta(minutes=max(self.break_minutes, MIN_CHUNK_MINUTES))
        earliest = earliest.replace(second=0, microsecond=0)
        earliest += timedelta(minutes=(-earliest.minute) % MIN_CHUNK_MINUTES)
        for offset in range(self.days_ahead):
            day = self.start_date + timedelta(days=offset)
            start = max(datetime.combine(day, time(self.study_start_hour), self.zone), earliest)
            end = datetime.combine(day, time(self.study_end_hour), self.zone)
            if start >= end:
                continue
            cursor = start
            for a, b in sorted(
                (max(start, a), min(end, b))
                for a, b in intervals
                if a < end and b > start
            ):
                if a > cursor:
                    slots.append((cursor, a))
                cursor = max(cursor, b)
            if cursor < end:
                slots.append((cursor, end))
        return slots

    def _daily_load(self):
        from apps.pomodoro.models import PomodoroSession
        from apps.pomodoro.models import StudyLog

        load = defaultdict(int)
        now = timezone.now()
        for offset in range(self.days_ahead):
            day = self.start_date + timedelta(days=offset)
            start = datetime.combine(day, time.min, self.zone)
            end = datetime.combine(day + timedelta(days=1), time.min, self.zone)
            for b in ScheduleBlock.objects.filter(
                user=self.user,
                start_time__lt=end,
                end_time__gt=max(start, now),
            ):
                load[day] += max(
                    0,
                    int(
                        (min(b.end_time, end) - max(b.start_time, start, now)).total_seconds()
                        / 60
                    ),
                )
            load[day] += sum(
                PomodoroSession.objects.filter(
                    user=self.user,
                    completed=True,
                    session_type="WORK",
                    start_time__gte=start,
                    start_time__lt=end,
                ).values_list("duration_minutes", flat=True)
            )
            load[day] += sum(
                StudyLog.objects.filter(
                    user=self.user, studied_on__gte=day, studied_on__lt=day + timedelta(days=1)
                ).values_list("minutes", flat=True)
            )
        return load

    # ── Ordering ──

    @staticmethod
    def _task_weight(task):
        # Priority drives the weight; difficulty nudges hard work earlier.
        return task.priority + task.difficulty * 0.1

    def _ordered_tasks(self, now):
        tasks = list(
            Task.objects.filter(user=self.user, status__in=["TODO", "IN_PROGRESS"]).select_related("course")
        )
        def key(task):
            seconds_left = (task.deadline - now).total_seconds()
            weighted = seconds_left / self._task_weight(task)
            return (weighted, task.deadline, -task.priority, -task.difficulty, task.pk)
        return sorted(tasks, key=key)

    # ── Core ──

    @transaction.atomic
    def run(self, record_undo=True):
        get_user_model().objects.select_for_update().get(pk=self.user.pk)
        now = timezone.now()
        if record_undo:
            from apps.scheduler.undo import save_snapshot

            save_snapshot(self.user)
        ScheduleBlock.objects.filter(
            user=self.user,
            is_auto_generated=True,
            is_locked=False,
            start_time__gte=max(now, self.window_start),
            start_time__lt=self.window_end,
        ).delete()
        tasks = self._ordered_tasks(now)
        horizon = max([self.window_end, now] + [t.deadline for t in tasks])
        busy = busy_intervals(self.user, self.window_start, horizon)
        planned = planned_minutes_map(self.user, tasks, now, busy=busy)
        focus = focus_minutes_map(self.user, tasks)
        slots = self.find_free_slots(self.get_existing_busy_intervals(busy))
        load = self._daily_load()
        cap = self.user.daily_study_goal_hours * 60
        created = []
        self.report = []
        for task in tasks:
            task_focus = focus.get(task.pk, 0)
            needed = max(0, remaining_minutes(task, task_focus) - planned.get(task.pk, 0))
            for i, (start, end) in enumerate(slots):
                if needed <= 0:
                    break
                if start >= end or start >= task.deadline:
                    continue
                day = start.astimezone(self.zone).date()
                while needed > 0:
                    available = int((min(end, task.deadline) - start).total_seconds() / 60)
                    allocation = min(
                        needed, available, self.block_minutes, max(0, cap - load[day])
                    )
                    if allocation <= 0 or (
                        allocation < MIN_CHUNK_MINUTES and allocation < needed
                    ):
                        break
                    finish = start + timedelta(minutes=allocation)
                    b = ScheduleBlock(
                        user=self.user,
                        task=task,
                        title=f"[Học] {task.title}",
                        start_time=start,
                        end_time=finish,
                        is_auto_generated=True,
                    )
                    created.append(b)
                    needed -= allocation
                    load[day] += allocation
                    start = finish + timedelta(minutes=self.break_minutes)
                    slots[i] = (start, end)
            if needed:
                if task.deadline <= now:
                    reason = "Đã quá deadline"
                elif task.deadline > self.window_end:
                    reason = (
                        f"Deadline nằm ngoài cửa sổ lập lịch {self.days_ahead} ngày tới; "
                        "công việc sẽ được xếp tiếp trong các lần chạy sau"
                    )
                else:
                    reason = (
                        "Không đủ thời gian trước deadline trong khung giờ học "
                        "và giới hạn mỗi ngày"
                    )
                self.report.append(
                    {
                        "task_id": task.pk,
                        "title": task.title,
                        "missing_minutes": needed,
                        "reason": reason,
                    }
                )
        if created:
            ScheduleBlock.objects.bulk_create(created)
        for task in tasks:
            refresh_scheduled(task, now=now, busy=busy, focus=focus.get(task.pk, 0))
        return created

    def preview(self):
        """Return proposals without persisting them (runs then rolls back)."""
        proposals = []
        report = []
        with transaction.atomic():
            created = self.run(record_undo=False)
            proposals = [
                {
                    "task_id": b.task_id,
                    "title": b.title,
                    "start_time": b.start_time,
                    "end_time": b.end_time,
                    "minutes": b.duration_minutes,
                }
                for b in created
            ]
            report = list(self.report)
            transaction.set_rollback(True)
        return proposals, report
