import re
from datetime import datetime, timedelta, time as datetime_time, timezone as datetime_timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.utils import timezone

from apps.tasks.models import Task

from .models import ScheduleBlock


def escape_text(value):
    return (
        str(value)
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\r", "\\n")
        .replace("\n", "\\n")
    )


def fold_line(line):
    folded = []
    current = []
    current_octets = 0
    limit = 75

    for character in line:
        octets = len(character.encode("utf-8"))
        if current_octets + octets > limit:
            folded.append("".join(current))
            current = []
            current_octets = 0
            folded.append("\r\n ")
            limit = 74
        current.append(character)
        current_octets += octets

    folded.append("".join(current))
    return "".join(folded)


def format_utc(value):
    if timezone.is_naive(value):
        value = timezone.make_aware(value)
    return value.astimezone(datetime_timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def build_calendar(user, now=None):
    now = now or timezone.now()
    if timezone.is_naive(now):
        now = timezone.make_aware(now)
    start = now - timedelta(days=30)
    end = now + timedelta(days=180)
    stamp = format_utc(now)
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//StudyFlow//Task2//VI",
        "CALSCALE:GREGORIAN",
        "X-WR-CALNAME:StudyFlow",
    ]

    blocks = (
        ScheduleBlock.objects.filter(
            user=user,
            start_time__gte=start,
            start_time__lte=end,
        )
        .select_related("task")
        .order_by("start_time", "pk")
    )
    for block in blocks:
        description = block.notes
        if block.task_id and block.task.user_id == user.pk:
            description = "\n".join(
                value for value in (description, f"Công việc: {block.task.title}") if value
            )
        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:block-{block.pk}@studyflow",
                f"DTSTAMP:{stamp}",
                f"DTSTART:{format_utc(block.start_time)}",
                f"DTEND:{format_utc(block.end_time)}",
                f"SUMMARY:{escape_text(block.title)}",
                f"DESCRIPTION:{escape_text(description)}",
                "END:VEVENT",
            ]
        )

    tasks = (
        Task.objects.filter(
            user=user,
            deadline__gte=start,
            deadline__lte=end,
        )
        .exclude(status=Task.Status.COMPLETED)
        .order_by("deadline", "pk")
    )
    for task in tasks:
        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:task-{task.pk}@studyflow",
                f"DTSTAMP:{stamp}",
                f"DTSTART:{format_utc(task.deadline - timedelta(minutes=30))}",
                f"DTEND:{format_utc(task.deadline)}",
                f"SUMMARY:{escape_text('Hạn: ' + task.title)}",
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                f"DESCRIPTION:{escape_text('Hạn: ' + task.title)}",
                "TRIGGER:-PT60M",
                "END:VALARM",
                "END:VEVENT",
            ]
        )

    lines.append("END:VCALENDAR")
    return "".join(f"{fold_line(line)}\r\n" for line in lines)


def _unfold_ics(content):
    return re.sub(r"\r?\n[ \t]", "", content).replace("\r\n", "\n").split("\n")


def _parse_ics_datetime(value, params, default_zone):
    value = (value or "").strip()
    if not value:
        return None
    if len(value) == 8:
        date = datetime.strptime(value, "%Y%m%d")
        return datetime.combine(date.date(), datetime_time.min, default_zone)
    if value.endswith("Z"):
        parsed = datetime.strptime(value, "%Y%m%dT%H%M%SZ")
        return parsed.replace(tzinfo=datetime_timezone.utc)
    parsed = datetime.strptime(value, "%Y%m%dT%H%M%S")
    zone = default_zone
    tzid = params.get("TZID")
    if tzid:
        try:
            zone = ZoneInfo(tzid)
        except (ZoneInfoNotFoundError, ValueError):
            zone = default_zone
    return parsed.replace(tzinfo=zone)


def parse_ics_events(content, default_zone):
    """Trả về danh sách {title, start_time, end_time} từ các VEVENT đơn giản.

    Chỉ đọc VEVENT đầu tiên của mỗi khối; bỏ qua RRULE (lặp phức tạp) để an toàn.
    """
    events = []
    current = None
    pending = {}
    for raw in _unfold_ics(content):
        line = raw.strip()
        if line == "BEGIN:VEVENT":
            current = {}
            pending = {}
        elif line == "END:VEVENT":
            if current is not None:
                title = pending.get("SUMMARY", "Sự kiện nhập từ ICS")
                start = pending.get("DTSTART")
                end = pending.get("DTEND")
                if start and end and end > start:
                    events.append(
                        {"title": title[:200], "start_time": start, "end_time": end}
                    )
            current = None
        elif current is not None or line:
            if ":" not in line:
                continue
            head, _, value = line.partition(":")
            name, _, params_raw = head.partition(";")
            name = name.strip().upper()
            if name not in {"SUMMARY", "DTSTART", "DTEND"}:
                continue
            params = {}
            for chunk in params_raw.split(";"):
                if "=" in chunk:
                    key, _, val = chunk.partition("=")
                    params[key.strip().upper()] = val.strip()
            if name == "SUMMARY":
                pending[name] = value.replace("\\,", ",").replace("\\n", " ").strip()
            else:
                pending[name] = _parse_ics_datetime(value, params, default_zone)
    return events
