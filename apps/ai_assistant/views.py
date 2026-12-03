import logging
from datetime import datetime, timedelta

import requests
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import AIConfigurationForm
from .model_catalog import TIER_LABELS, classify_model_tier, detect_key_tier, sort_models
from .models import AIConfiguration, AIInsight
from .planning import apply_proposal, risk_cards
from .services import AIServiceBridge, clean_ai_text, habit_analysis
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


def _mark_pending(request, kind):
    latest_id = AIInsight.objects.filter(user=request.user, insight_type=kind).order_by('-pk').values_list('pk', flat=True).first()
    request.session['ai_pending'] = {
        'kind': kind,
        'since': timezone.now().isoformat(),
        'after_id': latest_id or 0,
    }

@login_required
def insights_view(request):
    """Trang xem danh sách các thông báo phân tích và cảnh báo của AI."""
    insights = list(AIInsight.objects.filter(user=request.user, is_dismissed=False)[:50])
    for insight in insights:
        insight.content = clean_ai_text(
            insight.content,
            fallback='Nội dung phân tích cũ không đọc được. Hãy chạy phân tích mới.',
        )
        insight.actionable_advice = clean_ai_text(insight.actionable_advice)
    selected_task = request.GET.get('task', '')
    selected_task = int(selected_task) if (selected_task.isascii() and selected_task.isdigit()
        and len(selected_task) <= 19 and 0 < int(selected_task) <= 2**63-1) else None
    cards, extra = risk_cards(request.user, task_id=selected_task)
    return render(request, 'ai_assistant/insights.html', {
        'insights': insights,
        'habits': habit_analysis(request.user),
        'risk_cards': cards,
        'extra_risks': extra,
        'has_ai_key': _has_ai_key(request.user),
        'pending': bool(request.session.get('ai_pending')),
    })


@login_required
@require_POST
def apply_schedule_suggestion(request):
    token = request.POST.get('token', '')
    if not token or len(token) > 10000:
        messages.error(request, 'Thiếu gợi ý hợp lệ. Hãy tải lại trang.')
        return redirect('ai_assistant:insights')
    try:
        block = apply_proposal(request.user, token)
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
    else:
        messages.success(request, f'Đã áp dụng và khóa khung học: {block.title}.')
    return redirect('ai_assistant:insights')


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
        created_at__gte=since,
        pk__gt=pending.get('after_id', 0),
    ).exists():
        request.session.pop('ai_pending', None)
        return JsonResponse({'status': 'done'})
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
    _mark_pending(request, AIInsight.InsightType.DEADLINE_RISK)
    try:
        generate_deadline_insight.delay(request.user.pk, True)
    except Exception:
        request.session.pop('ai_pending', None)
        logger.exception('Không xếp được tác vụ phân tích AI cho user_id=%s', request.user.pk)
        messages.error(request, 'Không thể bắt đầu phân tích AI. Vui lòng thử lại sau.')
    else:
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
        AIServiceBridge.daily_summary(request.user, force=True)
        messages.success(request, 'Đã tạo tóm tắt hôm nay theo dữ liệu học tập của bạn.')
        return redirect('ai_assistant:insights')
    _mark_pending(request, AIInsight.InsightType.DAILY_SUMMARY)
    try:
        generate_daily_summary.delay(request.user.pk, True)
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
@require_POST
def clear_insights(request):
    updated = AIInsight.objects.filter(
        user=request.user, is_dismissed=False
    ).update(is_dismissed=True)
    if updated:
        messages.success(request, f'Đã xóa {updated} cảnh báo.')
    else:
        messages.info(request, 'Không có cảnh báo nào để xóa.')
    return redirect('ai_assistant:insights')
