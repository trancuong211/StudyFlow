from collections import defaultdict
from datetime import datetime, time, timedelta
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from apps.accounts.timezones import user_zone
from apps.tasks.models import Task
from apps.scheduler.models import ScheduleBlock
from apps.scheduler.availability import busy_intervals
from apps.scheduler.progress import (
    focus_minutes_map,
    planned_minutes_map,
    refresh_scheduled,
    remaining_minutes,
)


class ScheduleOptimizer:
    """EDF greedy scheduler with weekly availability, daily caps and preserved edits."""
    def __init__(self, user, start_date=None, days_ahead=7, study_hours=None):
        self.user = user
        self.zone = user_zone(user)
        self.start_date = start_date or timezone.localdate(timezone=user_zone(user))
        self.days_ahead = min(max(int(days_ahead), 1), 31)
        self.study_start_hour, self.study_end_hour = study_hours or (user.study_start_hour, user.study_end_hour)
        self.window_start = datetime.combine(self.start_date, time.min, self.zone)
        self.window_end = datetime.combine(self.start_date + timedelta(days=self.days_ahead), time.min, self.zone)
        self.report = []

    def get_existing_busy_intervals(self, busy=None):
        blocks = ScheduleBlock.objects.filter(user=self.user, start_time__lt=self.window_end,
                                               end_time__gt=self.window_start)
        intervals = [(b.start_time - timedelta(minutes=15), b.end_time + timedelta(minutes=15)) for b in blocks]
        if busy is None:
            busy = busy_intervals(self.user, self.window_start, self.window_end)
        return intervals + busy

    def find_free_slots(self, intervals):
        slots = []
        earliest = timezone.now() + timedelta(minutes=15)
        earliest = earliest.replace(second=0, microsecond=0)
        earliest += timedelta(minutes=(-earliest.minute) % 15)
        for offset in range(self.days_ahead):
            day = self.start_date + timedelta(days=offset)
            start = max(datetime.combine(day, time(self.study_start_hour), self.zone), earliest)
            end = datetime.combine(day, time(self.study_end_hour), self.zone)
            if start >= end:
                continue
            cursor = start
            for a, b in sorted((max(start, a), min(end, b)) for a, b in intervals if a < end and b > start):
                if a > cursor:
                    slots.append((cursor, a))
                cursor = max(cursor, b)
            if cursor < end:
                slots.append((cursor, end))
        return slots

    def _daily_load(self):
        """Phút đã chiếm mỗi ngày; phiên Pomodoro trùng khung đã xếp không bị đếm đôi."""
        from apps.pomodoro.models import PomodoroSession

        load = defaultdict(int)
        now = timezone.now()
        block_intervals = []
        for block in ScheduleBlock.objects.filter(
            user=self.user, start_time__lt=self.window_end, end_time__gt=now
        ):
            block_intervals.append((block.start_time, block.end_time))
            block_end = min(block.end_time, self.window_end)
            cursor = max(block.start_time, now)
            while cursor < block_end:
                day = cursor.astimezone(self.zone).date()
                day_end = datetime.combine(day + timedelta(days=1), time.min, self.zone)
                segment_end = min(block_end, day_end)
                if segment_end <= cursor:
                    break
                load[day] += int((segment_end - cursor).total_seconds() / 60)
                cursor = segment_end
        for session in PomodoroSession.objects.filter(
            user=self.user,
            completed=True,
            session_type=PomodoroSession.SessionType.WORK,
            start_time__gte=self.window_start,
            start_time__lt=self.window_end,
        ):
            session_end = session.end_time or (
                session.start_time + timedelta(minutes=session.duration_minutes)
            )
            if any(
                start < session_end and end > session.start_time
                for start, end in block_intervals
            ):
                continue
            load[session.start_time.astimezone(self.zone).date()] += session.duration_minutes
        return load

    @transaction.atomic
    def run(self):
        get_user_model().objects.select_for_update().get(pk=self.user.pk)
        now = timezone.now()
        ScheduleBlock.objects.filter(user=self.user, is_auto_generated=True, is_locked=False,
                                      start_time__gte=max(now, self.window_start), start_time__lt=self.window_end).delete()
        tasks = list(Task.objects.filter(user=self.user, status__in=['TODO', 'IN_PROGRESS'])
                     .order_by('deadline', '-priority', '-difficulty'))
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
                    available = int((min(end, task.deadline) - start).total_seconds()/60)
                    allocation = min(needed, available, 120, max(0, cap-load[day]))
                    if allocation <= 0 or (allocation < 15 and allocation < needed):
                        break
                    finish = start + timedelta(minutes=allocation)
                    b = ScheduleBlock(user=self.user, task=task, title=f'[Học] {task.title}',
                            start_time=start, end_time=finish, is_auto_generated=True)
                    created.append(b)
                    needed -= allocation
                    load[day] += allocation
                    start = finish + timedelta(minutes=15)
                    slots[i] = (start, end)
            if needed:
                if task.deadline <= now:
                    reason = 'Đã quá deadline'
                elif task.deadline > self.window_end:
                    reason = ('Deadline nằm ngoài cửa sổ lập lịch 7 ngày tới; '
                              'công việc sẽ được xếp tiếp trong các lần chạy sau')
                else:
                    reason = ('Không đủ thời gian trước deadline trong khung giờ học '
                              'và giới hạn mỗi ngày')
                self.report.append({'task_id': task.pk, 'title': task.title,
                                    'missing_minutes': needed, 'reason': reason})
        if created:
            ScheduleBlock.objects.bulk_create(created)
        for task in tasks:
            refresh_scheduled(task, now=now, busy=busy, focus=focus.get(task.pk, 0))
        return created
