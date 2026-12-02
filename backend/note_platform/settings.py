"""
Django settings for note_platform project.
"""

import os
import sys
from pathlib import Path
from decouple import config

BASE_DIR = Path(__file__).resolve().parent.parent

# Add project root and backend folder to PYTHONPATH dynamically
sys.path.insert(0, str(BASE_DIR.parent))
sys.path.insert(0, str(BASE_DIR))

# ==============================================================================
# امنیت
# ==============================================================================
SECRET_KEY = os.getenv('SECRET_KEY', config('SECRET_KEY', default='django-insecure-change-me'))

DEBUG = os.getenv('DEBUG', 'True') == 'True'

ALLOWED_HOSTS = [h.strip() for h in os.getenv('ALLOWED_HOSTS', '*').split(',') if h.strip()]

SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

raw_csrf_origins = os.getenv('CSRF_TRUSTED_ORIGINS', '')
if raw_csrf_origins:
    CSRF_TRUSTED_ORIGINS = [o.strip() for o in raw_csrf_origins.split(',') if o.strip()]
else:
    CSRF_TRUSTED_ORIGINS = [
        'https://tafakormag.ir',
        'http://tafakormag.ir',
        'https://*.tafakormag.ir',
        'http://5.202.19.101',
        'http://5.202.19.101:8085',
        'http://5.202.19.101:8086',
        'http://localhost',
        'http://127.0.0.1',
    ]

if not DEBUG:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_BROWSER_XSS_FILTER = True
    SECURE_CONTENT_TYPE_NOSNIFF = True

# ==============================================================================
# اپلیکیشن‌ها
# ==============================================================================
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',

    'rest_framework',
    'rest_framework.authtoken',
    'corsheaders',
    'apps.accounts',
    'apps.ai',
    'apps.notes',
    'apps.payments',
    'apps.donations',
    'apps.marketplace',
    'apps.plugin_system',
    'apps.subscriptions',
    'apps.ota',
]

# ==============================================================================
# پیکربندی سیستم پلاگین تفاخر (Tafakor Plugin System)
# ==============================================================================
INSTALLED_TAFAKOR_PLUGINS = [
    'plugins.quran',
]

# الحاق پویا و ایمن اپلیکیشن‌های پلاگین به INSTALLED_APPS
for _plugin_app in INSTALLED_TAFAKOR_PLUGINS:
    if _plugin_app not in INSTALLED_APPS:
        INSTALLED_APPS.append(_plugin_app)

# ==============================================================================
# REST Framework
# ==============================================================================
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework.authentication.TokenAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
    'DEFAULT_THROTTLE_CLASSES': [
        'rest_framework.throttling.ScopedRateThrottle',
    ],
    'DEFAULT_THROTTLE_RATES': {
        'khatm_actions': '60/minute',
    },
    'EXCEPTION_HANDLER': 'note_platform.exceptions.custom_exception_handler',
}

# ==============================================================================
# Celery Periodic Tasks (Celery Beat Schedule)
# ==============================================================================
CELERY_BEAT_SCHEDULE = {
    'release-expired-khatm-slots-every-5-mins': {
        'task': 'plugins.quran.tasks.task_release_expired_khatm_slots',
        'schedule': 300.0,
    },
}

# ==============================================================================
# توکن‌های ربات‌ها و کلیدهای API
# ==============================================================================
TELEGRAM_BOT_TOKEN = os.getenv('TELEGRAM_BOT_TOKEN', config('TELEGRAM_BOT_TOKEN', default=''))
TELEGRAM_API_URL = os.getenv('TELEGRAM_API_URL', config('TELEGRAM_API_URL', default='https://api.telegram.org/bot'))
BALE_BOT_TOKEN = os.getenv('BALE_BOT_TOKEN', config('BALE_BOT_TOKEN', default=''))
BOT_API_KEY = os.getenv('BOT_API_KEY', config('BOT_API_KEY', default=''))
OTA_API_KEY = os.getenv('OTA_API_KEY', config('OTA_API_KEY', default=''))
KAVENEGAR_API_KEY = os.getenv('KAVENEGAR_API_KEY', config('KAVENEGAR_API_KEY', default=''))
KAVENEGAR_SENDER = os.getenv('KAVENEGAR_SENDER', config('KAVENEGAR_SENDER', default=''))

# ==============================================================================
# پیکربندی درگاه پرداخت زرین‌پال (ZarinPal Gateway)
# ==============================================================================
ZARINPAL_SANDBOX = os.getenv('ZARINPAL_SANDBOX', config('ZARINPAL_SANDBOX', default='True')) == 'True'
ZARINPAL_MERCHANT_ID = os.getenv('ZARINPAL_MERCHANT_ID', config('ZARINPAL_MERCHANT_ID', default='00000000-0000-0000-0000-000000000000'))

# ==============================================================================
# پیکربندی وب‌سرویس توسعه‌دهندگان کافه‌بازار (Cafe Bazaar In-App Purchase API)
# ==============================================================================
BAZAAR_SANDBOX = str(os.getenv('BAZAAR_SANDBOX', config('BAZAAR_SANDBOX', default='True'))).strip().lower() in ('true', '1', 'yes')
BAZAAR_CLIENT_ID = os.getenv('BAZAAR_CLIENT_ID', config('BAZAAR_CLIENT_ID', default=''))
BAZAAR_CLIENT_SECRET = os.getenv('BAZAAR_CLIENT_SECRET', config('BAZAAR_CLIENT_SECRET', default=''))
BAZAAR_REFRESH_TOKEN = os.getenv('BAZAAR_REFRESH_TOKEN', config('BAZAAR_REFRESH_TOKEN', default=''))
BAZAAR_PACKAGE_NAME = os.getenv('BAZAAR_PACKAGE_NAME', config('BAZAAR_PACKAGE_NAME', default='com.qurantafakor.app'))

# ==============================================================================
# پیکربندی وب‌سرویس توسعه‌دهندگان مایکت (Myket In-App Purchase API)
# ==============================================================================
MYKET_SANDBOX = str(os.getenv('MYKET_SANDBOX', config('MYKET_SANDBOX', default='True'))).strip().lower() in ('true', '1', 'yes')
MYKET_ACCESS_TOKEN = os.getenv('MYKET_ACCESS_TOKEN', config('MYKET_ACCESS_TOKEN', default='')).strip()
MYKET_PACKAGE_NAME = os.getenv('MYKET_PACKAGE_NAME', config('MYKET_PACKAGE_NAME', default='com.qurantafakor.app')).strip()
def _resolve_frontend_base_url() -> str:
    env_url = (os.getenv('FRONTEND_BASE_URL') or config('FRONTEND_BASE_URL', default='')).strip().rstrip('/')
    if env_url:
        if not env_url.startswith(('http://', 'https://')):
            env_url = f"https://{env_url}"
        return env_url

    for host in ALLOWED_HOSTS:
        h = host.strip().lower()
        if h and h not in ('*', 'localhost', '127.0.0.1', 'backend', 'web', 'frontend', 'db') and '.' in h:
            return f"https://{h}"

    if not DEBUG or os.getenv('PRODUCTION') == 'True' or os.getenv('DOCKER_CONTAINER') == 'True':
        return 'https://tafakormag.ir'

    return 'http://localhost:5001'

FRONTEND_BASE_URL = _resolve_frontend_base_url()
BACKEND_BASE_URL = os.getenv('BACKEND_BASE_URL', config('BACKEND_BASE_URL', default='http://localhost:8000'))

# ==============================================================================
# مدل کاربری سفارشی
# ==============================================================================
AUTH_USER_MODEL = 'accounts.User'

# ==============================================================================
# Middleware
# ==============================================================================
MIDDLEWARE = [
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

# ==============================================================================
# CORS & Reverse Proxy
# ==============================================================================
CORS_ALLOW_ALL_ORIGINS = True
USE_X_FORWARDED_HOST = True
USE_X_FORWARDED_PORT = True
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

# ==============================================================================
# مسیرهای اصلی
# ==============================================================================
ROOT_URLCONF = 'note_platform.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'note_platform.wsgi.application'

# ==============================================================================
# دیتابیس (PostgreSQL با قابلیت بازگشت به SQLite برای تست محلی)
# ==============================================================================
if os.getenv('DB_HOST'):  # اگر متغیر محیطی وجود داشت (= محیط Docker)
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': os.getenv('DB_NAME', 'tafakor'),
            'USER': os.getenv('DB_USER', 'postgres'),
            'PASSWORD': os.getenv('DB_PASSWORD', 'admin'),
            'HOST': os.getenv('DB_HOST', 'db'),
            'PORT': os.getenv('DB_PORT', '5432'),
        }
    }
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
            'OPTIONS': {
                'timeout': 30,
            },
        }
    }

# ==============================================================================
# اعتبارسنجی رمز
# ==============================================================================
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# ==============================================================================
# بین‌المللی‌سازی
# ==============================================================================
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

# ==============================================================================
# فایل‌های استاتیک و رسانه
# ==============================================================================
STATIC_URL = 'static/'
STATIC_ROOT = os.path.join(BASE_DIR, 'staticfiles')
STATICFILES_DIRS = [os.path.join(BASE_DIR, 'static')]

MEDIA_URL = '/media/'
MEDIA_ROOT = os.path.join(BASE_DIR, 'media')

# ==============================================================================
# Cache (Database-backed برای پشتیبانی از چند worker گانیکورن)
# ==============================================================================
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.db.DatabaseCache',
        'LOCATION': 'django_cache',
    }
}

# ==============================================================================
# سایر
# ==============================================================================
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# ==============================================================================
# آپلود فایل (افزایش سقف حجم فایل برای تصاویر پروفایل و تاپیک‌ها)
# ==============================================================================
DATA_UPLOAD_MAX_MEMORY_SIZE = 2147483648  # 2 GB
FILE_UPLOAD_MAX_MEMORY_SIZE = 524288000  # 500 MB

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
        },
    },
    'root': {
        'handlers': ['console'],
        'level': 'INFO',
    },
    'loggers': {
        'django.request': {
            'handlers': ['console'],
            'level': 'ERROR',
            'propagate': True,
        },
    },
}

# ==============================================================================
# هوش مصنوعی و دستیار تاپیک (Topic AI Assistant & RAG)
# ==============================================================================
AI_API_KEY = os.getenv('AI_API_KEY', config('AI_API_KEY', default=''))
AI_API_BASE_URL = os.getenv('AI_API_BASE_URL', config('AI_API_BASE_URL', default='https://openrouter.ai/api/v1'))
AI_MODEL = os.getenv('AI_MODEL', config('AI_MODEL', default='openai/gpt-4o-mini'))
AI_SERVICE_URL = os.getenv('AI_SERVICE_URL', config('AI_SERVICE_URL', default='')).rstrip('/')
AI_SERVICE_API_KEY = os.getenv('AI_SERVICE_API_KEY', config('AI_SERVICE_API_KEY', default=''))
AI_SERVICE_TIMEOUT = int(os.getenv('AI_SERVICE_TIMEOUT', config('AI_SERVICE_TIMEOUT', default='15')))

# ==============================================================================
# سامانه پچ و توزیع آنلاین فلاتر (OTA & Native Release Hub)
# ==============================================================================
PATCHES_URL = '/patches/'
PATCHES_ROOT = os.path.join(BASE_DIR, 'patches')
RELEASES_URL = '/releases/'
RELEASES_ROOT = os.path.join(BASE_DIR, 'releases')

os.makedirs(PATCHES_ROOT, exist_ok=True)
os.makedirs(RELEASES_ROOT, exist_ok=True)
