from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

class Course(models.Model):
    """
    Quản lý môn học của sinh viên.
    Mỗi môn học có màu đại diện để hiển thị trên Calendar và Dashboard.
    """
    COLOR_CHOICES = [
        ('#3B82F6', 'Xanh lam (Blue)'),
        ('#10B981', 'Xanh lá (Green)'),
        ('#F59E0B', 'Vàng hổ phách (Amber)'),
        ('#EF4444', 'Đỏ (Red)'),
        ('#8B5CF6', 'Tím (Purple)'),
        ('#EC4899', 'Hồng (Pink)'),
        ('#06B6D4', 'Xanh lơ (Cyan)'),
        ('#6B7280', 'Xám (Gray)'),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='courses',
        verbose_name='Người dùng'
    )
    name = models.CharField('Tên môn học', max_length=150)
    code = models.CharField('Mã môn học', max_length=30, blank=True)
    color = models.CharField('Màu sắc', max_length=20, choices=COLOR_CHOICES, default='#3B82F6')
    credits = models.PositiveSmallIntegerField('Số tín chỉ', default=3)
    instructor = models.CharField('Giảng viên', max_length=100, blank=True)
    semester = models.CharField('Học kỳ', max_length=50, default='Học kỳ 1')
    description = models.TextField('Mô tả', blank=True)
    is_active = models.BooleanField('Đang học', default=True)
    created_at = models.DateTimeField('Ngày tạo', auto_now_add=True)
    updated_at = models.DateTimeField('Ngày cập nhật', auto_now=True)

    class Meta:
        verbose_name = 'Môn học'
        verbose_name_plural = 'Danh sách môn học'
        ordering = ['name']

    def __str__(self):
        return f"{self.code} - {self.name}" if self.code else self.name

    @property
    def weighted_score(self):
        graded = [grade for grade in self.grades.all() if grade.weight > 0]
        if not graded:
            return None
        total_weight = sum(grade.weight for grade in graded)
        if not total_weight:
            return None
        return sum(grade.score * grade.weight for grade in graded) / total_weight

    @property
    def gpa4(self):
        score = self.weighted_score
        if score is None:
            return None
        return score_to_gpa4(score)


def score_to_gpa4(score):
    """Quy đổi điểm 10 sang thang 4 theo quy ước phổ biến."""
    if score >= 8.5:
        return 4.0
    if score >= 8.0:
        return 3.5
    if score >= 7.0:
        return 3.0
    if score >= 6.5:
        return 2.5
    if score >= 5.5:
        return 2.0
    if score >= 5.0:
        return 1.5
    if score >= 4.0:
        return 1.0
    return 0.0


class Exam(models.Model):
    EXAM_TYPES = [
        ("midterm", "Giữa kỳ"),
        ("final", "Cuối kỳ"),
        ("quiz", "Kiểm tra"),
        ("project", "Đồ án"),
    ]

    course = models.ForeignKey(
        Course, on_delete=models.CASCADE, related_name="exams", verbose_name="Môn học"
    )
    title = models.CharField("Tên kỳ thi", max_length=150)
    exam_type = models.CharField(
        "Loại", max_length=20, choices=EXAM_TYPES, default="midterm"
    )
    exam_date = models.DateTimeField("Thời gian thi")
    location = models.CharField("Địa điểm", max_length=150, blank=True)
    weight = models.PositiveSmallIntegerField(
        "Trọng số (%)", default=0, help_text="Để trống hoặc 0 nếu không tính."
    )
    notes = models.TextField("Ghi chú", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Kỳ thi"
        verbose_name_plural = "Lịch thi"
        ordering = ["exam_date"]

    def __str__(self):
        return f"{self.course.name} – {self.title}"

    def clean(self):
        if self.weight > 100:
            raise ValidationError({"weight": "Trọng số không vượt quá 100%."})


class Grade(models.Model):
    course = models.ForeignKey(
        Course, on_delete=models.CASCADE, related_name="grades", verbose_name="Môn học"
    )
    component = models.CharField("Thành phần", max_length=100)
    score = models.DecimalField("Điểm (thang 10)", max_digits=4, decimal_places=2)
    weight = models.PositiveSmallIntegerField("Trọng số (%)", default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Điểm"
        verbose_name_plural = "Bảng điểm"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["course", "component"], name="unique_grade_component"
            )
        ]

    def __str__(self):
        return f"{self.course.name} – {self.component}: {self.score}"

    def clean(self):
        if self.score < 0 or self.score > 10:
            raise ValidationError({"score": "Điểm phải trong khoảng 0 đến 10."})
        if self.weight > 100:
            raise ValidationError({"weight": "Trọng số không vượt quá 100%."})
