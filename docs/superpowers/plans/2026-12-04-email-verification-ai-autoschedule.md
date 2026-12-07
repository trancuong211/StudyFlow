# Xác thực Email khi Đăng ký + AI Tự động Sắp lịch — Kế hoạch Triển khai

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Gửi mã xác nhận qua email khi đăng ký (chỉ tạo tài khoản sau khi xác nhận) và tự động chạy bộ sắp lịch sau khi AI phân tích xong, có công tắc bật/tắt.

**Architecture:** Thêm model `EmailVerification` (DB-backed) lưu mã đã hash + dữ liệu đăng ký tạm; luồng đăng ký 2 bước với token ký. Thêm cờ `AIConfiguration.auto_schedule` (mặc định bật); sau khi tạo insight mới (`force=True`), task AI gọi `ScheduleOptimizer(user).run()` và ghi số khung vào `insight.details`.

**Tech Stack:** Django 5.2, Celery, SQLite (dev), template Django, `python manage.py test`.

**Spec:** `docs/superpowers/specs/2026-12-04-email-verification-ai-autoschedule-design.md`

## Global Constraints

- Không tạo `User` trước khi mã email đúng.
- Mã: 6 chữ số, hash bằng password hasher, hạn 10 phút, tối đa 5 lần nhập, cooldown gửi lại 60 giây.
- AI không tự đặt khung giờ; chỉ chạy `ScheduleOptimizer` hiện có.
- Công tắc `auto_schedule` mặc định `True`; tắt thì không xếp lịch.
- Chỉ tự xếp lịch khi task chạy với `force=True` (phân tích mới), không xếp khi dùng insight cache.
- Theo pattern UI hiện có (`auth-*`, `field`, `card`, `btn`, `checkbox-field`).

## Review Focus

- Người dùng mất URL xác nhận: email phải chứa cả mã lẫn link; đăng ký lại cùng email tạo mã mới.
- Mã hết hạn nhưng người dùng bấm gửi lại: phải tạo mã mới và gia hạn, không chặn cứng.
- Nhập sai quá 5 lần: phải xoá bản chờ và yêu cầu đăng ký lại.
- Trùng username/email đúng lúc xác nhận: không tạo user, báo lỗi, quay lại đăng ký.
- `force=False` (cache) không được xoá/tạo lại block hay ghi đè `details`.

---

### Task 1: Model `EmailVerification` + migration + admin

**Files:**
- Modify: `apps/accounts/models.py`
- Create: `apps/accounts/migrations/0004_emailverification.py`
- Modify: `apps/accounts/admin.py`
- Test: `apps/test_email_verification.py`

**Interfaces:**
- Produces: `EmailVerification` với các thuộc tính `email`, `code_hash`, `pending_data`, `attempts`, `last_sent_at`, `expires_at`, `created_at`; hằng `CODE_TTL`, `MAX_ATTEMPTS`, `RESEND_COOLDOWN`; phương thức `set_code(raw)`, `check_code(raw) -> bool`; property `is_expired`, `is_locked`; `can_resend() -> bool`.

- [ ] **Step 1: Viết test thất bại**

```python
# apps/test_email_verification.py
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import EmailVerification


class EmailVerificationModelTests(TestCase):
    def test_set_and_check_code_hashes(self):
        now = timezone.now()
        item = EmailVerification(
            email='a@example.com',
            last_sent_at=now,
            expires_at=now + timedelta(minutes=10),
        )
        item.set_code('123456')
        self.assertTrue(item.check_code('123456'))
        self.assertFalse(item.check_code('000000'))
        self.assertNotEqual(item.code_hash, '123456')

    def test_expiry_lock_and_resend_flags(self):
        now = timezone.now()
        item = EmailVerification(
            email='a@example.com',
            last_sent_at=now,
            expires_at=now - timedelta(seconds=1),
            attempts=5,
        )
        self.assertTrue(item.is_expired)
        self.assertTrue(item.is_locked)
        self.assertFalse(item.can_resend())
```

- [ ] **Step 2: Chạy test để thấy thất bại**

Run: `python manage.py test apps.test_email_verification.EmailVerificationModelTests -v 1`
Expected: FAIL — `ImportError`/`AttributeError` vì chưa có `EmailVerification`.

- [ ] **Step 3: Thêm model trong `apps/accounts/models.py`**

Thêm import `from datetime import timedelta` và `from django.contrib.auth.hashers import check_password, make_password` ở đầu file, rồi thêm sau class `User`:

```python
class EmailVerification(models.Model):
    """Bản đăng ký tạm chờ xác nhận email; xoá khi xác nhận thành công."""

    CODE_TTL = timedelta(minutes=10)
    MAX_ATTEMPTS = 5
    RESEND_COOLDOWN = timedelta(seconds=60)

    email = models.EmailField('Email', db_index=True)
    code_hash = models.CharField('Mã xác nhận (đã hash)', max_length=128)
    pending_data = models.JSONField('Dữ liệu đăng ký tạm', default=dict)
    attempts = models.PositiveSmallIntegerField('Số lần nhập sai', default=0)
    last_sent_at = models.DateTimeField('Lần gửi gần nhất')
    expires_at = models.DateTimeField('Hết hạn')
    created_at = models.DateTimeField('Ngày tạo', auto_now_add=True)

    def __str__(self):
        return f'Xác nhận email {self.email}'

    def set_code(self, raw_code):
        self.code_hash = make_password(raw_code)

    def check_code(self, raw_code):
        return check_password(raw_code, self.code_hash)

    @property
    def is_expired(self):
        return timezone.now() >= self.expires_at

    @property
    def is_locked(self):
        return self.attempts >= self.MAX_ATTEMPTS

    def can_resend(self):
        return timezone.now() - self.last_sent_at >= self.RESEND_COOLDOWN
```

Thêm import `timezone`: `from django.utils import timezone`.

- [ ] **Step 4: Tạo migration thủ công (tránh nhánh migration trùng số)**

Tạo `apps/accounts/migrations/0004_emailverification.py`:

```python
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('accounts', '0002_user_reminders_study_hours'),
        ('accounts', '0003_alter_user_daily_study_goal_hours_and_more'),
    ]

    operations = [
        migrations.CreateModel(
            name='EmailVerification',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('email', models.EmailField(db_index=True, max_length=254, verbose_name='Email')),
                ('code_hash', models.CharField(max_length=128, verbose_name='Mã xác nhận (đã hash)')),
                ('pending_data', models.JSONField(default=dict, verbose_name='Dữ liệu đăng ký tạm')),
                ('attempts', models.PositiveSmallIntegerField(default=0, verbose_name='Số lần nhập sai')),
                ('last_sent_at', models.DateTimeField(verbose_name='Lần gửi gần nhất')),
                ('expires_at', models.DateTimeField(verbose_name='Hết hạn')),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='Ngày tạo')),
            ],
        ),
    ]
```

Run: `python manage.py migrate`
Expected: áp dụng `0004_emailverification` không lỗi.

- [ ] **Step 5: Đăng ký admin**

Trong `apps/accounts/admin.py`:

```python
from .models import EmailVerification, User


@admin.register(EmailVerification)
class EmailVerificationAdmin(admin.ModelAdmin):
    list_display = ('email', 'attempts', 'last_sent_at', 'expires_at', 'created_at')
    readonly_fields = ('code_hash', 'pending_data', 'created_at')
    search_fields = ('email',)
```

- [ ] **Step 6: Chạy test để thấy pass**

Run: `python manage.py test apps.test_email_verification.EmailVerificationModelTests -v 1`
Expected: PASS (2 tests).

- [ ] **Step 7: Commit**

```bash
git add apps/accounts/models.py apps/accounts/migrations/0004_emailverification.py apps/accounts/admin.py apps/test_email_verification.py
git commit -m "feat(accounts): add EmailVerification model"
```

---

### Task 2: Dịch vụ xác thực email (`verification.py`)

**Files:**
- Create: `apps/accounts/verification.py`
- Modify: `apps/test_email_verification.py`

**Interfaces:**
- Consumes: `EmailVerification` (Task 1).
- Produces:
  - `generate_code() -> str` (6 chữ số)
  - `build_token(verification) -> str`
  - `load_verification(token) -> EmailVerification | None`
  - `create_pending_registration(*, username, email, full_name, user_timezone, daily_study_goal_hours, raw_password) -> tuple[EmailVerification, str]`
  - `send_verification_email(request, verification, code) -> bool`
  - `mask_email(email) -> str`
  - `prune_expired_verifications() -> None`

- [ ] **Step 1: Viết test thất bại**

Thêm vào `apps/test_email_verification.py`:

```python
from django.contrib.auth.hashers import check_password
from django.core import mail
from django.test import RequestFactory, TestCase, override_settings

from apps.accounts import verification


class VerificationHelperTests(TestCase):
    def _pending(self, email='a@example.com'):
        return verification.create_pending_registration(
            username='newuser',
            email=email,
            full_name='Người Mới',
            user_timezone='Asia/Ho_Chi_Minh',
            daily_study_goal_hours=4,
            raw_password='Str0ngPass!234',
        )

    def test_generate_code_is_six_digits(self):
        for _ in range(20):
            self.assertRegex(verification.generate_code(), r'^\d{6}$')

    def test_create_pending_hashes_password_and_replaces_old(self):
        self._pending()
        item, code = self._pending()
        self.assertEqual(EmailVerification.objects.filter(email='a@example.com').count(), 1)
        self.assertTrue(item.check_code(code))
        self.assertNotEqual(item.pending_data['password'], 'Str0ngPass!234')
        self.assertTrue(check_password('Str0ngPass!234', item.pending_data['password']))

    def test_token_round_trip_and_invalid(self):
        item, _ = self._pending()
        token = verification.build_token(item)
        self.assertEqual(verification.load_verification(token).pk, item.pk)
        self.assertIsNone(verification.load_verification('khong-hop-le'))

    def test_mask_email(self):
        self.assertEqual(verification.mask_email('abc@example.com'), 'a***@example.com')

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_send_email_contains_code(self):
        request = RequestFactory().get('/accounts/register/')
        item, code = self._pending()
        self.assertTrue(verification.send_verification_email(request, item, code))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['a@example.com'])
        self.assertIn(code, mail.outbox[0].body)
```

- [ ] **Step 2: Chạy test để thấy thất bại**

Run: `python manage.py test apps.test_email_verification.VerificationHelperTests -v 1`
Expected: FAIL — `ModuleNotFoundError: apps.accounts.verification`.

- [ ] **Step 3: Viết `apps/accounts/verification.py`**

```python
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.core import signing
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from .models import EmailVerification

TOKEN_SALT = 'accounts.email-verification'


def generate_code():
    return f'{secrets.randbelow(10 ** 6):06d}'


def build_token(verification):
    return signing.dumps({'id': verification.pk}, salt=TOKEN_SALT)


def load_verification(token):
    try:
        data = signing.loads(token, salt=TOKEN_SALT)
    except signing.BadSignature:
        return None
    if not isinstance(data, dict):
        return None
    return EmailVerification.objects.filter(pk=data.get('id')).first()


def create_pending_registration(*, username, email, full_name, user_timezone,
                                daily_study_goal_hours, raw_password):
    EmailVerification.objects.filter(email__iexact=email).delete()
    code = generate_code()
    now = timezone.now()
    item = EmailVerification(
        email=email,
        pending_data={
            'username': username,
            'email': email,
            'full_name': full_name,
            'timezone': user_timezone,
            'daily_study_goal_hours': daily_study_goal_hours,
            'password': make_password(raw_password),
        },
        last_sent_at=now,
        expires_at=now + EmailVerification.CODE_TTL,
    )
    item.set_code(code)
    item.save()
    return item, code


def send_verification_email(request, verification, code):
    subject = render_to_string('accounts/verification_subject.txt').strip()
    body = render_to_string('accounts/verification_email.txt', {
        'code': code,
        'email': verification.email,
        'verify_url': request.build_absolute_uri(
            reverse('accounts:register_verify', args=[build_token(verification)])
        ),
        'expires_minutes': int(EmailVerification.CODE_TTL.total_seconds() // 60),
    })
    return send_mail(
        subject, body, settings.DEFAULT_FROM_EMAIL, [verification.email],
        fail_silently=False,
    ) > 0


def mask_email(email):
    local, _, domain = (email or '').partition('@')
    if not domain:
        return email or ''
    return f'{local[:1]}***@{domain}'


def prune_expired_verifications():
    EmailVerification.objects.filter(
        created_at__lt=timezone.now() - timedelta(hours=24)
    ).delete()
```

- [ ] **Step 4: Chạy test để thấy pass**

Run: `python manage.py test apps.test_email_verification.VerificationHelperTests -v 1`
Expected: PASS (5 tests).

- [ ] **Step 5: Commit**

```bash
git add apps/accounts/verification.py apps/test_email_verification.py
git commit -m "feat(accounts): add email verification service helpers"
```

---

### Task 3: Form nhập mã

**Files:**
- Modify: `apps/accounts/forms.py`
- Modify: `apps/test_email_verification.py`

**Interfaces:**
- Produces: `EmailVerificationForm` với trường `code` (6 chữ số).

- [ ] **Step 1: Viết test thất bại**

Thêm vào `apps/test_email_verification.py`:

```python
from apps.accounts.forms import EmailVerificationForm


class EmailVerificationFormTests(TestCase):
    def test_accepts_six_digits(self):
        self.assertTrue(EmailVerificationForm({'code': '123456'}).is_valid())

    def test_rejects_wrong_length_or_non_digits(self):
        for code in ('12345', '1234567', 'abcdef'):
            with self.subTest(code=code):
                self.assertFalse(EmailVerificationForm({'code': code}).is_valid())
```

- [ ] **Step 2: Chạy test để thấy thất bại**

Run: `python manage.py test apps.test_email_verification.EmailVerificationFormTests -v 1`
Expected: FAIL — chưa có `EmailVerificationForm`.

- [ ] **Step 3: Thêm form trong `apps/accounts/forms.py`**

```python
class EmailVerificationForm(forms.Form):
    code = forms.RegexField(
        label='Mã xác nhận',
        regex=r'^\d{6}$',
        max_length=6,
        error_messages={
            'invalid': 'Mã xác nhận phải gồm đúng 6 chữ số.',
            'required': 'Vui lòng nhập mã xác nhận.',
        },
        widget=forms.TextInput(attrs={
            'class': 'input',
            'inputmode': 'numeric',
            'autocomplete': 'one-time-code',
            'placeholder': 'Nhập mã 6 số',
            'maxlength': '6',
        }),
    )
```

- [ ] **Step 4: Chạy test để thấy pass**

Run: `python manage.py test apps.test_email_verification.EmailVerificationFormTests -v 1`
Expected: PASS (2 tests).

- [ ] **Step 5: Commit**

```bash
git add apps/accounts/forms.py apps/test_email_verification.py
git commit -m "feat(accounts): add email verification code form"
```

---

### Task 4: Luồng đăng ký 2 bước (views + urls)

**Files:**
- Modify: `apps/accounts/views.py`
- Modify: `apps/accounts/urls.py`
- Modify: `apps/test_email_verification.py`

**Interfaces:**
- Consumes: `verification.*` (Task 2), `EmailVerificationForm` (Task 3).
- Produces: view `verify_registration(request, token)`, `resend_registration_code(request, token)`; URL names `accounts:register_verify`, `accounts:register_resend`.

- [ ] **Step 1: Viết test thất bại**

Thêm vào `apps/test_email_verification.py`:

```python
from unittest import mock

from django.contrib.auth import get_user_model
from django.urls import reverse

User = get_user_model()

PAYLOAD = {
    'username': 'newuser',
    'email': 'new@example.com',
    'full_name': 'Người Mới',
    'timezone': 'Asia/Ho_Chi_Minh',
    'daily_study_goal_hours': '4',
    'password1': 'Str0ngPass!234',
    'password2': 'Str0ngPass!234',
}


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class RegistrationFlowTests(TestCase):
    def _start(self):
        response = self.client.post(reverse('accounts:register'), PAYLOAD)
        item = EmailVerification.objects.get(email='new@example.com')
        url = reverse('accounts:register_verify', args=[verification.build_token(item)])
        return response, item, url

    def test_register_sends_code_and_does_not_create_user(self):
        response, _, _ = self._start()
        self.assertEqual(response.status_code, 302)
        self.assertIn('/accounts/register/verify/', response['Location'])
        self.assertFalse(User.objects.filter(email='new@example.com').exists())
        self.assertEqual(len(mail.outbox), 1)

    @mock.patch('apps.accounts.verification.generate_code', return_value='123456')
    def test_wrong_code_increments_attempts(self, _):
        _, item, url = self._start()
        self.client.post(url, {'code': '000000'})
        item.refresh_from_db()
        self.assertEqual(item.attempts, 1)
        self.assertFalse(User.objects.filter(email='new@example.com').exists())

    @mock.patch('apps.accounts.verification.generate_code', return_value='123456')
    def test_correct_code_creates_user_and_logs_in(self, _):
        _, item, url = self._start()
        response = self.client.post(url, {'code': '123456'}, follow=True)
        self.assertTrue(User.objects.filter(email='new@example.com').exists())
        self.assertFalse(EmailVerification.objects.filter(pk=item.pk).exists())
        user = User.objects.get(email='new@example.com')
        self.assertEqual(int(self.client.session['_auth_user_id']), user.pk)
        self.assertEqual(response.status_code, 200)

    @mock.patch('apps.accounts.verification.generate_code', return_value='123456')
    def test_expired_code_rejected(self, _):
        _, item, url = self._start()
        item.expires_at = timezone.now() - timedelta(seconds=1)
        item.save(update_fields=['expires_at'])
        self.client.post(url, {'code': '123456'})
        self.assertFalse(User.objects.filter(email='new@example.com').exists())

    def test_locked_after_max_attempts(self):
        _, item, url = self._start()
        item.attempts = EmailVerification.MAX_ATTEMPTS
        item.save(update_fields=['attempts'])
        self.client.post(url, {'code': '000000'})
        self.assertFalse(EmailVerification.objects.filter(pk=item.pk).exists())

    @mock.patch('apps.accounts.verification.generate_code', return_value='123456')
    def test_conflict_at_verify_returns_to_register(self, _):
        item, code = verification.create_pending_registration(
            username='newuser', email='new@example.com', full_name='',
            user_timezone='Asia/Ho_Chi_Minh', daily_study_goal_hours=4,
            raw_password='Str0ngPass!234',
        )
        User.objects.create_user(username='newuser', email='other@example.com', password='x')
        url = reverse('accounts:register_verify', args=[verification.build_token(item)])
        self.client.post(url, {'code': code})
        self.assertFalse(User.objects.filter(email='new@example.com').exists())
        self.assertFalse(EmailVerification.objects.filter(pk=item.pk).exists())

    @mock.patch('apps.accounts.verification.generate_code', return_value='123456')
    def test_resend_resets_attempts_after_cooldown(self, _):
        _, item, url = self._start()
        resend_url = reverse('accounts:register_resend', args=[verification.build_token(item)])
        self.client.post(resend_url)
        item.refresh_from_db()
        self.assertFalse(item.can_resend())
        item.attempts = 3
        item.last_sent_at = timezone.now() - timedelta(seconds=61)
        item.save(update_fields=['attempts', 'last_sent_at'])
        self.client.post(resend_url)
        item.refresh_from_db()
        self.assertEqual(item.attempts, 0)
```

- [ ] **Step 2: Chạy test để thấy thất bại**

Run: `python manage.py test apps.test_email_verification.RegistrationFlowTests -v 1`
Expected: FAIL — URL/view chưa tồn tại, đăng ký vẫn tạo user ngay.

- [ ] **Step 3: Cập nhật `apps/accounts/views.py`**

Thay toàn bộ `register` cũ bằng:

```python
class RegistrationConflict(Exception):
    pass


def register(request):
    if request.user.is_authenticated:
        return redirect('dashboard:index')

    if request.method == 'POST':
        form = CustomUserCreationForm(request.POST)
        if form.is_valid():
            verification.prune_expired_verifications()
            item, code = verification.create_pending_registration(
                username=form.cleaned_data['username'],
                email=form.cleaned_data['email'],
                full_name=form.cleaned_data.get('full_name', ''),
                user_timezone=form.cleaned_data['timezone'],
                daily_study_goal_hours=form.cleaned_data['daily_study_goal_hours'],
                raw_password=form.cleaned_data['password1'],
            )
            try:
                verification.send_verification_email(request, item, code)
            except Exception:
                logger.exception('Không gửi được email xác nhận cho %s', item.email)
                messages.error(
                    request,
                    'Chưa gửi được email xác nhận. Hãy bấm "Gửi lại mã" ở trang xác nhận.',
                )
            else:
                messages.info(
                    request,
                    f'Đã gửi mã xác nhận tới {item.email}. Nhập mã để hoàn tất đăng ký.',
                )
            return redirect(
                'accounts:register_verify',
                token=verification.build_token(item),
            )
    else:
        form = CustomUserCreationForm()
    return render(request, 'accounts/register.html', {'form': form})


def verify_registration(request, token):
    if request.user.is_authenticated:
        return redirect('dashboard:index')

    item = verification.load_verification(token)
    if item is None:
        messages.error(request, 'Liên kết xác nhận không hợp lệ. Vui lòng đăng ký lại.')
        return redirect('accounts:register')

    if request.method == 'POST':
        form = EmailVerificationForm(request.POST)
        if form.is_valid():
            if item.is_expired:
                messages.error(request, 'Mã xác nhận đã hết hạn. Hãy bấm "Gửi lại mã".')
                return redirect('accounts:register_verify', token=token)
            if item.is_locked:
                item.delete()
                messages.error(request, 'Bạn đã nhập sai quá nhiều lần. Vui lòng đăng ký lại.')
                return redirect('accounts:register')
            if not item.check_code(form.cleaned_data['code']):
                item.attempts += 1
                item.save(update_fields=['attempts'])
                if item.attempts >= EmailVerification.MAX_ATTEMPTS:
                    item.delete()
                    messages.error(request, 'Bạn đã nhập sai quá nhiều lần. Vui lòng đăng ký lại.')
                    return redirect('accounts:register')
                remaining = EmailVerification.MAX_ATTEMPTS - item.attempts
                form.add_error('code', f'Mã xác nhận không đúng. Còn {remaining} lần thử.')
            else:
                try:
                    with transaction.atomic():
                        pending = item.pending_data
                        if User.objects.filter(username__iexact=pending['username']).exists():
                            raise RegistrationConflict(
                                'Tên đăng nhập đã được sử dụng. Vui lòng đăng ký lại.'
                            )
                        if User.objects.filter(email__iexact=pending['email']).exists():
                            raise RegistrationConflict(
                                'Email đã được sử dụng. Vui lòng đăng ký lại.'
                            )
                        user = User(
                            username=pending['username'],
                            email=pending['email'],
                            full_name=pending.get('full_name', ''),
                            timezone=pending.get('timezone', 'Asia/Ho_Chi_Minh'),
                            daily_study_goal_hours=pending.get('daily_study_goal_hours', 4),
                        )
                        user.password = pending['password']
                        user.save()
                        item.delete()
                except RegistrationConflict as exc:
                    item.delete()
                    messages.error(request, str(exc))
                    return redirect('accounts:register')
                except IntegrityError:
                    item.delete()
                    messages.error(request, 'Không thể tạo tài khoản do trùng dữ liệu. Vui lòng đăng ký lại.')
                    return redirect('accounts:register')
                login(request, user)
                messages.success(request, 'Đăng ký tài khoản thành công!')
                return redirect('dashboard:index')
    else:
        form = EmailVerificationForm()

    return render(request, 'accounts/register_verify.html', {
        'form': form,
        'email': item.email,
        'masked_email': verification.mask_email(item.email),
        'token': token,
        'can_resend': item.can_resend(),
        'expired': item.is_expired,
    })


@require_POST
def resend_registration_code(request, token):
    item = verification.load_verification(token)
    if item is None:
        messages.error(request, 'Liên kết xác nhận không hợp lệ. Vui lòng đăng ký lại.')
        return redirect('accounts:register')
    if not item.can_resend():
        messages.warning(request, 'Vui lòng chờ ít nhất 60 giây trước khi gửi lại mã.')
        return redirect('accounts:register_verify', token=token)

    code = verification.generate_code()
    item.set_code(code)
    item.attempts = 0
    item.last_sent_at = timezone.now()
    item.expires_at = timezone.now() + EmailVerification.CODE_TTL
    item.save(update_fields=['code_hash', 'attempts', 'last_sent_at', 'expires_at'])
    try:
        verification.send_verification_email(request, item, code)
    except Exception:
        logger.exception('Không gửi lại được email xác nhận cho %s', item.email)
        messages.error(request, 'Chưa gửi lại được email. Vui lòng thử lại sau.')
    else:
        messages.success(request, f'Đã gửi lại mã xác nhận tới {item.email}.')
    return redirect('accounts:register_verify', token=token)
```

Cập nhật import đầu `apps/accounts/views.py`:

```python
import logging

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import verification
from .forms import CustomUserChangeForm, CustomUserCreationForm, EmailVerificationForm
from .models import EmailVerification, User

logger = logging.getLogger(__name__)
```

- [ ] **Step 4: Thêm URL trong `apps/accounts/urls.py`**

```python
from .views import (
    CustomLoginView, CustomLogoutView, profile, register,
    resend_registration_code, verify_registration,
)
```

Thêm vào `urlpatterns` sau dòng `register/`:

```python
    path('register/verify/<str:token>/', verify_registration, name='register_verify'),
    path('register/resend/<str:token>/', resend_registration_code, name='register_resend'),
```

- [ ] **Step 5: Chạy test để thấy pass**

Run: `python manage.py test apps.test_email_verification.RegistrationFlowTests -v 1`
Expected: PASS (7 tests). Trang xác nhận được kiểm tra ở Task 5.

- [ ] **Step 6: Commit**

```bash
git add apps/accounts/views.py apps/accounts/urls.py apps/test_email_verification.py
git commit -m "feat(accounts): add two-step registration with email verification"
```

---

### Task 5: Template trang xác nhận + email

**Files:**
- Create: `templates/accounts/register_verify.html`
- Create: `templates/accounts/verification_email.txt`
- Create: `templates/accounts/verification_subject.txt`
- Test: `apps/test_email_verification.py`

**Interfaces:**
- Consumes: context từ `verify_registration` (`form`, `email`, `masked_email`, `token`, `can_resend`, `expired`).

- [ ] **Step 1: Viết test thất bại**

Thêm vào `apps/test_email_verification.py`:

```python
@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class VerificationTemplateTests(TestCase):
    def test_email_and_page_rendered(self):
        response = self.client.post(reverse('accounts:register'), PAYLOAD)
        item = EmailVerification.objects.get(email='new@example.com')
        self.assertIn('mã xác nhận', mail.outbox[0].body.lower())
        self.assertIn('/accounts/register/verify/', mail.outbox[0].body)
        page = self.client.get(response['Location'])
        self.assertContains(page, verification.mask_email(item.email))
        self.assertContains(page, 'Gửi lại mã')
```

- [ ] **Step 2: Chạy test để thấy thất bại**

Run: `python manage.py test apps.test_email_verification.VerificationTemplateTests -v 1`
Expected: FAIL — thiếu template.

- [ ] **Step 3: Tạo `templates/accounts/verification_email.txt`**

```text
Xin chào,

Bạn đang đăng ký tài khoản StudyFlow bằng email này.

Mã xác nhận của bạn: {{ code }}

Hoặc mở liên kết sau để xác nhận:
{{ verify_url }}

Mã có hiệu lực trong {{ expires_minutes }} phút. Nếu bạn không yêu cầu đăng ký, hãy bỏ qua email này.
```

- [ ] **Step 4: Tạo `templates/accounts/verification_subject.txt`**

```text
[StudyFlow] Mã xác nhận đăng ký tài khoản
```

- [ ] **Step 5: Tạo `templates/accounts/register_verify.html`**

Dùng lại cấu trúc `auth-shell` của `login.html`:

```html
{% extends 'base.html' %}

{% block title %}Xác Nhận Email – StudyFlow{% endblock %}
{% block body_class %}auth-page{% endblock %}
{% block content_class %}content--auth{% endblock %}

{% block content %}
<div class="auth-shell">
    <aside class="auth-aside">
        <div class="auth-aside__brand">
            <div class="sidebar__logo">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21.42 10.92 12 5 2.58 10.92 12 16.84l9.42-5.92Z"/><path d="M12 16.84V22"/><path d="m5 13.5 7 4.5 7-4.5"/></svg>
            </div>
            <div><div class="sidebar__name">StudyFlow</div></div>
        </div>
        <div>
            <div class="auth-aside__quote">"Xác nhận email để bắt đầu hành trình học tập của bạn."</div>
            <div class="auth-aside__quote-attr">— StudyFlow</div>
        </div>
        <div class="auth-aside__footer">StudyFlow · Lập kế hoạch học tập cá nhân</div>
    </aside>

    <main class="auth-main">
        <div class="auth-form auth-form--wide">
            <div class="auth-form__head">
                <h1>Xác nhận email</h1>
                <p>Nhập mã 6 số đã gửi tới <strong>{{ masked_email }}</strong> để hoàn tất đăng ký.</p>
            </div>

            {% if expired %}
            <div class="alert alert--danger" role="alert">
                Mã đã hết hạn. Bấm "Gửi lại mã" để nhận mã mới.
            </div>
            {% endif %}

            <form method="post" class="form">
                {% csrf_token %}
                {% if form.non_field_errors %}
                <div class="alert alert--danger" role="alert">{{ form.non_field_errors }}</div>
                {% endif %}

                <div class="field{% if form.code.errors %} has-error{% endif %}">
                    <label class="field__label" for="{{ form.code.id_for_label }}">
                        {{ form.code.label }} <span class="req">*</span>
                    </label>
                    {{ form.code }}
                    {% if form.code.errors %}<div class="field__error">{{ form.code.errors }}</div>{% endif %}
                </div>

                <button type="submit" class="btn btn--primary">Xác nhận đăng ký</button>
            </form>

            <form method="post" action="{% url 'accounts:register_resend' token %}" style="margin-top:var(--sp-3);">
                {% csrf_token %}
                <button type="submit" class="btn btn--secondary" {% if not can_resend %}disabled{% endif %}>
                    Gửi lại mã
                </button>
                {% if not can_resend %}
                <p class="field__hint">Có thể gửi lại sau 60 giây.</p>
                {% endif %}
            </form>

            <p class="auth-footer">
                Nhập sai email? <a class="auth-link" href="{% url 'accounts:register' %}">Đăng ký lại</a>
            </p>
        </div>
    </main>
</div>
{% endblock %}
```

- [ ] **Step 6: Chạy test để thấy pass**

Run: `python manage.py test apps.test_email_verification.VerificationTemplateTests apps.test_email_verification.RegistrationFlowTests -v 1`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add templates/accounts/register_verify.html templates/accounts/verification_email.txt templates/accounts/verification_subject.txt apps/test_email_verification.py
git commit -m "feat(accounts): add verification email and confirmation page templates"
```

---

### Task 6: Giới hạn tần suất cho endpoint xác nhận

**Files:**
- Modify: `apps/accounts/limits.py`
- Modify: `apps/test_email_verification.py`

**Interfaces:**
- Produces: `_limit_rule(path) -> tuple[int, int] | None`.

- [ ] **Step 1: Viết test thất bại**

Thêm vào `apps/test_email_verification.py`:

```python
from apps.accounts.limits import _limit_rule


class RateLimitRuleTests(TestCase):
    def test_verification_rules(self):
        self.assertEqual(_limit_rule('/accounts/register/verify/abc/'), (20, 600))
        self.assertEqual(_limit_rule('/accounts/register/resend/abc/'), (5, 600))
        self.assertEqual(_limit_rule('/accounts/register/'), (10, 600))
        self.assertIsNone(_limit_rule('/accounts/profile/'))
```

- [ ] **Step 2: Chạy test để thấy thất bại**

Run: `python manage.py test apps.test_email_verification.RateLimitRuleTests -v 1`
Expected: FAIL — chưa có `_limit_rule`.

- [ ] **Step 3: Sửa `apps/accounts/limits.py`**

Thêm hằng số và hàm, thay đoạn `limits = {...}` trong `__call__`:

```python
LIMITS = [
    ('/accounts/register/verify/', (20, 600)),
    ('/accounts/register/resend/', (5, 600)),
    ('/accounts/login/', (20, 300)),
    ('/accounts/register/', (10, 600)),
    ('/accounts/password/reset/', (5, 600)),
]


def _limit_rule(path):
    for prefix, rule in LIMITS:
        if path.startswith(prefix):
            return rule
    return None
```

Trong `__call__`, thay `limits.get(request.path)` bằng `_limit_rule(request.path)` và xoá dict `limits` cũ.

- [ ] **Step 4: Chạy test để thấy pass**

Run: `python manage.py test apps.test_email_verification.RateLimitRuleTests -v 1`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add apps/accounts/limits.py apps/test_email_verification.py
git commit -m "feat(accounts): rate-limit verification and resend endpoints"
```

---

### Task 7: Cờ `auto_schedule` trên cấu hình AI (model + form + UI)

**Files:**
- Modify: `apps/ai_assistant/models.py`
- Create: `apps/ai_assistant/migrations/0007_aiconfiguration_auto_schedule.py`
- Modify: `apps/ai_assistant/forms.py`
- Modify: `templates/ai_assistant/settings.html`
- Test: `apps/test_ai_autoschedule.py`

**Interfaces:**
- Produces: `AIConfiguration.auto_schedule` (bool, default `True`); form lưu được cờ này.

- [ ] **Step 1: Viết test thất bại**

```python
# apps/test_ai_autoschedule.py
from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.ai_assistant.forms import AIConfigurationForm
from apps.ai_assistant.models import AIConfiguration

User = get_user_model()


class AutoScheduleConfigTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='cfg', email='cfg@example.com', password='pass12345'
        )

    def test_default_is_on(self):
        config = AIConfiguration.objects.create(user=self.user)
        self.assertTrue(config.auto_schedule)

    def test_form_saves_toggle(self):
        config = AIConfiguration.objects.create(user=self.user)
        form = AIConfigurationForm(
            data={'provider': 'openai', 'model_name': '', 'base_url': '', 'is_active': 'on'},
            instance=config,
        )
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        config.refresh_from_db()
        self.assertFalse(config.auto_schedule)
```

- [ ] **Step 2: Chạy test để thấy thất bại**

Run: `python manage.py test apps.test_ai_autoschedule.AutoScheduleConfigTests -v 1`
Expected: FAIL — chưa có trường `auto_schedule`.

- [ ] **Step 3: Thêm trường vào model**

Trong `apps/ai_assistant/models.py`, thêm sau `is_active`:

```python
    auto_schedule = models.BooleanField(
        'Tự động sắp lịch sau khi phân tích', default=True,
        help_text='Sau khi AI phân tích xong, tự động xếp lại các khung học chưa khóa.',
    )
```

- [ ] **Step 4: Tạo migration**

Run: `python manage.py makemigrations ai_assistant`
Expected: tạo `apps/ai_assistant/migrations/0007_aiconfiguration_auto_schedule.py`.

- [ ] **Step 5: Thêm vào form**

Trong `apps/ai_assistant/forms.py`, sửa `Meta.fields`:

```python
        fields = ('provider', 'model_name', 'base_url', 'is_active', 'auto_schedule')
```

- [ ] **Step 6: Thêm checkbox trong `templates/ai_assistant/settings.html`**

Trong khối `<div class="stack stack--sm">`, ngay dưới `is_active`:

```html
                    <label class="checkbox-field">
                        {{ form.auto_schedule }}
                        <span>{{ form.auto_schedule.label }}</span>
                    </label>
```

Và thêm một dòng trạng thái trong `<dl class="status-list">`:

```html
                    <div class="status-row">
                        <dt class="status-row__label">Tự động sắp lịch</dt>
                        <dd class="status-row__value{% if config.auto_schedule %} status-row__value--success{% else %} status-row__value--muted{% endif %}">
                            {% if config.auto_schedule %}Bật{% else %}Tắt{% endif %}
                        </dd>
                    </div>
```

- [ ] **Step 7: Chạy test để thấy pass**

Run: `python manage.py test apps.test_ai_autoschedule.AutoScheduleConfigTests -v 1`
Expected: PASS (2 tests).

- [ ] **Step 8: Commit**

```bash
git add apps/ai_assistant/models.py apps/ai_assistant/migrations/0007_aiconfiguration_auto_schedule.py apps/ai_assistant/forms.py templates/ai_assistant/settings.html apps/test_ai_autoschedule.py
git commit -m "feat(ai): add auto_schedule toggle to AI configuration"
```

---

### Task 8: Tự chạy sắp lịch sau phân tích AI

**Files:**
- Modify: `apps/ai_assistant/tasks.py`
- Modify: `apps/test_ai_autoschedule.py`

**Interfaces:**
- Consumes: `AIConfiguration.auto_schedule` (Task 7), `ScheduleOptimizer` (`apps/scheduler/engine/optimizer.py`).
- Produces: task `generate_deadline_insight` ghi `details['auto_scheduled_blocks']` và `details['auto_scheduled_at']` khi chạy mới và bật cờ.

- [ ] **Step 1: Viết test thất bại**

Thêm vào `apps/test_ai_autoschedule.py`:

```python
from datetime import timedelta
from unittest import mock

from django.utils import timezone

from apps.ai_assistant.models import AIInsight
from apps.ai_assistant.tasks import generate_deadline_insight
from apps.tasks.models import Task


class AutoScheduleTaskTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='runner', email='runner@example.com', password='pass12345'
        )
        Task.objects.create(
            user=self.user,
            title='Ôn thi',
            deadline=timezone.now() + timedelta(days=2),
            estimated_duration=60,
        )

    @mock.patch('apps.scheduler.engine.optimizer.ScheduleOptimizer.run')
    def test_auto_schedule_runs_and_records_count(self, run):
        run.return_value = [mock.Mock(), mock.Mock()]
        AIConfiguration.objects.create(user=self.user, auto_schedule=True)
        pk = generate_deadline_insight(self.user.pk, True)
        run.assert_called_once()
        insight = AIInsight.objects.get(pk=pk)
        self.assertEqual(insight.details.get('auto_scheduled_blocks'), 2)
        self.assertIn('auto_scheduled_at', insight.details)

    @mock.patch('apps.scheduler.engine.optimizer.ScheduleOptimizer.run')
    def test_auto_schedule_off(self, run):
        AIConfiguration.objects.create(user=self.user, auto_schedule=False)
        generate_deadline_insight(self.user.pk, True)
        run.assert_not_called()

    @mock.patch('apps.scheduler.engine.optimizer.ScheduleOptimizer.run')
    def test_cached_analysis_does_not_reschedule(self, run):
        run.return_value = []
        AIConfiguration.objects.create(user=self.user, auto_schedule=True)
        generate_deadline_insight(self.user.pk, True)
        run.reset_mock()
        generate_deadline_insight(self.user.pk, False)
        run.assert_not_called()

    @mock.patch('apps.scheduler.engine.optimizer.ScheduleOptimizer.run')
    def test_scheduler_error_does_not_break_analysis(self, run):
        run.side_effect = RuntimeError('boom')
        AIConfiguration.objects.create(user=self.user, auto_schedule=True)
        pk = generate_deadline_insight(self.user.pk, True)
        self.assertTrue(AIInsight.objects.filter(pk=pk).exists())
```

- [ ] **Step 2: Chạy test để thấy thất bại**

Run: `python manage.py test apps.test_ai_autoschedule.AutoScheduleTaskTests -v 1`
Expected: FAIL — task chưa gọi optimizer / chưa ghi details.

- [ ] **Step 3: Sửa `apps/ai_assistant/tasks.py`**

Thêm `import logging` và logger, thay `generate_deadline_insight`:

```python
import logging

logger = logging.getLogger(__name__)


@shared_task
def generate_deadline_insight(user_id, force=False):
    user = _active_user(user_id)
    if user is None:
        return None
    insight = AIServiceBridge.analyze_schedule_and_deadlines(user, force=force)
    if insight is None:
        return None

    config = AIServiceBridge._get_user_config(user)
    if force and config and config.auto_schedule:
        from apps.scheduler.engine.optimizer import ScheduleOptimizer
        try:
            created = ScheduleOptimizer(user).run()
        except Exception:
            logger.exception('Tự động sắp lịch thất bại cho user_id=%s', user.pk)
        else:
            details = dict(insight.details or {})
            details['auto_scheduled_blocks'] = len(created)
            details['auto_scheduled_at'] = timezone.now().isoformat()
            insight.details = details
            insight.save(update_fields=['details'])
    return insight.pk
```

- [ ] **Step 4: Chạy test để thấy pass**

Run: `python manage.py test apps.test_ai_autoschedule.AutoScheduleTaskTests -v 1`
Expected: PASS (4 tests).

- [ ] **Step 5: Commit**

```bash
git add apps/ai_assistant/tasks.py apps/test_ai_autoschedule.py
git commit -m "feat(ai): auto-run scheduler after fresh AI analysis"
```

---

### Task 9: Hiển thị kết quả tự sắp lịch trên trang insight

**Files:**
- Modify: `templates/ai_assistant/insights.html`
- Modify: `apps/test_ai_autoschedule.py`

**Interfaces:**
- Consumes: `insight.details['auto_scheduled_blocks']` (Task 8).

- [ ] **Step 1: Viết test thất bại**

Thêm vào `apps/test_ai_autoschedule.py`:

```python
from django.urls import reverse


class InsightAutoScheduleBadgeTests(TestCase):
    def test_badge_shows_block_count(self):
        user = User.objects.create_user(
            username='viewer', email='viewer@example.com', password='pass12345'
        )
        AIInsight.objects.create(
            user=user,
            insight_type=AIInsight.InsightType.DEADLINE_RISK,
            title='Cảnh báo',
            content='Nội dung',
            details={'auto_scheduled_blocks': 3},
        )
        self.client.force_login(user)
        response = self.client.get(reverse('ai_assistant:insights'))
        self.assertContains(response, '3 khung học')
```

- [ ] **Step 2: Chạy test để thấy thất bại**

Run: `python manage.py test apps.test_ai_autoschedule.InsightAutoScheduleBadgeTests -v 1`
Expected: FAIL — template chưa hiển thị.

- [ ] **Step 3: Thêm badge trong `templates/ai_assistant/insights.html`**

Trong `insight-card__meta`, ngay sau badge loại insight (trước `{% if insight.insight_type == 'DEADLINE_RISK' %}`):

```html
                                {% if 'auto_scheduled_blocks' in insight.details %}
                                <span class="badge badge--primary">
                                    {% if insight.details.auto_scheduled_blocks > 0 %}
                                    Đã tự động xếp {{ insight.details.auto_scheduled_blocks }} khung học
                                    {% else %}
                                    Đã tự động sắp lịch (không có khung mới)
                                    {% endif %}
                                </span>
                                {% endif %}
```

- [ ] **Step 4: Chạy test để thấy pass**

Run: `python manage.py test apps.test_ai_autoschedule.InsightAutoScheduleBadgeTests -v 1`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add templates/ai_assistant/insights.html apps/test_ai_autoschedule.py
git commit -m "feat(ai): show auto-scheduled block count on insights"
```

---

### Task 10: Kiểm tra tổng thể

**Files:** không sửa.

- [ ] **Step 1: Kiểm tra migration khớp model**

Run: `python manage.py makemigrations --check --dry-run`
Expected: `No changes detected`.

- [ ] **Step 2: Chạy toàn bộ test**

Run: `python manage.py test apps -v 1`
Expected: PASS toàn bộ (bao gồm test cũ + mới).

- [ ] **Step 3: Chạy system check**

Run: `python manage.py check`
Expected: `System check identified no issues (0 silenced).`

- [ ] **Step 4: Commit nếu có sửa sót**

```bash
git add -A
git commit -m "test: verify email verification and auto-schedule flows"
```
