"""Unit test cho StudyFlow: trang, bộ lọc, API block, AI fallback, completed_at, CSRF, múi giờ."""
import json
import os
import re
from datetime import date, datetime, timedelta
from datetime import timezone as dt_timezone
from unittest import mock

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from kombu.exceptions import OperationalError as KombuOperationalError

from apps.accounts.models import User
from apps.ai_assistant.models import AIConfiguration, AIInsight
from apps.calendar_sync.models import GoogleCalendarToken
from apps.courses.models import Course
from apps.scheduler.engine.optimizer import ScheduleOptimizer
from apps.scheduler.models import ScheduleBlock
from apps.tasks.models import Task

# 20:00 UTC = 03:00 ngày hôm sau theo giờ Asia/Ho_Chi_Minh
FIXED_NOW = datetime(2026, 1, 1, 20, 0, 0, tzinfo=dt_timezone.utc)
LOCAL_TODAY = date(2026, 1, 2)  # ngày hiện tại theo giờ VN tại FIXED_NOW


class SmokePageTests(TestCase):
    """Mục 1 & 5: mọi trang chính trả 200, bộ lọc tham số sai không gây 500."""

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username='smoke', password='pass12345')

    def setUp(self):
        self.client.force_login(self.user)

    def test_all_pages_return_200(self):
        paths = [
            '/',
            '/accounts/profile/',
            '/courses/',
            '/tasks/',
            '/scheduler/',
            '/pomodoro/',
            '/ai/chat/',
        ]
        for path in paths:
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200, f'{path} -> {response.status_code}')

    def test_invalid_filter_params_do_not_500(self):
        response = self.client.get('/tasks/?course=abc&priority=abc')
        self.assertEqual(response.status_code, 200)

    def test_invalid_status_filter_does_not_500(self):
        response = self.client.get('/tasks/?status=khong-ton-tai')
        self.assertEqual(response.status_code, 200)

    def test_sidebar_uses_existing_calendar_url(self):
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertNotIn('calendar_sync:sync', content)
        self.assertIn(reverse('calendar_sync:settings'), content)

    def test_sidebar_overlay_hidden_by_default(self):
        """Backdrop của sidebar không ở trạng thái mở mặc định."""
        content = self.client.get('/').content.decode()
        match = re.search(r'<div[^>]*id="sidebarBackdrop"[^>]*>', content)
        self.assertIsNotNone(match, 'không tìm thấy phần tử #sidebarBackdrop')
        self.assertNotIn('open', match.group(0))


class AuthProviderUITests(TestCase):
    @mock.patch(
        'apps.accounts.views._google_login_config',
        return_value={'web': {'client_id': 'client-id', 'client_secret': 'client-secret'}},
    )
    @mock.patch('apps.accounts.views.Flow.from_client_config')
    @mock.patch('apps.accounts.views.requests.get')
    def test_google_callback_session_survives_dashboard_redirect(
        self, userinfo_request, flow_factory, config
    ):
        email = 'google-session@example.com'
        user = User.objects.create_user(
            username='google-session', email=email, password='pass12345'
        )
        flow = mock.Mock()
        flow.credentials.token = 'access-token'
        flow_factory.return_value = flow
        userinfo_request.return_value.json.return_value = {
            'email': email,
            'email_verified': True,
            'name': 'Google Session',
        }

        session = self.client.session
        session['google_login_state'] = 'oauth-state'
        session['google_login_verifier'] = 'verifier'
        session.save()

        response = self.client.get(
            reverse('accounts:google_callback'),
            {'state': 'oauth-state', 'code': 'oauth-code'},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('dashboard:index'))
        self.assertEqual(
            self.client.session['_auth_user_backend'],
            'apps.accounts.backends.UsernameOrEmailBackend',
        )
        self.assertEqual(self.client.get(response.url).status_code, 200)
        config.assert_called_once()

    @mock.patch(
        'apps.accounts.views._google_login_config',
        return_value={'web': {'client_id': 'client-id', 'client_secret': 'client-secret'}},
    )
    @mock.patch('apps.accounts.views.Flow.from_client_config')
    def test_google_login_uses_canonical_google_scopes(self, from_client_config, config):
        flow = mock.Mock()
        flow.authorization_url.return_value = ('https://accounts.google.com/auth', 'oauth-state')
        flow.code_verifier = 'verifier'
        from_client_config.return_value = flow

        response = self.client.get(reverse('accounts:google_login'))

        self.assertEqual(response.status_code, 302)
        scopes = from_client_config.call_args.kwargs['scopes']
        self.assertIn('https://www.googleapis.com/auth/userinfo.email', scopes)
        self.assertIn('https://www.googleapis.com/auth/userinfo.profile', scopes)
        config.assert_called_once()

    @mock.patch('apps.accounts.views._google_login_config', return_value=None)
    def test_google_login_without_credentials_explains_configuration(self, config):
        response = self.client.get(reverse('accounts:google_login'), follow=True)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Đăng nhập Google chưa được cấu hình')
        config.assert_called_once()

    def test_login_google_action_is_separated_and_full_width(self):
        response = self.client.get(reverse('accounts:login'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'class="auth-divider"')
        self.assertContains(response, 'class="btn auth-google"')
        self.assertContains(response, 'Đăng nhập bằng Google')

    def test_register_google_action_is_separated_and_full_width(self):
        response = self.client.get(reverse('accounts:register'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'class="auth-divider"')
        self.assertContains(response, 'class="btn auth-google"')
        self.assertContains(response, 'Đăng ký bằng Google')


class TaskTests(TestCase):
    """Mục 7 & 9: completed_at theo form và trạng thái chuyển bằng POST."""

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username='taskuser', password='pass12345')
        cls.task = Task.objects.create(
            user=cls.user,
            title='Bài tập Toán',
            deadline=timezone.now() + timedelta(days=3),
            status=Task.Status.TODO,
        )

    def setUp(self):
        self.client.force_login(self.user)

    def _form_data(self, status, course_name=''):
        return {
            'course_name': course_name,
            'title': 'Bài tập Toán',
            'description': '',
            'priority': str(Task.Priority.HIGH),
            'estimated_duration': '60',
            'deadline': '2026-01-05T10:00',
            'status': status,
            'difficulty': str(Task.Difficulty.MEDIUM),
        }

    def test_completed_at_set_when_form_changes_to_completed(self):
        response = self.client.post(reverse('tasks:edit', args=[self.task.pk]), self._form_data('COMPLETED'))
        self.assertEqual(response.status_code, 302)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Task.Status.COMPLETED)
        self.assertIsNotNone(self.task.completed_at)

    def test_completed_at_cleared_when_form_changes_from_completed(self):
        self.task.mark_completed()
        self.assertIsNotNone(self.task.completed_at)
        response = self.client.post(reverse('tasks:edit', args=[self.task.pk]), self._form_data('TODO'))
        self.assertEqual(response.status_code, 302)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Task.Status.TODO)
        self.assertIsNone(self.task.completed_at)

    def test_toggle_status_get_returns_405(self):
        response = self.client.get(reverse('tasks:toggle_status', args=[self.task.pk]))
        self.assertEqual(response.status_code, 405)

    def test_toggle_status_post_sets_and_clears_completed_at(self):
        url = reverse('tasks:toggle_status', args=[self.task.pk])
        response = self.client.post(url)
        self.assertEqual(response.status_code, 302)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Task.Status.COMPLETED)
        self.assertIsNotNone(self.task.completed_at)

        response = self.client.post(url)
        self.assertEqual(response.status_code, 302)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Task.Status.TODO)
        self.assertIsNone(self.task.completed_at)

    def test_task_list_shows_complete_button(self):
        response = self.client.get(reverse('tasks:list'))
        self.assertContains(response, 'Hoàn thành')
        self.assertNotContains(response, 'Bỏ hoàn thành')

    def test_task_list_shows_undo_button_when_completed(self):
        self.task.mark_completed()
        response = self.client.get(reverse('tasks:list'))
        self.assertContains(response, 'Bỏ hoàn thành')

    def test_completed_tasks_sorted_last_in_all_tab(self):
        completed = Task.objects.create(
            user=self.user, title='Task da xong',
            deadline=timezone.now() - timedelta(days=5),
            status=Task.Status.COMPLETED,
        )
        response = self.client.get(reverse('tasks:list'))
        content = response.content.decode()
        self.assertLess(content.index(self.task.title), content.index(completed.title))

    def test_completed_tab_orders_by_completed_at_desc(self):
        older = Task.objects.create(
            user=self.user, title='Task cu', deadline=timezone.now() + timedelta(days=2),
            status=Task.Status.COMPLETED,
        )
        newer = Task.objects.create(
            user=self.user, title='Task moi', deadline=timezone.now() + timedelta(days=2),
            status=Task.Status.COMPLETED,
        )
        Task.objects.filter(pk=older.pk).update(completed_at=timezone.now())
        Task.objects.filter(pk=newer.pk).update(
            completed_at=timezone.now() - timedelta(hours=2)
        )
        response = self.client.get(reverse('tasks:list'), {'status': 'COMPLETED'})
        content = response.content.decode()
        self.assertLess(content.index(older.title), content.index(newer.title))

    def test_completed_task_shows_completion_time(self):
        completed_at = timezone.now() - timedelta(hours=2)
        self.task.status = Task.Status.COMPLETED
        self.task.completed_at = completed_at
        self.task.save()
        response = self.client.get(reverse('tasks:list'))
        expected = timezone.localtime(completed_at).strftime('%H:%M - %d/%m/%Y')
        self.assertContains(response, f'Đã hoàn thành lúc {expected}')

    def test_completed_task_without_timestamp_shows_plain_label(self):
        Task.objects.filter(pk=self.task.pk).update(
            status=Task.Status.COMPLETED, completed_at=None
        )
        response = self.client.get(reverse('tasks:list'))
        self.assertContains(response, 'Đã hoàn thành')
        self.assertNotContains(response, 'Đã hoàn thành lúc')


class TaskCourseInputTests(TestCase):
    """Ô "Môn học" ở form thêm/sửa task là ô text tự nhập (không còn dropdown)."""

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username='courseuser', password='pass12345')

    def setUp(self):
        self.client.force_login(self.user)

    def _data(self, course_name, title='Task mới'):
        return {
            'course_name': course_name,
            'title': title,
            'description': '',
            'priority': str(Task.Priority.MEDIUM),
            'estimated_duration': '45',
            'deadline': '2026-02-01T09:00',
            'status': Task.Status.TODO,
            'difficulty': str(Task.Difficulty.MEDIUM),
        }

    def test_create_form_renders_text_input_for_course(self):
        response = self.client.get(reverse('tasks:create'))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('name="course_name"', content)
        match = re.search(r'<input[^>]*name="course_name"[^>]*>', content)
        self.assertIsNotNone(match)
        self.assertIn('type="text"', match.group(0))
        self.assertNotIn('name="course"', content)

    def test_create_form_renders_every_required_field(self):
        content = self.client.get(reverse('tasks:create')).content.decode()
        for name in ('course_name', 'title', 'priority', 'estimated_duration',
                     'deadline', 'status', 'difficulty'):
            with self.subTest(field=name):
                self.assertIn(f'name="{name}"', content)

    def test_create_task_creates_new_course_by_name(self):
        response = self.client.post(reverse('tasks:create'), self._data('Đại số'))
        self.assertEqual(response.status_code, 302)
        task = Task.objects.get(title='Task mới')
        self.assertIsNotNone(task.course)
        self.assertEqual(task.course.name, 'Đại số')
        self.assertEqual(task.course.user_id, self.user.pk)

    def test_create_task_reuses_existing_course_case_insensitive(self):
        Course.objects.create(user=self.user, name='Vật lý')
        response = self.client.post(reverse('tasks:create'), self._data('  vậT LÝ  '))
        self.assertEqual(response.status_code, 302)
        task = Task.objects.get(title='Task mới')
        self.assertEqual(Course.objects.filter(user=self.user).count(), 1)
        self.assertEqual(task.course.name, 'Vật lý')

    def test_create_task_without_course_name(self):
        response = self.client.post(reverse('tasks:create'), self._data(''))
        self.assertEqual(response.status_code, 302)
        task = Task.objects.get(title='Task mới')
        self.assertIsNone(task.course)
        self.assertFalse(Course.objects.filter(user=self.user).exists())

    def test_create_task_defaults_difficulty_when_field_is_missing(self):
        data = self._data('')
        data.pop('difficulty')
        response = self.client.post(reverse('tasks:create'), data)
        self.assertEqual(response.status_code, 302)
        task = Task.objects.get(title='Task mới')
        self.assertEqual(task.difficulty, Task.Difficulty.MEDIUM)
    def test_create_task_auto_schedules_block_on_calendar(self):
        deadline = timezone.localtime(timezone.now() + timedelta(days=2))
        data = self._data('', title='Auto schedule task')
        data['deadline'] = deadline.strftime('%Y-%m-%dT%H:%M')
        response = self.client.post(reverse('tasks:create'), data)
        self.assertEqual(response.status_code, 302)
        task = Task.objects.get(title='Auto schedule task')
        self.assertTrue(task.schedule_blocks.exists())
        self.assertTrue(task.is_scheduled)

    def test_edit_form_prefills_course_name(self):
        course = Course.objects.create(user=self.user, name='Hóa học')
        task = Task.objects.create(
            user=self.user, course=course, title='Bài tập hóa',
            deadline=timezone.now() + timedelta(days=2),
        )
        content = self.client.get(reverse('tasks:edit', args=[task.pk])).content.decode()
        self.assertIn('name="course_name"', content)
        self.assertIn(f'value="{course.name}"', content)

    def test_edit_task_can_clear_course(self):
        course = Course.objects.create(user=self.user, name='Sinh học')
        task = Task.objects.create(
            user=self.user, course=course, title='Bài tập sinh',
            deadline=timezone.now() + timedelta(days=2),
        )
        response = self.client.post(reverse('tasks:edit', args=[task.pk]), self._data('', title='Bài tập sinh'))
        self.assertEqual(response.status_code, 302)
        task.refresh_from_db()
        self.assertIsNone(task.course)


class SchedulerTests(TestCase):
    """Mục 6 & 9: kéo–thả block, auto-schedule bằng POST."""

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username='scheduser', password='pass12345')
        cls.block = ScheduleBlock.objects.create(
            user=cls.user,
            title='Khung học',
            start_time=timezone.now() + timedelta(hours=1),
            end_time=timezone.now() + timedelta(hours=2),
        )

    def setUp(self):
        self.client.force_login(self.user)

    def _post_block(self, data):
        url = reverse('scheduler:api_update_block', args=[self.block.pk])
        return self.client.post(url, data=json.dumps(data), content_type='application/json')

    def test_update_block_with_null_end_does_not_400(self):
        response = self._post_block({
            'start': '2026-01-01T10:00:00+07:00',
            'end': None,
        })
        self.assertNotEqual(response.status_code, 400)
        self.assertEqual(response.status_code, 200)
        self.block.refresh_from_db()
        self.assertIsNotNone(self.block.start_time)

    def test_update_block_handles_z_suffix(self):
        response = self._post_block({
            'start': '2026-01-01T10:00:00Z',
            'end': '2026-01-01T11:00:00Z',
        })
        self.assertEqual(response.status_code, 200)
        self.block.refresh_from_db()
        self.assertEqual(self.block.end_time, datetime(2026, 1, 1, 11, 0, tzinfo=dt_timezone.utc))

    def test_update_block_end_before_start_returns_400(self):
        response = self._post_block({
            'start': '2026-01-01T11:00:00Z',
            'end': '2026-01-01T10:00:00Z',
        })
        self.assertEqual(response.status_code, 400)

    def test_update_block_without_end_keeps_old_end(self):
        old_end = self.block.end_time
        response = self._post_block({'start': '2026-01-01T10:00:00+07:00'})
        self.assertEqual(response.status_code, 200)
        self.block.refresh_from_db()
        self.assertEqual(self.block.end_time, old_end)

    def test_auto_schedule_get_returns_405(self):
        response = self.client.get(reverse('scheduler:auto_schedule'))
        self.assertEqual(response.status_code, 405)

    def test_auto_schedule_post_redirects(self):
        response = self.client.post(reverse('scheduler:auto_schedule'))
        self.assertEqual(response.status_code, 302)


class AIAssistantTests(TestCase):
    """Mục 4: AI service lỗi (non-200) vẫn trả insight, view không 500."""

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username='aiuser', password='pass12345')

    def setUp(self):
        self.client.force_login(self.user)

    def test_generate_insight_get_returns_405(self):
        response = self.client.get(reverse('ai_assistant:generate_insight'))
        self.assertEqual(response.status_code, 405)

    def test_generate_insight_without_key_redirects_to_settings(self):
        response = self.client.post(reverse('ai_assistant:generate_insight'))
        self.assertRedirects(response, reverse('ai_assistant:settings'))
        self.assertFalse(AIInsight.objects.filter(user=self.user).exists())

    def test_delete_insight_get_shows_confirmation_without_deleting(self):
        insight = AIInsight.objects.create(
            user=self.user,
            insight_type=AIInsight.InsightType.DEADLINE_RISK,
            title='Phân tích cần xóa',
            content='Nội dung',
        )

        response = self.client.get(reverse('ai_assistant:delete', args=[insight.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'không thể hoàn tác')
        self.assertTrue(AIInsight.objects.filter(pk=insight.pk).exists())

    def test_delete_insight_post_permanently_removes_owned_insight(self):
        insight = AIInsight.objects.create(
            user=self.user,
            insight_type=AIInsight.InsightType.DEADLINE_RISK,
            title='Phân tích cần xóa',
            content='Nội dung',
        )

        response = self.client.post(reverse('ai_assistant:delete', args=[insight.pk]))

        self.assertRedirects(response, reverse('ai_assistant:chat'))
        self.assertFalse(AIInsight.objects.filter(pk=insight.pk).exists())

    def test_delete_insight_cannot_delete_another_users_insight(self):
        other_user = User.objects.create_user(
            username='other-ai-user',
            email='other-ai-user@example.com',
            password='pass12345',
        )
        insight = AIInsight.objects.create(
            user=other_user,
            insight_type=AIInsight.InsightType.DEADLINE_RISK,
            title='Phân tích của người khác',
            content='Nội dung',
        )

        response = self.client.post(reverse('ai_assistant:delete', args=[insight.pk]))

        self.assertEqual(response.status_code, 404)
        self.assertTrue(AIInsight.objects.filter(pk=insight.pk).exists())

    def test_generate_insight_runs_inline_without_worker(self):
        config = AIConfiguration.objects.create(user=self.user, provider='openai')
        config.set_api_key('sk-user-key')
        config.save()
        message = mock.Mock(content='{"title": "Tiêu đề", "summary": "Đã phân tích", "advice": "Tiếp tục"}')
        fake_response = mock.Mock(choices=[mock.Mock(message=message)])
        fake_client = mock.Mock()
        fake_client.chat.completions.create.return_value = fake_response

        with mock.patch('apps.ai_assistant.views.settings.DEBUG', False), \
                mock.patch('apps.ai_assistant.views.settings.CELERY_TASK_ALWAYS_EAGER', False), \
                mock.patch('apps.ai_assistant.views.current_app.control.ping', return_value=[]), \
                mock.patch('openai.OpenAI', return_value=fake_client):
            response = self.client.post(reverse('ai_assistant:generate_insight'))

        self.assertRedirects(response, reverse('ai_assistant:chat'))
        insight = AIInsight.objects.get(user=self.user)
        self.assertEqual(insight.content, 'Đã phân tích')
        self.assertNotIn('ai_pending', self.client.session)

    def test_generate_insight_inline_when_broker_unreachable(self):
        config = AIConfiguration.objects.create(user=self.user, provider='openai')
        config.set_api_key('sk-user-key')
        config.save()
        message = mock.Mock(content='{"title": "Tiêu đề", "summary": "Đã phân tích", "advice": "Tiếp tục"}')
        fake_response = mock.Mock(choices=[mock.Mock(message=message)])
        fake_client = mock.Mock()
        fake_client.chat.completions.create.return_value = fake_response

        with mock.patch('apps.ai_assistant.views.settings.DEBUG', False), \
                mock.patch('apps.ai_assistant.views.settings.CELERY_TASK_ALWAYS_EAGER', False), \
                mock.patch(
                    'apps.ai_assistant.views.current_app.control.ping',
                    side_effect=KombuOperationalError('redis down'),
                ), \
                mock.patch('openai.OpenAI', return_value=fake_client), \
                self.assertLogs('apps.ai_assistant.views', level='WARNING') as logs:
            response = self.client.post(reverse('ai_assistant:generate_insight'))

        self.assertRedirects(response, reverse('ai_assistant:chat'))
        self.assertTrue(AIInsight.objects.filter(user=self.user).exists())
        broker_logs = [r for r in logs.records if 'broker Celery' in r.getMessage()]
        self.assertTrue(broker_logs)
        self.assertIsNone(broker_logs[0].exc_info)

    def test_generate_insight_queues_when_worker_is_available(self):
        config = AIConfiguration.objects.create(user=self.user, provider='openai')
        config.set_api_key('sk-user-key')
        config.save()
        queued = mock.Mock(id='task-123')

        with mock.patch('apps.ai_assistant.views.settings.DEBUG', True), \
                mock.patch('apps.ai_assistant.views.settings.CELERY_TASK_ALWAYS_EAGER', False), \
                mock.patch(
                    'apps.ai_assistant.views.current_app.control.ping',
                    return_value=[{'worker': {'ok': 'pong'}}],
                ), \
                mock.patch(
                    'apps.ai_assistant.views.generate_deadline_insight.delay',
                    return_value=queued,
                ) as delay:
            response = self.client.post(reverse('ai_assistant:generate_insight'))

        self.assertRedirects(response, reverse('ai_assistant:chat'))
        delay.assert_called_once_with(self.user.pk, True)
        self.assertEqual(self.client.session['ai_pending']['task_id'], 'task-123')

    def test_analysis_status_reports_failed_task(self):
        session = self.client.session
        session['ai_pending'] = {
            'kind': AIInsight.InsightType.DEADLINE_RISK,
            'since': timezone.now().isoformat(),
            'task_id': 'task-failed',
        }
        session.save()
        failed_result = mock.Mock()
        failed_result.failed.return_value = True
        failed_result.result = RuntimeError('task failed')

        with mock.patch(
            'apps.ai_assistant.views.current_app.AsyncResult',
            return_value=failed_result,
        ):
            response = self.client.get(reverse('ai_assistant:analysis_status'))

        self.assertEqual(response.json(), {'status': 'failed'})
        self.assertNotIn('ai_pending', self.client.session)

    def test_generate_insight_with_key_and_model_error_falls_back_to_rules(self):
        config = AIConfiguration.objects.create(user=self.user, provider='openai')
        config.set_api_key('sk-user-key')
        config.save()
        with mock.patch('openai.OpenAI', side_effect=Exception('boom')):
            response = self.client.post(reverse('ai_assistant:generate_insight'))
        self.assertEqual(response.status_code, 302)
        insight = AIInsight.objects.get(user=self.user)
        self.assertEqual(insight.source, 'rules')
        self.assertEqual(insight.details.get('fallback_reason'), 'ai_error')

    def test_generate_insight_with_non_json_content_still_creates_insight(self):
        config = AIConfiguration.objects.create(user=self.user, provider='openai')
        config.set_api_key('sk-user-key')
        config.save()
        message = mock.Mock(content='phan hoi khong phai json')
        fake_response = mock.Mock(choices=[mock.Mock(message=message)])
        fake_client = mock.Mock()
        fake_client.chat.completions.create.return_value = fake_response
        with mock.patch('openai.OpenAI', return_value=fake_client):
            response = self.client.post(reverse('ai_assistant:generate_insight'))
        self.assertEqual(response.status_code, 302)
        insight = AIInsight.objects.filter(user=self.user).latest('created_at')
        self.assertEqual(insight.content, 'phan hoi khong phai json')
        self.assertEqual(insight.source, 'openai')

    def test_generate_insight_with_truncated_json_falls_back_to_rules(self):
        config = AIConfiguration.objects.create(user=self.user, provider='openai')
        config.set_api_key('sk-user-key')
        config.save()
        message = mock.Mock(content='{"title": "Cảnh báo", "summary": "Bạn có 1 công việc đã')
        fake_response = mock.Mock(choices=[mock.Mock(message=message)])
        fake_client = mock.Mock()
        fake_client.chat.completions.create.return_value = fake_response

        with mock.patch('openai.OpenAI', return_value=fake_client):
            response = self.client.post(reverse('ai_assistant:generate_insight'))

        self.assertEqual(response.status_code, 302)
        insight = AIInsight.objects.get(user=self.user)
        self.assertEqual(insight.source, 'rules')
        self.assertEqual(insight.details.get('fallback_reason'), 'bad_response')
        self.assertNotIn('{"title"', insight.content)

    def test_daily_summary_without_key_redirects_to_settings(self):
        response = self.client.post(reverse('ai_assistant:daily_summary'))
        self.assertRedirects(response, reverse('ai_assistant:settings'))
        self.assertFalse(
            AIInsight.objects.filter(user=self.user, insight_type='DAILY_SUMMARY').exists()
        )

    def test_daily_summary_with_key_uses_model(self):
        config = AIConfiguration.objects.create(user=self.user, provider='openai')
        config.set_api_key('sk-user-key')
        config.save()
        message = mock.Mock(content='{"title": "Tóm tắt AI", "summary": "Nội dung", "advice": "Cố lên", "risk_level": "LOW"}')
        fake_response = mock.Mock(choices=[mock.Mock(message=message)])
        fake_client = mock.Mock()
        fake_client.chat.completions.create.return_value = fake_response
        with mock.patch('openai.OpenAI', return_value=fake_client):
            response = self.client.post(reverse('ai_assistant:daily_summary'))
        self.assertEqual(response.status_code, 302)
        insight = AIInsight.objects.filter(user=self.user, insight_type='DAILY_SUMMARY').latest('created_at')
        self.assertEqual(insight.title, 'Tóm tắt AI')
        self.assertEqual(insight.source, 'openai')

    def test_insights_page_returns_200(self):
        response = self.client.get(reverse('ai_assistant:chat'))
        self.assertEqual(response.status_code, 200)

    def test_ai_settings_page_returns_200(self):
        response = self.client.get(reverse('ai_assistant:settings'))
        self.assertEqual(response.status_code, 200)

    def test_ai_settings_saves_encrypted_key(self):
        response = self.client.post(reverse('ai_assistant:settings'), {
            'provider': 'openai',
            'model_name': 'gpt-4o-mini',
            'api_key': 'sk-secret-1234',
            'is_active': 'on',
        })
        self.assertEqual(response.status_code, 302)
        config = AIConfiguration.objects.get(user=self.user)
        self.assertTrue(config.has_api_key)
        self.assertNotIn('sk-secret-1234', config.api_key_encrypted)
        self.assertEqual(config.get_api_key(), 'sk-secret-1234')
        self.assertEqual(config.key_hint, '...1234')

    def test_ai_settings_hides_model_until_key_present(self):
        response = self.client.get(reverse('ai_assistant:settings'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="model-field" class="field hidden"')

    def test_ai_settings_custom_requires_base_url_and_model(self):
        response = self.client.post(reverse('ai_assistant:settings'), {
            'provider': 'custom',
            'model_name': '',
            'base_url': '',
            'is_active': 'on',
        })
        self.assertEqual(response.status_code, 200)
        self.assertIn('base_url', response.context['form'].errors)
        self.assertIn('model_name', response.context['form'].errors)

    def test_models_endpoint_requires_api_key(self):
        response = self.client.post(reverse('ai_assistant:models'), {'provider': 'openai'})
        self.assertEqual(response.status_code, 400)
        self.assertIn('error', response.json())

    def test_models_endpoint_lists_models_with_tiers(self):
        fake_response = mock.Mock(status_code=200)
        fake_response.json.return_value = {
            'data': [
                {
                    'id': 'meta-llama/llama-3-8b-instruct:free',
                    'name': 'Llama 3 Free',
                    'pricing': {'prompt': '0', 'completion': '0'},
                },
                {
                    'id': 'openai/gpt-4o',
                    'name': 'GPT-4o',
                    'pricing': {'prompt': '0.000005', 'completion': '0.000015'},
                },
            ]
        }

        with mock.patch('apps.ai_assistant.views.requests.get', return_value=fake_response):
            response = self.client.post(reverse('ai_assistant:models'), {
                'provider': 'custom',
                'base_url': 'https://openrouter.ai/api/v1',
                'api_key': 'sk-test-key',
            })

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['count'], 2)
        tiers = {model['id']: model['tier'] for model in payload['models']}
        self.assertEqual(tiers['meta-llama/llama-3-8b-instruct:free'], 'free')
        self.assertEqual(tiers['openai/gpt-4o'], 'paid')
        self.assertEqual(payload['models'][0]['tier'], 'free')

    def test_models_endpoint_detects_openrouter_free_key(self):
        models_response = mock.Mock(status_code=200)
        models_response.json.return_value = {
            'data': [
                {'id': 'meta-llama/llama-3-8b-instruct:free', 'pricing': {'prompt': '0', 'completion': '0'}},
                {'id': 'openai/gpt-4o', 'pricing': {'prompt': '0.000005', 'completion': '0.000015'}},
            ]
        }
        key_response = mock.Mock(status_code=200)
        key_response.json.return_value = {'data': {'is_free_tier': True}}

        def fake_get(url, **kwargs):
            return key_response if url.endswith('/key') else models_response

        with mock.patch('apps.ai_assistant.views.requests.get', side_effect=fake_get):
            response = self.client.post(reverse('ai_assistant:models'), {
                'provider': 'custom',
                'base_url': 'https://openrouter.ai/api/v1',
                'api_key': 'sk-or-free',
            })

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['key_tier'], 'free')
        self.assertEqual(payload['key_tier_label'], 'Miễn phí')

    def test_models_endpoint_detects_openrouter_paid_key(self):
        models_response = mock.Mock(status_code=200)
        models_response.json.return_value = {'data': [{'id': 'openai/gpt-4o'}]}
        key_response = mock.Mock(status_code=200)
        key_response.json.return_value = {'data': {'is_free_tier': False}}

        def fake_get(url, **kwargs):
            return key_response if url.endswith('/key') else models_response

        with mock.patch('apps.ai_assistant.views.requests.get', side_effect=fake_get):
            response = self.client.post(reverse('ai_assistant:models'), {
                'provider': 'custom',
                'base_url': 'https://openrouter.ai/api/v1',
                'api_key': 'sk-or-paid',
            })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['key_tier'], 'paid')

    def test_detect_key_tier_heuristics(self):
        from apps.ai_assistant.model_catalog import detect_key_tier

        self.assertEqual(detect_key_tier('openai', '', 'sk-x')['tier'], 'paid')
        self.assertEqual(detect_key_tier('custom', 'https://api.groq.com/openai/v1', 'gsk-x')['tier'], 'free')
        self.assertEqual(detect_key_tier('openai', 'https://api.groq.com/openai/v1', 'gsk-x')['tier'], 'free')
        self.assertEqual(detect_key_tier('openai', 'https://generativelanguage.googleapis.com/v1beta/openai/', 'gm-x')['tier'], 'free')
        self.assertEqual(detect_key_tier('custom', '', 'x')['tier'], 'unknown')

    def test_user_config_uses_own_key_not_fastapi(self):
        config = AIConfiguration.objects.create(user=self.user, provider='openai')
        config.set_api_key('sk-user-key')
        config.save()

        message = mock.Mock(content='{"title": "Tiêu đề AI", "summary": "Tóm tắt", "advice": "Lời khuyên"}')
        fake_response = mock.Mock(choices=[mock.Mock(message=message)])
        fake_client = mock.Mock()
        fake_client.chat.completions.create.return_value = fake_response

        with mock.patch('openai.OpenAI', return_value=fake_client) as openai_cls, \
                mock.patch('apps.ai_assistant.services.requests.post') as post:
            response = self.client.post(reverse('ai_assistant:generate_insight'))

        self.assertEqual(response.status_code, 302)
        openai_cls.assert_called_once()
        post.assert_not_called()
        insight = AIInsight.objects.filter(user=self.user).latest('created_at')
        self.assertEqual(insight.title, 'Tiêu đề AI')
        self.assertEqual(insight.content, 'Tóm tắt')


class TimeZoneTests(TestCase):
    """Mục 8: đầu/cuối ngày và khởi tạo lịch theo giờ địa phương."""

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username='tzuser', password='pass12345')

    def setUp(self):
        self.client.force_login(self.user)

    def test_dashboard_today_bounds_use_local_day(self):
        # 00:00 đúng giờ VN ngày 02/01 → phải thuộc "hôm nay"
        block_midnight = ScheduleBlock.objects.create(
            user=self.user,
            title='Đúng 00:00 VN',
            start_time=timezone.make_aware(datetime(2026, 1, 2, 0, 0)),
            end_time=timezone.make_aware(datetime(2026, 1, 2, 0, 30)),
        )
        # 01:00 giờ VN ngày 02/01 (nằm trong "hôm nay" theo VN nhưng trước 20:00 UTC)
        block_today = ScheduleBlock.objects.create(
            user=self.user,
            title='Sáng sớm VN',
            start_time=timezone.make_aware(datetime(2026, 1, 2, 1, 0)),
            end_time=timezone.make_aware(datetime(2026, 1, 2, 2, 0)),
        )
        # 23:59 giờ VN ngày 01/01 (hôm trước theo VN)
        block_yesterday = ScheduleBlock.objects.create(
            user=self.user,
            title='Đêm hôm trước',
            start_time=timezone.make_aware(datetime(2026, 1, 1, 23, 59)),
            end_time=timezone.make_aware(datetime(2026, 1, 1, 23, 59, 30)),
        )

        with mock.patch('apps.dashboard.views.timezone.now', return_value=FIXED_NOW):
            response = self.client.get(reverse('dashboard:index'))

        self.assertEqual(response.status_code, 200)
        today_blocks = list(response.context['today_schedule_blocks'])
        self.assertIn(block_midnight, today_blocks)
        self.assertIn(block_today, today_blocks)
        self.assertNotIn(block_yesterday, today_blocks)

    def test_optimizer_starts_from_local_date_and_covers_7_days(self):
        with mock.patch('apps.scheduler.engine.optimizer.timezone.now', return_value=FIXED_NOW):
            optimizer = ScheduleOptimizer(user=self.user)
            self.assertEqual(optimizer.start_date, LOCAL_TODAY)
            slots = optimizer.find_free_slots([])

        days = sorted({slot_start.date() for slot_start, _ in slots})
        self.assertEqual(len(days), 7, f'chỉ có {len(days)} ngày: {days}')
        self.assertEqual(days[0], LOCAL_TODAY)
        self.assertEqual(days[-1], LOCAL_TODAY + timedelta(days=6))

    def test_optimizer_first_slot_starts_after_local_midnight(self):
        with mock.patch('apps.scheduler.engine.optimizer.timezone.now', return_value=FIXED_NOW):
            optimizer = ScheduleOptimizer(user=self.user)
            slots = optimizer.find_free_slots([])
        first_start = min(slot_start for slot_start, _ in slots)
        self.assertEqual(first_start, timezone.make_aware(datetime(2026, 1, 2, 8, 0)))


class CalendarOAuthTests(TestCase):
    """Mục 11: luồng OAuth thật — thiếu config / state sai thì báo lỗi, không lưu token giả."""

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username='googleuser', password='pass12345')

    def setUp(self):
        self.client.force_login(self.user)

    def test_connect_without_credentials_shows_error(self):
        env = {'GOOGLE_CLIENT_ID': '', 'GOOGLE_CLIENT_SECRET': ''}
        with mock.patch.dict(os.environ, env):
            response = self.client.get(reverse('calendar_sync:connect'))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(GoogleCalendarToken.objects.filter(user=self.user).exists())
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_google_connected)

    def test_callback_with_wrong_state_is_rejected(self):
        self.session = self.client.session
        self.session['google_oauth_state'] = 'state-moi-ghi-nho'
        self.session.save()
        response = self.client.get(
            reverse('calendar_sync:oauth2callback'),
            {'code': 'abc123', 'state': 'state-sai'},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(GoogleCalendarToken.objects.filter(user=self.user).exists())
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_google_connected)

    def test_callback_without_code_is_rejected(self):
        response = self.client.get(reverse('calendar_sync:oauth2callback'))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(GoogleCalendarToken.objects.filter(user=self.user).exists())
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_google_connected)
