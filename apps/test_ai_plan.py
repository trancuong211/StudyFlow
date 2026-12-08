import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from apps.ai_assistant.history import record_message
from apps.ai_assistant.intent import is_schedule_request
from apps.ai_assistant.models import AIConfiguration, AIInsight, ChatMessage
from apps.ai_assistant.plan import (
    PLAN_REPORT_ITEMS,
    PLAN_UI_BLOCKS,
    build_plan,
    plan_prompt_block,
)
from apps.ai_assistant.views import _chat_prompt
from apps.scheduler.undo import UNDO_KEY

User = get_user_model()

SERVICES = 'apps.ai_assistant.services'


def _make_config(user):
    config = AIConfiguration.objects.create(user=user, provider='openai')
    config.set_api_key('test-key')
    config.save()
    return config


def _stream_body(response):
    return b''.join(
        chunk.encode('utf-8') if isinstance(chunk, str) else chunk
        for chunk in response.streaming_content
    ).decode('utf-8')


class IntentTests(SimpleTestCase):
    """Nhận diện câu yêu cầu xếp lịch mà không cần gọi AI."""

    def test_schedule_phrases(self):
        for text in (
            'Lên kế hoạch học cho tuần này',
            'Xếp lại lịch giúp tôi',
            'Lập kế hoạch ôn thi',
            'Tối nay tôi nên ưu tiên việc nào?',
            'Chia thời gian học giúp tôi',
        ):
            self.assertTrue(is_schedule_request(text), text)

    def test_schedule_phrases_without_accents(self):
        self.assertTrue(is_schedule_request('Lich hoc cua toi the nao?'))

    def test_unrelated_questions(self):
        for text in (
            'Có task nào quá hạn không?',
            'Giải thích deadline là gì',
            'Môn Giải tích có mấy chương?',
        ):
            self.assertFalse(is_schedule_request(text), text)

    def test_negated_schedule_request(self):
        for text in (
            'Đừng xếp lịch, chỉ giải thích thôi',
            'Không cần lên kế hoạch đâu',
            'Không muốn xếp lịch lúc này',
        ):
            self.assertFalse(is_schedule_request(text), text)

    def test_empty_message(self):
        self.assertFalse(is_schedule_request(''))
        self.assertFalse(is_schedule_request('   '))


class PlanBuilderTests(SimpleTestCase):
    """Kế hoạch chỉ đọc từ preview, cắt gọn để prompt và thẻ không phình."""

    def setUp(self):
        self.user = SimpleNamespace(timezone='Asia/Ho_Chi_Minh')
        self.zone = ZoneInfo('Asia/Ho_Chi_Minh')

    def _proposal(self, task_id, start, minutes=60):
        return {
            'task_id': task_id,
            'title': f'Việc {task_id}',
            'start_time': start,
            'end_time': start + timedelta(minutes=minutes),
            'minutes': minutes,
        }

    def _build(self, proposals, report=None):
        with mock.patch('apps.ai_assistant.plan.ScheduleOptimizer') as optimizer_cls:
            optimizer_cls.return_value.preview.return_value = (proposals, report or [])
            plan = build_plan(self.user)
        self.preview_only = optimizer_cls
        return plan

    def test_uses_preview_not_run_and_caps_blocks(self):
        start = datetime(2026, 12, 14, 19, 0, tzinfo=self.zone)
        proposals = [
            self._proposal(index, start + timedelta(days=index // 2))
            for index in range(PLAN_UI_BLOCKS + 3)
        ]
        report = [
            {
                'task_id': index,
                'title': f'Thiếu {index}',
                'missing_minutes': 30,
                'reason': 'Không đủ thời gian',
            }
            for index in range(PLAN_REPORT_ITEMS + 2)
        ]
        plan = self._build(proposals, report)

        self.preview_only.return_value.preview.assert_called_once_with()
        self.preview_only.return_value.run.assert_not_called()
        self.assertEqual(len(plan['blocks']), PLAN_UI_BLOCKS)
        self.assertEqual(plan['total_blocks'], PLAN_UI_BLOCKS + 3)
        self.assertEqual(plan['remaining_blocks'], 3)
        self.assertEqual(plan['total_minutes'], (PLAN_UI_BLOCKS + 3) * 60)
        self.assertEqual(len(plan['report']), PLAN_REPORT_ITEMS)
        self.assertFalse(plan['applied'])

    def test_formats_time_in_user_zone_and_sorts(self):
        later = datetime(2026, 12, 14, 20, 0, tzinfo=self.zone)
        earlier = datetime(2026, 12, 14, 19, 0, tzinfo=self.zone)
        plan = self._build([self._proposal(2, later), self._proposal(1, earlier)])

        first = plan['blocks'][0]
        self.assertEqual(first['day'], 'T2 14/12')
        self.assertEqual(first['start'], '19:00')
        self.assertEqual(first['end'], '20:00')
        self.assertEqual(first['title'], 'Việc 1')
        self.assertEqual(first['minutes'], 60)

    def test_empty_plan_keeps_report(self):
        report = [{'task_id': 1, 'title': 'Việc 1', 'missing_minutes': 60, 'reason': 'x'}]
        plan = self._build([], report)

        self.assertEqual(plan['blocks'], [])
        self.assertEqual(plan['total_blocks'], 0)
        self.assertEqual(plan['total_minutes'], 0)
        self.assertEqual(plan['report'], report)

    def test_prompt_block_states_slots_are_fixed(self):
        start = datetime(2026, 12, 14, 19, 0, tzinfo=self.zone)
        plan = self._build([
            self._proposal(1, start),
        ], [{'task_id': 2, 'title': 'Việc 2', 'missing_minutes': 45, 'reason': 'Sát deadline'}])
        block = plan_prompt_block(plan)

        self.assertIn('Kế hoạch đề xuất do thuật toán StudyFlow tính', block)
        self.assertIn('T2 14/12', block)
        self.assertIn('19:00', block)
        self.assertIn('Việc 2', block)
        self.assertIn('45 phút', block)
        self.assertIn('không được đổi', block)


class PlanPromptTests(TestCase):
    """Prompt chỉ đổi khi có kế hoạch; chat thường giữ nguyên như trước."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='planner', email='planner@example.com', password='pass12345'
        )

    def _prompt(self, plan=None):
        return _chat_prompt(
            self.user, 'Lên kế hoạch học cho tuần này', plan=plan
        )

    def test_plan_block_added_before_question(self):
        plan = {
            'blocks': [
                {
                    'task_id': 1,
                    'title': 'Học Giải tích',
                    'day': 'T2 14/12',
                    'start': '19:00',
                    'end': '20:00',
                    'minutes': 60,
                }
            ],
            'report': [],
        }
        prompt = self._prompt(plan)

        self.assertIn('Kế hoạch đề xuất do thuật toán StudyFlow tính', prompt)
        self.assertIn('Học Giải tích', prompt)
        self.assertIn('không được đổi', prompt)
        self.assertLess(prompt.index('Kế hoạch đề xuất'), prompt.index('Câu hỏi:'))

    def test_prompt_without_plan_is_unchanged(self):
        prompt = self._prompt()

        self.assertNotIn('Kế hoạch đề xuất', prompt)
        self.assertIn('- (không có công việc đang mở)', prompt)
        self.assertEqual(prompt, _chat_prompt(self.user, 'Lên kế hoạch học cho tuần này'))


class ChatMetadataTests(TestCase):
    """Tin assistant mang kế hoạch để tải lại trang vẫn dựng được thẻ."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='meta', email='meta@example.com', password='pass12345'
        )

    def test_records_metadata(self):
        saved = record_message(
            self.user,
            ChatMessage.Role.ASSISTANT,
            'Kế hoạch của bạn',
            metadata={'plan': {'total_blocks': 2}},
        )
        saved.refresh_from_db()
        self.assertEqual(saved.metadata, {'plan': {'total_blocks': 2}})

    def test_metadata_defaults_to_empty_dict(self):
        saved = record_message(self.user, ChatMessage.Role.USER, 'hỏi')
        saved.refresh_from_db()
        self.assertEqual(saved.metadata, {})


class ChatPlanStreamTests(TestCase):
    """SSE: thẻ kế hoạch đi trước chữ, message_id đi sau để bật nút Áp dụng."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='streamplan', email='streamplan@example.com', password='pass12345'
        )
        self.client.force_login(self.user)
        _make_config(self.user)

    def _post(self, message, route='chat_stream'):
        return self.client.post(
            reverse(f'ai_assistant:{route}'),
            data=json.dumps({'message': message}),
            content_type='application/json',
        )

    def _empty_plan(self):
        return {
            'blocks': [],
            'total_blocks': 0,
            'total_minutes': 0,
            'report': [],
            'applied': False,
        }

    @mock.patch(f'{SERVICES}.AIServiceBridge.stream_chat')
    @mock.patch('apps.ai_assistant.views.build_plan')
    def test_plan_event_comes_before_deltas_and_saved_after(self, build, stream):
        build.return_value = self._empty_plan()
        stream.return_value = iter(['Xin ', 'chào'])

        body = _stream_body(self._post('Lên kế hoạch học cho tuần này'))

        self.assertIn('event: plan', body)
        self.assertLess(body.index('event: plan'), body.index('"delta": "Xin "'))
        self.assertIn('event: saved', body)
        self.assertIn('event: done', body)
        build.assert_called_once_with(self.user)

        saved = ChatMessage.objects.filter(
            user=self.user, role=ChatMessage.Role.ASSISTANT
        ).latest('id')
        self.assertEqual(saved.content, 'Xin chào')
        self.assertEqual(saved.metadata['plan']['total_blocks'], 0)

    @mock.patch(f'{SERVICES}.AIServiceBridge.stream_chat')
    @mock.patch('apps.ai_assistant.views.build_plan')
    def test_plain_question_has_no_plan_event(self, build, stream):
        stream.return_value = iter(['Chào bạn'])

        body = _stream_body(self._post('Có task nào quá hạn không?'))

        build.assert_not_called()
        self.assertNotIn('event: plan', body)
        self.assertIn('event: saved', body)
        saved = ChatMessage.objects.filter(
            user=self.user, role=ChatMessage.Role.ASSISTANT
        ).latest('id')
        self.assertEqual(saved.metadata, {})

    @mock.patch(f'{SERVICES}.AIServiceBridge.stream_chat')
    @mock.patch('apps.ai_assistant.views.build_plan')
    def test_failure_after_partial_text_still_saves_plan(self, build, stream):
        build.return_value = self._empty_plan()

        def partial():
            yield 'Đang '
            raise RuntimeError('boom')

        stream.return_value = partial()

        body = _stream_body(self._post('Xếp lại lịch giúp tôi'))

        self.assertIn('event: plan', body)
        self.assertIn('event: saved', body)
        self.assertIn('event: error', body)
        self.assertLess(body.index('event: saved'), body.index('event: error'))
        saved = ChatMessage.objects.filter(
            user=self.user, role=ChatMessage.Role.ASSISTANT
        ).latest('id')
        self.assertEqual(saved.content, 'Đang')
        self.assertEqual(saved.metadata['plan']['total_blocks'], 0)

    @mock.patch(f'{SERVICES}.AIServiceBridge.stream_chat')
    @mock.patch('apps.ai_assistant.views.build_plan')
    def test_preview_failure_falls_back_to_normal_chat(self, build, stream):
        build.side_effect = RuntimeError('preview hỏng')
        stream.return_value = iter(['Vẫn trả lời được'])

        body = _stream_body(self._post('Xếp lại lịch giúp tôi'))

        self.assertNotIn('event: plan', body)
        self.assertIn('event: done', body)
        self.assertIn('Vẫn trả lời được', body)

    @mock.patch(f'{SERVICES}.AIServiceBridge.stream_chat')
    @mock.patch('apps.ai_assistant.views.build_plan')
    def test_error_before_first_delta_saves_nothing(self, build, stream):
        build.return_value = self._empty_plan()
        stream.side_effect = RuntimeError('boom')

        body = _stream_body(self._post('Xếp lại lịch giúp tôi'))

        self.assertIn('event: plan', body)
        self.assertIn('event: error', body)
        self.assertNotIn('event: saved', body)
        self.assertFalse(
            ChatMessage.objects.filter(
                user=self.user, role=ChatMessage.Role.ASSISTANT
            ).exists()
        )

    @mock.patch(f'{SERVICES}.AIServiceBridge._call_provider')
    @mock.patch('apps.ai_assistant.views.build_plan')
    def test_send_endpoint_returns_plan_and_message_id(self, build, call):
        build.return_value = self._empty_plan()
        call.return_value = ({'reply': 'Kế hoạch đây'}, 'model-x')

        response = self._post('Lập kế hoạch ôn thi', route='chat_send')
        data = response.json()

        self.assertEqual(data['status'], 'success')
        self.assertEqual(data['reply'], 'Kế hoạch đây')
        self.assertEqual(data['plan']['total_blocks'], 0)
        self.assertTrue(ChatMessage.objects.filter(pk=data['message_id']).exists())


class ChatApplyTests(TestCase):
    """Áp dụng kế hoạch: đúng người, đúng một lần, không xoá lịch khi rỗng."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='apply', email='apply@example.com', password='pass12345'
        )
        self.other = User.objects.create_user(
            username='other', email='other@example.com', password='pass12345'
        )
        self.client.force_login(self.user)

    def _plan(self, total_blocks=2):
        return {
            'blocks': [
                {
                    'task_id': 1,
                    'title': 'Học Giải tích',
                    'day': 'T2 14/12',
                    'start': '19:00',
                    'end': '20:00',
                    'minutes': 60,
                }
            ],
            'total_blocks': total_blocks,
            'total_minutes': 60 * total_blocks,
            'report': [],
            'applied': False,
        }

    def _message(self, plan=None, user=None):
        return record_message(
            user or self.user,
            ChatMessage.Role.ASSISTANT,
            'Kế hoạch của bạn',
            metadata={'plan': plan if plan is not None else self._plan()},
        )

    def _apply(self, message_id):
        return self.client.post(
            reverse('ai_assistant:chat_apply'),
            data=json.dumps({'message_id': message_id}),
            content_type='application/json',
        )

    @mock.patch('apps.ai_assistant.views.ScheduleOptimizer')
    def test_apply_runs_optimizer_and_marks_message(self, optimizer_cls):
        optimizer_cls.return_value.run.return_value = [object(), object()]
        optimizer_cls.return_value.report = [{'title': 'Thiếu giờ'}]
        message = self._message()

        response = self._apply(message.pk)
        data = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(data['status'], 'success')
        self.assertEqual(data['created'], 2)
        self.assertEqual(data['missing'], 1)
        message.refresh_from_db()
        plan = message.metadata['plan']
        self.assertTrue(plan['applied'])
        self.assertEqual(plan['applied_created'], 2)
        self.assertIn('applied_at', plan)
        optimizer_cls.assert_called_once_with(self.user)
        optimizer_cls.return_value.run.assert_called_once_with(record_undo=False)

    @mock.patch('apps.ai_assistant.views.ScheduleOptimizer')
    def test_second_apply_does_not_run_optimizer_again(self, optimizer_cls):
        plan = self._plan()
        plan['applied'] = True
        plan['applied_created'] = 3
        message = self._message(plan)

        response = self._apply(message.pk)
        data = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(data['status'], 'already_applied')
        self.assertEqual(data['created'], 3)
        optimizer_cls.return_value.run.assert_not_called()

    @mock.patch('apps.ai_assistant.views.ScheduleOptimizer')
    def test_other_users_message_is_not_found(self, optimizer_cls):
        message = self._message(user=self.other)

        response = self._apply(message.pk)

        self.assertEqual(response.status_code, 404)
        optimizer_cls.return_value.run.assert_not_called()

    @mock.patch('apps.ai_assistant.views.ScheduleOptimizer')
    def test_message_without_plan_is_rejected(self, optimizer_cls):
        message = record_message(
            self.user, ChatMessage.Role.ASSISTANT, 'Không có kế hoạch'
        )

        response = self._apply(message.pk)

        self.assertEqual(response.status_code, 400)
        optimizer_cls.return_value.run.assert_not_called()

    @mock.patch('apps.ai_assistant.views.ScheduleOptimizer')
    def test_empty_plan_does_not_delete_schedule(self, optimizer_cls):
        message = self._message(self._plan(total_blocks=0))

        response = self._apply(message.pk)

        self.assertEqual(response.status_code, 400)
        optimizer_cls.return_value.run.assert_not_called()
        message.refresh_from_db()
        self.assertFalse(message.metadata['plan']['applied'])

    @mock.patch('apps.ai_assistant.views.ScheduleOptimizer')
    def test_optimizer_failure_keeps_message_unapplied(self, optimizer_cls):
        optimizer_cls.return_value.run.side_effect = RuntimeError('boom')
        message = self._message()

        response = self._apply(message.pk)

        self.assertEqual(response.status_code, 500)
        message.refresh_from_db()
        self.assertFalse(message.metadata['plan']['applied'])

    @mock.patch('apps.ai_assistant.views.ScheduleOptimizer')
    def test_parallel_apply_only_runs_optimizer_once(self, optimizer_cls):
        message = self._message()
        concurrent_response = {}

        def concurrent_run(*, record_undo=True):
            if optimizer_cls.return_value.run.call_count == 1:
                concurrent_response['response'] = self._apply(message.pk)
            return [object()]

        optimizer_cls.return_value.run.side_effect = concurrent_run
        optimizer_cls.return_value.report = []

        response = self._apply(message.pk)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            concurrent_response['response'].json()['status'],
            'already_applied',
        )
        self.assertEqual(optimizer_cls.return_value.run.call_count, 1)

    @mock.patch('apps.ai_assistant.views.ScheduleOptimizer')
    def test_zero_created_rolls_back_and_restores_undo_snapshot(self, optimizer_cls):
        message = self._message()
        snapshot_key = UNDO_KEY % self.user.pk
        old_snapshot = [{'title': 'Lịch cũ'}]
        cache.set(snapshot_key, old_snapshot, timeout=3600)

        def run_without_creation(*, record_undo=True):
            cache.set(snapshot_key, [], timeout=3600)
            return []

        optimizer_cls.return_value.run.side_effect = run_without_creation
        optimizer_cls.return_value.report = []

        response = self._apply(message.pk)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(cache.get(snapshot_key), old_snapshot)
        message.refresh_from_db()
        self.assertFalse(message.metadata['plan']['applied'])
        optimizer_cls.return_value.run.assert_called_once_with(record_undo=False)

    def test_get_is_not_allowed(self):
        response = self.client.get(reverse('ai_assistant:chat_apply'))
        self.assertEqual(response.status_code, 405)

    def test_invalid_payload_is_rejected(self):
        response = self.client.post(
            reverse('ai_assistant:chat_apply'),
            data=json.dumps({'message_id': 'abc'}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 400)


class ChatPageMergeTests(TestCase):
    """Một trang duy nhất: chat + rail phân tích + thẻ kế hoạch lưu được."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='merged', email='merged@example.com', password='pass12345'
        )
        self.client.force_login(self.user)
        _make_config(self.user)

    def _page(self):
        return self.client.get(reverse('ai_assistant:chat'))

    def _plan(self, applied=False, total_blocks=2):
        plan = {
            'blocks': [
                {
                    'task_id': 1,
                    'title': 'Học Giải tích',
                    'day': 'T2 14/12',
                    'start': '19:00',
                    'end': '20:00',
                    'minutes': 60,
                }
            ],
            'total_blocks': total_blocks,
            'total_minutes': 60 * total_blocks,
            'report': [],
            'applied': applied,
        }
        if applied:
            plan['applied_created'] = 2
        return plan

    def _save_plan(self, plan):
        return record_message(
            self.user,
            ChatMessage.Role.ASSISTANT,
            'Kế hoạch của bạn',
            metadata={'plan': plan},
        )

    def test_old_insights_url_redirects_to_chat(self):
        response = self.client.get(reverse('ai_assistant:insights'))
        self.assertRedirects(response, reverse('ai_assistant:chat'))

    def test_page_shows_recent_insights_and_actions(self):
        AIInsight.objects.create(
            user=self.user,
            insight_type=AIInsight.InsightType.DEADLINE_RISK,
            title='Nguy cơ trễ hạn môn Giải tích',
            content='Bạn còn 2 việc sát hạn.',
        )

        response = self._page()

        self.assertContains(response, 'Nguy cơ trễ hạn môn Giải tích')
        self.assertContains(response, 'Chạy phân tích mới')
        self.assertContains(response, reverse('ai_assistant:generate_insight'))
        self.assertContains(response, 'css/ai_chat_layout.css')

    def test_analysis_action_renders_in_chat_composer(self):
        response = self._page()

        self.assertContains(response, 'id="chat-analyze"')
        self.assertContains(response, 'id="chat-analysis-status"')
        self.assertContains(response, 'role="status" aria-live="polite"')
        self.assertContains(response, 'Chạy phân tích mới')

    @mock.patch('apps.ai_assistant.views.generate_deadline_insight.delay')
    @mock.patch('apps.ai_assistant.views._run_inline_without_worker', return_value=True)
    def test_ajax_analysis_returns_done_without_redirect(self, run_inline, enqueue):
        response = self.client.post(
            reverse('ai_assistant:generate_insight'),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'done')
        run_inline.assert_called_once()
        enqueue.assert_not_called()

    @mock.patch('apps.ai_assistant.views.generate_deadline_insight.delay')
    @mock.patch('apps.ai_assistant.views._run_inline_without_worker', return_value=False)
    def test_ajax_analysis_enqueues_optimizer(self, run_inline, enqueue):
        enqueue.return_value.id = 'analysis-task'

        response = self.client.post(
            reverse('ai_assistant:generate_insight'),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'pending')
        enqueue.assert_called_once_with(self.user.pk, True)

    def test_saved_plan_renders_card_with_apply_button(self):
        message = self._save_plan(self._plan())

        response = self._page()

        self.assertContains(response, 'chat-plan')
        self.assertContains(response, f'data-message-id="{message.pk}"')
        self.assertContains(response, 'Học Giải tích')
        self.assertContains(response, '19:00–20:00')
        self.assertContains(response, 'data-chat-apply')
        self.assertContains(response, reverse('scheduler:calendar'))

    def test_applied_plan_shows_status_without_apply_button(self):
        self._save_plan(self._plan(applied=True))

        response = self._page()

        self.assertContains(response, 'Đã áp dụng 2 khung')
        self.assertNotContains(response, 'data-chat-apply>')

    def test_empty_plan_hides_apply_button(self):
        self._save_plan(self._plan(total_blocks=0))

        response = self._page()

        self.assertContains(response, 'Chưa có khung')
        self.assertNotContains(response, 'data-chat-apply>')

    def test_plain_message_has_no_plan_card(self):
        record_message(self.user, ChatMessage.Role.ASSISTANT, 'Chào bạn')

        response = self._page()

        self.assertNotContains(response, 'class="chat-plan')
