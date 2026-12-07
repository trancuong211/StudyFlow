from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.ai_assistant.forms import AIConfigurationForm
from apps.ai_assistant.models import AIConfiguration, AIInsight
from apps.ai_assistant.tasks import generate_deadline_insight
from apps.tasks.models import Task

User = get_user_model()


class AutoScheduleConfigTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='cfg', email='cfg@example.com', password='pass12345'
        )

    def test_default_is_on(self):
        config = AIConfiguration.objects.create(user=self.user)
        self.assertTrue(config.auto_schedule)

    def test_form_saves_toggle(self):
        config = AIConfiguration.objects.create(user=self.user)
        form = AIConfigurationForm(
            data={'provider': 'openai', 'model_name': '', 'base_url': '', 'is_active': 'on'},
            instance=config,
        )
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        config.refresh_from_db()
        self.assertFalse(config.auto_schedule)


class AutoScheduleTaskTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='runner', email='runner@example.com', password='pass12345'
        )
        Task.objects.create(
            user=self.user,
            title='Ôn thi',
            deadline=timezone.now() + timedelta(days=2),
            estimated_duration=60,
        )

    @mock.patch('apps.scheduler.engine.optimizer.ScheduleOptimizer.run')
    def test_auto_schedule_runs_and_records_count(self, run):
        run.return_value = [mock.Mock(), mock.Mock()]
        AIConfiguration.objects.create(user=self.user, auto_schedule=True)
        pk = generate_deadline_insight(self.user.pk, True)
        run.assert_called_once()
        insight = AIInsight.objects.get(pk=pk)
        self.assertEqual(insight.details.get('auto_scheduled_blocks'), 2)
        self.assertIn('auto_scheduled_at', insight.details)

    @mock.patch('apps.scheduler.engine.optimizer.ScheduleOptimizer.run')
    def test_auto_schedule_off(self, run):
        AIConfiguration.objects.create(user=self.user, auto_schedule=False)
        generate_deadline_insight(self.user.pk, True)
        run.assert_not_called()

    @mock.patch('apps.scheduler.engine.optimizer.ScheduleOptimizer.run')
    def test_cached_analysis_does_not_reschedule(self, run):
        run.return_value = []
        AIConfiguration.objects.create(user=self.user, auto_schedule=True)
        generate_deadline_insight(self.user.pk, True)
        run.reset_mock()
        generate_deadline_insight(self.user.pk, False)
        run.assert_not_called()

    @mock.patch('apps.scheduler.engine.optimizer.ScheduleOptimizer.run')
    def test_scheduler_error_does_not_break_analysis(self, run):
        run.side_effect = RuntimeError('boom')
        AIConfiguration.objects.create(user=self.user, auto_schedule=True)
        pk = generate_deadline_insight(self.user.pk, True)
        self.assertTrue(AIInsight.objects.filter(pk=pk).exists())


class InsightAutoScheduleBadgeTests(TestCase):
    def test_badge_shows_block_count(self):
        user = User.objects.create_user(
            username='viewer', email='viewer@example.com', password='pass12345'
        )
        AIInsight.objects.create(
            user=user,
            insight_type=AIInsight.InsightType.DEADLINE_RISK,
            title='Cảnh báo',
            content='Nội dung',
            details={'auto_scheduled_blocks': 3},
        )
        self.client.force_login(user)
        response = self.client.get(reverse('ai_assistant:insights'))
        self.assertContains(response, '3 khung học')
