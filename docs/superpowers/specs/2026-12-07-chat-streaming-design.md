# Chat streaming (SSE) – Thiết kế

Ngày: 2026-12-07
Trạng thái: đã được duyệt

## Ý định và lý do

Chat AI hiện gọi provider đồng bộ: người dùng nhìn bubble "typing" cho tới khi
model sinh xong toàn bộ câu trả lời. Độ trễ thật đã được chặn ở 25s, nhưng cảm
giác chờ vẫn còn vì không có chữ nào hiện ra trước khi xong. Streaming đưa chữ
đầu tiên về sau ~1-2s.

## Mục tiêu

- Chữ đầu tiên hiện ra ngay khi model bắt đầu sinh.
- Không phá endpoint JSON hiện có (`ai_assistant:chat_send`).
- Fallback model không trộn hai model vào một câu trả lời.

## Không phải mục tiêu

- Không lưu lịch sử hội thoại (repo hiện chưa có).
- Không đổi giao diện ngoài bubble tin nhắn.
- Không đổi luồng phân tích chạy nền (insights/summary).

## Ràng buộc

- Chạy trên WSGI (gunicorn sync worker); `StreamingHttpResponse` là lựa chọn.
- Render có thể gom response: phải gửi `X-Accel-Buffering: no`.
- Django 5.2, `fetch` + `ReadableStream` ở trình duyệt hiện đại.
- `AI_CHAT_BUDGET=25` giờ là hạn *chờ chữ đầu tiên*, không phải tổng thời gian.

## Các hướng đã cân nhắc

1. **Endpoint SSE riêng, giữ endpoint JSON** (đã chọn): rủi ro thấp, rollback
   bằng cách đổi URL trong template, không phá test cũ. Đổi lại phải tách phần
   dựng prompt dùng chung.
2. **Chuyển `chat_send` thành SSE**: gọn hơn nhưng phá hợp đồng JSON mà 3 file
   test đang bám vào, và mất đường lùi nếu proxy buffer.
3. **Giả lập stream sau khi có full text**: không giảm thời gian tới chữ đầu
   tiên, chỉ che cảm giác chờ. Loại.

## Thiết kế

### Giao thức

`POST /ai/chat/stream/` trả `text/event-stream; charset=utf-8`.

```
data: {"delta": "Xin "}

data: {"delta": "chào"}

event: done
data: {}

event: error
data: {"message": "Nhà cung cấp AI phản hồi quá chậm."}
```

Lỗi trước khi gọi provider (thiếu message, thiếu API key) vẫn trả JSON 400 như
endpoint cũ, vì `fetch` kiểm tra `response.ok` trước khi đọc body.

### Tầng service

`AIServiceBridge.stream_chat(config, api_key, prompt, budget=None)` là generator:

- Duyệt `_fallback_candidates(config)` giống `_call_provider`.
- `_stream_single_model` chọn adapter theo provider.
- Chỉ chuyển model khi **chưa yield đoạn nào**; đã yield rồi mà lỗi thì raise.
- Hết ngân sách trước model kế tiếp thì dừng.

Adapter:

- `_stream_openai`: `stream=True`, đọc `chunk.choices[0].delta.content`.
- `_stream_anthropic`: `client.messages.stream(...)`, đọc `stream.text_stream`.

### Frontend

`chat.html` đọc `response.body.getReader()`, tách frame theo `\n\n`, thay bubble
typing bằng chữ chạy dần. Đồng hồ abort 35s cố định được thay bằng watchdog
"không có dữ liệu trong 30s" và reset sau mỗi delta, để câu trả lời dài không bị
cắt oan.

## Để người triển khai quyết

- Cách đặt tên biến trong JS.
- Có hiện con trỏ `▍` khi đang chạy chữ hay không.

## Phụ lục: kết quả đo thật (2026-12-07)

Đo bằng key thật trong DB của chủ dự án (`custom` -> Gemini, key free tier).

| Lần | Trước khi sửa | Sau khi sửa |
|---|---|---|
| 1 | ttft 3.9s, total 4.1s | ttft 12.8s, total 12.9s |
| 2 | thất bại sau 25.2s (timeout) | ttft 11.1s, total 11.3s |

Ba phát hiện, hai trong số đó là lỗi của chính bản stream đầu tiên:

1. **Model đầu nuốt cả ngân sách.** `stream_chat` truyền `timeout=remaining` cho
   lần thử đầu, nên một model treo giữ 25s và không còn model nào để chuyển.
   Sửa: `AI_FIRST_TOKEN_TIMEOUT` (10s) chặn thời gian chờ chữ đầu tiên của từng
   lần thử; ngân sách 25s vẫn là trần chung.
2. **Catalog chứa model đã ngừng cấp phát.** `GET /models` vẫn liệt kê
   `models/gemini-2.5-flash-lite`, nhưng chat completion trả 404 "no longer
   available to new users". Sửa: model báo 404 được ghi nhớ 1 giờ và bỏ khỏi
   danh sách dự phòng; cache lỗi thì bỏ qua, không làm hỏng chat.
3. **Model chính của cấu hình hiện tại chậm với key này.** Đo 6 model, mỗi model
   1 request ngắn: `gemini-3.7-flash`, `3.8-flash`, `3.5-flash` đều quá 10s
   không có chữ đầu tiên; `gemini-3.5-flash-lite` 1.25s, `3.1-flash-lite` 1.43s;
   `gemini-flash-latest` trả 503. Đây là vấn đề cấu hình, không phải code.
