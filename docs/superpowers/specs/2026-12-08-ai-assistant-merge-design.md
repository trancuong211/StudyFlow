# Trợ lý AI hợp nhất: chat + phân tích + xếp lịch – Thiết kế

Ngày: 2026-12-08
Trạng thái: chờ duyệt (hướng Cách 1; AI chỉ chạy lại thuật toán trên dữ liệu sẵn có)

## Ý định và lý do

Chat AI và trang Phân tích là hai nơi riêng: chat chỉ trả lời, còn muốn AI đụng
vào lịch thì phải sang trang khác bấm "Chạy phân tích". Người dùng muốn một chỗ
duy nhất: nói việc cần làm, trợ lý vừa trả lời vừa **chạy lại thuật toán xếp
lịch** và trình bày kế hoạch ngay trong mạch chat, kèm nút áp dụng.

Người dùng đã chốt: AI **không** tạo/sửa công việc, không đổi giờ học hay lịch
bận; chỉ đọc dữ liệu hiện có và kích hoạt lại `ScheduleOptimizer`. Khung giờ vẫn
do thuật toán quyết định, đúng ranh giới trong `AGENTS.md`.

## Mục tiêu

- `/ai/chat/` là nơi duy nhất cho trợ lý: chat ở cột chính, phân tích gần đây ở
  cột phải; menu chỉ còn một mục "Trợ lý AI".
- Khi câu hỏi có ý định xếp lịch, server chạy `ScheduleOptimizer.preview()` (không
  ghi DB), đưa kế hoạch thật vào prompt để AI giải thích, và trả kèm một thẻ kế
  hoạch có nút "Áp dụng".
- Bấm "Áp dụng" chạy `ScheduleOptimizer.run()` (có snapshot hoàn tác), cập nhật
  trạng thái thẻ; tải lại trang vẫn thấy thẻ và trạng thái đã áp dụng.
- Phân tích deadline và tóm tắt hôm nay chạy như cũ nhưng kết quả hiện ở cột phải
  của trang chat.
- Chat thường (không có ý định xếp lịch) giữ nguyên hành vi và tốc độ hiện tại.

## Không phải mục tiêu

- AI tạo/sửa/xoá `Task`, `Course`, `BusyPeriod`, hoặc đổi `study_start_hour`,
  `daily_study_goal_hours`, `schedule_window_days`, `study_block_minutes`.
- AI tự chọn khung giờ hoặc tự bịa lịch.
- Tự áp dụng không cần người dùng bấm.
- Nhiều cuộc trò chuyện, tìm kiếm/xuất lịch sử, chat chạy qua Celery.
- Đổi thuật toán `optimizer.py`.

## Anti-goals (làm ra là hỏng, dù chạy được)

- Câu trả lời nhắc khung giờ không có trong bản preview.
- Áp dụng lịch của người khác, hoặc áp dụng hai lần cho cùng một thẻ.
- Thẻ kế hoạch biến mất khi tải lại trang.
- Chat thường chậm thêm vì phải gọi model thêm một lần để "đoán ý định".

## Ràng buộc

- `AGENTS.md`: `apps/scheduler/engine/optimizer.py` là nguồn duy nhất quyết định
  khung giờ; AI chỉ diễn giải.
- Ngân sách chat hiện tại: `AI_CHAT_BUDGET=25s`, `AI_FIRST_TOKEN_TIMEOUT=10s`.
  Không thêm lời gọi LLM trước khi stream.
- WSGI sync worker: preview chạy **trước** khi mở stream, không giữ transaction
  trong lúc stream.
- Migration tuyến tính trong `apps/ai_assistant` (tiếp theo `0009_chatmessage`).
- Dữ liệu riêng tư: mọi truy vấn lọc theo `request.user`.
- `static/css/styles.css` viết tay; `npm run build` chỉ dựng `tailwind.css` từ
  template nên vẫn phải chạy sau khi sửa template.

## Các hướng đã cân nhắc

### Giao diện (người dùng đã chọn Cách 1)

1. **Một trang chat + cột phân tích** (đã chọn): đúng "một chỗ duy nhất", tận
   dụng lại card insight và nút phân tích sẵn có.
2. **Một trang hai tab "Trò chuyện" / "Phân tích"**: ít đụng giao diện hơn nhưng
   vẫn là hai khu vực tách biệt.
3. **Giữ hai trang, thêm nút xếp lịch vào chat**: nhỏ nhất nhưng không đúng yêu
   cầu.

### Cách kích hoạt việc xếp lịch

- **A. Gọi LLM phân loại ý định trước**: chính xác hơn nhưng cộng thêm 0,7–1,7s
  vào mọi câu hỏi và tốn thêm quota.
- **B. Nhận diện ý định bằng Python, chạy preview trước khi dựng prompt** (đã
  chọn): không thêm lời gọi model, test được, khớp đúng phạm vi "chỉ chạy lại
  thuật toán". Đoán sai chỉ làm xuất hiện/không xuất hiện thẻ kế hoạch — không
  thay đổi dữ liệu.
- **C. Luôn có nút "Xếp lịch" thủ công**: không cần đoán nhưng không phải "nói là
  làm".

Chọn B vì giữ nguyên độ trễ đã tối ưu trước đó; danh sách từ khoá hẹp và có
kiểm tra phủ định để hạn chế dương tính giả.

## Thiết kế

### Luồng

```
Người dùng gửi câu hỏi
  │
  ├─ có ý định xếp lịch? ── không ─→ prompt hiện tại ─→ stream trả lời như cũ
  │ có
  ├─ optimizer.preview()  (tính, không ghi DB)
  ├─ dựng prompt + khối "Kế hoạch đề xuất"
  ├─ SSE: event plan (JSON) → delta… → event saved(message_id) → event done
  └─ người dùng bấm "Áp dụng"
       └─ POST /ai/chat/apply/ → optimizer.run() (snapshot hoàn tác)
          → metadata của tin nhắn thành applied → thẻ đổi trạng thái
```

### Nhận diện ý định — `apps/ai_assistant/intent.py`

Hàm thuần, không DB, không gọi mạng:

```python
def is_schedule_request(message: str) -> bool
```

- Chuẩn hoá: lowercase, bỏ dấu tiếng Việt (NFD + bỏ combining marks), `đ → d`.
- Danh sách cụm dương tính (so khớp chuỗi con trên bản đã bỏ dấu):
  `xep lich`, `xep lai`, `sap xep`, `sap lai`, `len lich`, `lap lich`,
  `len ke hoach`, `lap ke hoach`, `ke hoach`, `lich hoc`, `lich on`,
  `thoi khoa bieu`, `phan bo thoi gian`, `chia thoi gian`, `bo tri thoi gian`,
  `don bai`, `don on`, `doi lich`, `doi khung`, `chay lai lich`, `tinh lai lich`,
  `nen hoc gi`, `hoc gi hom nay`, `hoc gi tuan nay`, `uu tien viec nao`.
- Danh sách phủ định (nếu có thì trả `False`):
  `dung xep`, `khong xep`, `khong can xep`, `khong muon xep`, `chua can xep`,
  `khoi xep`, `khong can len ke hoach`.
- Ví dụ phải đúng: "Lên kế hoạch học cho tuần này" → True; "Tối nay tôi nên ưu
  tiên việc nào?" → True; "Có task nào quá hạn không?" → False; "Đừng xếp lịch,
  chỉ giải thích thôi" → False; "Lich hoc cua toi the nao?" (không dấu) → True.

### Kế hoạch đề xuất — `apps/ai_assistant/plan.py`

`build_plan(user)` gọi `ScheduleOptimizer(user).preview()` và trả dict thuần
JSON (không chứa model Django):

| Khoá | Nội dung |
|---|---|
| `days_ahead` | cửa sổ lập lịch hiện tại |
| `block_minutes`, `break_minutes` | cấu hình đang dùng |
| `blocks` | tối đa 12 khung để hiển thị: `task_id`, `title`, `day` ("T2 14/12"), `start`, `end` ("19:00"), `minutes` |
| `total_blocks`, `total_minutes` | tổng thật (kể cả phần không hiển thị) |
| `report` | tối đa 5 việc chưa xếp đủ: `title`, `missing_minutes`, `reason` |
| `applied` | luôn `False` khi mới tạo |
| `generated_at` | ISO, để hiển thị "tính lúc …" nếu cần |

- Giờ hiển thị theo timezone của người dùng (`user_zone`), dạng chuỗi; không để
  JS tự đổi múi giờ.
- `preview()` đã tự rollback; không được gọi `run()` ở đây.
- Prompt chỉ nhận tối đa 15 khung + 5 mục báo cáo để không phình token.
- Trường hợp không có khung nào: `blocks=[]`, giữ `report` để AI giải thích lý do.

### Prompt

`_chat_prompt(user, message, plan=None)`:

- `plan=None`: giữ **nguyên** chuỗi hiện tại (có test so khớp).
- Có plan: chèn khối trước câu hỏi, sau lịch sử:

```
Kế hoạch đề xuất do thuật toán StudyFlow tính (khung giờ cố định, bạn không được đổi):
T2 14/12: 19:00–20:00 Học Giải tích (60 phút); …
Chưa xếp đủ: Giải tích thiếu 120 phút — không đủ thời gian trước deadline.
```

- Thêm chỉ thị: "Khi có phần Kế hoạch đề xuất, hãy giải thích ngắn gọn vì sao
  các khung được xếp như vậy và việc nào còn thiếu; không đề xuất khung giờ
  khác ngoài phần đó." Giữ trần ~120 từ như hiện tại.

### Giao thức stream

| Event | Khi nào | Payload |
|---|---|---|
| `plan` | ngay trước delta đầu tiên, chỉ khi có ý định xếp lịch | toàn bộ dict plan |
| `message` (mặc định) | từng đoạn chữ | `{"delta": "..."}` |
| `saved` | sau khi ghi tin assistant (kể cả khi stream lỗi giữa chừng) | `{"message_id": 42}` |
| `done` | stream xong bình thường | `{}` |
| `error` | stream lỗi | `{"message": "..."}` |

- `plan` gửi trước delta để thẻ hiện sớm; JS chèn thẻ ngay dưới bong bóng đang
  chạy chữ.
- Nút "Áp dụng" chỉ bật sau khi nhận `saved` (có `message_id`). Nếu stream lỗi
  giữa chừng, server ghi phần chữ đã hiện + plan, gửi `saved` rồi `error`, nên
  thẻ vẫn áp dụng được.
- Không có ý định xếp lịch: không có `plan`, không có metadata; `saved` vẫn gửi
  (không phá JS cũ nếu bỏ qua event lạ).

### Áp dụng

`POST /ai/chat/apply/`, JSON `{"message_id": <id>}`, đăng nhập bắt buộc:

1. Lấy `ChatMessage(pk, user=request.user, role=assistant)`; không có → 404.
2. Không có `metadata.plan` → 400.
3. `metadata.plan.applied == True` → 200 `{"status": "already_applied", "created": n}`.
4. `created = ScheduleOptimizer(user).run()` (mặc định có snapshot hoàn tác).
5. Ghi `metadata.plan.applied = True`, `applied_created = len(created)`,
   `applied_at = now`.
6. Trả `{"status": "success", "created": n, "missing": len(report)}`.

- Không thêm tin nhắn mới vào mạch chat; trạng thái nằm trên thẻ.
- Lỗi optimizer → 500 JSON, thẻ giữ nguyên nút để thử lại; log kèm user_id.
- Kế hoạch có thể cũ giữa lúc xem và lúc bấm; `run()` tính lại từ dữ liệu mới
  nhất, response báo số khung thực tế đã tạo.

### Dữ liệu

`ChatMessage` thêm:

| Trường | Kiểu | Ghi chú |
|---|---|---|
| `metadata` | `JSONField(default=dict, blank=True)` | chỉ tin assistant dùng; chứa `{"plan": {...}}` |

Migration `0010_chatmessage_metadata`. `record_message(user, role, content,
metadata=None)`; giữ nguyên hành vi cũ khi `metadata=None`.

### Gộp trang

```
Trợ lý AI                                   [Cuộc trò chuyện mới] [Cài đặt AI]
┌──────────────────────────────────┬───────────────────┐
│ chat-log (cuộn)                  │ Phân tích         │
│  …                               │ [Phân tích mới]   │
│  ┌ Kế hoạch đề xuất ───────────┐ │ [Tóm tắt hôm nay] │
│  │ T2 14/12  19:00–20:00 Giải… │ │ • card insight    │
│  │ [Áp dụng]  [Xem trên lịch]  │ │ • card insight    │
│  └─────────────────────────────┘ │ (poll khi chạy)   │
│ [Nhập câu hỏi…]                  │                   │
└──────────────────────────────────┴───────────────────┘
```

- `chat_view` truyền thêm: `insights` (5 bản chưa ẩn gần nhất), `pending`
  (session `ai_pending`), `has_ai_key`; bỏ `habits` (template cũ không dùng).
- Rail là partial `templates/ai_assistant/_insights_panel.html`: hai form POST
  tới `generate_insight` / `daily_summary`, danh sách card rút gọn (badge loại,
  tiêu đề, nội dung, lời khuyên, nút Xóa), khối chờ + đoạn JS poll
  `analysis_status` chuyển từ `insights.html` sang, reload về `ai_assistant:chat`.
- `insights_view` thành `redirect('ai_assistant:chat')` để link cũ vẫn sống;
  `generate_insight`, `generate_summary`, `dismiss`, `delete_insight` đổi
  redirect về chat; `delete_insight` đổi `back_url`.
- Xoá `templates/ai_assistant/insights.html` sau khi chuyển nội dung.
- Điều hướng: bỏ mục "AI phân tích" trong `sidebar.html`; đổi "Chat AI" thành
  "Trợ lý AI"; tabbar trong `base.html` trỏ `ai_assistant:chat`; link "quay lại"
  ở trang cài đặt trỏ chat.
- Trang trống: sửa câu giới thiệu thành "AI giải thích và đề xuất; khung giờ do
  thuật toán StudyFlow tính. Bạn xem trước rồi bấm Áp dụng."; thêm gợi ý
  "Lên kế hoạch học cho tuần này".
- CSS mới trong `styles.css`: `.chat-page__body` (grid 2 cột, cột phải ~320px,
  xuống dưới ở màn hẹp), `.chat-rail`, `.chat-plan*`, card insight rút gọn. Thẻ
  kế hoạch dùng lại biến màu sẵn có.

### Hiệu năng

- Không thêm lời gọi model. Chi phí thêm chỉ là `preview()` (truy vấn DB nội bộ)
  trước khi stream; đo và ghi lại trong lúc kiểm chứng.
- Prompt dài thêm ~300–600 ký tự khi có kế hoạch; vẫn nằm trong trần hiện tại.

## Xử lý lỗi

| Tình huống | Hành vi |
|---|---|
| `preview()` lỗi | log; coi như không có ý định xếp lịch, chat trả lời bình thường, không có thẻ |
| Stream lỗi trước delta đầu | không lưu tin assistant; `error`; thẻ (nếu đã gửi) không có `message_id` nên nút Áp dụng tắt |
| Stream lỗi sau delta | lưu phần chữ đã hiện + plan; gửi `saved` rồi `error`; thẻ vẫn áp dụng được |
| `apply` khi tin đã bị xoá / của người khác | 404 |
| `apply` tin không có plan | 400 |
| `apply` lần hai | 200 `already_applied`, không chạy lại optimizer |
| `apply` optimizer lỗi | 500 JSON, log; thẻ giữ nút |
| AI trả về rỗng | như hiện tại: báo lỗi, tin assistant không lưu |

## Kiểm thử

Module mới `apps/test_ai_plan.py` (dự kiến ~30 test):

- `intent`: các ví dụ ở trên, cả có dấu/không dấu, phủ định, chuỗi rỗng.
- `plan`: shape đúng; cắt còn 12 khung; tổng vẫn đúng; giờ theo timezone; rỗng
  có report; `preview` được gọi chứ không phải `run`.
- prompt: có plan thì có khối + chỉ thị; không plan thì chuỗi y hệt hiện tại.
- stream: `plan` đứng trước delta; có `saved` + `message_id`; metadata lưu đúng;
  không có ý định thì không có `plan`; lỗi giữa chừng vẫn lưu partial + plan.
- apply: chạy `run`, cập nhật metadata, trả số khung; lần hai không chạy lại;
  404 với tin người khác; 400 với tin không plan; GET bị chặn.
- trang: thẻ kế hoạch render từ metadata; trạng thái đã áp dụng; rail có
  insight + nút phân tích; `/ai/` redirect về chat.
- Cập nhật test cũ đang GET `ai_assistant:insights` và kiểm nội dung
  (`test_ai_autoschedule`, `test_ai_model_fallback`) sang trang chat.

Kiểm chứng cuối: `python manage.py test` toàn bộ, `manage.py check`,
`makemigrations --check --dry-run`, `node --check` trên JS đã render,
`npm run build`.

## Kiểm chứng thật

Tạo người dùng tạm, sao chép cấu hình AI (provider/model/base/key) từ tài khoản
đang có key, tạo 2–3 công việc với deadline gần. Hỏi "Lên kế hoạch học cho tuần
này", xác nhận thẻ có khung giờ thật, bấm Áp dụng, kiểm tra `ScheduleBlock` được
tạo, rồi hoàn tác và xoá người dùng tạm. Không đụng dữ liệu thật của chủ tài
khoản.

## Rủi ro

- `preview()` mở transaction và rollback; trên PostgreSQL có khoá dòng user
  trong thời gian ngắn. Chấp nhận được vì chạy trước stream, không song song.
- Từ khoá bỏ sót → không có thẻ. Người dùng nói lại hoặc bấm gợi ý; không mất
  dữ liệu.
- Kế hoạch xem trước và lúc áp dụng có thể lệch nếu dữ liệu đổi ở giữa; response
  áp dụng báo số khung thực tế.
- Thêm `JSONField` cần migration; `start-web.sh` đã chạy `migrate` khi deploy.
- Stream vẫn giữ một worker WSGI (giới hạn đã biết, không đổi trong lần này).

## Để người triển khai quyết

- Danh sách từ khoá chính xác và thứ tự kiểm tra phủ định.
- Tên hàm/class trong `intent.py`, `plan.py`; tên file partial.
- Câu chữ trên thẻ, nhãn nút, cách rút gọn danh sách khung.
- Số test cụ thể và cách chia test class.
- Có hiển thị `generated_at` trên thẻ hay không.
