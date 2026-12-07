import logging
from datetime import timedelta

from celery import shared_task
from django.contrib.auth import get_user_model
from django.utils import timezone

from .models import AIInsight
from .services import AIServiceBridge

logger = logging.getLogger(__name__)


def _active_user(user_id):
    return get_user_model().objects.filter(pk=user_id, is_active=True).first()


@shared_task
def generate_deadline_insight(user_id, force=False):
    user = _active_user(user_id)
    if user is None:
        return None
    insight = AIServiceBridge.analyze_schedule_and_deadlines(user, force=force)
    if insight is None:
        return None

    config = AIServiceBridge._get_user_config(user)
    if force and config and config.auto_schedule:
        from apps.scheduler.engine.optimizer import ScheduleOptimizer
        try:
            created = ScheduleOptimizer(user).run()
        except Exception:
            logger.exception('Tự động sắp lịch thất bại cho user_id=%s', user.pk)
        else:
            details = dict(insight.details or {})
            details['auto_scheduled_blocks'] = len(created)
            details['auto_scheduled_at'] = timezone.now().isoformat()
            insight.details = details
            insight.save(update_fields=['details'])
    return insight.pk


@shared_task
def generate_daily_summary(user_id, force=False):
    user = _active_user(user_id)
    if user is None:
        return None
    insight = AIServiceBridge.daily_summary(user, force=force)
    return insight.pk if insight else None


@shared_task
def prune_ai_insights(days=90):
    cutoff = timezone.now() - timedelta(days=days)
    deleted, _ = AIInsight.objects.filter(created_at__lt=cutoff).delete()
    return deleted
