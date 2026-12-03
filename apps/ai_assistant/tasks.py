from datetime import timedelta

from celery import shared_task
from django.contrib.auth import get_user_model
from django.utils import timezone

from .models import AIInsight
from .services import AIServiceBridge


def _active_user(user_id):
    return get_user_model().objects.filter(pk=user_id, is_active=True).first()


@shared_task
def generate_deadline_insight(user_id, force=False):
    user = _active_user(user_id)
    if user is None:
        return None
    insight = AIServiceBridge.analyze_schedule_and_deadlines(user, force=force)
    return insight.pk if insight else None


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
