from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts import two_factor
from apps.ai_assistant.models import AIConfiguration
from apps.courses.models import Course, Grade
from apps.notifications.models import Notification
from apps.resources.forms import ResourceForm
from apps.scheduler.availability import recurring_intervals
from apps.scheduler.models import BusyPeriod, BusyPeriodSkip
from apps.tasks.models import Task
from apps.tasks.nl import parse_task_text

User = get_user_model()


class MediumFeatureTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='medium', email='medium@example.com', password='ComplexPass123!'
        )
        self.client.force_login(self.user)

    def test_recurring_busy_respects_weekdays_and_skips(self):
        now = timezone.localtime()
        first = now + timedelta(days=(2 - now.weekday()) % 7 or 7)
        period = BusyPeriod.objects.create(
            user=self.user,
            title='CLB',
            start_time=first.replace(hour=18, minute=0, second=0, microsecond=0),
            end_time=first.replace(hour=19, minute=0, second=0, microsecond=0),
            repeats_weekly=True,
            repeat_weekdays=[2],
        )
        skip_date = first.date() + timedelta(days=7)
        BusyPeriodSkip.objects.create(period=period, occurrence_date=skip_date)
        start = now + timedelta(days=7)
        end = now + timedelta(days=28)
        slots = recurring_intervals(period, start, end)
        self.assertTrue(slots)
        self.assertNotIn(skip_date, [slot[0].date() for slot in slots])
        self.assertTrue(all(slot[0].weekday() == 2 for slot in slots))

    def test_natural_language_task_parser(self):
        now = timezone.localtime()
        parsed = parse_task_text('Nộp báo cáo Toán trước 20h ngày 10/12, gấp, 2 giờ', now=now)
        self.assertIn('báo cáo', parsed['title'].lower())
        self.assertEqual(parsed['deadline'].hour, 20)
        self.assertEqual(parsed['priority'], 4)
        self.assertEqual(parsed['estimated_duration'], 120)

    def test_quick_add_creates_task(self):
        response = self.client.post(
            reverse('tasks:quick_add'),
            {'text': 'Ôn thi Vật lý ngày mai lúc 19h, 90 phút'},
        )
        self.assertEqual(response.status_code, 302)
        task = Task.objects.get(user=self.user)
        self.assertIn('Vật lý', task.title)
        self.assertEqual(task.estimated_duration, 90)

    def test_resource_rejects_fake_pdf(self):
        form = ResourceForm(
            data={'title': 'Fake', 'url': ''},
            files={'file': SimpleUploadedFile('fake.pdf', b'not a pdf', content_type='application/pdf')},
            user=self.user,
        )
        self.assertFalse(form.is_valid())
        self.assertIn('file', form.errors)

    def test_course_weighted_gpa(self):
        course = Course.objects.create(user=self.user, name='Toán', credits=3)
        Grade.objects.create(course=course, component='Giữa kỳ', score=8, weight=40)
        Grade.objects.create(course=course, component='Cuối kỳ', score=9, weight=60)
        self.assertAlmostEqual(float(course.weighted_score), 8.6, places=2)
        self.assertEqual(course.gpa4, 4.0)

    def test_notifications_bulk_actions(self):
        Notification.objects.create(user=self.user, title='A', content='x')
        Notification.objects.create(user=self.user, title='B', content='y', is_read=True)
        response = self.client.post(reverse('notifications:read_all'))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Notification.objects.filter(user=self.user, is_read=False).exists())
        response = self.client.post(reverse('notifications:delete_all'))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Notification.objects.filter(user=self.user).exists())

    def test_two_factor_totp_roundtrip(self):
        secret = two_factor.generate_secret()
        code = two_factor.totp_code(secret)
        self.assertTrue(two_factor.verify(secret, code))
        self.assertFalse(two_factor.verify(secret, '000000'))

    def test_account_export_is_json_attachment(self):
        response = self.client.get(reverse('accounts:export'))
        self.assertEqual(response.status_code, 200)
        self.assertIn('attachment', response['Content-Disposition'])
        self.assertIn('account', response.json())

    def test_read_only_api_endpoints(self):
        Task.objects.create(
            user=self.user,
            title='API task',
            deadline=timezone.now() + timedelta(days=1),
        )
        for name in ('dashboard:api_tasks', 'dashboard:api_courses', 'dashboard:api_schedule'):
            response = self.client.get(reverse(name))
            self.assertEqual(response.status_code, 200)
            self.assertIn('results', response.json())

    def test_ai_breakdown_fallback_creates_subtasks(self):
        task = Task.objects.create(
            user=self.user,
            title='Viết tiểu luận',
            deadline=timezone.now() + timedelta(days=3),
        )
        response = self.client.post(reverse('tasks:breakdown', args=[task.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(task.subtasks.exists())

    def test_new_pages_render(self):
        course = Course.objects.create(user=self.user, name='Hoá', credits=3)
        for url in (
            reverse('courses:detail', args=[course.pk]),
            reverse('scheduler:busy_import'),
            reverse('accounts:two_factor_setup'),
            reverse('accounts:delete'),
            reverse('tasks:quick_add'),
            reverse('dashboard:stats'),
            reverse('dashboard:manifest'),
            reverse('dashboard:service_worker'),
            reverse('notifications:list'),
            reverse('ai_assistant:chat'),
        ):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)

    def test_chat_requires_ai_config(self):
        response = self.client.post(
            reverse('ai_assistant:chat_send'),
            data={'message': 'Tối nay nên học gì?'},
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 400)
        self.assertTrue(response.json()['needs_config'])

    def test_chat_returns_reply_when_ai_is_configured(self):
        config = AIConfiguration.objects.create(user=self.user, provider='openai')
        config.set_api_key('sk-test-key')
        config.save()
        with mock.patch(
            'apps.ai_assistant.views.AIServiceBridge._call_provider',
            return_value=({'reply': 'Học bài trước.'}, 'gpt-4o-mini'),
        ):
            response = self.client.post(
                reverse('ai_assistant:chat_send'),
                data={'message': 'Tối nay nên học gì?'},
                content_type='application/json',
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['reply'], 'Học bài trước.')

    def test_chat_page_shows_config_warning(self):
        response = self.client.get(reverse('ai_assistant:chat'))
        self.assertContains(response, 'Cấu hình AI ngay')
        self.assertContains(response, 'chat-composer')
        self.assertContains(response, 'chat-suggestion')

    def test_chat_prompt_includes_overdue_tasks(self):
        config = AIConfiguration.objects.create(user=self.user, provider='openai')
        config.set_api_key('sk-test-key')
        config.save()
        now = timezone.now()
        Task.objects.create(
            user=self.user, title='Nộp báo cáo', deadline=now - timedelta(days=2)
        )
        Task.objects.create(
            user=self.user, title='Ôn thi', deadline=now - timedelta(hours=3)
        )
        captured = {}

        def fake_provider(config, api_key, prompt, parse, **kwargs):
            captured['prompt'] = prompt
            return {'reply': 'ok'}, 'gpt-4o-mini'

        with mock.patch(
            'apps.ai_assistant.views.AIServiceBridge._call_provider',
            side_effect=fake_provider,
        ):
            response = self.client.post(
                reverse('ai_assistant:chat_send'),
                data={'message': 'Có task nào quá hạn không?'},
                content_type='application/json',
            )

        self.assertEqual(response.status_code, 200)
        prompt = captured['prompt']
        self.assertIn('quá hạn: 2', prompt)
        self.assertIn('[QUÁ HẠN 2 ngày]', prompt)
        self.assertIn('Nộp báo cáo', prompt)
        self.assertIn('Ôn thi', prompt)

    def test_drag_create_block_api(self):
        start = timezone.now() + timedelta(days=1)
        response = self.client.post(
            reverse('scheduler:api_create_block'),
            data={
                'start': start.isoformat(),
                'end': (start + timedelta(hours=1)).isoformat(),
                'title': 'Khung kéo chọn',
            },
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'success')
