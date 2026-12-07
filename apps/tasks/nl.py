import re
import unicodedata
from datetime import datetime, time as datetime_time, timedelta

from django.utils import timezone


def _strip_accents(value):
    normalized = unicodedata.normalize('NFD', value)
    return ''.join(char for char in normalized if unicodedata.category(char) != 'Mn')


DATE_PATTERN = re.compile(r'\b(\d{1,2})[/-](\d{1,2})(?:[/-](\d{4}))?\b')
TIME_PATTERN = re.compile(r'\b(\d{1,2})(?:\s*[:h]\s*(\d{2}))?\s*(?:h|gio|tieng)\b')
COLON_TIME_PATTERN = re.compile(r'\b(\d{1,2}):(\d{2})\b')
DURATION_HOURS = re.compile(r'\b(\d+(?:[.,]\d+)?)\s*(?:gio|tieng)\b')
DURATION_MINUTES = re.compile(r'\b(\d+)\s*(?:phut|p)\b')


def _extract_deadline(text, now):
    zone = timezone.get_current_timezone()
    date_match = DATE_PATTERN.search(text)
    day = month = year = None
    if date_match:
        day, month = int(date_match.group(1)), int(date_match.group(2))
        year = int(date_match.group(3)) if date_match.group(3) else now.year
        if not date_match.group(3):
            try:
                candidate = datetime(year, month, day)
            except ValueError:
                candidate = None
            if candidate and candidate.date() < now.date():
                year += 1

    time_match = TIME_PATTERN.search(text) or COLON_TIME_PATTERN.search(text)
    hour, minute = 23, 59
    has_time = False
    if time_match:
        hour = int(time_match.group(1))
        minute = int(time_match.group(2) or 0)
        has_time = True
        if hour > 23 or minute > 59:
            hour, minute, has_time = 23, 59, False

    if day and month:
        try:
            target_date = datetime(year, month, day).date()
        except ValueError:
            target_date = now.date()
    elif has_time:
        target_date = now.date()
        candidate = timezone.make_aware(datetime.combine(target_date, datetime_time(hour, minute)), zone)
        if candidate <= now:
            target_date = now.date() + timedelta(days=1)
    else:
        target_date = now.date()

    deadline = timezone.make_aware(
        datetime.combine(target_date, datetime_time(hour, minute)), zone
    )
    if deadline <= now and not date_match:
        deadline = timezone.make_aware(
            datetime.combine(now.date() + timedelta(days=1), datetime_time(hour, minute)), zone
        )
    return deadline


def _extract_priority(text):
    if any(word in text for word in ('gap', 'khan cap', 'urgent', 'ngay lap tuc')):
        return 4
    if 'quan trong' in text:
        return 3
    if any(word in text for word in ('thap', 'khi nao cung duoc', 'khong gap')):
        return 1
    return 2


def _extract_duration(text):
    hours = DURATION_HOURS.search(text)
    if hours:
        value = float(hours.group(1).replace(',', '.'))
        return max(1, min(100000, round(value * 60)))
    minutes = DURATION_MINUTES.search(text)
    if minutes:
        return max(1, min(100000, int(minutes.group(1))))
    return 60


def _clean_title(original, plain):
    title = original
    removable = [
        DATE_PATTERN,
        TIME_PATTERN,
        COLON_TIME_PATTERN,
        DURATION_HOURS,
        DURATION_MINUTES,
    ]
    for pattern in removable:
        title = pattern.sub(' ', title)
    for phrase in (
        'gấp', 'khẩn cấp', 'quan trọng', 'ngay lập tức',
        'trước', 'vào lúc', 'lúc', 'deadline', 'hạn chót',
        'không gấp', 'thấp', 'khi nào cũng được',
    ):
        title = re.sub(rf'\b{re.escape(phrase)}\b', ' ', title, flags=re.IGNORECASE)
    title = re.sub(r'\s+', ' ', title).strip(' ,.;:-')
    return title or original.strip()


def parse_task_text(raw_text, now=None):
    text = (raw_text or '').strip()
    if not text:
        return None
    now = now or timezone.localtime()
    plain = _strip_accents(text.casefold())
    return {
        'title': _clean_title(text, plain)[:200],
        'deadline': _extract_deadline(plain, now),
        'priority': _extract_priority(plain),
        'estimated_duration': _extract_duration(plain),
    }
