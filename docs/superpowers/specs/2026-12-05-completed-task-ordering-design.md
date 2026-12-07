# Thiết kế: Sắp xếp công việc đã hoàn thành

## Mục tiêu
Sau khi đánh dấu hoàn thành, công việc không còn chen giữa các task đang làm và thể hiện rõ
thời điểm hoàn thành.

## Hành vi
- Không xếp lịch lại task đã hoàn thành (giữ nguyên logic hiện tại).
- Tab "Tất cả": task `COMPLETED` xuống cuối; các task còn lại vẫn theo deadline rồi ưu tiên.
- Tab "Đã xong" (`?status=COMPLETED`): sắp theo `completed_at` mới nhất trước.
- Dòng task đã xong hiển thị "Đã hoàn thành lúc H:i - d/m/Y" thay cho nhãn "Đã hoàn thành" chung.

## Không làm
- Không đổi model, migration, scheduler, calendar hay dashboard.
- Không tự động chuyển trạng thái hoặc tạo khung lịch mới.

## Thay đổi
- `apps/tasks/views.py::task_list`: sắp xếp bằng `Case/When` cho tab Tất cả và
  `completed_at` giảm dần cho tab Đã xong.
- `templates/tasks/task_list.html`: hiện `task.completed_at` khi có.

## Kiểm thử
- Task đã xong nằm sau task chưa xong trong tab Tất cả dù deadline sớm hơn.
- Tab Đã xong sắp task hoàn thành gần nhất lên đầu.
- Trang danh sách hiển thị "Hoàn thành lúc" cùng thời điểm hoàn thành.
