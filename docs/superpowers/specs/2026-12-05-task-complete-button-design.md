# Thiết kế: Nút hoàn thành công việc

## Mục tiêu
Thêm nút có nhãn để người dùng đánh dấu công việc đã xong ngay trên danh sách task,
rõ ràng hơn checkbox tròn hiện tại.

## Phạm vi
- Chỉ sửa `templates/tasks/task_list.html`.
- Giữ nguyên checkbox tròn; thêm nút vào `.list-row__actions`, trước Sửa/Xóa.
- Chưa xong: nút "Hoàn thành" (`btn btn--primary btn--sm`).
- Đã xong: nút "Bỏ hoàn thành" (`btn btn--secondary btn--sm`).
- Dùng form POST tới `tasks:toggle_status` với CSRF, tái sử dụng view hiện có
  (cập nhật `completed_at`, hủy các block lịch tương lai, chạy auto-schedule khi mở lại).

## Không làm
- Không đổi model, view, URL hay logic trạng thái.
- Không thêm AJAX; submit reload trang như checkbox hiện tại.
- Không thêm nút ở Dashboard (giữ checkbox như cũ).

## Kiểm thử
- GET trang danh sách: task chưa xong hiển thị "Hoàn thành".
- GET trang danh sách: task đã xong hiển thị "Bỏ hoàn thành".
- POST toggle vẫn hoạt động (đã có test sẵn).
