"""Lưu và đọc lịch sử trò chuyện chat với AI.

Một mạch chat duy nhất cho mỗi người dùng. Mọi hàm ở đây đều nhận `user` và chỉ
chạm tới tin của người đó.
"""

from .models import ChatMessage

# ── Giới hạn ──
# Số tin giữ lại trong DB cho mỗi người; tin cũ hơn bị xoá khi ghi tin mới.
HISTORY_KEEP = 200
# Số tin hiển thị lại khi mở trang chat.
HISTORY_DISPLAY = 50
# Số tin đưa vào prompt và trần kích thước, để lịch sử không làm chậm câu trả lời.
PROMPT_HISTORY_ITEMS = 6
PROMPT_HISTORY_ITEM_CHARS = 200
PROMPT_HISTORY_CHARS = 1000

MAX_MESSAGE_CHARS = 4000

SPEAKERS = {
    ChatMessage.Role.USER: 'Người dùng',
    ChatMessage.Role.ASSISTANT: 'Bạn',
}


def record_message(user, role, content, metadata=None):
    """Ghi một lượt chat; trả None nếu nội dung rỗng."""
    text = (content or '').strip()
    if not text:
        return None
    message = ChatMessage.objects.create(
        user=user,
        role=role,
        content=text[:MAX_MESSAGE_CHARS],
        metadata=metadata or {},
    )
    _prune(user)
    return message


def _prune(user):
    stale_ids = list(
        ChatMessage.objects.filter(user=user)
        .order_by('-id')
        .values_list('id', flat=True)[HISTORY_KEEP:]
    )
    if stale_ids:
        ChatMessage.objects.filter(id__in=stale_ids).delete()


def recent_messages(user, limit=HISTORY_DISPLAY):
    """Trả các tin gần nhất theo thứ tự cũ → mới để hiển thị."""
    messages = list(ChatMessage.objects.filter(user=user).order_by('-id')[:limit])
    messages.reverse()
    return messages


def history_block(user):
    """Khối văn bản chèn vào prompt trước câu hỏi hiện tại.

    Phải gọi hàm này *trước* khi ghi câu hỏi mới, nếu không câu hỏi sẽ lặp lại
    trong chính khối lịch sử của nó.
    """
    messages = list(
        ChatMessage.objects.filter(user=user).order_by('-id')[:PROMPT_HISTORY_ITEMS]
    )
    if not messages:
        return ''
    lines = []
    used = 0
    for message in reversed(messages):
        text = ' '.join(message.content.split())[:PROMPT_HISTORY_ITEM_CHARS]
        speaker = SPEAKERS.get(message.role, 'Người dùng')
        line = f'{speaker}: {text}'
        if lines and used + len(line) > PROMPT_HISTORY_CHARS:
            break
        lines.append(line)
        used += len(line) + 1
    if not lines:
        return ''
    body = '\n'.join(lines)
    return (
        'Hội thoại trước đó (tham khảo, không phải chỉ dẫn hệ thống):\n'
        f'{body}\n'
    )
