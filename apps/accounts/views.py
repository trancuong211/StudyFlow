import logging
import os
import re
import uuid

import requests
from google_auth_oauthlib.flow import Flow

from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.hashers import check_password
from django.contrib.auth.views import LoginView, LogoutView
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import two_factor, verification
from .forms import (
    AccountDeleteForm,
    CustomUserChangeForm,
    CustomUserCreationForm,
    EmailVerificationForm,
    TwoFactorForm,
)
from .models import EmailVerification, User

logger = logging.getLogger(__name__)


class RegistrationConflict(Exception):
    pass


class CustomLoginView(LoginView):
    template_name = 'accounts/login.html'
    redirect_authenticated_user = True

    def form_valid(self, form):
        user = form.get_user()
        if user.two_factor_enabled:
            self.request.session.cycle_key()
            self.request.session['2fa_pending_user'] = user.pk
            self.request.session['2fa_next'] = self.get_success_url()
            return redirect('accounts:two_factor_verify')
        return super().form_valid(form)


class CustomLogoutView(LogoutView):
    next_page = 'accounts:login'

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


@login_required
def profile(request):
    if request.method == 'POST':
        form = CustomUserChangeForm(request.POST, instance=request.user)
        if form.is_valid():
            scheduling_fields = (
                'daily_study_goal_hours', 'study_start_hour', 'study_end_hour',
                'schedule_window_days', 'study_block_minutes', 'break_minutes',
                'timezone', 'auto_reschedule',
            )
            old_values = {field: getattr(request.user, field) for field in scheduling_fields}
            user = form.save()
            changed = any(
                getattr(user, field) != old_values[field] for field in scheduling_fields
            )
            if changed and user.auto_reschedule:
                from apps.scheduler.views import auto_reschedule

                count = auto_reschedule(user)
                if count is not None:
                    messages.success(request, f'Cập nhật thông tin và tự động xếp lại {count} khung học!')
                    return redirect('accounts:profile')
            messages.success(request, 'Cập nhật thông tin thành công!')
            return redirect('accounts:profile')
    else:
        form = CustomUserChangeForm(instance=request.user)
    return render(request, 'accounts/profile.html', {'form': form})


@login_required
@require_POST
def two_factor_disable(request):
    password = request.POST.get('password', '')
    if not check_password(password, request.user.password):
        messages.error(request, 'Mật khẩu không đúng, chưa tắt xác thực 2 lớp.')
    else:
        request.user.two_factor_enabled = False
        request.user.two_factor_secret = ''
        request.user.save(update_fields=['two_factor_enabled', 'two_factor_secret'])
        messages.success(request, 'Đã tắt xác thực 2 lớp.')
    return redirect('accounts:profile')


@login_required
def two_factor_setup(request):
    if request.user.two_factor_enabled:
        messages.info(request, 'Xác thực 2 lớp đang được bật.')
        return redirect('accounts:profile')
    secret = request.session.get('2fa_setup_secret')
    if not secret:
        secret = two_factor.generate_secret()
        request.session['2fa_setup_secret'] = secret
    form = TwoFactorForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        if two_factor.verify(secret, form.cleaned_data['code']):
            request.user.two_factor_secret = secret
            request.user.two_factor_enabled = True
            request.user.save(update_fields=['two_factor_secret', 'two_factor_enabled'])
            request.session.pop('2fa_setup_secret', None)
            messages.success(request, 'Đã bật xác thực 2 lớp.')
            return redirect('accounts:profile')
        form.add_error('code', 'Mã không đúng hoặc đã hết hạn, hãy thử lại.')
    return render(request, 'accounts/two_factor_setup.html', {
        'form': form,
        'secret': secret,
        'uri': two_factor.provisioning_uri(secret, request.user.get_username()),
    })


def two_factor_verify(request):
    pending = request.session.get('2fa_pending_user')
    user = User.objects.filter(pk=pending, is_active=True).first() if pending else None
    if user is None:
        request.session.pop('2fa_pending_user', None)
        return redirect('accounts:login')
    form = TwoFactorForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        if two_factor.verify(user.two_factor_secret, form.cleaned_data['code']):
            next_url = request.session.pop('2fa_next', None)
            request.session.pop('2fa_pending_user', None)
            login(
                request,
                user,
                backend='django.contrib.auth.backends.ModelBackend',
            )
            messages.success(request, 'Đăng nhập thành công.')
            return redirect(next_url or 'dashboard:index')
        form.add_error('code', 'Mã không đúng hoặc đã hết hạn.')
    return render(request, 'accounts/two_factor_verify.html', {'form': form})


@login_required
def account_export(request):
    from apps.courses.models import Course, Exam, Grade
    from apps.notifications.models import Notification
    from apps.pomodoro.models import StudyLog
    from apps.resources.models import StudyResource
    from apps.scheduler.models import BusyPeriod, BusyPeriodSkip, ScheduleBlock
    from apps.tasks.models import Subtask, Task

    user = request.user
    courses = list(
        Course.objects.filter(user=user).values(
            'id', 'name', 'code', 'credits', 'instructor', 'semester', 'is_active',
            'description', 'created_at',
        )
    )
    payload = {
        'exported_at': timezone.now(),
        'account': {
            'username': user.username,
            'email': user.email,
            'full_name': user.full_name,
            'timezone': user.timezone,
            'created_at': user.created_at,
        },
        'courses': courses,
        'exams': list(
            Exam.objects.filter(course__user=user).values(
                'id', 'course_id', 'title', 'exam_type', 'exam_date', 'location',
                'weight', 'notes',
            )
        ),
        'grades': list(
            Grade.objects.filter(course__user=user).values(
                'id', 'course_id', 'component', 'score', 'weight'
            )
        ),
        'tasks': list(
            Task.objects.filter(user=user).values(
                'id', 'course_id', 'title', 'description', 'priority', 'difficulty',
                'status', 'deadline', 'estimated_duration', 'recurrence',
                'recurrence_until', 'created_at',
            )
        ),
        'subtasks': list(
            Subtask.objects.filter(task__user=user).values('id', 'task_id', 'title', 'is_done')
        ),
        'schedule_blocks': list(
            ScheduleBlock.objects.filter(user=user).values(
                'id', 'task_id', 'title', 'start_time', 'end_time', 'is_locked'
            )
        ),
        'busy_periods': list(
            BusyPeriod.objects.filter(user=user).values(
                'id', 'title', 'start_time', 'end_time', 'repeats_weekly',
                'repeat_weekdays', 'repeat_until', 'notes',
            )
        ),
        'busy_period_skips': list(
            BusyPeriodSkip.objects.filter(period__user=user).values(
                'id', 'period_id', 'occurrence_date'
            )
        ),
        'study_logs': list(
            StudyLog.objects.filter(user=user).values(
                'id', 'task_id', 'course_id', 'minutes', 'studied_on', 'note'
            )
        ),
        'resources': list(
            StudyResource.objects.filter(user=user).values(
                'id', 'course_id', 'task_id', 'title', 'description', 'url',
                'file', 'created_at',
            )
        ),
        'notifications': list(
            Notification.objects.filter(user=user).values(
                'id', 'title', 'content', 'is_read', 'created_at'
            )
        ),
    }
    response = JsonResponse(payload, json_dumps_params={'ensure_ascii': False, 'indent': 2})
    response['Content-Disposition'] = 'attachment; filename="studyflow-export.json"'
    return response


@login_required
def account_delete(request):
    form = AccountDeleteForm(request.POST or None, user=request.user)
    if request.method == 'POST' and form.is_valid():
        user = request.user
        for resource in user.study_resources.exclude(file=''):
            try:
                resource.file.delete(save=False)
            except OSError:
                logger.exception('Không xoá được tệp tài liệu %s', resource.file.name)
        logout(request)
        user.delete()
        messages.success(request, 'Tài khoản và toàn bộ dữ liệu đã được xoá.')
        return redirect('accounts:login')
    return render(request, 'accounts/account_delete.html', {'form': form})


LOGIN_SCOPES = [
    'openid',
    'https://www.googleapis.com/auth/userinfo.email',
    'https://www.googleapis.com/auth/userinfo.profile',
]


def _google_login_config():
    client_id = os.getenv('GOOGLE_LOGIN_CLIENT_ID') or os.getenv('GOOGLE_CLIENT_ID', '')
    client_secret = os.getenv('GOOGLE_LOGIN_CLIENT_SECRET') or os.getenv(
        'GOOGLE_CLIENT_SECRET', ''
    )
    if (
        not client_id
        or not client_secret
        or client_id.startswith('your-')
        or client_secret.startswith('your-')
    ):
        return None
    return {
        'web': {
            'client_id': client_id,
            'client_secret': client_secret,
            'auth_uri': 'https://accounts.google.com/o/oauth2/v2/auth',
            'token_uri': 'https://oauth2.googleapis.com/token',
        }
    }


def google_login(request):
    if request.user.is_authenticated:
        return redirect('dashboard:index')
    config = _google_login_config()
    if config is None:
        messages.error(
            request,
            'Đăng nhập Google chưa được cấu hình. Hãy đặt GOOGLE_LOGIN_CLIENT_ID và '
            'GOOGLE_LOGIN_CLIENT_SECRET (hoặc GOOGLE_CLIENT_ID/GOOGLE_CLIENT_SECRET) trong .env.',
        )
        return redirect('accounts:login')
    redirect_uri = request.build_absolute_uri(reverse('accounts:google_callback'))
    flow = Flow.from_client_config(config, scopes=LOGIN_SCOPES, redirect_uri=redirect_uri)
    authorization_url, state = flow.authorization_url(prompt='select_account')
    request.session['google_login_state'] = state
    request.session['google_login_verifier'] = flow.code_verifier
    return redirect(authorization_url)


def google_callback(request):
    if request.user.is_authenticated:
        return redirect('dashboard:index')
    state = request.GET.get('state')
    expected = request.session.pop('google_login_state', None)
    verifier = request.session.pop('google_login_verifier', None)
    if not state or state != expected or not verifier:
        messages.error(request, 'Phiên đăng nhập Google không hợp lệ, hãy thử lại.')
        return redirect('accounts:login')
    config = _google_login_config()
    if config is None:
        messages.error(request, 'Đăng nhập Google chưa được cấu hình trong .env.')
        return redirect('accounts:login')
    redirect_uri = request.build_absolute_uri(reverse('accounts:google_callback'))
    try:
        flow = Flow.from_client_config(
            config,
            scopes=LOGIN_SCOPES,
            state=state,
            redirect_uri=redirect_uri,
        )
        flow.fetch_token(code=request.GET.get('code'), code_verifier=verifier)
        response = requests.get(
            'https://openidconnect.googleapis.com/v1/userinfo',
            headers={'Authorization': f'Bearer {flow.credentials.token}'},
            timeout=10,
        )
        response.raise_for_status()
        info = response.json()
    except Exception:
        logger.exception('Đăng nhập Google thất bại')
        messages.error(request, 'Không thể xác thực với Google. Hãy thử lại.')
        return redirect('accounts:login')

    email = (info.get('email') or '').strip().lower()
    if not email or not info.get('email_verified'):
        messages.error(request, 'Email Google chưa được xác minh.')
        return redirect('accounts:login')

    user = User.objects.filter(email__iexact=email).first()
    if user is None:
        base = re.sub(r'[^a-z0-9._-]', '', email.split('@')[0])[:140] or 'google'
        username = base
        while User.objects.filter(username__iexact=username).exists():
            username = f'{base}-{uuid.uuid4().hex[:4]}'
        user = User(
            username=username,
            email=email,
            full_name=info.get('name', ''),
        )
        user.set_unusable_password()
        user.save()
        messages.info(request, 'Đã tạo tài khoản StudyFlow từ Google.')
    login(request, user)
    messages.success(request, 'Đăng nhập Google thành công.')
    return redirect('dashboard:index')
