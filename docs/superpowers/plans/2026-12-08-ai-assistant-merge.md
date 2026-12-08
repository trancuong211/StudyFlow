# Trợ lý AI hợp nhất Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Gộp chat AI và trang phân tích thành một trang `/ai/chat/`, trong đó câu hỏi có ý định xếp lịch sẽ chạy lại thuật toán, hiện thẻ kế hoạch và cho người dùng bấm áp dụng.

**Architecture:** Nhận diện ý định bằng Python (không gọi model thêm) → `ScheduleOptimizer.preview()` trước khi dựng prompt → AI chỉ diễn giải kế hoạch thật → SSE gửi thẻ kế hoạch, rồi chữ, rồi `message_id`. Thẻ lưu trong `ChatMessage.metadata`; nút Áp dụng gọi `ScheduleOptimizer.run()` (có snapshot hoàn tác) và đánh dấu đã áp dụng.

**Tech Stack:** Django 5.2, SSE qua `StreamingHttpResponse`, JSONField, template server-rendered + JS thuần, `styles.css` viết tay.

**Spec:** `docs/superpowers/specs/2026-12-08-ai-assistant-merge-design.md`

## Global Constraints

- Không thêm lời gọi LLM nào trước khi stream; AI không chọn khung giờ.
- `ScheduleOptimizer.preview()` không ghi DB; `run()` mặc định ghi snapshot hoàn tác.
- Mọi truy vấn lọc `user=request.user`.
- Migration tuyến tính trong `apps/ai_assistant` (tiếp `0009_chatmessage`).
- Prompt khi không có kế hoạch phải giữ nguyên chuỗi hiện tại.
- Không đụng thuật toán `apps/scheduler/engine/optimizer.py`.
- Chạy `npm run build` sau khi sửa template.

## Review Focus

1. Người dùng xếp lịch khi chưa có công việc nào → thẻ nói rõ chưa có việc, không bịa khung, ẩn nút Áp dụng.
2. Câu có từ khoá nhưng phủ định ("đừng xếp lịch") → không preview, trả lời thường.
3. Bấm Áp dụng hai lần (hai tab) → lần hai không chạy lại optimizer.
4. Tải lại trang trước/sau khi áp dụng → thẻ còn và trạng thái đúng.
5. Stream lỗi sau khi đã hiện chữ → tin + thẻ vẫn lưu, áp dụng được; tin của người khác → 404.

---

### Task 1: Nhận diện ý định xếp lịch

**Files:**
- Create: `apps/ai_assistant/intent.py`
- Test: `apps/test_ai_plan.py`

**Interfaces:**
- Produces: `is_schedule_request(message: str) -> bool`

- [x] **Step 1: Write the failing test**

```python
class IntentTests(SimpleTestCase):
    def test_schedule_phrases(self):
        for text in ('Lên kế hoạch học cho tuần này', 'Xếp lại lịch giúp tôi',
                     'Tối nay tôi nên ưu tiên việc nào?', 'Lich hoc cua toi the nao?'):
            self.assertTrue(is_schedule_request(text), text)

    def test_unrelated_questions(self):
        for text in ('Có task nào quá hạn không?', 'Giải thích deadline là gì',
                     'Đừng xếp lịch, chỉ giải thích thôi', 'Không cần lên kế hoạch'):
            self.assertFalse(is_schedule_request(text), text)

    def test_empty_message(self):
        self.assertFalse(is_schedule_request(''))
```

- [x] **Step 2: Run test to verify it fails** — `python manage.py test apps.test_ai_plan.IntentTests --verbosity 1` → FAIL (module/import).

- [x] **Step 3: Implement** `intent.py`: `_fold(text)` chuẩn hoá lowercase + bỏ dấu (NFD, bỏ `Mn`, `đ→d`); `NEGATION_PHRASES` gồm `dung xep`, `khong xep`, `khong can xep`, `khong muon xep`, `chua can xep`, `khoi xep`, `khong can len ke hoach`; `SCHEDULE_PHRASES` đúng danh sách trong spec; trả `False` nếu rỗng hoặc có phủ định, ngược lại `any(phrase in folded ...)`.

- [x] **Step 4: Run test to verify it passes.**

- [x] **Step 5: Commit** `git add apps/ai_assistant/intent.py apps/test_ai_plan.py && git commit -m "feat: detect schedule intent in chat"`

---

### Task 2: Dựng kế hoạch đề xuất từ optimizer

**Files:**
- Create: `apps/ai_assistant/plan.py`
- Modify: `apps/test_ai_plan.py`

**Interfaces:**
- Produces: `build_plan(user) -> dict`; `plan_prompt_block(plan: dict) -> str`
- Consumes: `ScheduleOptimizer(user).preview() -> (list[dict], list[dict])`, mỗi proposal có `task_id`, `title`, `start_time`, `end_time`, `minutes`.

- [x] **Step 1: Write the failing test** — patch `apps.ai_assistant.plan.ScheduleOptimizer`, cho `preview` trả 15 proposal (2 ngày) + 1 report; assert: `preview` được gọi, `run` không; `blocks` dài 12; `total_blocks == 15`; `total_minutes` bằng tổng thật; `blocks[0]` có `day/start/end/title/minutes`; `report` cắt còn 5; plan rỗng có `blocks == []`; `plan_prompt_block` chứa giờ + câu "không được đổi".

- [x] **Step 2: Run test to verify it fails.**

- [x] **Step 3: Implement** `plan.py` với `PLAN_UI_BLOCKS=12`, `PLAN_PROMPT_BLOCKS=15`, `PLAN_PROMPT_REPORT=5`; `build_plan` sắp xếp proposal theo `start_time`, format giờ bằng `user_zone(user)` (`T2 14/12`, `19:00`), giữ `applied=False`; `plan_prompt_block` chỉ dùng 15 khung + 5 report và thêm câu cấm đổi khung giờ.

- [x] **Step 4: Run tests; expect PASS.**

- [x] **Step 5: Commit.**

---

### Task 3: Đưa kế hoạch vào prompt

**Files:**
- Modify: `apps/ai_assistant/views.py` (`_chat_prompt`)
- Modify: `apps/test_ai_plan.py`

**Interfaces:**
- Produces: `_chat_prompt(user, message, plan=None) -> str` (giữ chữ ký cũ khi `plan=None`).

- [x] **Step 1: Write failing tests** — prompt có `plan` phải chứa `Kế hoạch đề xuất do thuật toán StudyFlow tính` và tên khung; prompt không `plan` phải bằng đúng prompt cũ (so với gọi 2 tham số) và không chứa cụm trên.

- [x] **Step 2: Run → FAIL.**

- [x] **Step 3: Implement** chèn `plan_prompt_block(plan)` giữa ngữ cảnh công việc và `history_block`, chỉ khi `plan`.

- [x] **Step 4: Run `apps.test_ai_plan apps.test_ai_chat_prompt apps.test_ai_chat_history`; expect PASS.**

- [x] **Step 5: Commit.**

---

### Task 4: Lưu metadata trên tin nhắn

**Files:**
- Modify: `apps/ai_assistant/models.py` (`ChatMessage.metadata`)
- Create: `apps/ai_assistant/migrations/0010_chatmessage_metadata.py` (makemigrations)
- Modify: `apps/ai_assistant/history.py` (`record_message`)
- Modify: `apps/test_ai_plan.py`

**Interfaces:**
- Produces: `record_message(user, role, content, metadata=None) -> ChatMessage | None`; `ChatMessage.metadata: dict` mặc định `{}`.

- [x] **Step 1: Write failing test** — `record_message(..., metadata={'plan': {'x': 1}})` lưu đúng; gọi không metadata → `{}`; tin rỗng vẫn trả `None`.

- [x] **Step 2: Run → FAIL** (`ChatMessage` không có `metadata`).

- [x] **Step 3: Implement** field + truyền metadata trong `record_message`; chạy `python manage.py makemigrations ai_assistant`.

- [x] **Step 4: Run test + `makemigrations --check --dry-run`.**

- [x] **Step 5: Commit.**

---

### Task 5: SSE gửi kế hoạch + message_id (và endpoint không stream)

**Files:**
- Modify: `apps/ai_assistant/views.py` (`chat_stream`, `chat_message`, helper `_sse`)
- Modify: `apps/test_ai_plan.py`

**Interfaces:**
- Produces: event `plan` (payload `build_plan`), event `saved` (`{"message_id": int}`), event `done`; metadata `{"plan": plan}` trên tin assistant.
- Consumes: `is_schedule_request`, `build_plan`, `_chat_prompt(..., plan=...)`.

- [x] **Step 1: Write failing tests** (mock `views.build_plan`/`views.is_schedule_request` hoặc dùng câu thật + mock proposer; mock `AIServiceBridge.stream_chat`):
  - có ý định: frame đầu là `event: plan`, có `event: saved` với id, tin assistant có metadata plan;
  - không có ý định: không có `event: plan`;
  - stream lỗi sau 1 delta: vẫn có `saved` + metadata + `error`;
  - `chat_send` trả `reply`, `plan`, `message_id`.

- [x] **Step 2: Run → FAIL.**

- [x] **Step 3: Implement** `_sse(event, payload)`; trong `chat_stream` tính plan trước prompt, gửi `plan` trước delta, ghi metadata, gửi `saved` trước `done`/`error`; bọc `build_plan` trong try/except để lỗi preview chỉ làm mất thẻ (log). `chat_message` dùng chung luồng.

- [x] **Step 4: Run `apps.test_ai_plan apps.test_ai_chat_stream apps.test_ai_chat_history`; expect PASS.**

- [x] **Step 5: Commit.**

---

### Task 6: Endpoint áp dụng + chống bấm hai lần

**Files:**
- Modify: `apps/ai_assistant/views.py` (`chat_apply`)
- Modify: `apps/ai_assistant/urls.py` (`chat/apply/`)
- Modify: `apps/test_ai_plan.py`

**Interfaces:**
- Produces: `POST /ai/chat/apply/` JSON `{message_id}` → `{"status": "success"|"already_applied", "created": int, "missing": int}`; 400/404/500 như spec.

- [x] **Step 1: Write failing tests** — patch `views.ScheduleOptimizer`:
  - lần đầu: `run` gọi 1 lần, metadata `applied=True`, `applied_created=N`;
  - lần hai: `run` không gọi, trả `already_applied`;
  - tin người khác → 404; tin không plan → 400; GET → 405; optimizer lỗi → 500 và metadata chưa đổi.

- [x] **Step 2: Run → FAIL.**

- [x] **Step 3: Implement** theo spec (lấy tin theo user + role, kiểm tra `metadata['plan']`, `run()`, cập nhật metadata bằng dict mới rồi `save(update_fields=['metadata'])`).

- [x] **Step 4: Run tests → PASS.**

- [x] **Step 5: Commit.**

---

### Task 7: Gộp giao diện + điều hướng

**Files:**
- Modify: `templates/ai_assistant/chat.html` (layout 2 cột, thẻ kế hoạch, JS `plan`/`saved`, nút Áp dụng, empty state)
- Create: `templates/ai_assistant/_insights_panel.html`
- Delete: `templates/ai_assistant/insights.html`
- Modify: `apps/ai_assistant/views.py` (`insights_view`, redirects, `chat_view` context)
- Modify: `templates/components/sidebar.html`, `templates/base.html`, `templates/ai_assistant/settings.html`
- Modify: `static/css/styles.css`
- Modify: `apps/test_ai_autoschedule.py`, `apps/test_ai_model_fallback.py`, `apps/test_ai_plan.py`

**Interfaces:**
- `chat_view` context: `chat_messages`, `insights` (5), `has_ai_key`, `pending`.
- `/ai/` → 302 `ai_assistant:chat`; các POST phân tích/xoá redirect về chat.

- [x] **Step 1: Write failing tests** — `/ai/` redirect; chat page chứa insight title + `Chạy phân tích mới`; tin có metadata plan render `chat-plan`, nút `data-chat-apply`; tin `applied` hiện "Đã áp dụng" và không có nút; cập nhật 2 test cũ sang URL chat.

- [x] **Step 2: Run → FAIL.**

- [x] **Step 3: Implement** template + partial + CSS + JS + nav/redirects; xoá `insights.html`; `record_message` metadata đã có từ Task 4.

- [x] **Step 4: Run `apps.test_ai_plan apps.test_ai_autoschedule apps.test_ai_model_fallback apps.test_medium_features`; expect PASS.**

- [x] **Step 5: Render JS và `node --check`; chạy `npm run build`.**

- [x] **Step 6: Commit.**

---

### Task 8: Kiểm chứng toàn bộ

- [x] `python manage.py test` → toàn bộ PASS.
- [x] `python manage.py check`; `python manage.py makemigrations --check --dry-run` → sạch.
- [x] Trích `<script>` từ `chat.html` đã render, thay `{% url %}`/`{{ csrf_token }}`, `node --check`.
- [x] `npm run build`.
- [x] Kiểm chứng thật với người dùng tạm + cấu hình AI sao chép: hỏi kế hoạch, bấm áp dụng, xác nhận `ScheduleBlock`, hoàn tác, xoá người dùng tạm.
- [x] Tick các mục trong plan, báo kết quả tiếng Việt.

## Self-Review

- Spec coverage: intent (T1), plan/preview/caps (T2), prompt (T3), metadata/migration (T4), SSE + non-stream (T5), apply/idempotency (T6), merge UI/nav/redirect (T7), verification (T8). Đủ.
- Type consistency: `build_plan` trả dict với `blocks/report/total_blocks/total_minutes/applied`; `record_message` nhận `metadata`; `_chat_prompt` nhận `plan`; endpoint trả `message_id`.
- Review Focus: các mục 1–5 đều có test ở T2 (rỗng), T1 (phủ định), T6 (hai lần), T7 (tải lại), T5+T6 (lỗi giữa chừng, 404).
