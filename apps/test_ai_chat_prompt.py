from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from apps.ai_assistant.views import _chat_prompt
from apps.tasks.models import Task

User = get_user_model()


class ChatPromptTests(TestCase):
    """Prompt chat phải gọn: ít dòng task hơn nhưng vẫn báo đúng tổng số."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='prompt', email='p@example.com', password='pass12345'
        )
        now = timezone.now()
        self.overdue_titles = []
        for index in range(20):
            title = f'Quá hạn số {index}'
            self.overdue_titles.append(title)
            Task.objects.create(
                user=self.user, title=title,
                deadline=now - timedelta(days=index + 1),
            )
        for index in range(20):
            Task.objects.create(
                user=self.user, title=f'Sắp tới số {index}',
                deadline=now + timedelta(days=index + 1),
            )

    def _prompt(self):
        return _chat_prompt(self.user, 'Tối nay tôi nên ưu tiên việc nào?')

    def _task_lines(self, prompt):
        return [line for line in prompt.splitlines() if line.startswith('- [')]

    def test_caps_listed_tasks_at_ten(self):
        self.assertEqual(len(self._task_lines(self._prompt())), 10)

    def test_still_reports_real_totals(self):
        prompt = self._prompt()
        self.assertIn('Tổng công việc đang mở: 40', prompt)
        self.assertIn('quá hạn: 20', prompt)

    def test_lists_overdue_before_upcoming(self):
        lines = self._task_lines(self._prompt())
        self.assertTrue(all('QUÁ HẠN' in line for line in lines[:5]))
        self.assertTrue(all('[còn ' in line for line in lines[5:]))
        # Quá hạn lâu nhất đứng đầu vì danh sách sắp theo hạn tăng dần.
        self.assertIn('Quá hạn số 19', lines[0])

    def test_asks_for_short_answer(self):
        self.assertIn('120 từ', self._prompt())

    def test_prompt_stays_under_2200_chars(self):
        """Chặn hồi quy: prompt không được phình lại như trước (2831 ký tự)."""
        self.assertLess(len(self._prompt()), 2200)
