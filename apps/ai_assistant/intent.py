"""Nhận diện câu chat có ý định xếp lại lịch học hay không.

Chạy thuần Python để không thêm lời gọi model trước khi stream; đoán sai chỉ ảnh
hưởng việc có hiện thẻ kế hoạch hay không, không thay đổi dữ liệu.
"""

import unicodedata

# Cụm từ được so khớp trên bản đã bỏ dấu, chữ thường.
SCHEDULE_PHRASES = (
    'xep lich',
    'xep lai',
    'sap xep',
    'sap lai',
    'len lich',
    'lap lich',
    'len ke hoach',
    'lap ke hoach',
    'ke hoach',
    'lich hoc',
    'lich on',
    'thoi khoa bieu',
    'phan bo thoi gian',
    'chia thoi gian',
    'bo tri thoi gian',
    'don bai',
    'don on',
    'doi lich',
    'doi khung',
    'chay lai lich',
    'tinh lai lich',
    'nen hoc gi',
    'hoc gi hom nay',
    'hoc gi tuan nay',
    'uu tien viec nao',
)

# Người dùng chủ động nói không muốn xếp lịch.
NEGATION_PHRASES = (
    'dung xep',
    'khong xep',
    'khong can xep',
    'khong muon xep',
    'chua can xep',
    'khoi xep',
    'khong can len ke hoach',
)


def _fold(text):
    lowered = (text or '').lower()
    decomposed = unicodedata.normalize('NFD', lowered)
    without_marks = ''.join(
        char for char in decomposed if unicodedata.category(char) != 'Mn'
    )
    return without_marks.replace('đ', 'd')


def is_schedule_request(message):
    """True khi câu nói có yêu cầu xếp/sắp lại lịch và không bị phủ định."""
    folded = _fold(message)
    if not folded.strip():
        return False
    if any(phrase in folded for phrase in NEGATION_PHRASES):
        return False
    return any(phrase in folded for phrase in SCHEDULE_PHRASES)
