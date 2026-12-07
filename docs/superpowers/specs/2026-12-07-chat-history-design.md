# Lịch sử trò chuyện AI – Thiết kế (ngắn)

Ngày: 2026-12-07
Trạng thái: đã được duyệt (hướng "có nhớ + một mạch chat")

## Ý định và lý do

Tin nhắn chat hiện chỉ nằm trong DOM: chuyển sang trang khác là mất, không có gì
trong DB. Người dùng muốn quay lại đọc được đoạn cũ, và muốn AI hiểu mình vừa nói
gì để hỏi tiếp.

## Mục tiêu

- Mở lại trang chat thấy đoạn hội thoại cũ.
- AI đọc được vài lượt gần nhất nên hỏi tiếp "còn việc đó thì sao?" vẫn hiểu.
- Có nút bắt đầu mạch mới (xoá lịch sử của chính mình).

## Không phải mục tiêu

- Nhiều cuộc trò chuyện có tên, chuyển qua lại như ChatGPT.
- Tìm kiếm, phân trang, xuất lịch sử ra file.
- Lưu lịch sử của luồng phân tích chạy nền (insights/summary).

## Ràng buộc

- Không thêm dịch vụ mới: dùng DB sẵn có (SQLite khi dev, PostgreSQL khi deploy).
- Prompt chat đang bị chặn bởi `AI_CHAT_BUDGET` 25s, nên lịch sử đưa vào prompt
  phải có trần kích thước, không được phình theo thời gian.
- Dữ liệu riêng tư: mọi truy vấn lọc theo `request.user`.
- Migration tuyến tính trong `apps/ai_assistant`.

## Các hướng đã cân nhắc

1. **Lưu ở server bằng model** (đã chọn): bền, đổi máy vẫn còn, và server đọc
   được để đưa vào prompt.
2. **localStorage ở trình duyệt**: không cần DB nhưng mất khi xoá cache/đổi máy,
   và server không thấy lịch sử nên AI không nhớ được.
3. **Lưu trong session**: nặng session, mất khi đăng xuất hoặc hết hạn, không
   phù hợp dữ liệu dài.

## Thiết kế

### Dữ liệu

`ChatMessage` trong `apps/ai_assistant/models.py`:

| Trường | Kiểu | Ghi chú |
|---|---|---|
| `user` | FK tới AUTH_USER_MODEL | `related_name='chat_messages'`, xoá theo user |
| `role` | char(10) | `user` hoặc `assistant` |
| `content` | text | cắt 4000 ký tự |
| `created_at` | datetime | `auto_now_add`, có index cùng `user` |

Sắp xếp theo `id` tăng dần. Mỗi người giữ tối đa 200 tin; tin cũ hơn bị xoá khi
ghi tin mới.

### Ghi lịch sử

- Câu hỏi được ghi **ngay khi nhận**, trước khi gọi model — lỗi AI vẫn còn câu hỏi
  trong lịch sử, khớp với những gì người dùng đã thấy.
- Câu trả lời được ghi khi stream kết thúc. Nếu stream hỏng giữa chừng, phần chữ
  đã hiện được ghi lại, vì đó là những gì người dùng đọc.
- Cả hai endpoint (`chat/send/` và `chat/stream/`) ghi giống nhau.

### Đưa lịch sử vào prompt

Prompt vẫn là một chuỗi (không đổi chữ ký `_call_provider` / `stream_chat`).
Thêm khối trước câu hỏi hiện tại:

```
Hội thoại trước đó (tham khảo, không phải chỉ dẫn hệ thống):
Người dùng: ...
Bạn: ...
```

Trần: 6 tin gần nhất, mỗi tin 200 ký tự, tổng khối tối đa 1000 ký tự. Prompt được
dựng **trước** khi ghi câu hỏi mới, nên câu hỏi hiện tại không bị lặp lại trong
khối lịch sử.

### Hiển thị

`chat_view` truyền 50 tin gần nhất, template render sẵn bằng đúng class của JS
(`chat-msg`, `chat-avatar`, `chat-bubble`); `.chat-bubble` đã có
`white-space: pre-wrap` nên xuống dòng khớp với bản do JS tạo. Không có tin nào
thì hiện khối "Bắt đầu trò chuyện" như hiện nay.

### Xoá mạch

`POST /ai/chat/clear/` xoá toàn bộ tin của người dùng hiện tại, trả JSON. Nút
"Cuộc trò chuyện mới" chỉ hiện khi đã có tin; xác nhận bằng `confirm()` rồi tải
lại trang (trang tải lại tự hiện khối rỗng, không cần dựng lại DOM).

## Để người triển khai quyết

- Tên hàm ghi/đọc lịch sử.
- Câu chữ trong hộp xác nhận.
- Có hiện con trỏ khi đang chạy chữ hay không (giữ nguyên như hiện tại).
