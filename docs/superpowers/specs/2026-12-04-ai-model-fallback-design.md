# Thiết kế: Tự động chuyển model dự phòng theo gói API key

## Mục tiêu
Khi model đang dùng gọi lỗi (không tồn tại, timeout, trả nội dung hỏng...), tự động thử
các model dự phòng **phù hợp với khả năng của API key** thay vì rơi ngay về phân tích rules.

- Key gói **free**: chỉ chuyển sang model `free`. Không có model free nào để chuyển → thông báo user.
- Key gói **paid**: được chuyển sang model trả phí (và free).
- Key **unknown**: chỉ dùng đúng danh sách dự phòng người dùng tự thêm (không tự gợi ý), tránh tốn phí ngoài ý muốn.

## Không làm
- Không chuyển sang provider khác (mỗi provider cần API key/base_url riêng).
- Không tự chọn model trả phí ngoài danh sách người dùng cấu hình (hướng C: list thủ công + nút gợi ý).
- Không fallback khi `auth_error` (sai key thì đổi model vô ích).

## Cập nhật sau kiểm thử
- Key **free** mà chưa cấu hình model dự phòng: tự lấy tối đa 3 model chat `free` từ
  `model_catalog` (ưu tiên `flash-lite`/`flash`/`lite`, bỏ model ảnh/âm thanh/embedding...).
  Không phát sinh chi phí nên an toàn. Key `unknown`/`paid` vẫn chỉ dùng danh sách thủ công.

## Hướng đã chọn
- **A**: danh sách dự phòng thủ công — kiểm soát chi phí nhưng phải tự cấu hình.
- **B**: tự lấy model kế tiếp từ catalog — tự chữa nhưng có thể âm thầm chọn model trả phí.
- **C (chọn)**: danh sách thủ công + nút "Gợi ý" điền sẵn model phù hợp từ catalog đã tải.
  Kết hợp kiểm soát chi phí của A với tiện lợi của B.

## Thay đổi dữ liệu (`AIConfiguration`)
- `key_tier`: `free|paid|unknown`, default `unknown`.
- `model_catalog`: JSON list `[{"id", "tier"}]` — snapshot lần tải model gần nhất.
- `fallback_models`: JSON list id model, có thứ tự ưu tiên.
- Migration mới `0008_...`.

## Luồng
1. Khi `ai_models` tải thành công: lưu `key_tier` + `model_catalog` vào config của user (nếu đã có).
2. Form lưu `fallback_models` từ hidden JSON: dedupe, bỏ model chính, tối đa 5.
3. `_call_provider` duyệt danh sách: `[model chính] + fallback hợp lệ`.
   - Fallback hợp lệ = `fallback_models` đã cấu hình; nếu key free và danh sách rỗng,
     tự lấy tối đa 3 model chat free từ catalog.
   - Mỗi model: retry lỗi tạm thời (429/5xx) tối đa `AI_MAX_ATTEMPTS`.
   - `timeout`, `model_not_found`, `bad_response` → sang model kế.
   - `auth_error` → dừng.
   - Hết ngân sách thời gian → dừng.
4. Trả về `(content, model_đã_dùng)`; insight ghi `details.model`, `details.fallback_used`,
   `details.fallback_from` (nếu có).
5. Key free + không có model free chat nào trong catalog → `fallback_reason='no_free_model'`,
   `fallback_message` hướng dẫn tải lại model và thêm dự phòng.

## Cấu hình thời gian
- `AI_REQUEST_TIMEOUT` giữ 30s/model.
- `AI_TOTAL_BUDGET` nâng 40 → **75s** để kịp thử 1 fallback sau timeout (30 + 1 + 30 < 75, vẫn < Gunicorn 90s).
- Khi có Celery worker, chạy nền nên không ảnh hưởng request; khi inline có thể lâu hơn.

## UI
- `templates/ai_assistant/settings.html`:
  - Khối "Model dự phòng": danh sách có tier badge, nút ↑/↓/✕, select thêm từ catalog.
  - Nút "Gợi ý": free→model free, paid→model paid; unknown→không tự điền (chỉ thêm thủ công).
  - Hidden input `fallback_models_json`.
- `templates/ai_assistant/insights.html`: hiện `details.fallback_message` khi có (thay vì chỉ badge chung).

## Kiểm thử
- Lọc fallback theo `key_tier` (free loại paid; paid cho phép; unknown chỉ list thủ công).
- Key free + danh sách trống tự dùng tối đa 3 model chat free từ catalog; bỏ model non-chat.
- `_call_provider` chuyển model khi `model_not_found`/`bad_response`/`timeout`; dừng khi `auth_error`.
- Ghi đúng model đã dùng vào insight.
- `no_free_model` + message khi key free không có model free chat nào trong catalog.
- `ai_models` lưu tier/catalog; form lưu/validate `fallback_models_json`.
- Template settings render khối dự phòng; insights hiện message.
