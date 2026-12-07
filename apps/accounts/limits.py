import hashlib

from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponse


def _client_ip(request):
    """Lấy IP thật khi request đến từ proxy đáng tin cậy, nếu không dùng REMOTE_ADDR."""
    if settings.TRUST_X_FORWARDED_FOR:
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "")


LIMITS = [
    ("/accounts/register/verify/", (20, 600)),
    ("/accounts/register/resend/", (5, 600)),
    ("/accounts/login/", (20, 300)),
    ("/accounts/register/", (10, 600)),
    ("/accounts/password/reset/", (5, 600)),
    ("/ai/analyze/", (10, 3600)),
    ("/ai/summary/", (10, 3600)),
    ("/ai/models/", (20, 3600)),
]


def _limit_rule(path):
    for prefix, rule in LIMITS:
        if path.startswith(prefix):
            return rule
    return None


class AuthenticationRateLimitMiddleware:
    """Shared Redis fixed-window limits; disabled by default in local development."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        rule = _limit_rule(request.path)
        if settings.AUTH_RATE_LIMIT_ENABLED and request.method == "POST" and rule:
            limit, window = rule
            account = (
                request.POST.get("username")
                or request.POST.get("email")
                or ""
            ).casefold()
            identity = _client_ip(request) + ":" + account
            digest = hashlib.sha256(identity.encode()).hexdigest()
            key = f"auth-limit:{request.path}:{digest}"
            try:
                cache.add(key, 0, timeout=window)
                try:
                    attempts = cache.incr(key)
                except ValueError:
                    cache.set(key, 1, timeout=window)
                    attempts = 1
            except Exception:
                return HttpResponse(
                    "Tạm thời không thể đăng nhập. Vui lòng thử lại sau.", status=503
                )
            if attempts > limit:
                response = HttpResponse(
                    "Bạn đã thao tác quá nhiều lần. Vui lòng chờ vài phút rồi thử lại.",
                    status=429,
                )
                response["Retry-After"] = str(window)
                return response
        return self.get_response(request)
