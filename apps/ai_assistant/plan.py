"""Dựng bản kế hoạch đề xuất từ thuật toán xếp lịch.

Module này chỉ đọc kết quả `preview()` (không ghi DB) và định dạng lại cho thẻ
trên giao diện cùng phần văn bản đưa vào prompt. AI không được đổi khung giờ.
"""

from django.utils import timezone

from apps.accounts.timezones import user_zone
from apps.scheduler.engine.optimizer import ScheduleOptimizer

# Số khung hiển thị trên thẻ và trong prompt; tổng thật vẫn được báo riêng.
PLAN_UI_BLOCKS = 12
# Số việc chưa xếp đủ thời gian đưa ra thẻ/prompt.
PLAN_REPORT_ITEMS = 5

WEEKDAY_LABELS = ('T2', 'T3', 'T4', 'T5', 'T6', 'T7', 'CN')


def build_plan(user):
    """Chạy preview và trả dict thuần JSON để lưu metadata / gửi SSE."""
    optimizer = ScheduleOptimizer(user)
    proposals, report = optimizer.preview()
    zone = user_zone(user)

    ordered = sorted(proposals, key=lambda item: item['start_time'])
    blocks = []
    total_minutes = 0
    for proposal in ordered:
        minutes = int(proposal.get('minutes') or 0)
        total_minutes += minutes
        if len(blocks) >= PLAN_UI_BLOCKS:
            continue
        start = proposal['start_time'].astimezone(zone)
        end = proposal['end_time'].astimezone(zone)
        blocks.append({
            'task_id': proposal.get('task_id'),
            'title': proposal.get('title') or '',
            'day': f'{WEEKDAY_LABELS[start.weekday()]} {start:%d/%m}',
            'start': f'{start:%H:%M}',
            'end': f'{end:%H:%M}',
            'minutes': minutes,
        })

    return {
        'generated_at': timezone.now().isoformat(),
        'days_ahead': optimizer.days_ahead,
        'block_minutes': optimizer.block_minutes,
        'break_minutes': optimizer.break_minutes,
        'blocks': blocks,
        'total_blocks': len(ordered),
        'remaining_blocks': max(0, len(ordered) - len(blocks)),
        'total_minutes': total_minutes,
        'report': [
            {
                'task_id': item.get('task_id'),
                'title': item.get('title') or '',
                'missing_minutes': int(item.get('missing_minutes') or 0),
                'reason': item.get('reason') or '',
            }
            for item in report[:PLAN_REPORT_ITEMS]
        ],
        'applied': False,
    }


def plan_prompt_block(plan):
    """Khối văn bản mô tả kế hoạch thật để model diễn giải."""
    if not plan:
        return ''

    lines = [
        'Kế hoạch đề xuất do thuật toán StudyFlow tính '
        '(khung giờ cố định, bạn không được đổi):'
    ]
    blocks = plan.get('blocks') or []
    if blocks:
        for block in blocks:
            lines.append(
                f"- {block['day']} {block['start']}–{block['end']}: "
                f"{block['title']} ({block['minutes']} phút)"
            )
    else:
        lines.append('- (không có khung học nào được tạo trong cửa sổ lập lịch)')

    report = plan.get('report') or []
    if report:
        lines.append('Chưa xếp đủ thời gian:')
        for item in report:
            lines.append(
                f"- {item['title']}: thiếu {item['missing_minutes']} phút — "
                f"{item['reason']}"
            )

    lines.append('Chỉ giải thích các khung trên; không đề xuất khung giờ khác.')
    return '\n'.join(lines) + '\n'
