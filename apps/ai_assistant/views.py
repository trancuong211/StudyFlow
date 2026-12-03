import logging
from datetime import datetime, timedelta

import requests
from celery import current_app
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import AIConfigurationForm
from .model_catalog import TIER_LABELS, classify_model_tier, detect_key_tier, sort_models
from .models import AIConfiguration, AIInsight
from .services import habit_analysis
from .tasks import generate_daily_summary, generate_deadline_insight

logger = logging.getLogger(__name__)

OPENAI_DEFAULT_BASE = 'https://api.openai.com/v1'
ANTHROPIC_DEFAULT_BASE = 'https://api.anthropic.com'


def _extract_model_list(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ('data', 'models'):
            value = payload.get(key)
            if isinstance(value, list):
                return value
    return []


def _fetch_openai_models(api_key, base_url):
    base = (base_url or OPENAI_DEFAULT_BASE).rstrip('/')
    response = requests.get(
        f'{base}/models',
        headers={'Authorization': f'Bearer {api_key}'},
        timeout=15,
    )
    if response.status_code in (401, 403):
        raise ValueError('API key không hợp lệ hoặc không có quyền truy cập.')
    if response.status_code >= 400:
        raise ValueError(f'Dịch vụ trả về lỗi {response.status_code}.')
    try:
        payload = response.json()
    except ValueError as exc:
        raise ValueError('Dịch vụ trả về dữ liệu không hợp lệ.') from exc
    return _extract_model_list(payload)


def _fetch_anthropic_models(api_key, base_url):
    base = (base_url or ANTHROPIC_DEFAULT_BASE).rstrip('/')
    response = requests.get(
        f'{base}/v1/models',
        headers={
            'x-api-key': api_key,
            'anthropic-version': '2023-06-01',
        },
        timeout=15,
    )
    if response.status_code in (401, 403):
        raise ValueError('API key không hợp lệ hoặc không có quyền truy cập.')
    if response.status_code >= 400:
        raise ValueError(f'Dịch vụ trả về lỗi {response.status_code}.')
    try:
        payload = response.json()
    except ValueError as exc:
        raise ValueError('Dịch vụ trả về dữ liệu không hợp lệ.') from exc
    return _extract_model_list(payload)

def _has_ai_key(user):
    try:
        config = user.ai_config
    except AIConfiguration.DoesNotExist:
        return False
    return bool(config.is_active and config.get_api_key())


def _mark_pending(request, kind, task_id):
    request.session['ai_pending'] = {
        'kind': kind,
        'since': timezone.now().isoformat(),
        'task_id': task_id,
    }


def _run_inline_without_worker(task, user_id):
    if settings.CELERY_TASK_ALWAYS_EAGER:
        return False

    try:
        workers = current_app.control.ping(timeout=1)
    except Exception:
        logger.warning('Không kiểm tra được Celery worker; chạy phân tích AI trực tiếp.', exc_info=True)
        workers = []

    if workers:
        return False

    logger.warning('Không có Celery worker; chạy phân tích AI trực tiếp.')
    task.apply(args=(user_id, True), throw=True)
    return True


@login_required
def insights_view(request):
    """Trang xem danh sách các thông báo phân tích và cảnh báo của AI."""
    insights = AIInsight.objects.filter(user=request.user, is_dismissed=False)[:50]
    return render(request, 'ai_assistant/insights.html', {
        'insights': insights,
        'habits': habit_analysis(request.user),
        'has_ai_key': _has_ai_key(request.user),
        'pending': bool(request.session.get('ai_pending')),
    })


@login_required
def analysis_status(request):
    """Trạng thái tác vụ phân tích AI đang chạy nền cho người dùng hiện tại."""
    pending = request.session.get('ai_pending')
    if not pending:
        return JsonResponse({'status': 'idle'})
    try:
        since = datetime.fromisoformat(pending['since'])
        kind = pending['kind']
    except (KeyError, TypeError, ValueError):
        request.session.pop('ai_pending', None)
        return JsonResponse({'status': 'idle'})
    if AIInsight.objects.filter(
        user=request.user,
        insight_type=kind,
        created_at__gte=since - timedelta(seconds=5),
    ).exists():
        request.session.pop('ai_pending', None)
        return JsonResponse({'status': 'done'})
    task_id = pending.get('task_id')
    if task_id:
        task_result = current_app.AsyncResult(task_id)
        if task_result.failed():
            logger.error(
                'Tác vụ phân tích AI thất bại cho user_id=%s, task_id=%s, error_type=%s',
                request.user.pk,
                task_id,
                type(task_result.result).__name__,
            )
            request.session.pop('ai_pending', None)
            return JsonResponse({'status': 'failed'})
        if task_result.successful():
            request.session.pop('ai_pending', None)
            return JsonResponse({'status': 'failed'})
    if timezone.now() - since > timedelta(seconds=90):
        request.session.pop('ai_pending', None)
        return JsonResponse({'status': 'timeout'})
    return JsonResponse({'status': 'pending'})


@login_required
@require_POST
def generate_insight(request):
    """Kích hoạt yêu cầu AI phân tích lại lịch và deadline ở chế độ nền."""
    if not _has_ai_key(request.user):
        messages.warning(request, 'Vui lòng nhập API key trong Cài đặt AI trước khi chạy phân tích.')
        return redirect('ai_assistant:settings')
    ran_inline = False
    try:
        ran_inline = _run_inline_without_worker(generate_deadline_insight, request.user.pk)
        if ran_inline:
            messages.success(request, 'Đã hoàn tất phân tích lịch và deadline.')
        else:
            result = generate_deadline_insight.delay(request.user.pk, True)
            _mark_pending(request, AIInsight.InsightType.DEADLINE_RISK, result.id)
    except Exception:
        request.session.pop('ai_pending', None)
        logger.exception('Không thể hoàn tất hoặc xếp tác vụ phân tích AI cho user_id=%s', request.user.pk)
        messages.error(request, 'Không thể hoàn tất phân tích AI. Vui lòng thử lại sau.')
    else:
        if not ran_inline:
            messages.info(request, 'AI đang phân tích lịch và deadline. Trang sẽ tự cập nhật.')
    return redirect('ai_assistant:insights')

@login_required
def ai_settings(request):
    """Trang cấu hình nhà cung cấp AI và API key riêng của người dùng."""
    config, _ = AIConfiguration.objects.get_or_create(user=request.user)

    if request.method == 'POST':
        form = AIConfigurationForm(request.POST, instance=config)
        if form.is_valid():
            form.save()
            messages.success(request, 'Đã lưu cài đặt AI.')
            return redirect('ai_assistant:settings')
    else:
        form = AIConfigurationForm(instance=config)

    return render(request, 'ai_assistant/settings.html', {'form': form, 'config': config})

@login_required
@require_POST
def ai_models(request):
    """Trả về danh sách model mà API key hiện tại có thể sử dụng."""
    provider = (request.POST.get('provider') or '').strip()
    api_key = (request.POST.get('api_key') or '').strip()
    base_url = (request.POST.get('base_url') or '').strip()

    valid_providers = {choice.value for choice in AIConfiguration.Provider}
    if provider not in valid_providers:
        return JsonResponse(
            {'error': 'Nhà cung cấp không hợp lệ.', 'models': []},
            status=400,
        )

    if not api_key:
        config = AIConfiguration.objects.filter(user=request.user).first()
        if config:
            api_key = config.get_api_key()
    if not api_key:
        return JsonResponse(
            {'error': 'Vui lòng nhập API key để tải danh sách model.', 'models': []},
            status=400,
        )

    try:
        if provider == AIConfiguration.Provider.ANTHROPIC:
            raw_models = _fetch_anthropic_models(api_key, base_url)
        else:
            raw_models = _fetch_openai_models(api_key, base_url)
    except requests.RequestException:
        logger.warning(
            'Không tải được danh sách model cho user_id=%s',
            request.user.pk,
            exc_info=True,
        )
        return JsonResponse(
            {
                'error': 'Không kết nối được tới dịch vụ AI. Kiểm tra API key hoặc Base URL.',
                'models': [],
            },
            status=502,
        )
    except ValueError as exc:
        return JsonResponse({'error': str(exc), 'models': []}, status=400)

    models = []
    for item in raw_models:
        if not isinstance(item, dict):
            continue
        model_id = item.get('id')
        if not model_id:
            continue
        tier = classify_model_tier(model_id, item, provider, base_url)
        models.append({
            'id': model_id,
            'name': item.get('name') or item.get('display_name') or model_id,
            'tier': tier,
            'tier_label': TIER_LABELS[tier],
        })

    models = sort_models(models)
    key_tier = detect_key_tier(provider, base_url, api_key, http_get=requests.get)
    return JsonResponse({
        'models': models,
        'count': len(models),
        'error': None,
        'key_tier': key_tier['tier'],
        'key_tier_label': key_tier['label'],
        'key_note': key_tier['note'],
    })

@login_required
@require_POST
def generate_summary(request):
    if not _has_ai_key(request.user):
        messages.warning(request, 'Vui lòng nhập API key trong Cài đặt AI trước khi tạo tóm tắt.')
        return redirect('ai_assistant:settings')
    try:
        result = generate_daily_summary.delay(request.user.pk, True)
        _mark_pending(request, AIInsight.InsightType.DAILY_SUMMARY, result.id)
    except Exception:
        request.session.pop('ai_pending', None)
        logger.exception('Không xếp được tác vụ tóm tắt AI cho user_id=%s', request.user.pk)
        messages.error(request, 'Không thể bắt đầu tạo tóm tắt. Vui lòng thử lại sau.')
    else:
        messages.info(request, 'AI đang tạo tóm tắt hôm nay. Trang sẽ tự cập nhật.')
    return redirect('ai_assistant:insights')


@login_required
@require_POST
def dismiss(request, pk):
    insight = get_object_or_404(AIInsight, pk=pk, user=request.user)
    insight.is_dismissed = True
    insight.save(update_fields=['is_dismissed'])
    return redirect('ai_assistant:insights')


@login_required
def delete_insight(request, pk):
    insight = get_object_or_404(AIInsight, pk=pk, user=request.user)
    if request.method == 'POST':
        title = insight.title
        insight.delete()
        messages.success(request, f'Đã xóa bản phân tích "{title}".')
        return redirect('ai_assistant:insights')
    return render(request, 'shared/delete.html', {
        'item': f'bản phân tích "{insight.title}"',
        'back_url': 'ai_assistant:insights',
    })
