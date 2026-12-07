"""
Django settings for StudyFlow project.
"""

from pathlib import Path
import os
import sys
import dj_database_url
from dotenv import load_dotenv
from django.core.exceptions import ImproperlyConfigured

# Load .env file
load_dotenv()

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# Add apps folder to sys.path so apps can be imported directly or via apps.
sys.path.insert(0, str(BASE_DIR / 'apps'))

# SECURITY WARNING: keep the secret key used in production secret!
INSECURE_DEFAULT_SECRET_KEY = 'django-insecure-studyflow-super-secret-key-change-in-production'
SECRET_KEY = os.getenv('SECRET_KEY', INSECURE_DEFAULT_SECRET_KEY)

# SECURITY WARNING: don't run with debug turned on in production!
# DEBUG mặc định là False; dev bật bằng cách đặt DEBUG=True trong .env
DEBUG = os.getenv('DEBUG', 'False').lower() in ('true', '1', 't')

ALLOWED_HOSTS = [
    h.strip() for h in os.getenv('ALLOWED_HOSTS', 'localhost,127.0.0.1').split(',') if h.strip()
]

CSRF_TRUSTED_ORIGINS = [
    o.strip() for o in os.getenv('CSRF_TRUSTED_ORIGINS', '').split(',') if o.strip()
]
if not DEBUG and (not SECRET_KEY or SECRET_KEY == INSECURE_DEFAULT_SECRET_KEY
                  or len(SECRET_KEY) < 32 or SECRET_KEY.startswith(('django-insecure-', 'change-me'))):
    raise ImproperlyConfigured(
        "SECRET_KEY mặc định/insecure không được dùng khi DEBUG=False. "
        "Hãy đặt SECRET_KEY mạnh trong .env (xem .env.example) hoặc bật DEBUG=True khi dev."
    )

# Application definition

DJANGO_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
]

THIRD_PARTY_APPS = [
    'django_celery_beat',
]

LOCAL_APPS = [
    'apps.accounts',
    'apps.courses',
    'apps.tasks',
    'apps.scheduler',
    'apps.pomodoro',
    'apps.calendar_sync',
    'apps.ai_assistant',
    'apps.dashboard',
    'apps.resources',
    'apps.notifications',
]

INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'apps.accounts.limits.AuthenticationRateLimitMiddleware',
    'apps.accounts.timezones.UserTimezoneMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'studyflow.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'studyflow.wsgi.application'
ASGI_APPLICATION = 'studyflow.asgi.application'

# Database Configuration (PostgreSQL / SQLite)
# USE_SQLITE=True -> dùng SQLite; USE_SQLITE=False -> dùng PostgreSQL qua DATABASE_URL
USE_SQLITE = os.getenv('USE_SQLITE', 'True').lower() in ('true', '1', 't')

if USE_SQLITE:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
        }
    }
else:
    DATABASES = {
        'default': dj_database_url.config(
            default=os.getenv(
                'DATABASE_URL',
                'postgres://studyflow_user:studyflow_password@localhost:5432/studyflow_db'
            ),
            conn_max_age=600,
        )
    }

# Custom User Model
AUTH_USER_MODEL = 'accounts.User'
AUTHENTICATION_BACKENDS = ['apps.accounts.backends.UsernameOrEmailBackend']

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# Internationalization
LANGUAGE_CODE = 'vi'
TIME_ZONE = 'Asia/Ho_Chi_Minh'
USE_I18N = True
USE_TZ = True

# Static files (CSS, JavaScript, Images)
STATIC_URL = '/static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'

# WhiteNoise: cho phép serve static ngay cả khi DEBUG=False / chưa chạy collectstatic
# (nếu không, CSS + Tailwind JS trả 404 → trang hiển thị như HTML thô, không giao diện).
# Production vẫn nên chạy `python manage.py collectstatic`.
WHITENOISE_USE_FINDERS = DEBUG

# Media files
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'
MEDIA_ROOT = Path(os.getenv('MEDIA_ROOT', str(MEDIA_ROOT)))

# Default primary key field type
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Login / Logout redirects
LOGIN_URL = 'accounts:login'
LOGIN_REDIRECT_URL = 'dashboard:index'
LOGOUT_REDIRECT_URL = 'accounts:login'

# Celery Configuration
CELERY_BROKER_URL = os.getenv('CELERY_BROKER_URL', 'redis://localhost:6379/0')
CELERY_RESULT_BACKEND = os.getenv('CELERY_RESULT_BACKEND', 'redis://localhost:6379/0')
CACHE_URL = os.getenv('CACHE_URL', CELERY_BROKER_URL)
CACHES = {'default': {
    'BACKEND': 'django.core.cache.backends.locmem.LocMemCache' if DEBUG else 'django.core.cache.backends.redis.RedisCache',
    'LOCATION': 'studyflow-dev' if DEBUG else CACHE_URL,
}}
TRUST_X_FORWARDED_FOR = os.getenv(
    'TRUST_X_FORWARDED_FOR', 'True' if os.getenv('RENDER') else 'False'
).lower() == 'true'
AUTH_RATE_LIMIT_ENABLED = os.getenv('AUTH_RATE_LIMIT_ENABLED', str(not DEBUG)).lower() == 'true'
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_TIMEZONE = TIME_ZONE
TESTING = 'test' in sys.argv
CELERY_TASK_ALWAYS_EAGER = TESTING
CELERY_TASK_EAGER_PROPAGATES = True

# AI Settings
# Thời gian chờ tối đa cho một lần gọi model (đọc phản hồi).
AI_REQUEST_TIMEOUT = float(os.getenv('AI_REQUEST_TIMEOUT', '30'))
# Giới hạn riêng cho bước bắt tay TCP/TLS: host chết phải fail nhanh.
AI_CONNECT_TIMEOUT = float(os.getenv('AI_CONNECT_TIMEOUT', '5'))
AI_MAX_ATTEMPTS = int(os.getenv('AI_MAX_ATTEMPTS', '2'))
# Ngân sách tổng cho phân tích chạy nền (có thể thử nhiều model dự phòng).
AI_TOTAL_BUDGET = float(os.getenv('AI_TOTAL_BUDGET', '75'))
# Chat là tương tác trực tiếp nên cần trần thời gian thấp hơn nhiều.
AI_CHAT_BUDGET = float(os.getenv('AI_CHAT_BUDGET', '25'))
# Hạn chờ chữ đầu tiên của một model khi stream. Model treo phải nhường chỗ cho
# model dự phòng thay vì nuốt hết AI_CHAT_BUDGET.
AI_FIRST_TOKEN_TIMEOUT = float(os.getenv('AI_FIRST_TOKEN_TIMEOUT', '10'))
# Chat trả lời ngắn; giới hạn output giúp giảm thời gian sinh token.
AI_MAX_OUTPUT_TOKENS = int(os.getenv('AI_MAX_OUTPUT_TOKENS', '400'))

# HTTPS settings for trusted deployment proxies and secure cookies.
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
SECURE_SSL_REDIRECT = os.getenv('SECURE_SSL_REDIRECT', str(not DEBUG)).lower() == 'true'
SECURE_REDIRECT_EXEMPT = [r'^health/$']
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SECURE_HSTS_SECONDS = 3600 if not DEBUG else 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = os.getenv('SECURE_HSTS_INCLUDE_SUBDOMAINS', 'False').lower() == 'true'
SECURE_HSTS_PRELOAD = os.getenv('SECURE_HSTS_PRELOAD', 'False').lower() == 'true'
SITE_URL = os.getenv('SITE_URL', '').rstrip('/') or ('https://' + os.environ['RENDER_EXTERNAL_HOSTNAME'] if os.getenv('RENDER_EXTERNAL_HOSTNAME') else 'http://localhost:8000')
if os.getenv('RENDER_EXTERNAL_HOSTNAME'):
    ALLOWED_HOSTS.append(os.environ['RENDER_EXTERNAL_HOSTNAME'])
    CSRF_TRUSTED_ORIGINS.append('https://' + os.environ['RENDER_EXTERNAL_HOSTNAME'])
EMAIL_BACKEND = os.getenv('EMAIL_BACKEND', 'django.core.mail.backends.console.EmailBackend' if DEBUG else 'django.core.mail.backends.smtp.EmailBackend')
EMAIL_HOST = os.getenv('EMAIL_HOST', 'localhost')
EMAIL_PORT = int(os.getenv('EMAIL_PORT', '587'))
EMAIL_USE_TLS = os.getenv('EMAIL_USE_TLS', 'True').lower() == 'true'
EMAIL_HOST_USER = os.getenv('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.getenv('EMAIL_HOST_PASSWORD', '')
EMAIL_TIMEOUT = 10
DEFAULT_FROM_EMAIL = os.getenv('DEFAULT_FROM_EMAIL', 'StudyFlow <noreply@studyflow.local>')
DATA_UPLOAD_MAX_MEMORY_SIZE = 11 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 2 * 1024 * 1024
STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage' if not DEBUG else 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}
if os.getenv('AWS_STORAGE_BUCKET_NAME'):
    STORAGES['default'] = {
        'BACKEND': 'storages.backends.s3.S3Storage',
        'OPTIONS': {
            'bucket_name': os.getenv('AWS_STORAGE_BUCKET_NAME'),
            'region_name': os.getenv('AWS_S3_REGION_NAME') or None,
            'endpoint_url': os.getenv('AWS_S3_ENDPOINT_URL') or None,
            'default_acl': 'private',
            'querystring_auth': True,
        },
    }
    MEDIA_URL = f"https://{os.getenv('AWS_STORAGE_BUCKET_NAME')}.s3.amazonaws.com/"
from celery.schedules import crontab
CELERY_BEAT_SCHEDULE = {
    'deadline-and-study-reminders': {'task': 'apps.notifications.tasks.send_due_reminders', 'schedule': 300.0},
    'daily-briefings': {'task': 'apps.notifications.tasks.daily_briefings', 'schedule': crontab(minute='*/15')},
    'google-calendar-sync': {'task': 'apps.calendar_sync.tasks.sync_connected_calendars', 'schedule': 900.0},
    'prune-ai-insights': {'task': 'apps.ai_assistant.tasks.prune_ai_insights', 'schedule': crontab(hour=3, minute=0)},
    'refresh-scheduled-flags': {'task': 'apps.scheduler.tasks.refresh_scheduled_flags', 'schedule': 900.0},
    'nightly-reschedule': {'task': 'apps.scheduler.tasks.nightly_reschedule', 'schedule': crontab(hour=2, minute=0)},
}

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {
        'console': {'class': 'logging.StreamHandler'},
    },
    'root': {'handlers': ['console'], 'level': 'INFO'},
    'loggers': {
        'django.request': {'handlers': ['console'], 'level': 'ERROR', 'propagate': False},
    },
}

SENTRY_DSN = os.getenv('SENTRY_DSN', '')
if SENTRY_DSN:
    try:
        import sentry_sdk
        from sentry_sdk.integrations.django import DjangoIntegration

        sentry_sdk.init(
            dsn=SENTRY_DSN,
            integrations=[DjangoIntegration()],
            traces_sample_rate=float(os.getenv('SENTRY_TRACES_SAMPLE_RATE', '0.1')),
            send_default_pii=False,
            environment=os.getenv('SENTRY_ENVIRONMENT', 'production' if not DEBUG else 'development'),
        )
    except ImportError:
        pass
