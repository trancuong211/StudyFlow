from django.test import SimpleTestCase

from apps.ai_assistant.intent import is_schedule_request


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
