import itertools
import json
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.ai_assistant.models import AIConfiguration
from apps.ai_assistant.services import AIServiceBridge

User = get_user_model()

SERVICES = 'apps.ai_assistant.services'


def _fake_clock(step=0.01):
    """Đồng hồ nhảy đều mỗi lần đọc, thay cho sleep thật khi test ngân sách."""
    ticks = itertools.count()
    return mock.Mock(side_effect=lambda: next(ticks) * step)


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


class ProviderBudgetTests(TestCase):
    """Ngân sách tổng phải chặn cả chuỗi fallback, không reset theo từng model."""

    def setUp(self):
        self.config = _make_config(_make_user('budget'))

    @mock.patch(f'{SERVICES}._time.monotonic', new_callable=_fake_clock)
    @mock.patch(f'{SERVICES}.AIServiceBridge._call_model_with_retries')
    def test_stops_trying_candidates_after_budget_exhausted(self, call, monotonic):
        call.side_effect = TimeoutError('slow')
        with self.assertRaises(TimeoutError):
            AIServiceBridge._call_provider(
                self.config, 'sk-test', 'p', lambda content: None, budget=0.015
            )
        self.assertEqual(call.call_count, 1)

    @mock.patch(f'{SERVICES}._time.monotonic', new_callable=_fake_clock)
    @mock.patch(f'{SERVICES}.AIServiceBridge._call_model_with_retries')
    def test_shrinks_timeout_for_each_later_candidate(self, call, monotonic):
        call.side_effect = TimeoutError('slow')
        with self.assertRaises(TimeoutError):
            AIServiceBridge._call_provider(
                self.config, 'sk-test', 'p', lambda content: None, budget=10
            )
        remaining = [c.kwargs['remaining'] for c in call.call_args_list]
        self.assertEqual(len(remaining), 3)
        self.assertEqual(remaining, sorted(remaining, reverse=True))
        self.assertLessEqual(remaining[0], 10)

    @override_settings(AI_TOTAL_BUDGET=12)
    @mock.patch(f'{SERVICES}._time.monotonic', new_callable=_fake_clock)
    @mock.patch(f'{SERVICES}.AIServiceBridge._call_model_with_retries')
    def test_default_budget_comes_from_settings(self, call, monotonic):
        call.side_effect = TimeoutError('slow')
        with self.assertRaises(TimeoutError):
            AIServiceBridge._call_provider(
                self.config, 'sk-test', 'p', lambda content: None
            )
        remaining = call.call_args.kwargs['remaining']
        self.assertGreater(remaining, 11)
        self.assertLessEqual(remaining, 12)


class PerAttemptTimeoutTests(TestCase):
    def setUp(self):
        self.config = _make_config(_make_user('timeout'))

    @mock.patch(f'{SERVICES}.AIServiceBridge._call_single_model')
    def test_timeout_never_exceeds_request_timeout(self, call):
        call.return_value = 'ok'
        AIServiceBridge._call_model_with_retries(
            self.config, 'sk-test', 'p', 'main', remaining=600
        )
        self.assertEqual(
            call.call_args.kwargs['timeout'], settings.AI_REQUEST_TIMEOUT
        )

    @mock.patch(f'{SERVICES}.AIServiceBridge._call_single_model')
    def test_timeout_follows_smaller_remaining_budget(self, call):
        call.return_value = 'ok'
        AIServiceBridge._call_model_with_retries(
            self.config, 'sk-test', 'p', 'main', remaining=7
        )
        self.assertAlmostEqual(call.call_args.kwargs['timeout'], 7, places=3)


class RetryBudgetTests(TestCase):
    """Retry chỉ được chạy khi còn đủ thời gian trong ngân sách."""

    def setUp(self):
        self.config = _make_config(_make_user('retry'))

    @mock.patch(f'{SERVICES}._time.sleep')
    @mock.patch(f'{SERVICES}.AIServiceBridge._call_single_model')
    def test_retries_transient_error_when_budget_allows(self, call, sleep):
        class Flaky(Exception):
            status_code = 503

        call.side_effect = [Flaky('503'), 'ok']
        result = AIServiceBridge._call_model_with_retries(
            self.config, 'sk-test', 'p', 'main', remaining=25
        )
        self.assertEqual(result, 'ok')
        self.assertEqual(call.call_count, 2)
        sleep.assert_called_once()

    @mock.patch(f'{SERVICES}._time.sleep')
    @mock.patch(f'{SERVICES}.AIServiceBridge._call_single_model')
    def test_stops_retrying_when_no_time_left(self, call, sleep):
        class Flaky(Exception):
            status_code = 503

        call.side_effect = Flaky('503')
        with self.assertRaises(Flaky):
            AIServiceBridge._call_model_with_retries(
                self.config, 'sk-test', 'p', 'main', remaining=1
            )
        self.assertEqual(call.call_count, 1)
        sleep.assert_not_called()


class ChatBudgetTests(TestCase):
    def setUp(self):
        self.user = _make_user('chatter')
        self.client.force_login(self.user)
        _make_config(self.user)

    @mock.patch(f'{SERVICES}.AIServiceBridge._call_provider')
    def test_chat_uses_its_own_budget(self, call):
        call.return_value = ({'reply': 'xin chào'}, 'main')
        response = self.client.post(
            reverse('ai_assistant:chat_send'),
            data=json.dumps({'message': 'hôm nay tôi cần làm gì?'}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(call.call_args.kwargs.get('budget'), settings.AI_CHAT_BUDGET)
        self.assertLess(settings.AI_CHAT_BUDGET, settings.AI_TOTAL_BUDGET)


class ChatErrorTests(TestCase):
    def setUp(self):
        self.user = _make_user('chatfail')
        self.client.force_login(self.user)
        _make_config(self.user)

    @mock.patch(f'{SERVICES}.AIServiceBridge._call_provider')
    def test_chat_reports_timeout_reason(self, call):
        class Slow(Exception):
            status_code = 408

        call.side_effect = Slow('408')
        response = self.client.post(
            reverse('ai_assistant:chat_send'),
            data=json.dumps({'message': 'hôm nay học gì?'}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 502)
        self.assertEqual(
            response.json()['message'], AIServiceBridge.failure_message('timeout')
        )


class ProviderClientTests(TestCase):
    """Timeout phải tách connect/read và output phải có trần."""

    def setUp(self):
        self.config = _make_config(_make_user('client'), provider='openai')

    @mock.patch('openai.OpenAI')
    def test_openai_uses_output_token_limit(self, ctor):
        AIServiceBridge._call_openai('sk-x', self.config, 'p', 'main', timeout=10)
        kwargs = ctor.return_value.chat.completions.create.call_args.kwargs
        self.assertEqual(kwargs['max_tokens'], settings.AI_MAX_OUTPUT_TOKENS)
        self.assertLessEqual(settings.AI_MAX_OUTPUT_TOKENS, 500)

    @mock.patch('openai.OpenAI')
    def test_openai_uses_split_connect_read_timeout(self, ctor):
        AIServiceBridge._call_openai('sk-x', self.config, 'p', 'main', timeout=10)
        self.assertEqual(
            ctor.call_args.kwargs['timeout'],
            (settings.AI_CONNECT_TIMEOUT, settings.AI_REQUEST_TIMEOUT),
        )
        kwargs = ctor.return_value.chat.completions.create.call_args.kwargs
        self.assertEqual(kwargs['timeout'], (settings.AI_CONNECT_TIMEOUT, 10))

    @mock.patch('anthropic.Anthropic')
    def test_anthropic_uses_split_connect_read_timeout(self, ctor):
        config = _make_config(_make_user('claude'), provider='anthropic')
        AIServiceBridge._call_anthropic('sk-x', config, 'p', 'main', timeout=10)
        kwargs = ctor.return_value.messages.create.call_args.kwargs
        self.assertEqual(kwargs['timeout'], (settings.AI_CONNECT_TIMEOUT, 10))
