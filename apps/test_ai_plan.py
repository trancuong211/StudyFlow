from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from apps.ai_assistant.intent import is_schedule_request
from apps.ai_assistant.plan import (
    PLAN_REPORT_ITEMS,
    PLAN_UI_BLOCKS,
    build_plan,
    plan_prompt_block,
)
from apps.ai_assistant.views import _chat_prompt

User = get_user_model()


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
