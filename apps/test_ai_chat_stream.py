import json
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from apps.ai_assistant.models import AIConfiguration
from apps.ai_assistant.services import AIServiceBridge, ModelFallbackError

User = get_user_model()

SERVICES = 'apps.ai_assistant.services'


def _make_user(name):
    return User.objects.create_user(
        username=name, email=f'{name}@example.com', password='pass12345'
    )


def _make_config(user, **overrides):
    values = {
        'provider': 'custom',
        'model_name': 'main',
        'key_tier': 'paid',
        'model_catalog': [
            {'id': 'main', 'tier': 'paid'},
            {'id': 'alt-a', 'tier': 'paid'},
            {'id': 'alt-b', 'tier': 'paid'},
        ],
        'fallback_models': ['alt-a', 'alt-b'],
    }
    values.update(overrides)
    config = AIConfiguration.objects.create(user=user, **values)
    config.set_api_key('sk-test')
    config.save()
    return config


def _failing(exc):
    def generator():
        raise exc
        yield  # pragma: no cover - chỉ để hàm là generator

    return generator()


def _yielding(*deltas):
    return iter(deltas)


class CacheIsolatedTestCase(TestCase):
    """Cô lập cache giữa các test.

    Model bị provider báo 404 được ghi vào cache dùng chung của tiến trình; nếu
    không xoá, test này sẽ làm test khác thấy danh sách model dự phòng bị thiếu.
    """

    def setUp(self):
        super().setUp()
        cache.clear()

    def tearDown(self):
        cache.clear()
        super().tearDown()


class StreamProviderTests(CacheIsolatedTestCase):
    """stream_chat: chỉ đổi model khi chưa phát ra chữ nào."""

    def setUp(self):
        super().setUp()
        self.config = _make_config(_make_user('stream'))

    @mock.patch(f'{SERVICES}.AIServiceBridge._stream_single_model')
    def test_yields_deltas_in_order(self, stream):
        stream.return_value = _yielding('Xin ', 'chào', ' bạn')
        chunks = list(AIServiceBridge.stream_chat(self.config, 'k', 'p', budget=10))
        self.assertEqual(chunks, ['Xin ', 'chào', ' bạn'])
        self.assertEqual(stream.call_count, 1)

    @mock.patch(f'{SERVICES}.AIServiceBridge._stream_single_model')
    def test_falls_back_when_model_fails_before_first_delta(self, stream):
        class NotFound(Exception):
            status_code = 404

        stream.side_effect = [_failing(NotFound('404')), _yielding('ok')]
        chunks = list(AIServiceBridge.stream_chat(self.config, 'k', 'p', budget=10))
        self.assertEqual(chunks, ['ok'])
        self.assertEqual(stream.call_count, 2)

    @mock.patch(f'{SERVICES}.AIServiceBridge._stream_single_model')
    def test_falls_back_when_model_returns_nothing(self, stream):
        stream.side_effect = [_yielding(), _yielding('ok')]
        chunks = list(AIServiceBridge.stream_chat(self.config, 'k', 'p', budget=10))
        self.assertEqual(chunks, ['ok'])
        self.assertEqual(stream.call_count, 2)

    @mock.patch(f'{SERVICES}.AIServiceBridge._stream_single_model')
    def test_does_not_fall_back_after_first_delta(self, stream):
        class Auth(Exception):
            status_code = 401

        def partial():
            yield 'a'
            raise Auth('401')

        stream.return_value = partial()
        collected = []
        with self.assertRaises(Auth):
            for chunk in AIServiceBridge.stream_chat(
                self.config, 'k', 'p', budget=10
            ):
                collected.append(chunk)
        self.assertEqual(collected, ['a'])
        self.assertEqual(stream.call_count, 1)

    @mock.patch(f'{SERVICES}.AIServiceBridge._stream_single_model')
    def test_raises_last_error_when_every_model_fails(self, stream):
        stream.side_effect = [
            _failing(TimeoutError('slow')),
            _failing(TimeoutError('slow')),
            _failing(TimeoutError('slow')),
        ]
        with self.assertRaises(TimeoutError):
            list(AIServiceBridge.stream_chat(self.config, 'k', 'p', budget=10))

    @mock.patch(f'{SERVICES}.AIServiceBridge._stream_single_model')
    def test_stops_before_any_model_when_budget_is_gone(self, stream):
        with self.assertRaises(ModelFallbackError):
            list(AIServiceBridge.stream_chat(self.config, 'k', 'p', budget=0))
        stream.assert_not_called()


class StreamAdapterTests(CacheIsolatedTestCase):
    """Adapter provider: bỏ chunk rỗng, giữ đúng tham số stream."""

    def setUp(self):
        super().setUp()
        self.config = _make_config(_make_user('adapter'), provider='openai')

    @mock.patch('openai.OpenAI')
    def test_openai_skips_empty_and_none_deltas(self, ctor):
        ctor.return_value.chat.completions.create.return_value = iter([
            mock.Mock(choices=[mock.Mock(delta=mock.Mock(content=None))]),
            mock.Mock(choices=[]),
            mock.Mock(choices=[mock.Mock(delta=mock.Mock(content='Xin '))]),
            mock.Mock(choices=[mock.Mock(delta=mock.Mock(content='chào'))]),
        ])
        chunks = list(
            AIServiceBridge._stream_openai(
                'k', self.config, 'p', 'main', timeout=10
            )
        )
        self.assertEqual(chunks, ['Xin ', 'chào'])

    @mock.patch('openai.OpenAI')
    def test_openai_requests_stream_with_bounded_output(self, ctor):
        ctor.return_value.chat.completions.create.return_value = iter([])
        list(
            AIServiceBridge._stream_openai(
                'k', self.config, 'p', 'main', timeout=10
            )
        )
        kwargs = ctor.return_value.chat.completions.create.call_args.kwargs
        self.assertTrue(kwargs['stream'])
        self.assertEqual(kwargs['max_tokens'], settings.AI_MAX_OUTPUT_TOKENS)
        self.assertEqual(kwargs['timeout'], (settings.AI_CONNECT_TIMEOUT, 10))

    @mock.patch('anthropic.Anthropic')
    def test_anthropic_streams_text(self, ctor):
        opened = ctor.return_value.messages.stream.return_value.__enter__.return_value
        opened.text_stream = ['Xin ', 'chào']
        config = _make_config(_make_user('adapter-claude'), provider='anthropic')
        chunks = list(
            AIServiceBridge._stream_anthropic(
                'k', config, 'p', 'main', timeout=10
            )
        )
        self.assertEqual(chunks, ['Xin ', 'chào'])

    @mock.patch(f'{SERVICES}.AIServiceBridge._stream_anthropic')
    @mock.patch(f'{SERVICES}.AIServiceBridge._stream_openai')
    def test_single_model_dispatches_by_provider(self, openai_stream, anthropic_stream):
        AIServiceBridge._stream_single_model(
            self.config, 'k', 'p', 'main', timeout=5
        )
        openai_stream.assert_called_once()
        anthropic_stream.assert_not_called()


class FirstTokenCapTests(CacheIsolatedTestCase):
    """Model treo phải nhường chỗ, không được nuốt hết ngân sách chat.

    Đo thật ngày 2026-12-07: model đầu treo 25s làm cả câu trả lời thất bại dù
    model thứ ba vẫn dùng được — vì lần thử đầu được cấp `remaining` (= cả ngân sách).
    """

    def setUp(self):
        super().setUp()
        self.config = _make_config(_make_user('cap'))

    @mock.patch(f'{SERVICES}.AIServiceBridge._stream_single_model')
    def test_caps_wait_for_first_token(self, stream):
        stream.return_value = _yielding('ok')
        with self.settings(AI_CHAT_BUDGET=25, AI_FIRST_TOKEN_TIMEOUT=6):
            list(AIServiceBridge.stream_chat(self.config, 'k', 'p'))
        self.assertEqual(stream.call_args.kwargs['timeout'], 6)

    @mock.patch(f'{SERVICES}.AIServiceBridge._stream_single_model')
    def test_never_exceeds_remaining_budget(self, stream):
        stream.return_value = _yielding('ok')
        with self.settings(AI_CHAT_BUDGET=3, AI_FIRST_TOKEN_TIMEOUT=6):
            list(AIServiceBridge.stream_chat(self.config, 'k', 'p'))
        self.assertLessEqual(stream.call_args.kwargs['timeout'], 3)

    def test_hanging_models_leave_room_for_the_next_one(self):
        clock = {'now': 0.0}

        def hang(config, api_key, prompt, model_name, timeout=None):
            clock['now'] += timeout
            raise TimeoutError('treo')

        stream = mock.Mock(side_effect=hang)
        fake_time = mock.Mock()
        fake_time.monotonic.side_effect = lambda: clock['now']
        with mock.patch(f'{SERVICES}._time', fake_time), mock.patch(
            f'{SERVICES}.AIServiceBridge._stream_single_model', stream
        ), self.settings(AI_CHAT_BUDGET=25, AI_FIRST_TOKEN_TIMEOUT=10):
            with self.assertRaises(TimeoutError):
                list(AIServiceBridge.stream_chat(self.config, 'k', 'p'))
        self.assertEqual(stream.call_count, 3)


class BrokenModelTests(CacheIsolatedTestCase):
    """Model provider báo 404 phải được ghi nhớ để không thử lại mỗi câu hỏi."""

    def setUp(self):
        super().setUp()
        self.config = _make_config(_make_user('broken'))

    def test_missing_model_is_skipped_next_time(self):
        class NotFound(Exception):
            status_code = 404

        with mock.patch(f'{SERVICES}.AIServiceBridge._stream_single_model') as stream:
            stream.side_effect = [_failing(NotFound('404')), _yielding('ok')]
            chunks = list(AIServiceBridge.stream_chat(self.config, 'k', 'p'))
        self.assertEqual(chunks, ['ok'])
        self.assertEqual(
            AIServiceBridge._fallback_candidates(self.config), ['alt-a', 'alt-b']
        )

    def test_temporary_error_is_not_remembered(self):
        class Busy(Exception):
            status_code = 503

        with mock.patch(f'{SERVICES}.AIServiceBridge._stream_single_model') as stream:
            stream.side_effect = [_failing(Busy('503')), _yielding('ok')]
            list(AIServiceBridge.stream_chat(self.config, 'k', 'p'))
        self.assertEqual(
            AIServiceBridge._fallback_candidates(self.config),
            ['main', 'alt-a', 'alt-b'],
        )

    def test_keeps_primary_when_every_model_is_marked(self):
        for model in ('main', 'alt-a', 'alt-b'):
            AIServiceBridge._mark_model_unavailable(model)
        self.assertEqual(AIServiceBridge._fallback_candidates(self.config), ['main'])

    def test_cache_failure_does_not_break_selection(self):
        with mock.patch(f'{SERVICES}.cache.get', side_effect=RuntimeError('redis down')):
            self.assertEqual(
                AIServiceBridge._fallback_candidates(self.config),
                ['main', 'alt-a', 'alt-b'],
            )


def _stream_body(response):
    """Nối nội dung StreamingHttpResponse, chấp nhận cả str lẫn bytes."""
    return b''.join(
        chunk.encode('utf-8') if isinstance(chunk, str) else chunk
        for chunk in response.streaming_content
    ).decode('utf-8')


class ChatStreamViewTests(CacheIsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.user = _make_user('streamview')
        self.client.force_login(self.user)
        _make_config(self.user)

    def _post(self, message='hôm nay tôi nên học gì?'):
        return self.client.post(
            reverse('ai_assistant:chat_stream'),
            data=json.dumps({'message': message}),
            content_type='application/json',
        )

    @mock.patch(f'{SERVICES}.AIServiceBridge.stream_chat')
    def test_streams_deltas_as_event_stream(self, stream):
        stream.return_value = iter(['Xin ', 'chào'])
        response = self._post()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response['Content-Type'].startswith('text/event-stream'))
        self.assertEqual(response['X-Accel-Buffering'], 'no')
        body = _stream_body(response)
        self.assertIn('data: {"delta": "Xin "}', body)
        self.assertIn('data: {"delta": "chào"}', body)
        self.assertIn('event: done', body)

    @mock.patch(f'{SERVICES}.AIServiceBridge.stream_chat')
    def test_reports_error_event_with_reason(self, stream):
        class Slow(Exception):
            status_code = 408

        stream.side_effect = Slow('408')
        body = _stream_body(self._post())
        self.assertIn('event: error', body)
        self.assertIn(AIServiceBridge.failure_message('timeout'), body)

    def test_rejects_empty_message(self):
        response = self._post('   ')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['status'], 'error')

    def test_requires_api_key(self):
        other = _make_user('stream-nokey')
        self.client.force_login(other)
        response = self._post()
        self.assertEqual(response.status_code, 400)
        self.assertTrue(response.json().get('needs_config'))

    def test_chat_page_uses_stream_endpoint(self):
        response = self.client.get(reverse('ai_assistant:chat'))
        self.assertContains(response, reverse('ai_assistant:chat_stream'))


