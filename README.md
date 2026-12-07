# StudyFlow

Ứng dụng web lập kế hoạch học tập cá nhân: quản lý môn học, deadline, lịch bận, khung giờ học, Pomodoro, tài liệu và trợ lý AI. Thuật toán lập lịch là trọng tâm; AI chỉ diễn giải dữ liệu và đề xuất hành động, không quyết định kết quả xếp lịch. Tùy chọn `auto_schedule` chỉ kích hoạt lại thuật toán sau khi phân tích, không để AI tự chọn giờ học.

Tài liệu liên quan:
- [KIEM_TRA_CHUC_NANG.md](KIEM_TRA_CHUC_NANG.md) — kiểm tra chức năng và cách chạy test trình duyệt.
- [DESIGN.md](DESIGN.md) — quy ước giao diện.
- [AGENTS.md](AGENTS.md) — quy ước làm việc trong repo.

## Tính năng

- **Tài khoản**: đăng ký, đăng nhập bằng username hoặc email, đổi/reset mật khẩu, múi giờ và mục tiêu học; phân quyền user/staff/admin; giới hạn tần suất đăng nhập.
- **Môn học và công việc**: CRUD, ưu tiên, độ khó, thời lượng, deadline, tìm kiếm/lọc.
- **Calendar**: xem ngày/tuần/tháng, tạo khung học thủ công, kéo–thả, khóa lịch, kiểm tra trùng giờ và deadline.
- **Lịch bận**: ca làm/hoạt động cá nhân, lặp hằng tuần và ngày kết thúc.
- **Tự động lập lịch**: ưu tiên deadline kết hợp trọng số ưu tiên/độ khó, giới hạn giờ học mỗi ngày, giữ các khung đã chỉnh/khóa, báo cáo phần chưa xếp đủ; cấu hình số ngày lập lịch, độ dài khối và thời gian nghỉ.
- **Lập lịch thông minh**: xem trước trước khi áp dụng, hoàn tác lần xếp gần nhất, nút "dời khung đã lỡ", tự lập lại lịch khi lịch bận/giờ học/mục tiêu thay đổi và tự lập lại định kỳ ban đêm.
- **Pomodoro**: trạng thái lưu ở server, pause/resume/reload, chống ghi nhận trùng; ghi giờ học thủ công khi không dùng timer.
- **Thống kê**: tỷ lệ hoàn thành/đúng hạn, phút học theo tháng và theo môn (Pomodoro + giờ ghi tay).
- **Tài liệu**: link hoặc file tối đa 10 MB, gắn môn/task, tải xuống riêng tư.
- **Nhắc việc**: thông báo trong app và email tùy chọn qua Celery/Beat.
- **Trợ lý AI**: cảnh báo rủi ro deadline, thói quen 30 ngày, tóm tắt ngày; dùng API key riêng của từng người dùng và có fallback theo quy tắc.
- **Google Calendar**: OAuth, nhập sự kiện bận từ lịch primary, xuất/cập nhật khung học, refresh token.

## Công nghệ

Django 5.2 + template, Tailwind CSS 4 build local, FullCalendar 6 + Luxon; PostgreSQL cho production và SQLite cho local; Redis + Celery + django-celery-beat; Gunicorn + WhiteNoise. AI dùng SDK `openai` và `anthropic`.

## Kiến trúc

```text
studyflow/             Cấu hình Django, Celery, health check
apps/accounts/         User, auth, múi giờ, giới hạn đăng nhập
apps/courses/          Môn học
apps/tasks/            Công việc/deadline
apps/scheduler/        Lịch bận, khung học, optimizer, tiến độ
apps/pomodoro/         Timer lưu trạng thái phía server
apps/resources/        Tài liệu riêng tư
apps/notifications/    Nhắc việc, email, tác vụ nền
apps/calendar_sync/    OAuth, token mã hóa, import/export Google Calendar
apps/ai_assistant/     Cấu hình AI, phân tích, insight, tác vụ nền
apps/dashboard/        Dashboard, seed_demo
ai_service/            FastAPI tùy chọn (không nằm trong deploy mặc định)
templates/, static/    Giao diện và tài nguyên đã build
docker/, render.yaml   Cấu hình triển khai
```

Trợ lý AI trong Django gọi trực tiếp nhà cung cấp bằng API key của người dùng (OpenAI, Anthropic hoặc dịch vụ tương thích OpenAI như OpenRouter/Gemini/Groq/Ollama). Phân tích chạy nền bằng Celery; khi chưa cấu hình key hoặc key lỗi, hệ thống dùng phân tích theo quy tắc. Thư mục `ai_service/` vẫn giữ để chạy thử độc lập nhưng không được deploy mặc định.

## Yêu cầu

- Python 3.11 (CI và Render dùng 3.11).
- Node 22 nếu sửa/build giao diện.
- Redis nếu dùng Celery (nhắc việc, phân tích AI nền).
- PostgreSQL cho production/Docker; SQLite cho chạy local nhanh.

## Chạy local nhanh

```sh
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python manage.py migrate
python manage.py runserver
```

Windows: kích hoạt bằng `.venv\Scripts\activate`.

Mở http://localhost:8000 và đăng ký tài khoản. `.env.example` dành cho local: `DEBUG=True`, `USE_SQLITE=True` và email in ra console. Không dùng secret mẫu ở production.

Nếu thay template, CSS hoặc JS:

```sh
npm ci
npm run build
python manage.py collectstatic --noinput
```

Asset đã build được lưu trong repo nên Render không cần Node lúc chạy. Tailwind 4 cần trình duyệt hiện đại; Google Fonts là tùy chọn, không có mạng thì dùng font hệ thống.

### Dữ liệu demo và admin

```sh
python manage.py seed_demo --username studyflow-demo
python manage.py createsuperuser
```

Lệnh demo hỏi mật khẩu, tạo dữ liệu giả riêng và từ chối ghi đè user đã tồn tại. Tài khoản demo không có quyền admin. Không seed mật khẩu cố định lên production.

## Đóng gói chia sẻ

Khi tạo gói zip/artifact để chia sẻ mã nguồn, chỉ lấy phần được Git theo dõi (ví dụ `git archive`) và **loại bỏ** `.env`, `db.sqlite3`, thư mục `media/`, `.idea/`, `.ruff_cache/`, `node_modules/`, `staticfiles/`. `.gitignore` và `.dockerignore` đã chặn các mục này, nhưng công cụ nén thủ công vẫn có thể vô tình đưa chúng vào. `.env` chỉ nên chứa secret local; `.env.example` mới là mẫu chia sẻ.

## Cấu hình môi trường

Các biến chính trong `.env`:

| Biến | Ý nghĩa |
| --- | --- |
| `SECRET_KEY` | Khóa bí mật Django; cũng dùng để mã hóa API key AI và token Google. |
| `DEBUG` | `True` cho local; production phải `False`. |
| `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` | Danh sách host/origin hợp lệ. |
| `SITE_URL` | URL công khai dùng trong email/thông báo. |
| `USE_SQLITE` | `True` để dùng SQLite local; Docker/Render đặt `False`. |
| `DATABASE_URL` | Chuỗi kết nối PostgreSQL khi không dùng SQLite. |
| `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND` | Redis broker/result backend. |
| `AI_REQUEST_TIMEOUT` | Thời gian chờ tối đa (giây) cho một lời gọi AI, mặc định 30. |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI` | Cấu hình OAuth Google Calendar. |
| `EMAIL_*`, `DEFAULT_FROM_EMAIL` | SMTP và người gửi email. |
| `OPENAI_API_KEY`, `OPENAI_MODEL` | Chỉ dùng cho `ai_service/` tùy chọn; Django dùng key người dùng nhập trong UI. |

Không đặt API key trong JS/template và không commit `.env`.

## Trợ lý AI

1. Vào **Cài đặt AI**, chọn nhà cung cấp, nhập API key và tải danh sách model khả dụng.
2. API key được mã hóa trước khi lưu bằng khóa dẫn xuất từ `SECRET_KEY`.
3. Bấm **Chạy phân tích mới** hoặc **Tạo tóm tắt**: tác vụ được đẩy vào Celery, trang tự cập nhật khi xong.
4. Kết quả phân tích rủi ro/tóm tắt được lưu thành `AIInsight` và cache theo dấu vân tay ngữ cảnh trong 5 phút để tránh gọi API lặp lại.

Khi chưa có key, tác vụ dùng phân tích quy tắc (quá hạn, deadline trong 48 giờ, ngày vượt mục tiêu học). Khi có key, chỉ tiêu đề/deadline/ưu tiên/thời lượng của tối đa 15 task và thống kê thói quen được gửi tới nhà cung cấp; file tài liệu không được gửi.

Dọn insight cũ định kỳ (mặc định giữ 90 ngày):

```sh
python manage.py prune_ai_insights --days 90
```

## Celery và nhắc việc

Chạy Redis, sau đó mở hai terminal:

```sh
celery -A studyflow worker -l info --concurrency=2
celery -A studyflow beat -l info --scheduler django_celery_beat.schedulers:DatabaseScheduler
```

Cần **đúng một beat**. Không có Redis thì có thể chạy job trực tiếp để demo:

```sh
python manage.py send_reminders
```

Email development in ra console. Email thật cần SMTP; web và worker phải dùng cùng `EMAIL_*` và `SITE_URL`. Người dùng có thể tắt nhận email trong hồ sơ; thông báo trong app vẫn hoạt động.

## Docker

Bật Docker Engine/Desktop, tạo `.env`, đặt `SECRET_KEY` và `POSTGRES_PASSWORD` riêng, rồi:

```sh
docker compose up --build
docker compose exec web python manage.py createsuperuser
```

Web ở http://localhost:8000. Compose dùng PostgreSQL cho web/worker/beat dù `.env` local có `USE_SQLITE=True`. Web khởi động bằng Gunicorn, chạy migration và collectstatic; worker/beat chờ web healthy. DB/Redis không mở port ra host.

Volume giữ PostgreSQL, Redis và tệp tài liệu. Không dùng `docker compose down -v` nếu muốn giữ dữ liệu. Đổi `POSTGRES_PASSWORD` không tự đổi mật khẩu của DB đã có volume.

Production cần HTTPS reverse proxy, `DEBUG=False`, `SECRET_KEY` mạnh và `ALLOWED_HOSTS`/`CSRF_TRUSTED_ORIGINS`/`SITE_URL` đúng. Không chạy public bằng `runserver`.

## Google Calendar

1. Trong Google Cloud, bật Google Calendar API; cấu hình OAuth consent và thêm test user nếu ứng dụng ở chế độ Testing.
2. Tạo OAuth client kiểu Web Application với callback local chính xác: `http://localhost:8000/calendar/oauth2callback/`.
3. Đặt `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI` trong `.env`.
4. Mở **Đồng bộ Google Calendar**, kết nối tài khoản và chọn **Đồng bộ ngay**.
5. Sự kiện Google hiển thị màu xanh lá trên lịch; chạy lại lập lịch để tránh lịch bận mới.

Production dùng callback HTTPS đúng URL thật. Phạm vi: lịch primary, nhập 7 ngày trước đến 90 ngày tới; xuất khung học tương lai trong cửa sổ 90 ngày. Sự kiện transparent không chiếm giờ; app chỉ dọn sự kiện có dấu sở hữu StudyFlow khi khung local bị xóa.

Đồng bộ không hai chiều: hãy sửa khung học đã xuất tại StudyFlow. Disconnect không xóa sự kiện đã xuất trong Google. Token được mã hóa bằng khóa dẫn xuất từ `SECRET_KEY`; giữ secret ổn định, đổi secret thì phải kết nối lại Google. Backup dữ liệu trước khi nâng cấp/rollback.

## Deploy Render

Blueprint tạo tài nguyên trả phí; xem chi phí Render trước khi xác nhận.

1. Đưa mã nguồn và asset mới lên repository.
2. Render → New Blueprint → chọn repo và `render.yaml`.
3. Blueprint gồm web, worker, beat, PostgreSQL, Redis và disk media.
4. Đặt `SITE_URL` của worker thành URL HTTPS thật của web.
5. Thêm `EMAIL_*`/`DEFAULT_FROM_EMAIL` cho web và worker.
6. Thêm `GOOGLE_*` cho web; `GOOGLE_REDIRECT_URI` là URL HTTPS thật + `/calendar/oauth2callback/`.
7. Chờ web `/health/` healthy; nếu worker/beat khởi động trước khi migrate xong, restart sau khi web healthy.
8. Trong shell web chạy `python manage.py createsuperuser`.

Web dùng `RENDER_EXTERNAL_HOSTNAME` để thêm allowed host/CSRF origin và suy ra `SITE_URL`. Media nằm ở `/var/data/media` trên persistent disk. Blueprint giữ web một instance với local disk; nếu scale nhiều instance, cần chuyển sang object storage.

Kiểm tra schema Blueprint (chỉ đọc, không deploy):

```sh
pip install -r requirements-dev.txt
python scripts/validate-deployment.py
```

Health check kiểm tra DB, không bảo đảm SMTP/Google/AI/Redis đều healthy; theo dõi log từng dịch vụ.

## Kiểm thử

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

GitHub Actions chạy test trên PostgreSQL. Test bao phủ auth, ownership, CRUD, lập lịch/goal/deadline/busy, timer, tài liệu/rollback, mock Google, email chống trùng/retry và AI (fallback, cache, tác vụ nền).

Kiểm tra Chromium riêng (database test tách biệt, không đụng dữ liệu local):

```sh
pip install -r requirements-dev.txt
python -m playwright install chromium
python manage.py test apps.browser_checks --verbosity 1
```

Ảnh kiểm tra lưu ở `test-results/ui-review/` và không đưa vào Git.

Production:

```sh
python manage.py check --deploy
```

Mặc định còn cảnh báo HSTS `includeSubdomains`/`preload`. Chỉ bật `SECURE_HSTS_INCLUDE_SUBDOMAINS` và `SECURE_HSTS_PRELOAD` khi kiểm soát miền và đáp ứng HTTPS toàn bộ subdomain.

## Kịch bản demo

1. Đăng ký hoặc dùng user demo; chỉnh mục tiêu ngày và giờ học.
2. Thêm môn và task với deadline/ưu tiên/thời lượng khác nhau.
3. Nhập ca làm lặp tuần và chạy lập lịch.
4. Chỉ ra ngày không vượt mục tiêu và task thiếu thời gian được báo.
5. Chỉnh/khóa khung rồi chạy lại: khung đã chỉnh được giữ.
6. Mở timer, pause, reload, resume; thống kê chỉ tính WORK hoàn thành.
7. Thêm tài liệu; đăng nhập tài khoản khác để chứng minh dữ liệu riêng tư.
8. Chạy phân tích AI: giải thích nhãn rules/provider và cơ chế fallback.
9. Với cấu hình thật: demo thông báo, Google import/export và URL public.

## Giới hạn

- Thuật toán lập lịch là heuristic, không tối ưu toàn cục.
- Chưa có push/SMS, cộng tác nhóm, SSO và đo hiệu quả học tập.
- Chất lượng phân tích AI phụ thuộc nhà cung cấp/model và API key của người dùng.
- Các dịch vụ ngoài (Google, SMTP, OpenAI/Anthropic) cần credential thật để nghiệm thu đầy đủ.
