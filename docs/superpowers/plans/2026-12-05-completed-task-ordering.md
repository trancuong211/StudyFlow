# Sắp xếp công việc đã hoàn thành — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Đưa task đã hoàn thành xuống cuối tab Tất cả, sắp tab Đã xong theo giờ hoàn thành mới nhất và hiện giờ hoàn thành.

**Architecture:** Chỉ đổi thứ tự truy vấn trong `task_list` và một dòng hiển thị trong template. Không đổi model/migration.

**Tech Stack:** Django ORM (`Case/When`, `F`), Django templates, TestCase.

**Spec:** `docs/superpowers/specs/2026-12-05-completed-task-ordering-design.md`

## Global Constraints

- Không commit.
- Không đổi scheduler/calendar/dashboard.
- Giao diện tiếng Việt.

## Review Focus

- Task đã xong phải nằm sau task chưa xong dù deadline sớm hơn.
- Tab Đã xong phải mới nhất trước, kể cả khi `completed_at` được set thủ công.
- Không làm hỏng lọc theo trạng thái/ưu tiên/môn học/tìm kiếm.

---

### Task 1: Sắp xếp và hiển thị giờ hoàn thành

**Files:**
- Modify: `apps/tasks/views.py:1-8,119-133`
- Modify: `templates/tasks/task_list.html:93-95`
- Test: `apps/tests.py` (class `TaskTests`)

**Interfaces:**
- Consumes: `Task.Status.COMPLETED`, `Task.completed_at`.
- Produces: không có API mới.

- [ ] **Step 1: Viết test thất bại**

Thêm vào `TaskTests`:

```python
    def test_completed_tasks_sorted_last_in_all_tab(self):
        completed = Task.objects.create(
            user=self.user, title='Task da xong',
            deadline=timezone.now() - timedelta(days=5),
            status=Task.Status.COMPLETED,
        )
        response = self.client.get(reverse('tasks:list'))
        content = response.content.decode()
        self.assertLess(content.index(self.task.title), content.index(completed.title))

    def test_completed_tab_orders_by_completed_at_desc(self):
        older = Task.objects.create(
            user=self.user, title='Task cu', deadline=timezone.now() + timedelta(days=2),
            status=Task.Status.COMPLETED,
        )
        newer = Task.objects.create(
            user=self.user, title='Task moi', deadline=timezone.now() + timedelta(days=2),
            status=Task.Status.COMPLETED,
        )
        Task.objects.filter(pk=older.pk).update(
            completed_at=timezone.now() - timedelta(hours=2)
        )
        Task.objects.filter(pk=newer.pk).update(completed_at=timezone.now())
        response = self.client.get(reverse('tasks:list'), {'status': 'COMPLETED'})
        content = response.content.decode()
        self.assertLess(content.index(newer.title), content.index(older.title))

    def test_completed_task_shows_completion_time(self):
        self.task.status = Task.Status.COMPLETED
        self.task.completed_at = timezone.now() - timedelta(hours=2)
        self.task.save()
        response = self.client.get(reverse('tasks:list'))
        self.assertContains(response, 'Hoàn thành lúc')
```

- [ ] **Step 2: Chạy test để xác nhận fail**

Run: `python manage.py test apps.tests.TaskTests.test_completed_tasks_sorted_last_in_all_tab apps.tests.TaskTests.test_completed_tab_orders_by_completed_at_desc apps.tests.TaskTests.test_completed_task_shows_completion_time -v 1`

Expected: FAIL (task xong đứng trước; tab Đã xong chưa sắp; chưa có "Hoàn thành lúc").

- [ ] **Step 3: Sửa `apps/tasks/views.py`**

Thêm import:

```python
from django.db.models import Case, F, Value, When
```

Sau khi áp dụng các filter, thay đoạn tạo `page_obj` bằng:

```python
    if status_filter == Task.Status.COMPLETED:
        tasks = tasks.order_by(F('completed_at').desc(nulls_last=True), '-updated_at')
    else:
        tasks = tasks.order_by(
            Case(When(status=Task.Status.COMPLETED, then=Value(1)), default=Value(0)),
            'deadline',
            '-priority',
        )

    page_obj = Paginator(tasks, 20).get_page(request.GET.get('page'))
```

- [ ] **Step 4: Sửa `templates/tasks/task_list.html`**

Thay nhãn "Đã hoàn thành" trong khối meta bằng:

```html
                        {% if task.completed_at %}
                        <span class="text-success">Hoàn thành lúc {{ task.completed_at|date:"H:i - d/m/Y" }}</span>
                        {% else %}
                        <span class="text-success">Đã hoàn thành</span>
                        {% endif %}
```

- [ ] **Step 5: Chạy test để xác nhận pass**

Run: `python manage.py test apps.tests.TaskTests -v 1`

Expected: PASS.

- [ ] **Step 6: Chạy toàn bộ suite**

Run: `python manage.py test apps -v 1`

Expected: PASS toàn bộ.
