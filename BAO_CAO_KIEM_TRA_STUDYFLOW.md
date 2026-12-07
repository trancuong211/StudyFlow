# Báo cáo kiểm tra hệ thống StudyFlow

Ngày kiểm tra: 05/12/2026. Nguồn: `WEBLTPY.zip` (Django 5.2 + Celery + FastAPI tùy chọn).

## 1. Kết luận

StudyFlow đã đủ các chức năng cốt lõi theo README. Phần lập lịch còn vài lỗi logic và hệ thống thiếu một số chức năng đáng thêm. Các điểm dưới đây đều được kiểm chứng bằng cách chạy code, không chỉ đọc tài liệu.

## 2. Đã kiểm chứng

| Hạng mục | Kết quả |
|---|---|
| Test Django | 178 test, tất cả đạt |
| Test FastAPI (`ai_service`) | 4 test, tất cả đạt |
| `manage.py check` | Không lỗi |
| `migrate` trên DB sạch | Chạy bình thường |
| `makemigrations --check` trên DB sạch | Không có thay đổi |
| Celery Beat | Có khai báo trong `settings.py`: nhắc việc (5 phút), tóm tắt ngày (15 phút, chạy lúc 7h), đồng bộ Google (15 phút), dọn insight (3h sáng) |
| `ruff` | 155 cảnh báo, chủ yếu về phong cách code (import chưa sắp xếp, `except` quá rộng, mutable class default) |
| Đối chiếu chức năng | 11 nhóm chức năng trong README đều có code và route tương ứng |

Các nhóm chức năng đã có: tài khoản (đăng ký có xác nhận email, đăng nhập username/email, đổi/reset mật khẩu, giới hạn tần suất đăng nhập), môn học, công việc, calendar (ngày/tuần/tháng, kéo–thả, khóa khung, xuất ICS), lịch bận lặp tuần, tự động lập lịch, Pomodoro lưu ở server, tài liệu (link/file tối đa 10 MB, tải riêng tư), nhắc việc (trong app và email), trợ lý AI (nhiều nhà cung cấp, model dự phòng, fallback theo quy tắc) và Google Calendar.

### Chưa kiểm chứng được

- Test Chromium (`apps/browser_checks.py`).
- PostgreSQL và Redis/Celery chạy thật end-to-end.
- Google OAuth thật, SMTP thật, gọi AI provider thật.
- Deploy Render và URL public.

## 3. Lỗi và điểm yếu đã xác nhận

### 3.1. Cờ `is_scheduled` bị cũ khi bỏ lỡ khung học

Kịch bản: tạo task 120 phút, lập lịch, rồi dời khung học vào quá khứ (giả lập đã bỏ lỡ).

- Phút đã xếp trong tương lai: 0.
- Phút còn thiếu: 120.
- `is_scheduled`: vẫn là `True`.

Hậu quả: danh sách task vẫn hiện "Đã xếp lịch" và prompt gửi cho AI dùng cờ sai. Không có tác vụ nền nào tự lập lại lịch khi thời gian trôi qua. Chỉ lưu task, bấm nút lập lịch hoặc AI `auto_schedule` mới chạy lại.

### 3.2. Ưu tiên chỉ là tiêu chí phụ sau deadline

Thuật toán là EDF greedy: `order_by('deadline', '-priority', '-difficulty')`.

Kịch bản quá tải (giới hạn 1 giờ/ngày, hai task cùng cần 60 phút trước deadline):

- Task THẤP có deadline sớm hơn: được xếp.
- Task KHẨN CẤP có deadline muộn hơn 1 giờ: bị bỏ, thiếu 60 phút.

Độ khó cũng chỉ là tiêu chí phụ, không ảnh hưởng giờ nào được chọn.

### 3.3. Tham số lập lịch cố định trong code

- Cửa sổ lập lịch: 7 ngày.
- Mỗi khối tối đa: 120 phút.
- Nghỉ giữa khối: 15 phút.
- Không có tùy chọn nào cho người dùng.

Kịch bản: task 40 giờ, hạn 20 ngày, mục tiêu 4 giờ/ngày. Chỉ xếp được 28 giờ (1680 phút). Phần còn lại (720 phút) chờ có người chạy lại.

### 3.4. Đổi dữ liệu nền không tự lập lại lịch

Thêm, sửa hoặc xóa lịch bận, đổi giờ học hoặc đổi mục tiêu ngày không kích hoạt lập lại. App chỉ hiện thông báo nhắc người dùng chạy lại bằng tay.

### 3.5. Migration lộn xộn

- `accounts` có hai file `0002`, và `0002_user_reminders_study_hours` lại phụ thuộc `0003_...`.
- `ai_assistant` cũng có hai file `0002`, được gộp bằng `0004_merge_...`.
- DB sạch chạy được. Nhưng `db.sqlite3` đi kèm có lịch sử không nhất quán, nên `makemigrations --check` báo `InconsistentMigrationHistory` trên DB đó.
- Khuyến nghị: squash migration và không đóng gói `db.sqlite3`.

### 3.6. Gói zip chứa file không nên chia sẻ

- `.env`: có mật khẩu DB local ở dạng rõ. Các API key và secret khác là placeholder.
- `db.sqlite3`: có 1 tài khoản người dùng.
- `.idea/` và `.ruff_cache/`.

`.env` và `db.sqlite3` không bị git theo dõi, nên repo vẫn an toàn. Nếu zip đã gửi cho người khác, hãy đổi mật khẩu DB.

### 3.7. Tài liệu lỗi thời hoặc sai

- `KIEM_TRA_CHUC_NANG.md` ghi 98 test và ngày 04/10/2026, trong khi thực tế khoảng 180 test.
- `AGENTS.md` mô tả dự án như một Node package không có test, không đúng với dự án Django.
- README nói AI "không thay đổi kết quả xếp lịch". Thực tế có tùy chọn `auto_schedule` chạy lại thuật toán sau khi phân tích. Thuật toán vẫn không do AI quyết định, nhưng cách diễn đạt nên chính xác hơn.

## 4. Chức năng nên thêm

### Ưu tiên cao

| Chức năng | Lý do |
|---|---|
| Tự lập lại lịch định kỳ (hằng đêm hoặc khi có khung bị lỡ) và nút "dời khung đã lỡ" | Khắc phục 3.1, 3.3 và 3.4 |
| Xếp lịch có trọng số ưu tiên và độ khó khi quá tải | Khắc phục 3.2; đặt việc khó vào giờ học hiệu quả |
| Cấu hình độ dài khối, thời gian nghỉ, số ngày lập lịch | Khắc phục 3.3 |
| Xem trước lịch (preview) và hoàn tác | Hiện bấm chạy là xóa và xếp lại ngay |
| Ghi nhận thời gian học thủ công | Tiến độ hiện chỉ tính từ Pomodoro; người không dùng timer chỉ có cách đánh dấu hoàn thành |
| Trang thống kê | Dashboard có biểu đồ 7 ngày và giờ vàng, nhưng chưa có thống kê theo môn, theo tháng hay tỷ lệ hoàn thành đúng hạn |

### Ưu tiên trung bình

- **Công việc:** checklist hoặc subtask, task lặp, phần trăm hoàn thành, nhắc tùy chỉnh (hiện cố định 24 giờ, 1 giờ và 30 phút trước khung học).
- **Lịch bận:** bỏ qua một lần lặp, lặp theo thứ trong tuần, nhập thời khóa biểu từ file ICS.
- **Calendar:** kéo chọn để tạo khung học trực tiếp trên lịch (hiện phải qua form).
- **Thông báo:** "đánh dấu tất cả đã đọc" và xóa thông báo (hiện chỉ có xem và đánh dấu từng cái).
- **Tài khoản:** xóa tài khoản, xuất dữ liệu cá nhân, đổi email có xác minh, 2FA hoặc đăng nhập Google.
- **Tài liệu:** lọc theo môn hoặc task, kiểm tra loại file thật (hiện chỉ kiểm tra đuôi file), giới hạn dung lượng mỗi người.
- **Môn học:** lưu trữ học kỳ, lịch thi, điểm/GPA.

### Nâng cao

- Chat hỏi đáp với AI, AI tự chia nhỏ task, nhập task bằng ngôn ngữ tự nhiên.
- PWA hoặc REST API, dark mode, đa ngôn ngữ.
- Đồng bộ Google hai chiều, học nhóm.

### Vận hành

- Giám sát lỗi (ví dụ Sentry) và sao lưu DB định kỳ.
- Giới hạn tần suất cho các endpoint gọi AI.
- Chuyển media sang object storage nếu cần chạy nhiều instance.

## 5. Thứ tự sửa đề xuất

1. Lỗi 3.1 và 3.4 cùng việc tự lập lại lịch định kỳ, vì ảnh hưởng trực tiếp đến độ tin cậy của phần lập lịch.
2. Trọng số ưu tiên và độ khó (3.2) cùng cấu hình tham số lập lịch (3.3).
3. Dọn gói đóng gói và migration (3.5, 3.6), cập nhật tài liệu (3.7).
4. Thống kê, ghi nhận giờ học thủ công và các chức năng ưu tiên trung bình.
5. Nghiệm thu các phần chưa kiểm chứng: PostgreSQL/Redis, Google OAuth, SMTP, AI thật và deploy.
