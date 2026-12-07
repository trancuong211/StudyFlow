from datetime import timedelta

from django.contrib.auth.decorators import login_required
from django.db.models import F, Sum
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.templatetags.static import static
from django.utils import timezone
from django.views.decorators.http import require_safe
from apps.courses.models import Course
from apps.tasks.models import Task
from apps.scheduler.models import ScheduleBlock
from apps.pomodoro.models import PomodoroSession, StudyLog
from apps.ai_assistant.models import AIInsight
from apps.ai_assistant.services import habit_analysis

@login_required
def index(request):
    """
    Dashboard tổng quan tiến độ học tập:
    - Thống kê môn học, task cần làm, deadline khẩn cấp
    - Tổng phút Pomodoro đã tập trung hôm nay
    - Cảnh báo mới nhất từ AI
    - Lịch học hôm nay
    """
    now = timezone.now()
    # Đầu/cuối ngày theo giờ địa phương (TIME_ZONE = Asia/Ho_Chi_Minh)
    local_now = timezone.localtime(now)
    today_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    today_end = local_now.replace(hour=23, minute=59, second=59, microsecond=999999)

    # Thống kê cơ bản
    total_courses = Course.objects.filter(user=request.user, is_active=True).count()
    pending_tasks = Task.objects.filter(
        user=request.user,
        status__in=[Task.Status.TODO, Task.Status.IN_PROGRESS]
    )
    total_pending_tasks = pending_tasks.count()

    # Deadline trong vòng 3 ngày tới
    three_days_later = now + timedelta(days=3)
    urgent_deadlines = pending_tasks.filter(deadline__lte=three_days_later).order_by('deadline')[:5]

    # Tổng thời gian Pomodoro hôm nay
    today_pomodoro_mins = PomodoroSession.objects.filter(
        user=request.user,
        start_time__gte=today_start,
        start_time__lte=today_end,
        session_type=PomodoroSession.SessionType.WORK,
        completed=True
    ).aggregate(total=Sum('duration_minutes'))['total'] or 0

    # Các block học tập được xếp trong ngày hôm nay
    today_schedule_blocks = ScheduleBlock.objects.filter(
        user=request.user,
        start_time__gte=today_start,
        start_time__lte=today_end
    ).order_by('start_time')

    # AI Insight mới nhất
    latest_insight = AIInsight.objects.filter(user=request.user, is_dismissed=False).first()

    context = {
        'total_courses': total_courses,
        'total_pending_tasks': total_pending_tasks,
        'urgent_deadlines': urgent_deadlines,
        'today_pomodoro_mins': today_pomodoro_mins,
        'today_schedule_blocks': today_schedule_blocks,
        'latest_insight': latest_insight,
        'habits': habit_analysis(request.user),
        'daily_summary': AIInsight.objects.filter(user=request.user, insight_type='DAILY_SUMMARY', created_at__gte=today_start, is_dismissed=False).first(),
        'unread_count': request.user.notifications.filter(is_read=False).count(),
    }
    return render(request, 'dashboard/index.html', context)


def _study_minutes(user, start, end):
    pomodoro = (
        PomodoroSession.objects.filter(
            user=user,
            completed=True,
            session_type=PomodoroSession.SessionType.WORK,
            start_time__gte=start,
            start_time__lt=end,
        ).aggregate(total=Sum('duration_minutes'))['total']
        or 0
    )
    manual = (
        StudyLog.objects.filter(user=user, studied_on__gte=start, studied_on__lt=end)
        .aggregate(total=Sum('minutes'))['total']
        or 0
    )
    return pomodoro + manual


@login_required
def stats(request):
    """Thống kê theo môn, theo tháng và tỷ lệ hoàn thành đúng hạn."""
    local_now = timezone.localtime()
    first_this_month = local_now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    months = []
    cursor = first_this_month
    for _ in range(6):
        months.append(cursor)
        cursor = (cursor - timedelta(days=1)).replace(
            day=1, hour=0, minute=0, second=0, microsecond=0
        )
    months.reverse()

    month_rows = []
    max_month = 0
    for start in months:
        if start.month == 12:
            end = start.replace(year=start.year + 1, month=1)
        else:
            end = start.replace(month=start.month + 1)
        minutes = _study_minutes(request.user, start, end)
        max_month = max(max_month, minutes)
        month_rows.append({'label': f'T{start.month}', 'minutes': minutes})

    for row in month_rows:
        row['percent'] = round(row['minutes'] * 100 / max_month) if max_month else 0

    course_minutes = {}
    for row in (
        PomodoroSession.objects.filter(
            user=request.user,
            completed=True,
            session_type=PomodoroSession.SessionType.WORK,
            task__course__isnull=False,
        )
        .values('task__course__name', 'task__course__color')
        .annotate(total=Sum('duration_minutes'))
    ):
        key = row['task__course__name']
        course_minutes.setdefault(key, {'name': key, 'color': row['task__course__color'], 'minutes': 0})
        course_minutes[key]['minutes'] += row['total']
    for row in (
        StudyLog.objects.filter(user=request.user, course__isnull=False)
        .values('course__name', 'course__color')
        .annotate(total=Sum('minutes'))
    ):
        key = row['course__name']
        course_minutes.setdefault(key, {'name': key, 'color': row['course__color'], 'minutes': 0})
        course_minutes[key]['minutes'] += row['total']
    courses = sorted(course_minutes.values(), key=lambda item: item['minutes'], reverse=True)
    max_course = courses[0]['minutes'] if courses else 0
    for item in courses:
        item['percent'] = round(item['minutes'] * 100 / max_course) if max_course else 0

    tasks = Task.objects.filter(user=request.user)
    total_tasks = tasks.count()
    completed = tasks.filter(status=Task.Status.COMPLETED)
    completed_count = completed.count()
    on_time_count = completed.filter(completed_at__lte=F('deadline')).count()
    completion_rate = round(completed_count * 100 / total_tasks) if total_tasks else 0
    on_time_rate = round(on_time_count * 100 / completed_count) if completed_count else 0
    scheduled_count = tasks.filter(is_scheduled=True).exclude(
        status=Task.Status.COMPLETED
    ).count()

    return render(
        request,
        'dashboard/stats.html',
        {
            'month_rows': month_rows,
            'courses': courses,
            'total_tasks': total_tasks,
            'completed_count': completed_count,
            'on_time_count': on_time_count,
            'completion_rate': completion_rate,
            'on_time_rate': on_time_rate,
            'scheduled_count': scheduled_count,
            'total_minutes': sum(row['minutes'] for row in month_rows),
        },
    )


@login_required
@require_safe
def api_tasks(request):
    items = Task.objects.filter(user=request.user).values(
        'id', 'title', 'description', 'priority', 'difficulty', 'status',
        'deadline', 'estimated_duration', 'is_scheduled', 'course_id', 'created_at',
    )[:500]
    return JsonResponse({'count': len(items), 'results': list(items)})


@login_required
@require_safe
def api_courses(request):
    items = Course.objects.filter(user=request.user).values(
        'id', 'name', 'code', 'credits', 'semester', 'is_active'
    )
    return JsonResponse({'count': len(items), 'results': list(items)})


@login_required
@require_safe
def api_schedule(request):
    items = ScheduleBlock.objects.filter(user=request.user).values(
        'id', 'task_id', 'title', 'start_time', 'end_time', 'is_locked'
    )[:500]
    return JsonResponse({'count': len(items), 'results': list(items)})


@require_safe
def manifest(request):
    payload = {
        'name': 'StudyFlow – Quản lý học tập thông minh',
        'short_name': 'StudyFlow',
        'description': 'Lập lịch học, deadline và phiên tập trung.',
        'start_url': '/',
        'scope': '/',
        'display': 'standalone',
        'background_color': '#0f172a',
        'theme_color': '#0f172a',
        'lang': 'vi',
        'icons': [
            {
                'src': static('img/icon.svg'),
                'sizes': 'any',
                'type': 'image/svg+xml',
                'purpose': 'any maskable',
            }
        ],
    }
    return JsonResponse(payload, content_type='application/manifest+json')


SERVICE_WORKER = """
const CACHE = 'studyflow-v1';
const ASSETS = ['/static/css/tailwind.css', '/static/css/styles.css', '/static/js/ui.js'];
self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(ASSETS)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key))))
      .then(() => self.clients.claim())
  );
});
self.addEventListener('fetch', (event) => {
  if (event.request.method !== 'GET') return;
  event.respondWith(
    fetch(event.request).catch(() => caches.match(event.request).then((hit) => hit || caches.match('/')))
  );
});
"""


@require_safe
def service_worker(request):
    return HttpResponse(SERVICE_WORKER, content_type='application/javascript')
