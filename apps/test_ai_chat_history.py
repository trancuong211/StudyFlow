import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.ai_assistant.history import (
    PROMPT_HISTORY_CHARS,
    PROMPT_HISTORY_ITEMS,
    record_message,
    recent_messages,
)
from apps.ai_assistant.models import ChatMessage

User = get_user_model()

SERVICES = 'apps.ai_assistant.services'


def _make_user(name):
    return User.objects.create_user(
        username=name, email=f'{name}@example.com', password='pass12345'
    )


class ChatHistoryStoreTests(TestCase):
    """Ghi/đọc lịch sử: cắt khoảng trắng, giới hạn số tin, tách theo người dùng."""

    def setUp(self):
        self.user = _make_user('history')

    def test_records_trimmed_message(self):
        message = record_message(self.user, ChatMessage.Role.USER, '  xin chào  ')
        self.assertEqual(message.content, 'xin chào')
        self.assertEqual(message.role, 'user')
        self.assertEqual(ChatMessage.objects.count(), 1)

    def test_ignores_empty_content(self):
        self.assertIsNone(record_message(self.user, ChatMessage.Role.USER, '   '))
        self.assertEqual(ChatMessage.objects.count(), 0)

    def test_truncates_very_long_content(self):
        message = record_message(self.user, ChatMessage.Role.USER, 'x' * 5000)
        self.assertEqual(len(message.content), 4000)

    def test_recent_messages_returns_oldest_first(self):
        for index in range(3):
            record_message(self.user, ChatMessage.Role.USER, f'tin {index}')
        contents = [m.content for m in recent_messages(self.user, 10)]
        self.assertEqual(contents, ['tin 0', 'tin 1', 'tin 2'])

    def test_recent_messages_limits_and_keeps_newest(self):
        for index in range(5):
            record_message(self.user, ChatMessage.Role.USER, f'tin {index}')
        contents = [m.content for m in recent_messages(self.user, 2)]
        self.assertEqual(contents, ['tin 3', 'tin 4'])

    def test_keeps_only_two_hundred_messages(self):
        for index in range(205):
            record_message(self.user, ChatMessage.Role.USER, f'tin {index}')
        self.assertEqual(ChatMessage.objects.filter(user=self.user).count(), 200)
        newest = ChatMessage.objects.filter(user=self.user).order_by('id').last()
        self.assertEqual(newest.content, 'tin 204')

    def test_does_not_mix_users(self):
        other = _make_user('history-other')
        record_message(other, ChatMessage.Role.USER, 'của người khác')
        record_message(self.user, ChatMessage.Role.USER, 'của tôi')
        contents = [m.content for m in recent_messages(self.user, 10)]
        self.assertEqual(contents, ['của tôi'])


class ChatHistoryPromptBlockTests(TestCase):
    """Khối lịch sử đưa vào prompt phải có trần kích thước."""

    def setUp(self):
        self.user = _make_user('history-prompt')

    def _prompt(self):
        from apps.ai_assistant.views import _chat_prompt

        return _chat_prompt(self.user, 'Tối nay tôi nên ưu tiên việc nào?')

    def test_prompt_without_history_is_unchanged(self):
        self.assertNotIn('Hội thoại trước đó', self._prompt())
        self.assertIn(
            '- (không có công việc đang mở)\n\nCâu hỏi: ', self._prompt()
        )

    def test_history_block_separated_from_question_by_blank_line(self):
        record_message(self.user, ChatMessage.Role.USER, 'tin cũ')
        prompt = self._prompt()
        self.assertIn('\n\nCâu hỏi: Tối nay tôi nên ưu tiên việc nào?', prompt)

    def test_prompt_includes_previous_turns_with_speakers(self):
        record_message(self.user, ChatMessage.Role.USER, 'Tôi đang ôn môn Giải tích')
        record_message(self.user, ChatMessage.Role.ASSISTANT, 'Bạn nên ôn chương 3')
        prompt = self._prompt()
        self.assertIn('Hội thoại trước đó', prompt)
        self.assertIn('Người dùng: Tôi đang ôn môn Giải tích', prompt)
        self.assertIn('Bạn: Bạn nên ôn chương 3', prompt)

    def test_history_block_has_a_hard_cap(self):
        for index in range(20):
            record_message(self.user, ChatMessage.Role.USER, f'đoạn hội thoại {index} ' * 20)
        prompt = self._prompt()
        block = prompt.split('Hội thoại trước đó')[1].split('Câu hỏi:')[0]
        self.assertLessEqual(len(block), PROMPT_HISTORY_CHARS + 200)
        self.assertLessEqual(block.count('\n'), PROMPT_HISTORY_ITEMS + 3)

    def test_question_is_not_repeated_in_history_block(self):
        prompt = self._prompt()
        self.assertNotIn('Câu hỏi: Tối nay tôi nên ưu tiên việc nào?', prompt.split('Câu hỏi:')[0])


def _make_config(user):
    from apps.ai_assistant.models import AIConfiguration

    config = AIConfiguration.objects.create(
        user=user,
        provider='custom',
        model_name='main',
        key_tier='paid',
        model_catalog=[{'id': 'main', 'tier': 'paid'}],
        fallback_models=[],
    )
    config.set_api_key('sk-test')
    config.save()
    return config


def _consume(response):
    return b''.join(
        chunk.encode('utf-8') if isinstance(chunk, str) else chunk
        for chunk in response.streaming_content
    ).decode('utf-8')


class ChatRecordingTests(TestCase):
    """Hai endpoint chat đều phải để lại dấu vết trong lịch sử."""

    def setUp(self):
        self.user = _make_user('record')
        self.client.force_login(self.user)
        _make_config(self.user)

    def _post(self, url_name, message):
        return self.client.post(
            reverse(f'ai_assistant:{url_name}'),
            data=json.dumps({'message': message}),
            content_type='application/json',
        )

    def _stored(self):
        return list(
            ChatMessage.objects.filter(user=self.user).values_list('role', 'content')
        )

    @mock.patch(f'{SERVICES}.AIServiceBridge._call_provider')
    def test_send_records_question_and_reply(self, call):
        call.return_value = ({'reply': 'Bạn nên ôn chương 3'}, 'main')
        response = self._post('chat_send', 'Tôi nên ôn gì?')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self._stored(), [
            ('user', 'Tôi nên ôn gì?'),
            ('assistant', 'Bạn nên ôn chương 3'),
        ])

    @mock.patch(f'{SERVICES}.AIServiceBridge.stream_chat')
    def test_stream_records_question_and_joined_reply(self, stream):
        stream.return_value = iter(['Xin ', 'chào', ' bạn'])
        response = self._post('chat_stream', 'Chào AI')
        _consume(response)
        self.assertEqual(self._stored(), [
            ('user', 'Chào AI'),
            ('assistant', 'Xin chào bạn'),
        ])

    @mock.patch(f'{SERVICES}.AIServiceBridge.stream_chat')
    def test_stream_error_before_any_delta_keeps_only_question(self, stream):
        stream.side_effect = RuntimeError('boom')
        _consume(self._post('chat_stream', 'Câu hỏi bị lỗi'))
        self.assertEqual(self._stored(), [('user', 'Câu hỏi bị lỗi')])

    @mock.patch(f'{SERVICES}.AIServiceBridge.stream_chat')
    def test_stream_error_midway_keeps_what_user_saw(self, stream):
        def partial():
            yield 'phần đã hiện'
            raise RuntimeError('boom')

        stream.return_value = partial()
        _consume(self._post('chat_stream', 'Câu hỏi dài'))
        self.assertEqual(self._stored(), [
            ('user', 'Câu hỏi dài'),
            ('assistant', 'phần đã hiện'),
        ])

    @mock.patch(f'{SERVICES}.AIServiceBridge.stream_chat')
    def test_second_question_sees_first_turn_in_prompt(self, stream):
        stream.return_value = iter(['ok'])
        _consume(self._post('chat_stream', 'Tôi đang ôn Giải tích'))
        _consume(self._post('chat_stream', 'Thế còn chương 3 thì sao?'))
        prompt = stream.call_args.args[2]
        self.assertIn('Người dùng: Tôi đang ôn Giải tích', prompt)
        self.assertIn('Bạn: ok', prompt)
        self.assertNotIn('Thế còn chương 3 thì sao?\nBạn:', prompt)


class ChatHistoryPageTests(TestCase):
    """Mở lại trang chat phải thấy đoạn cũ thay vì khối rỗng."""

    def setUp(self):
        self.user = _make_user('page')
        self.client.force_login(self.user)
        _make_config(self.user)

    def _page(self):
        return self.client.get(reverse('ai_assistant:chat'))

    def test_renders_saved_conversation(self):
        record_message(self.user, ChatMessage.Role.USER, 'Câu hỏi cũ')
        record_message(self.user, ChatMessage.Role.ASSISTANT, 'Trả lời cũ')
        response = self._page()
        self.assertContains(response, 'Câu hỏi cũ')
        self.assertContains(response, 'Trả lời cũ')
        self.assertContains(response, 'chat-msg--user')
        self.assertContains(response, 'chat-msg--assistant')
        self.assertNotContains(response, 'Bắt đầu trò chuyện')

    def test_keeps_empty_state_without_history(self):
        self.assertContains(self._page(), 'Bắt đầu trò chuyện')

    def test_shows_clear_button_only_with_history(self):
        self.assertNotContains(self._page(), 'id="chat-clear"')
        record_message(self.user, ChatMessage.Role.USER, 'một tin')
        response = self._page()
        self.assertContains(response, 'id="chat-clear"')
        self.assertContains(response, 'Cuộc trò chuyện mới')
        self.assertContains(response, reverse('ai_assistant:chat_clear'))

    def test_limits_rendered_messages(self):
        for index in range(60):
            record_message(self.user, ChatMessage.Role.USER, f'tin-{index:04d}')
        response = self._page()
        self.assertContains(response, 'tin-0059')
        self.assertNotContains(response, 'tin-0000')


class ChatClearTests(TestCase):
    """Nút 'Cuộc trò chuyện mới' chỉ xoá tin của chính người gọi."""

    def setUp(self):
        self.user = _make_user('clear')
        self.other = _make_user('clear-other')
        self.client.force_login(self.user)
        _make_config(self.user)

    def test_clear_removes_only_own_messages(self):
        record_message(self.user, ChatMessage.Role.USER, 'của tôi')
        record_message(self.other, ChatMessage.Role.USER, 'của người khác')
        response = self.client.post(reverse('ai_assistant:chat_clear'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(ChatMessage.objects.filter(user=self.user).count(), 0)
        self.assertEqual(ChatMessage.objects.filter(user=self.other).count(), 1)

    def test_clear_requires_post(self):
        response = self.client.get(reverse('ai_assistant:chat_clear'))
        self.assertEqual(response.status_code, 405)

    def test_clear_requires_login(self):
        self.client.logout()
        response = self.client.post(reverse('ai_assistant:chat_clear'))
        self.assertEqual(response.status_code, 302)
