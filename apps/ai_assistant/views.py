import json
import logging
from datetime import datetime, timedelta

import requests
from celery import current_app
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db import transaction
from django.http import JsonResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from kombu.exceptions import OperationalError as BrokerConnectionError

from apps.scheduler.engine.optimizer import ScheduleOptimizer
from apps.scheduler.undo import UNDO_KEY, UNDO_TIMEOUT, save_snapshot

from .forms import AIConfigurationForm
from .history import history_block, recent_messages, record_message
from .intent import is_schedule_request
from .model_catalog import TIER_LABELS, classify_model_tier, detect_key_tier, sort_models
from .models import AIConfiguration, AIInsight, ChatMessage
from .plan import build_plan, plan_prompt_block
from .services import AIServiceBridge
from .tasks import generate_daily_summary, generate_deadline_insight

logger = logging.getLogger(__name__)

OPENAI_DEFAULT_BASE = 'https://api.openai.com/v1'
ANTHROPIC_DEFAULT_BASE = 'https://api.anthropic.com'

# Số việc mỗi loại được liệt kê trong prompt chat (quá hạn + sắp tới).
CHAT_LISTED_TASKS = 5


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
    except (BrokerConnectionError, OSError):
        logger.warning('Không kết nối được broker Celery; chạy phân tích AI trực tiếp.')
        workers = []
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
    """Trang phân tích cũ đã gộp vào trợ lý AI."""
    return redirect('ai_assistant:chat')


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
    ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    if not _has_ai_key(request.user):
        if ajax:
            return JsonResponse(
                {
                    'status': 'error',
                    'message': 'Vui lòng nhập API key trong Cài đặt AI trước khi chạy phân tích.',
                    'redirect': reverse('ai_assistant:settings'),
                },
                status=400,
            )
        messages.warning(request, 'Vui lòng nhập API key trong Cài đặt AI trước khi chạy phân tích.')
        return redirect('ai_assistant:settings')
    ran_inline = False
    try:
        ran_inline = _run_inline_without_worker(generate_deadline_insight, request.user.pk)
        if ran_inline:
            if not ajax:
                messages.success(request, 'Đã hoàn tất phân tích lịch và deadline.')
        else:
            result = generate_deadline_insight.delay(request.user.pk, True)
            _mark_pending(request, AIInsight.InsightType.DEADLINE_RISK, result.id)
    except Exception:
        request.session.pop('ai_pending', None)
        logger.exception('Không thể hoàn tất hoặc xếp tác vụ phân tích AI cho user_id=%s', request.user.pk)
        if ajax:
            return JsonResponse(
                {'status': 'error', 'message': 'Không thể hoàn tất phân tích AI. Vui lòng thử lại sau.'},
                status=500,
            )
        messages.error(request, 'Không thể hoàn tất phân tích AI. Vui lòng thử lại sau.')
    else:
        if not ran_inline and not ajax:
            messages.info(request, 'AI đang phân tích lịch và deadline. Trang sẽ tự cập nhật.')
    if ajax:
        if ran_inline:
            return JsonResponse({
                'status': 'done',
                'message': 'Đã hoàn tất phân tích lịch và deadline.',
            })
        return JsonResponse({
            'status': 'pending',
            'message': 'AI đang phân tích lịch và deadline.',
        })
    return redirect('ai_assistant:chat')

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

    catalog = []
    tier_by_id = {}
    for item in config.model_catalog or []:
        model_id = (item or {}).get('id')
        if not model_id:
            continue
        tier = (item or {}).get('tier') or 'unknown'
        tier_by_id[model_id] = tier
        catalog.append({
            'id': model_id,
            'tier': tier,
            'tier_label': TIER_LABELS.get(tier, TIER_LABELS.get('unknown', 'Không rõ')),
        })

    initial_fallbacks = []
    for model_id in config.fallback_models or []:
        tier = tier_by_id.get(model_id, 'unknown')
        initial_fallbacks.append({
            'id': model_id,
            'tier': tier,
            'tier_label': TIER_LABELS.get(tier, TIER_LABELS.get('unknown', 'Không rõ')),
        })

    return render(request, 'ai_assistant/settings.html', {
        'form': form,
        'config': config,
        'model_catalog': catalog,
        'initial_fallbacks': initial_fallbacks,
    })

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
    config = AIConfiguration.objects.filter(user=request.user).first()
    if config is not None:
        config.key_tier = key_tier['tier']
        config.model_catalog = [{'id': m['id'], 'tier': m['tier']} for m in models]
        config.save(update_fields=['key_tier', 'model_catalog'])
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
    return redirect('ai_assistant:chat')


@login_required
@require_POST
def dismiss(request, pk):
    insight = get_object_or_404(AIInsight, pk=pk, user=request.user)
    insight.is_dismissed = True
    insight.save(update_fields=['is_dismissed'])
    return redirect('ai_assistant:chat')


@login_required
def delete_insight(request, pk):
    insight = get_object_or_404(AIInsight, pk=pk, user=request.user)
    if request.method == 'POST':
        title = insight.title
        insight.delete()
        messages.success(request, f'Đã xóa bản phân tích "{title}".')
        return redirect('ai_assistant:chat')
    return render(request, 'shared/delete.html', {
        'item': f'bản phân tích "{insight.title}"',
        'back_url': 'ai_assistant:chat',
    })


def _format_chat_delta(delta):
    minutes = max(0, int(delta.total_seconds() // 60))
    days, remainder = divmod(minutes, 1440)
    hours, minutes = divmod(remainder, 60)
    parts = []
    if days:
        parts.append(f'{days} ngày')
    if hours:
        parts.append(f'{hours} giờ')
    if minutes and not days:
        parts.append(f'{minutes} phút')
    return ' '.join(parts) or '0 phút'


def _chat_task_context(user, now):
    """Ngữ cảnh công việc cho chat.

    Chỉ liệt kê vài việc mỗi loại: danh sách dài vừa tốn token đầu vào vừa khiến
    model kể lể hết từng việc, làm câu trả lời dài và chậm. Tổng số thật vẫn được
    báo ở phần đầu để model không hiểu sai quy mô.
    """
    tasks = user.tasks.filter(status__in=['TODO', 'IN_PROGRESS'])
    overdue_qs = tasks.filter(deadline__lt=now).order_by('deadline')
    upcoming_qs = tasks.filter(deadline__gte=now).order_by('deadline')
    overdue_count = overdue_qs.count()
    total = tasks.count()
    lines = [
        f'- [QUÁ HẠN {_format_chat_delta(now - task.deadline)}] {task.title}'
        f' | hạn {timezone.localtime(task.deadline):%d/%m/%Y %H:%M}'
        f' | ưu tiên {task.get_priority_display()} | {task.get_status_display()}'
        for task in overdue_qs[:CHAT_LISTED_TASKS]
    ]
    lines.extend(
        f'- [còn {_format_chat_delta(task.deadline - now)}] {task.title}'
        f' | hạn {timezone.localtime(task.deadline):%d/%m/%Y %H:%M}'
        f' | ưu tiên {task.get_priority_display()} | {task.get_status_display()}'
        for task in upcoming_qs[:CHAT_LISTED_TASKS]
    )
    header = (
        f'Thời điểm hiện tại: {now:%d/%m/%Y %H:%M} ({timezone.get_current_timezone_name()}).\n'
        f'Tổng công việc đang mở: {total}; trong đó quá hạn: {overdue_count}.'
    )
    if len(lines) < total:
        header += f' (chỉ liệt kê {len(lines)} việc gần nhất)'
    return header + '\n' + ('\n'.join(lines) or '- (không có công việc đang mở)')


@login_required
def chat_view(request):
    config = AIServiceBridge._get_user_config(request.user)
    return render(request, 'ai_assistant/chat.html', {
        'ai_ready': bool(config and config.has_api_key),
        'chat_messages': recent_messages(request.user),
        'insights': AIInsight.objects.filter(
            user=request.user, is_dismissed=False
        ).order_by('-created_at')[:5],
        'pending': bool(request.session.get('ai_pending')),
    })


@login_required
@require_POST
def chat_message(request):
    message, config, error = _chat_preflight(request)
    if error is not None:
        return error
    plan = _schedule_plan(request.user, message)
    # Prompt dựng trước khi ghi câu hỏi, nếu không câu hỏi lặp lại trong lịch sử.
    prompt = _chat_prompt(request.user, message, plan=plan)
    record_message(request.user, ChatMessage.Role.USER, message)

    def parse(content):
        text = (content or '').strip()
        return {'reply': text[:4000]} if text else None

    try:
        data, _ = AIServiceBridge._call_provider(
            config, config.get_api_key(), prompt, parse,
            budget=settings.AI_CHAT_BUDGET,
        )
    except Exception as exc:
        reason = AIServiceBridge._classify_error(exc)
        logger.exception(
            'Chat AI thất bại cho user_id=%s (reason=%s)', request.user.pk, reason
        )
        return JsonResponse({
            'status': 'error',
            'message': AIServiceBridge.failure_message(
                reason, config.get_model_name()
            ),
        }, status=502)
    saved = record_message(
        request.user,
        ChatMessage.Role.ASSISTANT,
        data['reply'],
        metadata={'plan': plan} if plan else None,
    )
    payload = {'status': 'success', 'reply': data['reply']}
    if plan is not None:
        payload['plan'] = plan
    if saved is not None:
        payload['message_id'] = saved.pk
    return JsonResponse(payload)


@login_required
@require_POST
def chat_stream(request):
    """Trả lời chat dạng SSE: đẩy từng đoạn chữ ngay khi model sinh ra."""
    message, config, error = _chat_preflight(request)
    if error is not None:
        return error
    plan = _schedule_plan(request.user, message)
    # Prompt dựng trước khi ghi câu hỏi, nếu không câu hỏi lặp lại trong lịch sử.
    prompt = _chat_prompt(request.user, message, plan=plan)
    record_message(request.user, ChatMessage.Role.USER, message)
    user = request.user
    metadata = {'plan': plan} if plan else None

    def event_stream():
        if plan is not None:
            yield _sse('plan', plan)
        parts = []
        try:
            for delta in AIServiceBridge.stream_chat(
                config,
                config.get_api_key(),
                prompt,
                budget=settings.AI_CHAT_BUDGET,
            ):
                parts.append(delta)
                yield 'data: ' + json.dumps(
                    {'delta': delta}, ensure_ascii=False
                ) + '\n\n'
        except Exception as exc:
            reason = AIServiceBridge._classify_error(exc)
            logger.exception(
                'Chat stream thất bại cho user_id=%s (reason=%s)',
                user.pk, reason,
            )
            # Giữ lại phần chữ người dùng đã đọc, để lần sau mở trang khớp với
            # những gì họ từng thấy; thẻ kế hoạch cũng phải áp dụng được.
            if parts:
                saved = record_message(
                    user, ChatMessage.Role.ASSISTANT, ''.join(parts),
                    metadata=metadata,
                )
                if saved is not None:
                    yield _sse('saved', {'message_id': saved.pk})
            yield _sse('error', {
                'message': AIServiceBridge.failure_message(
                    reason, config.get_model_name()
                ),
            })
            return
        saved = record_message(
            user, ChatMessage.Role.ASSISTANT, ''.join(parts), metadata=metadata
        )
        if saved is not None:
            yield _sse('saved', {'message_id': saved.pk})
        yield 'event: done\ndata: {}\n\n'

    response = StreamingHttpResponse(
        event_stream(), content_type='text/event-stream; charset=utf-8'
    )
    response['Cache-Control'] = 'no-cache'
    # Render/nginx không được gom response lại, nếu không stream mất tác dụng.
    response['X-Accel-Buffering'] = 'no'
    return response


@login_required
@require_POST
def chat_clear(request):
    """Xoá toàn bộ lịch sử chat của chính người dùng hiện tại."""
    ChatMessage.objects.filter(user=request.user).delete()
    return JsonResponse({'status': 'success'})


def _sse(event, payload):
    return f'event: {event}\ndata: ' + json.dumps(
        payload, ensure_ascii=False
    ) + '\n\n'


def _schedule_plan(user, message):
    """Kế hoạch đề xuất, hoặc None khi câu hỏi không đòi xếp lịch/preview lỗi."""
    if not is_schedule_request(message):
        return None
    try:
        return build_plan(user)
    except Exception:
        logger.exception(
            'Không dựng được kế hoạch đề xuất cho user_id=%s', user.pk
        )
        return None


@login_required
@require_POST
def chat_apply(request):
    """Áp dụng kế hoạch lưu trên một tin assistant; mỗi kế hoạch chỉ chạy một lần."""
    try:
        payload = json.loads(request.body or b'{}')
        message_id = int(payload.get('message_id'))
    except (ValueError, TypeError, AttributeError):
        return JsonResponse(
            {'status': 'error', 'message': 'Yêu cầu không hợp lệ.'}, status=400
        )
    message = ChatMessage.objects.filter(
        pk=message_id,
        user=request.user,
        role=ChatMessage.Role.ASSISTANT,
    ).first()
    if message is None:
        return JsonResponse(
            {'status': 'error', 'message': 'Không tìm thấy kế hoạch.'}, status=404
        )
    metadata = message.metadata or {}
    plan = metadata.get('plan')
    if not isinstance(plan, dict):
        return JsonResponse(
            {
                'status': 'error',
                'message': 'Tin nhắn này không có kế hoạch để áp dụng.',
            },
            status=400,
        )
    if plan.get('applied'):
        return JsonResponse({
            'status': 'already_applied',
            'created': plan.get('applied_created', 0),
        })
    if int(plan.get('total_blocks') or 0) <= 0:
        return JsonResponse(
            {
                'status': 'error',
                'message': 'Kế hoạch không có khung nào để áp dụng.',
            },
            status=400,
        )
    claimed = ChatMessage.objects.filter(
        pk=message.pk,
        user=request.user,
        role=ChatMessage.Role.ASSISTANT,
        apply_status=ChatMessage.ApplyStatus.PENDING,
    ).update(apply_status=ChatMessage.ApplyStatus.APPLYING)
    if not claimed:
        message.refresh_from_db(fields=['metadata', 'apply_status'])
        updated_plan = message.metadata.get('plan', {}) if isinstance(message.metadata, dict) else {}
        return JsonResponse({
            'status': 'already_applied',
            'created': updated_plan.get('applied_created', 0),
        })

    snapshot_key = UNDO_KEY % request.user.pk
    previous_snapshot = cache.get(snapshot_key)
    try:
        save_snapshot(request.user)
        with transaction.atomic():
            optimizer = ScheduleOptimizer(request.user)
            created = optimizer.run(record_undo=False)
            if not created:
                raise RuntimeError('optimizer_created_no_blocks')

            updated_plan = dict(plan)
            updated_plan['applied'] = True
            updated_plan['applied_created'] = len(created)
            updated_plan['applied_at'] = timezone.now().isoformat()
            updated_metadata = dict(metadata)
            updated_metadata['plan'] = updated_plan
            message.metadata = updated_metadata
            message.apply_status = ChatMessage.ApplyStatus.APPLIED
            message.save(update_fields=['metadata', 'apply_status'])
    except Exception as exc:
        if previous_snapshot is None:
            cache.delete(snapshot_key)
        else:
            cache.set(snapshot_key, previous_snapshot, timeout=UNDO_TIMEOUT)
        ChatMessage.objects.filter(pk=message.pk).update(
            apply_status=ChatMessage.ApplyStatus.PENDING
        )
        if isinstance(exc, RuntimeError) and str(exc) == 'optimizer_created_no_blocks':
            return JsonResponse(
                {
                    'status': 'error',
                    'message': 'Không tạo được khung học nào. Lịch hiện tại đã được giữ nguyên.',
                },
                status=400,
            )
        logger.exception(
            'Áp dụng kế hoạch chat thất bại cho user_id=%s', request.user.pk
        )
        return JsonResponse(
            {
                'status': 'error',
                'message': 'Không áp dụng được kế hoạch. Hãy thử lại.',
            },
            status=500,
        )

    return JsonResponse({
        'status': 'success',
        'created': len(created),
        'missing': len(optimizer.report),
    })


def _chat_preflight(request):
    """Đọc message + cấu hình AI cho cả hai endpoint chat.

    Trả (message, config, None) khi hợp lệ, hoặc (message, None, JsonResponse 400).
    """
    try:
        payload = json.loads(request.body or b'{}')
    except (ValueError, TypeError):
        payload = {}
    message = (payload.get('message') or request.POST.get('message') or '').strip()
    if not message:
        return '', None, JsonResponse(
            {'status': 'error', 'message': 'Hãy nhập câu hỏi.'}, status=400
        )
    config = AIServiceBridge._get_user_config(request.user)
    if config is None or not config.has_api_key:
        return message, None, JsonResponse({
            'status': 'error',
            'message': 'Cần cấu hình API key trong Cài đặt AI để dùng chat.',
            'needs_config': True,
        }, status=400)
    return message[:2000], config, None


def _chat_prompt(user, message, plan=None):
    now = timezone.localtime()
    return (
        'Bạn là trợ lý học tập StudyFlow, trả lời ngắn gọn bằng tiếng Việt '
        '(tối đa khoảng 120 từ, tối đa 5 gạch đầu dòng), '
        'không tự bịa lịch học. Chỉ dựa vào dữ liệu công việc bên dưới; '
        'nếu có mục [QUÁ HẠN] thì phải nói rõ là có việc quá hạn, '
        'không được trả lời là không có.\n'
        + _chat_task_context(user, now)
        + '\n'
        + plan_prompt_block(plan)
        + history_block(user)
        + f'\nCâu hỏi: {message}'
    )
