# Chat History Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Giữ lại hội thoại chat giữa các lần chuyển trang, và cho AI đọc vài lượt gần nhất để trả lời tiếp.

**Architecture:** Thêm model `ChatMessage` (user, role, content, created_at) + module `apps/ai_assistant/history.py` ghi/đọc lịch sử. `chat_view` render 50 tin gần nhất; `chat_stream`/`chat_message` ghi câu hỏi và câu trả lời; `_chat_prompt` chèn khối lịch sử có trần; endpoint `chat/clear/` xoá mạch.

**Tech Stack:** Django 5.2 ORM + template, SQLite/PostgreSQL, không thêm phụ thuộc.

**Spec:** `docs/superpowers/specs/2026-12-07-chat-history-design.md`

## Global Constraints

- Mọi truy vấn lịch sử lọc theo `request.user`; không endpoint nào đọc tin của người khác.
- Ghi câu hỏi **trước** khi gọi model; dựng prompt **trước** khi ghi câu hỏi.
- Khối lịch sử trong prompt: 6 tin, mỗi tin 200 ký tự, tổng ≤ 1000 ký tự.
- Prompt khi chưa có lịch sử phải giữ nguyên như bản hiện tại (test cũ < 2200 ký tự).
- `ChatMessage.Meta.ordering = ['id']`; giữ tối đa 200 tin/người.
- `chat_clear` chỉ nhận POST và chỉ xoá tin của chính người gọi.

## Review Focus

- Người dùng B không thấy, không xoá được tin của người dùng A.
- Stream hỏng sau khi đã có chữ: phần đã hiện vẫn được lưu, lần sau mở lại khớp.
- Stream hỏng trước khi có chữ: không tạo tin rỗng của assistant.
- Câu hỏi vừa gửi không xuất hiện lặp trong khối lịch sử của chính prompt đó.
- Hội thoại dài 300 tin: trang chỉ tải 50, prompt chỉ lấy 6, DB còn 200.

## File Structure

- `apps/ai_assistant/models.py` — thêm `ChatMessage`.
- `apps/ai_assistant/history.py` — `record_message`, `recent_messages`, `history_block`.
- `apps/ai_assistant/views.py` — `_chat_prompt` dùng `history_block`; ghi tin trong `chat_message`, `chat_stream`; `chat_view` truyền `chat_messages`; view `chat_clear`.
- `apps/ai_assistant/urls.py` — route `chat/clear/`.
- `templates/ai_assistant/chat.html` — render lịch sử server-side, nút "Cuộc trò chuyện mới", cuộn xuống cuối khi tải.
- `apps/ai_assistant/migrations/0009_chatmessage.py` — sinh bằng `makemigrations`.
- `apps/test_ai_chat_history.py` — test mới.

---

### Task 1: Model + module lịch sử

**Files:**
- Modify: `apps/ai_assistant/models.py`
- Create: `apps/ai_assistant/history.py`
- Test: `apps/test_ai_chat_history.py`

**Interfaces:**
- Produces: `ChatMessage(user, role, content, created_at)`, `ChatMessage.Role.USER/ASSISTANT`, `record_message(user, role, content) -> ChatMessage|None`, `recent_messages(user, limit) -> list[ChatMessage]`, `history_block(user) -> str`

- [ ] **Step 1: Viết test thất bại**
  - ghi tin cắt khoảng trắng, bỏ nội dung rỗng, cắt 4000 ký tự
  - `recent_messages` trả đúng thứ tự cũ → mới, đúng số lượng
  - `history_block` rỗng khi chưa có tin; có nhãn "Người dùng" / "Bạn"
  - giữ tối đa 200 tin/người
  - tin của người khác không lẫn vào
- [ ] **Step 2:** `python manage.py test apps.test_ai_chat_history` → xác nhận fail
- [ ] **Step 3:** Thêm model + module; `python manage.py makemigrations ai_assistant`
- [ ] **Step 4:** Chạy lại test → pass

### Task 2: Prompt có lịch sử

**Files:** Modify `apps/ai_assistant/views.py`
- [ ] **Step 1: Test** — có tin cũ thì prompt chứa "Hội thoại trước đó" và nội dung cũ; 20 tin thì khối lịch sử ≤ 1000 ký tự; không có tin thì prompt không đổi.
- [ ] **Step 2:** chạy → fail
- [ ] **Step 3:** `_chat_prompt` chèn `history_block(user)` ngay trước câu hỏi.
- [ ] **Step 4:** chạy → pass

### Task 3: Ghi lịch sử trong hai endpoint chat

**Files:** Modify `apps/ai_assistant/views.py`
- [ ] **Step 1: Test** — `chat/send/` tạo 2 tin đúng thứ tự; `chat/stream/` tạo 2 tin sau khi stream xong; stream lỗi trước chữ đầu tiên chỉ còn 1 tin (câu hỏi); stream lỗi giữa chừng lưu phần đã phát.
- [ ] **Step 2:** chạy → fail
- [ ] **Step 3:** dựng prompt → ghi câu hỏi → gọi model → ghi câu trả lời.
- [ ] **Step 4:** chạy → pass

### Task 4: Trang chat hiển thị lịch sử + nút xoá mạch

**Files:** Modify `apps/ai_assistant/views.py`, `apps/ai_assistant/urls.py`, `templates/ai_assistant/chat.html`
- [ ] **Step 1: Test** — trang chat render tin cũ (kể cả tin của lượt trước), không hiện khối rỗng khi có tin, hiện nút "Cuộc trò chuyện mới"; `chat/clear/` xoá hết tin của mình, không xoá của người khác, GET bị 405.
- [ ] **Step 2:** chạy → fail
- [ ] **Step 3:** cài đặt view + route + template + JS nút xoá và cuộn cuối trang.
- [ ] **Step 4:** chạy → pass

### Task 5: Kiểm chứng toàn bộ

- [ ] `python manage.py check`
- [ ] `python manage.py makemigrations --check --dry-run`
- [ ] `python manage.py test --verbosity 1` → OK
- [ ] Chạy thật bằng key trong DB: 2 câu liên tiếp, câu 2 dựa vào câu 1; mở lại trang thấy đủ 4 tin.
