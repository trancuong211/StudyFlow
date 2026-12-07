# StudyFlow

Ứng dụng web lập kế hoạch học tập cá nhân xây dựng trên **Django 5.2**: quản lý môn học, kỳ thi/bảng điểm, công việc & deadline, lịch bận, tự động xếp khung giờ học, Pomodoro, tài liệu ôn tập, thông báo nhắc việc, đồng bộ Google Calendar và trợ lý AI.

**Nguyên tắc cốt lõi:** Thuật toán `ScheduleOptimizer` trong `apps/scheduler/engine/optimizer.py` là nguồn sự thật duy nhất để phân bổ thời gian học. Trợ lý AI chỉ diễn giải số liệu đã tính sẵn, trò chuyện hỏi đáp và đề xuất chia nhỏ công việc — **AI không tự chọn khung giờ học**. Tùy chọn `auto_schedule` trong cấu hình AI chỉ kích hoạt chạy lại `ScheduleOptimizer` sau khi phân tích xong.

Tài liệu liên quan:
- [DESIGN.md](DESIGN.md) — quy ước hệ thống thiết kế và giao diện.
- [AGENTS.md](AGENTS.md) — quy ước phát triển, kiểm thử và đóng gói trong repo.
- [KIEM_TRA_CHUC_NANG.md](KIEM_TRA_CHUC_NANG.md) — phạm vi kiểm tra chức năng và kiểm thử trình duyệt.
- [BAO_CAO_KIEM_TRA_STUDYFLOW.md](BAO_CAO_KIEM_TRA_STUDYFLOW.md) — báo cáo rà soát chi tiết.

---

## Công nghệ sử dụng

- **Backend:** Python 3.11, Django 5.2 (server-rendered templates, custom `User` model, middleware múi giờ người dùng và giới hạn tần suất).
- **Frontend & Assets:** Tailwind CSS 4 (`@tailwindcss/cli`), FullCalendar 6, Luxon 3, Preact (đóng gói sẵn qua `npm run build` vào `static/`), hỗ trợ PWA (`manifest.webmanifest`, `sw.js`) và giao diện sáng/tối.
- **Cơ sở dữ liệu & Cache:** SQLite cho local nhanh (`USE_SQLITE=True`), PostgreSQL 16 (`dj-database-url`, `psycopg2-binary`) cho Docker/production; `LocMemCache` khi `DEBUG=True` và Redis cache khi `DEBUG=False`.
- **Tác vụ nền & Lịch định kỳ:** Celery + Redis + `django-celery-beat` (`DatabaseScheduler`).
- **Tích hợp & AI:** SDK `openai` và `anthropic` (hỗ trợ OpenAI, Anthropic Claude và các endpoint tương thích OpenAI như OpenRouter, Gemini, Groq, Ollama), Google Calendar API (`google-api-python-client`, `google-auth-oauthlib`), `cryptography` mã hóa token/API key.
- **Triển khai & Vận hành:** Gunicorn, WhiteNoise, tùy chọn Sentry (`SENTRY_DSN`) và S3 object storage (`django-storages`), cùng `ai_service/` FastAPI độc lập (tùy chọn, không nằm trong deploy mặc định).

---

## Cấu trúc dự án

```text
studyflow/                 Cấu hình Django (settings, urls, celery, health, wsgi/asgi)
apps/
  accounts/                User, đăng ký xác minh email, đăng nhập (username/email/Google), 2FA TOTP, rate limit, múi giờ, export/xóa tài khoản
  courses/                 Môn học (Course), lịch thi (Exam), bảng điểm (Grade) & quy đổi GPA thang 4
  tasks/                   Công việc/deadline (Task), việc con (Subtask), lặp lại (DAILY/WEEKLY/MONTHLY), nhập ngôn ngữ tự nhiên (nl.py)
  scheduler/               Lịch bận (BusyPeriod, BusyPeriodSkip), khung học (ScheduleBlock), engine/optimizer.py, availability, progress, undo, ics, tasks
  pomodoro/                Timer lưu trạng thái phía server (PomodoroSession) và ghi giờ học thủ công (StudyLog)
  resources/               Tài liệu ôn tập riêng tư (link hoặc file <= 10 MB, hạn mức 500 MB/user)
  notifications/           Thông báo trong app & gửi email nhắc việc/tóm tắt ngày chống trùng (Notification)
  calendar_sync/           OAuth Google Calendar, mã hóa token, đồng bộ sự kiện bận & xuất khung học
  ai_assistant/            Cấu hình AI theo user (AIConfiguration), AIInsight, lịch sử ChatMessage, streaming SSE, fallback model & rule-based
  dashboard/               Trang tổng quan, thống kê, API JSON (/api/tasks, /api/courses, /api/schedule), PWA, lệnh seed_demo & backup_db
  tests.py, test_*.py      Bộ test Django (nghiệp vụ, workflow, AI streaming/fallback, ICS, xác minh email, browser_checks)
ai_service/                Microservice FastAPI tùy chọn (phân tích rủi ro & tóm tắt ngày độc lập, không deploy mặc định)
src/                       Mã nguồn CSS đầu vào cho Tailwind 4 (tailwind-input.css)
templates/                 Django templates cho từng app và components dùng chung
static/                    CSS/JS/vendor/icon đã build sẵn để phục vụ trực tiếp qua WhiteNoise
scripts/                   build-assets.cjs, start-web.sh, validate-deployment.py
docker/                    Dockerfile.django, Dockerfile.fastapi
.github/workflows/         CI chạy kiểm tra và test trên PostgreSQL (tests.yml)
docker-compose.yml         Chạy local đầy đủ: PostgreSQL, Redis, Django web, Celery worker, Celery beat
render.yaml                Render Blueprint (web, worker, beat, PostgreSQL, Redis, disk media)
```

### Bảng định tuyến cấp gốc (`studyflow/urls.py`)

| Prefix | App | Vai trò chính |
| --- | --- | --- |
| `/` | `apps.dashboard` | Tổng quan, `/stats/`, `/api/tasks/`, `/api/courses/`, `/api/schedule/`, PWA |
| `/accounts/` | `apps.accounts` | Đăng nhập, đăng ký + OTP email, 2FA TOTP, Google OAuth, hồ sơ, export/xóa |
| `/courses/` | `apps.courses` | Quản lý môn học, kỳ thi, bảng điểm |
| `/tasks/` | `apps.tasks` | Danh sách/lọc task, thêm nhanh ngôn ngữ tự nhiên, chia nhỏ AI, subtask |
| `/scheduler/` | `apps.scheduler` | Calendar (FullCalendar 6), API block, tự động lập lịch, preview/undo/missed, lịch bận, ICS |
| `/pomodoro/` | `apps.pomodoro` | Timer đồng bộ server (`/api/state`, `/api/start`, `/api/session/...`), ghi giờ học `/logs/` |
| `/resources/` | `apps.resources` | Kho tài liệu riêng tư (link/upload/download kiểm tra quyền sở hữu) |
| `/notifications/` | `apps.notifications` | Danh sách nhắc việc, đánh dấu đã đọc, xóa thông báo |
| `/calendar/` | `apps.calendar_sync` | Kết nối OAuth, đồng bộ và ngắt kết nối Google Calendar |
| `/ai/` | `apps.ai_assistant` | Phân tích `AIInsight`, Chat AI + SSE stream, cài đặt AI & tải danh sách model |
| `/health/` | `studyflow.health` | Health check kiểm tra kết nối cơ sở dữ liệu |
| `/admin/` | Django Admin | Trang quản trị cho tài khoản `is_staff` / `superuser` |

---

## Luồng hoạt động của hệ thống

### 1. Tài khoản, xác thực & bảo mật (`apps/accounts`)
- **Đăng ký & xác minh email:** Khi người dùng gửi form đăng ký, hệ thống chưa tạo `User` ngay mà lưu bản tạm `EmailVerification` (mã OTP 6 chữ số được hash, hiệu lực 10 phút, tối đa 5 lần nhập sai, giãn cách gửi lại 60 giây) và gửi email xác nhận. Chỉ khi nhập đúng mã tại `/accounts/register/verify/<token>/`, bản ghi `User` mới được tạo.
- **Đăng nhập & 2FA:** Hỗ trợ đăng nhập bằng `username` hoặc `email` (`UsernameOrEmailBackend`), hoặc qua Google OAuth (`/accounts/google/login/` → `/accounts/google/callback/`). Nếu tài khoản bật 2FA TOTP (`two_factor_enabled`), phiên đăng nhập chuyển qua bước xác thực mã 6 số (`/accounts/2fa/verify/`) trước khi hoàn tất login.
- **Bảo vệ & Múi giờ:** `AuthenticationRateLimitMiddleware` giới hạn tần suất theo IP + tài khoản cho các endpoint nhạy cảm (`/accounts/login/`, `/accounts/register/`, `/accounts/password/reset/`, `/ai/analyze/`, `/ai/summary/`, `/ai/models/`) khi `AUTH_RATE_LIMIT_ENABLED=True` (mặc định bật khi `DEBUG=False`). `UserTimezoneMiddleware` tự kích hoạt múi giờ theo `user.timezone` trên mỗi request.
- **Quyền riêng tư dữ liệu:** Hỗ trợ xuất toàn bộ dữ liệu cá nhân dạng JSON (`/accounts/profile/export/`) và tự xóa tài khoản kèm xóa tệp đính kèm vật lý (`/accounts/profile/delete/`).

### 2. Môn học, kỳ thi, bảng điểm & công việc (`apps/courses`, `apps/tasks`)
- **Môn học:** Quản lý `Course` (mã, tên, tín chỉ, giảng viên, học kỳ, màu hiển thị trên Calendar), gắn với `Exam` (giữa kỳ/cuối kỳ/quiz/đồ án) và `Grade` (tính `weighted_score` theo trọng số và quy đổi `gpa4`).
- **Công việc & Việc con:** `Task` lưu mức ưu tiên (`1–4`), độ khó (`1–3`), thời lượng ước tính (`estimated_duration`), `deadline`, nhắc tùy chỉnh (`reminder_lead_minutes`), lặp lại (`NONE`, `DAILY`, `WEEKLY`, `MONTHLY` kèm `recurrence_until`) và danh sách `Subtask` để tính `progress_percent`.
  - **Thêm nhanh bằng ngôn ngữ tự nhiên (`/tasks/quick-add/`):** `apps/tasks/nl.py` phân tích chuỗi tiếng Việt để bóc tách ngày/giờ deadline, mức độ ưu tiên (gấp, khẩn cấp, quan trọng, thấp...) và thời lượng (giờ/phút).
  - **Hoàn thành & lặp lại:** Khi gọi `mark_completed()`, nếu task có chế độ lặp và chưa vượt `recurrence_until`, hệ thống tự sinh `Task` cho chu kỳ kế tiếp. Khi trạng thái chuyển sang `COMPLETED`, mọi `ScheduleBlock` trong tương lai của task bị xóa và `is_scheduled` chuyển về `False`.
  - **Tự động xếp lịch khi thay đổi task:** Tạo task mới, sửa các trường ảnh hưởng lịch (`deadline`, `estimated_duration`, `priority`, `status`) hoặc mở lại task đã hoàn thành sẽ kích hoạt chạy lại `ScheduleOptimizer`. Hệ thống cũng từ chối đặt deadline mới sớm hơn khung học thủ công hoặc khung đã khóa còn tồn tại.

### 3. Lập lịch tự động & Calendar (`apps/scheduler`)
- **Đầu vào của `ScheduleOptimizer` (`apps/scheduler/engine/optimizer.py`):**
  - Danh sách `Task` ở trạng thái `TODO` / `IN_PROGRESS`.
  - Thời lượng cần xếp của mỗi task: `remaining_minutes = max(0, estimated_duration - focus_minutes)`, trong đó `focus_minutes` là tổng phút từ `PomodoroSession` (`WORK`, `completed=True`) và `StudyLog`.
  - Cấu hình cá nhân trên `User`: `study_start_hour`–`study_end_hour`, `daily_study_goal_hours` (trần phút mỗi ngày), `schedule_window_days` (1–31 ngày), `study_block_minutes` (15–240 phút), `break_minutes` (0–60 phút), khối nhỏ nhất là `MIN_CHUNK_MINUTES = 15`.
  - Khoảng bận không thể xếp: `BusyPeriod` (hỗ trợ lặp hằng tuần theo các thứ `repeat_weekdays`, ngày kết thúc `repeat_until`, bỏ qua một ngày cụ thể bằng `BusyPeriodSkip`, nhập từ tệp `.ics`), `GoogleCalendarEvent` (`is_busy=True`), và các `ScheduleBlock` thủ công hoặc đã khóa (`is_locked=True`).
- **Luồng thực thi thuật toán:**
  1. Khóa bản ghi `User` trong transaction (`select_for_update`), lưu snapshot các khung tự động chưa khóa hiện tại vào cache (`undo.py`, giữ 1 giờ).
  2. Xóa các `ScheduleBlock` tự động chưa khóa trong cửa sổ tương lai.
  3. Sắp xếp task theo **Weighted-EDF**: `seconds_left / (priority + difficulty * 0.1)`, ưu tiên deadline gần và trọng số cao.
  4. Quét các khe trống theo từng ngày trong cửa sổ lập lịch, cắt khối học tối đa `study_block_minutes` (kèm khoảng nghỉ `break_minutes`) và không vượt `daily_study_goal_hours * 60` của ngày đó (tải ngày tính cả block tương lai, Pomodoro và StudyLog trong ngày).
  5. Tạo hàng loạt `ScheduleBlock`, cập nhật cờ `is_scheduled` của từng task và ghi danh sách task chưa xếp đủ kèm lý do (`Đã quá deadline`, `Deadline nằm ngoài cửa sổ lập lịch...`, `Không đủ thời gian trước deadline...`) vào `report`.
- **Tương tác & tự lập lại lịch:**
  - **Xem trước (`/scheduler/auto-schedule/preview/`):** Chạy `optimizer.preview()` trong transaction rồi `rollback` để hiển thị đề xuất trước khi áp dụng.
  - **Hoàn tác (`/scheduler/auto-schedule/undo/`):** Khôi phục các block tự động từ snapshot cache.
  - **Dời khung đã lỡ (`/scheduler/auto-schedule/missed/`):** Xóa các block tự động chưa khóa đã qua giờ kết thúc rồi chạy lại `ScheduleOptimizer`.
  - **Tự động lập lại (`auto_reschedule`):** Khi bật `auto_reschedule=True`, thay đổi `BusyPeriod` (thêm/sửa/xóa/skip/import ICS) hoặc đổi cài đặt học trong hồ sơ sẽ tự kích hoạt xếp lại lịch; ban đêm Celery Beat cũng chạy `nightly_reschedule`.
  - **Lịch tương tác & ICS:** FullCalendar 6 cho phép tạo/kéo-thả/khóa block qua API (`/scheduler/api/...`, kiểm tra trùng lịch bận, trùng block khác và không vượt deadline) và xuất toàn bộ khung học + deadline ra tệp `.ics` (`/scheduler/export.ics`).

### 4. Pomodoro, ghi giờ học & thống kê (`apps/pomodoro`, `apps/dashboard`)
- **Pomodoro phía server:** `PomodoroSession` lưu `target_minutes` (WORK 25m, SHORT_BREAK 5m, LONG_BREAK 15m), `elapsed_seconds`, `running_since`, `is_active`. Ràng buộc DB chỉ cho phép tối đa 1 phiên active mỗi người dùng, giữ nguyên tiến độ khi pause/resume/reload. Phiên bị bỏ quên quá `2 × target_minutes` được tự đóng (`completed=False`) để không cộng sai thời gian học.
- **Ghi giờ học thủ công (`StudyLog`):** Ghi lại số phút đã học theo ngày/môn/task khi không bật timer.
- **Tổng quan & Thống kê:** Dashboard (`/`) hiển thị môn đang học, task chờ, deadline 3 ngày tới, phút Pomodoro hôm nay, lịch hôm nay, thói quen 30 ngày và insight mới nhất. Trang Thống kê (`/stats/`) tổng hợp phút học từ `PomodoroSession` (`WORK`, `completed=True`) + `StudyLog` theo 6 tháng gần nhất, theo từng môn học và tỷ lệ hoàn thành / đúng hạn.

### 5. Trợ lý AI & Chat SSE (`apps/ai_assistant`)
- **Cấu hình riêng từng user (`AIConfiguration`):** Hỗ trợ OpenAI, Anthropic Claude hoặc endpoint tương thích OpenAI (`base_url`). API key được mã hóa trước khi lưu bằng khóa dẫn xuất từ `SECRET_KEY`. Người dùng có thể tải danh sách model từ provider (`/ai/models/`), phân loại `key_tier` và chọn `fallback_models` (với key gói `free`, hệ thống có thể tự chọn tối đa 3 model chat free từ catalog đã tải khi chưa cấu hình dự phòng).
- **Phân tích rủi ro & Tóm tắt ngày:**
  - Các chỉ số và mức rủi ro (`LOW`, `MEDIUM`, `HIGH`, `CRITICAL`) được tính hoàn toàn bằng Python (`_risk_snapshot` trong `apps/ai_assistant/services.py`) dựa trên task quá hạn, task trong 48 giờ, task thiếu giờ xếp lịch và ngày vượt mục tiêu học; LLM chỉ tạo tiêu đề, tóm tắt và lời khuyên.
  - Kết quả lưu thành `AIInsight` và cache trong 5 phút theo `context_fingerprint`.
  - Khi bấm **Chạy phân tích mới** hoặc **Tạo tóm tắt**, nếu có Celery worker đang chạy thì đẩy tác vụ nền và trang tự hỏi `/ai/status/`; nếu không có worker (như khi chạy local đơn giản) thì tự chạy trực tiếp (`_run_inline_without_worker`). Nếu chưa có API key hoặc gọi AI thất bại (hết quota, timeout, 404 model...), hệ thống tự dùng phân tích theo quy tắc (`source='rules'`).
- **Chat AI & Chia nhỏ task:**
  - `/ai/chat/` nạp ngữ cảnh công việc đang mở (quá hạn / sắp hạn) và tối đa 6 lượt hội thoại gần nhất từ `ChatMessage` (lưu tối đa 200 tin/user, hiển thị 50 tin gần nhất).
  - `/ai/chat/stream/` trả lời theo thời gian thực qua Server-Sent Events (SSE), giới hạn bởi `AI_CHAT_BUDGET` và `AI_FIRST_TOKEN_TIMEOUT`; nếu model chính lỗi/treo trước khi phát ký tự đầu tiên, hệ thống tự chuyển sang model dự phòng.
  - `/tasks/<pk>/breakdown/` gọi `AIServiceBridge.suggest_subtasks` để gợi ý tối đa 6 việc con (có fallback 3 việc con mẫu khi chưa có key hoặc lỗi AI).

### 6. Google Calendar, nhắc việc & tài liệu (`apps/calendar_sync`, `apps/notifications`, `apps/resources`)
- **Google Calendar:** Kết nối OAuth 2.0, mã hóa `access_token` / `refresh_token` / `client_secret` bằng `EncryptedTextField`. Khi đồng bộ (thủ công hoặc định kỳ mỗi 15 phút):
  - Nhập sự kiện từ lịch `primary` trong cửa sổ `-7 ngày` đến `+90 ngày` vào `GoogleCalendarEvent` (bỏ qua sự kiện transparent). Nếu trùng với `ScheduleBlock` tương lai, tạo `Notification` cảnh báo xung đột.
  - Xuất/cập nhật các `ScheduleBlock` tương lai lên Google Calendar kèm `extendedProperties.private.studyflow_owner`, và chỉ xóa sự kiện trên Google có dấu sở hữu của StudyFlow khi block local đã bị xóa.
  - Tự refresh token khi hết hạn; nếu token bị thu hồi (`invalid_grant`), đánh dấu `needs_reauth=True` và gửi thông báo kết nối lại.
- **Nhắc việc:** `send_due_reminders` tạo thông báo in-app và gửi email (nếu `user.email_reminders=True`) khi task quá hạn, còn ≤ 24 giờ, ≤ 1 giờ, chạm ngưỡng `reminder_lead_minutes` tùy chỉnh hoặc trước `ScheduleBlock` 30 phút. Dùng `dedup_key` để không tạo trùng và `emailed_at` để thử gửi lại email khi SMTP lỗi tạm thời.
- **Tài liệu ôn tập (`StudyResource`):** Lưu link (`http://`/`https://`) hoặc tệp (tối đa 10 MB/tệp, tổng dung lượng 500 MB/user). Tệp được tải xuống qua route `/resources/<pk>/download/` có kiểm tra đăng nhập và quyền sở hữu; khi thay/xóa tệp, tệp cũ chỉ bị xóa vật lý sau `transaction.on_commit`.

### 7. Tác vụ định kỳ Celery Beat (`studyflow/settings.py`)

| Tên lịch | Task | Tần suất | Mô tả |
| --- | --- | --- | --- |
| `deadline-and-study-reminders` | `apps.notifications.tasks.send_due_reminders` | Mỗi 5 phút (`300s`) | Nhắc deadline (24h, 1h, tùy chỉnh, quá hạn) và nhắc trước khung học 30 phút |
| `daily-briefings` | `apps.notifications.tasks.daily_briefings` | Mỗi 15 phút (`*/15`) | Gửi tóm tắt ngày qua thông báo + email vào khung 07:00–07:59 theo múi giờ từng user |
| `google-calendar-sync` | `apps.calendar_sync.tasks.sync_connected_calendars` | Mỗi 15 phút (`900s`) | Đồng bộ 2 chiều cục bộ (import bận, export khung học) cho tài khoản đã kết nối |
| `refresh-scheduled-flags` | `apps.scheduler.tasks.refresh_scheduled_flags` | Mỗi 15 phút (`900s`) | Đồng bộ lại cờ `Task.is_scheduled` theo thời lượng thực tế còn thiếu |
| `nightly-reschedule` | `apps.scheduler.tasks.nightly_reschedule` | 02:00 hằng ngày | Tự lập lại lịch cho user bật `auto_reschedule` |
| `prune-ai-insights` | `apps.ai_assistant.tasks.prune_ai_insights` | 03:00 hằng ngày | Dọn `AIInsight` cũ quá 90 ngày |

---

## Yêu cầu hệ thống

- **Python 3.11** (CI và Render sử dụng 3.11).
- **Node.js 22** nếu chỉnh sửa template/CSS/JS và cần build lại asset.
- **Redis** nếu chạy Celery worker/beat (nhắc việc nền, phân tích AI nền, đồng bộ Google định kỳ) và cache/rate limit production.
- **PostgreSQL 16** cho Docker/production; **SQLite** cho chạy local nhanh.

---

## Cài đặt & chạy local

### 1. Chạy nhanh với SQLite

**Linux / macOS:**
```sh
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python manage.py migrate
python manage.py runserver
```

**Windows (PowerShell):**
```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
Copy-Item .env.example .env
python manage.py migrate
python manage.py runserver
```

Truy cập `http://localhost:8000`. Mặc định `.env.example` đặt `DEBUG=True`, `USE_SQLITE=True`, `EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend` (mã xác nhận đăng ký và email nhắc việc sẽ in ra terminal chạy server). Không dùng `SECRET_KEY` mẫu khi triển khai production.

### 2. Build giao diện & static assets (khi sửa template/CSS/JS)

```sh
npm ci
npm run build
python manage.py collectstatic --noinput
```

Lệnh `npm run build` biên dịch `src/tailwind-input.css` ra `static/css/tailwind.css` và chạy `scripts/build-assets.cjs` để sao chép các tệp vendor FullCalendar/Luxon vào `static/vendor/`. Các asset đã build được commit sẵn trong repo để môi trường deploy Python không cần Node lúc chạy.

### 3. Lệnh quản trị hữu ích

```sh
# Tạo tài khoản demo kèm dữ liệu mẫu (không ghi đè user đã có)
python manage.py seed_demo --username studyflow-demo

# Tạo tài khoản quản trị Django Admin
python manage.py createsuperuser

# Sao lưu CSDL (SQLite hoặc PostgreSQL qua pg_dump) vào thư mục backups/
python manage.py backup_db --keep 7

# Chạy gửi nhắc việc thủ công (không cần Celery/Redis)
python manage.py send_reminders

# Dọn AIInsight cũ hơn 90 ngày
python manage.py prune_ai_insights --days 90
```

---

## Cấu hình môi trường (`.env`)

| Biến | Mặc định / Mẫu | Ý nghĩa |
| --- | --- | --- |
| `SECRET_KEY` | — | Khóa bí mật Django; dùng để dẫn xuất khóa mã hóa API key AI và token Google. Bắt buộc mạnh khi `DEBUG=False`. |
| `DEBUG` | `True` (local) / `False` | Chế độ debug. Production bắt buộc `False`. |
| `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` | `localhost,127.0.0.1` | Danh sách host/origin hợp lệ (cách nhau bằng dấu phẩy). |
| `SITE_URL` | `http://localhost:8000` | URL công khai dùng trong liên kết email/thông báo (Render tự suy ra từ `RENDER_EXTERNAL_HOSTNAME`). |
| `USE_SQLITE` | `True` | `True` dùng `db.sqlite3`; `False` dùng PostgreSQL qua `DATABASE_URL`. |
| `DATABASE_URL` | `postgres://...` | Chuỗi kết nối PostgreSQL khi `USE_SQLITE=False`. |
| `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND` | `redis://localhost:6379/0` | Kết nối Redis cho Celery và result backend. |
| `CACHE_URL` | Theo `CELERY_BROKER_URL` | URL Redis cache khi `DEBUG=False`. |
| `AI_REQUEST_TIMEOUT`, `AI_CONNECT_TIMEOUT` | `30`, `5` | Timeout đọc phản hồi và bắt tay TCP/TLS (giây) cho một lần gọi model AI. |
| `AI_MAX_ATTEMPTS`, `AI_TOTAL_BUDGET` | `2`, `75` | Số lần retry lỗi tạm thời và ngân sách thời gian tổng (giây) cho phân tích AI nền. |
| `AI_CHAT_BUDGET`, `AI_FIRST_TOKEN_TIMEOUT`, `AI_MAX_OUTPUT_TOKENS` | `25`, `10`, `400` | Ngân sách tổng cho chat, hạn chờ chữ đầu tiên khi stream SSE và giới hạn token trả lời. |
| `OPENAI_API_KEY`, `OPENAI_MODEL` | — | Chỉ dùng cho `ai_service/` FastAPI tùy chọn; Django dùng API key riêng của từng user. |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI` | `.../calendar/oauth2callback/` | OAuth đồng bộ Google Calendar. |
| `GOOGLE_LOGIN_CLIENT_ID`, `GOOGLE_LOGIN_CLIENT_SECRET` | Dùng chung `GOOGLE_CLIENT_*` nếu trống | OAuth đăng nhập Google (redirect URI: `.../accounts/google/callback/`). |
| `AUTH_RATE_LIMIT_ENABLED`, `TRUST_X_FORWARDED_FOR` | `False` khi local | Bật rate limit trên cache Redis và đọc header `X-Forwarded-For` sau reverse proxy. |
| `EMAIL_BACKEND`, `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL` | Console khi `DEBUG=True` | Cấu hình SMTP gửi email xác nhận đăng ký, đặt lại mật khẩu và nhắc việc. |
| `MEDIA_ROOT` | `./media` | Thư mục lưu tệp tài liệu tải lên khi dùng lưu trữ cục bộ. |
| `AWS_STORAGE_BUCKET_NAME`, `AWS_S3_REGION_NAME`, `AWS_S3_ENDPOINT_URL` | Trống | Tùy chọn lưu tài liệu trên S3 / object storage thay cho ổ đĩa cục bộ. |
| `SENTRY_DSN`, `SENTRY_TRACES_SAMPLE_RATE`, `SENTRY_ENVIRONMENT` | Trống | Tùy chọn theo dõi lỗi qua Sentry. |

---

## Celery, Docker, Render & CI

### Chạy Celery local
Khởi động Redis, sau đó mở hai terminal (cùng thư mục gốc và virtualenv):
```sh
celery -A studyflow worker -l info --concurrency=2
celery -A studyflow beat -l info --scheduler django_celery_beat.schedulers:DatabaseScheduler
```
Chỉ chạy **đúng một** tiến trình `beat`. Web và worker cần dùng chung cấu hình `EMAIL_*`, `SITE_URL`, `DATABASE_URL` và `SECRET_KEY`.

### Chạy với Docker Compose
Tạo `.env` với `SECRET_KEY` và `POSTGRES_PASSWORD` riêng, sau đó:
```sh
docker compose up --build
docker compose exec web python manage.py createsuperuser
```
`docker-compose.yml` khởi chạy 5 dịch vụ (`db` PostgreSQL 16, `redis` 7, `web` Gunicorn cổng `8000`, `celery_worker`, `celery_beat`), tự chạy `migrate` và `collectstatic` trong `scripts/start-web.sh`. Không dùng `docker compose down -v` nếu muốn giữ volume dữ liệu (`postgres_data`, `redis_data`, `media_data`).

### Triển khai Render (`render.yaml`)
1. Đưa mã nguồn và asset đã build lên repository.
2. Trong Render, chọn **New Blueprint** và trỏ tới `render.yaml` (gồm web, worker, beat, PostgreSQL, Redis keyvalue và persistent disk `/var/data` cho media).
3. Cấu hình các biến `sync: false` (`SITE_URL`, `EMAIL_*`, `GOOGLE_*`). Nếu dùng Google Login, bổ sung Authorized redirect URI `/accounts/google/callback/` bên cạnh `/calendar/oauth2callback/`.
4. Kiểm tra web healthy tại `/health/`, tạo superuser qua shell web: `python manage.py createsuperuser`.

Kiểm tra schema Blueprint cục bộ (chỉ đọc, không deploy):
```sh
pip install -r requirements-dev.txt
python scripts/validate-deployment.py
```

---

## Kiểm thử & chất lượng mã

### Kiểm tra chuẩn trước khi commit / CI
```sh
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test --verbosity 2
python -m unittest ai_service.test_api
npm ci
npm run build
python manage.py collectstatic --noinput
git diff --check
```
Workflow CI tại `.github/workflows/tests.yml` tự động chạy trên Python 3.11, Node 22 và PostgreSQL 16, đồng thời kiểm tra không có sai lệch chưa commit ở `static/css/tailwind.css` và `static/vendor`.

### Kiểm thử giao diện trình duyệt (Playwright / Chromium)
```sh
pip install -r requirements-dev.txt
python -m playwright install chromium
python manage.py test apps.browser_checks --verbosity 1
```
Ảnh chụp kiểm tra (nếu sinh ra) nằm trong `test-results/ui-review/` và được `.gitignore` loại trừ.

### Kiểm tra cấu hình bảo mật production
```sh
python manage.py check --deploy
```

---

## Đóng gói chia sẻ & giới hạn

- **Đóng gói mã nguồn:** Chỉ đóng gói các tệp được Git theo dõi (ví dụ `git archive`); **loại bỏ** `.env`, `db.sqlite3`, `media/`, `backups/`, `.idea/`, `.ruff_cache/`, `node_modules/`, `staticfiles/`.
- **Giới hạn hiện tại:**
  - Thuật toán lập lịch là heuristic (Weighted-EDF), tối ưu cục bộ theo từng cửa sổ ngày thay vì bài toán tối ưu toàn cục.
  - Đồng bộ Google Calendar không phải đồng bộ 2 chiều cho các chỉnh sửa thực hiện trực tiếp trên Google Calendar đối với block đã xuất (nên chỉnh sửa khung học tại StudyFlow).
  - Chưa hỗ trợ push notification/SMS hay cộng tác nhóm.
  - Các tính năng phụ thuộc dịch vụ ngoài (SMTP, Google OAuth/Calendar, OpenAI/Anthropic, Redis/PostgreSQL) cần cấu hình credential và hạ tầng thật để nghiệm thu end-to-end.
