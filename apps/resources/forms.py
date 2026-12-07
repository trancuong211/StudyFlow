from pathlib import Path

from django import forms
from django.urls import reverse

from apps.courses.models import Course
from apps.tasks.models import Task

from .models import StudyResource


class PrivateResourceFileInput(forms.ClearableFileInput):
    template_name = "resources/widgets/private_file_input.html"
    download_url = None

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context["widget"]["download_url"] = self.download_url
        return context


class ResourceForm(forms.ModelForm):
    class Meta:
        model = StudyResource
        fields = ["title", "course", "task", "description", "url", "file"]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
            "file": PrivateResourceFileInput(),
        }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.user = user
        self.fields["course"].queryset = Course.objects.filter(user=user)
        self.fields["task"].queryset = Task.objects.filter(user=user)
        if self.instance.pk:
            self.fields["file"].widget.download_url = reverse(
                "resources:download", args=[self.instance.pk]
            )

    ALLOWED_EXTENSIONS = {
        ".pdf",
        ".doc",
        ".docx",
        ".ppt",
        ".pptx",
        ".xls",
        ".xlsx",
        ".txt",
        ".md",
        ".csv",
        ".png",
        ".jpg",
        ".jpeg",
    }

    def clean_file(self):
        file = self.cleaned_data.get("file")
        if file:
            if file.size > 10 * 1024 * 1024:
                raise forms.ValidationError("Tệp vượt quá 10 MB.")
            suffix = Path(file.name).suffix.lower()
            if suffix not in self.ALLOWED_EXTENSIONS:
                raise forms.ValidationError(
                    "Chọn PDF, Office, văn bản hoặc ảnh PNG/JPG."
                )
            head = file.read(4096)
            file.seek(0)
            if not _signature_matches(head, suffix):
                raise forms.ValidationError(
                    "Nội dung tệp không khớp với phần mở rộng. Hãy kiểm tra lại tệp."
                )
        return file


def _signature_matches(head, suffix):
    if suffix == ".pdf":
        return head.startswith(b"%PDF")
    if suffix == ".png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if suffix in {".jpg", ".jpeg"}:
        return head.startswith(b"\xff\xd8\xff")
    if suffix in {".docx", ".pptx", ".xlsx"}:
        return head.startswith(b"PK\x03\x04")
    if suffix in {".doc", ".ppt", ".xls"}:
        return head.startswith(b"\xd0\xcf\x11\xe0")
    if suffix in {".txt", ".md", ".csv"}:
        if not head or b"\x00" in head:
            return False
        printable = sum(
            1 for byte in head if 32 <= byte < 127 or byte in (9, 10, 13) or byte >= 128
        )
        return printable / len(head) > 0.9
    return False
