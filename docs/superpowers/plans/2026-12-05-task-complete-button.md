# Nút hoàn thành công việc — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Thêm nút "Hoàn thành"/"Bỏ hoàn thành" cạnh Sửa/Xóa trên danh sách task.

**Architecture:** Chỉ sửa template danh sách task, tái sử dụng form POST + view `tasks:toggle_status` sẵn có. Không đổi model/view/URL.

**Tech Stack:** Django templates, Django TestCase.

**Spec:** `docs/superpowers/specs/2026-12-05-task-complete-button-design.md`

## Global Constraints

- Không commit (người dùng chưa yêu cầu).
- Không đổi logic trạng thái hiện có.
- Giao diện tiếng Việt, dùng class `btn btn--primary btn--sm` và `btn btn--secondary btn--sm`.

## Review Focus

- Task đã hoàn thành phải hiện "Bỏ hoàn thành", không hiện "Hoàn thành".
- Bấm nút phải POST kèm CSRF tới đúng task, không ảnh hưởng checkbox hiện có.

---

### Task 1: Nút hoàn thành trong danh sách task

**Files:**
- Modify: `templates/tasks/task_list.html:110-113`
- Test: `apps/tests.py` (class `TaskTests`)

**Interfaces:**
- Consumes: URL `tasks:toggle_status` (POST, đã có), biến template `task.status`.
- Produces: không có API mới.

- [ ] **Step 1: Viết test thất bại**

Thêm vào `TaskTests`:

```python
    def test_task_list_shows_complete_button(self):
        response = self.client.get(reverse('tasks:list'))
        self.assertContains(response, 'Hoàn thành')
        self.assertNotContains(response, 'Bỏ hoàn thành')

    def test_task_list_shows_undo_button_when_completed(self):
        self.task.mark_completed()
        response = self.client.get(reverse('tasks:list'))
        self.assertContains(response, 'Bỏ hoàn thành')
```

- [ ] **Step 2: Chạy test để xác nhận fail**

Run: `python manage.py test apps.tests.TaskTests.test_task_list_shows_complete_button apps.tests.TaskTests.test_task_list_shows_undo_button_when_completed -v 1`

Expected: FAIL vì chưa có nút "Bỏ hoàn thành".

- [ ] **Step 3: Thêm nút vào `templates/tasks/task_list.html`**

Trong `.list-row__actions`, trước link Sửa, thêm:

```html
                <form method="post" action="{% url 'tasks:toggle_status' task.id %}">
                    {% csrf_token %}
                    {% if task.status == 'COMPLETED' %}
                    <button type="submit" class="btn btn--secondary btn--sm">Bỏ hoàn thành</button>
                    {% else %}
                    <button type="submit" class="btn btn--primary btn--sm">Hoàn thành</button>>
                    {% endif %}
                </form>
```

- [ ] **Step 4: Chạy test để xác nhận pass**

Run: `python manage.py test apps.tests.TaskTests -v 1`

Expected: PASS.

- [ ] **Step 5: Chạy toàn bộ suite**

Run: `python manage.py test apps -v 1`

Expected: PASS toàn bộ.
