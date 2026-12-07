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
