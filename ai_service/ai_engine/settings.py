"""
Django settings for standalone Tafakor AI & Knowledge Service (ai_service).
Designed to run either alongside the main backend in Docker or on an isolated server.
"""
import os
from pathlib import Path
from decouple import config

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.getenv(
    "AI_SERVICE_SECRET_KEY",
    config("AI_SERVICE_SECRET_KEY", default="dev-only-ai-service-secret-change-in-prod"),
)

DEBUG = str(os.getenv("AI_SERVICE_DEBUG", config("AI_SERVICE_DEBUG", default="False"))).lower() in (
    "1",
    "true",
    "yes",
)

ALLOWED_HOSTS = [
    h.strip()
    for h in os.getenv("AI_SERVICE_ALLOWED_HOSTS", config("AI_SERVICE_ALLOWED_HOSTS", default="*")).split(",")
    if h.strip()
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "knowledge",
    "editor",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "ai_engine.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "ai_engine.wsgi.application"

# Database configuration: PostgreSQL in Docker/Prod, SQLite locally
DB_HOST = os.getenv("AI_SERVICE_DB_HOST", config("AI_SERVICE_DB_HOST", default=""))
if DB_HOST:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.getenv("AI_SERVICE_DB_NAME", config("AI_SERVICE_DB_NAME", default="tafakor_ai")),
            "USER": os.getenv("AI_SERVICE_DB_USER", config("AI_SERVICE_DB_USER", default="postgres")),
            "PASSWORD": os.getenv("AI_SERVICE_DB_PASSWORD", config("AI_SERVICE_DB_PASSWORD", default="admin")),
            "HOST": DB_HOST,
            "PORT": os.getenv("AI_SERVICE_DB_PORT", config("AI_SERVICE_DB_PORT", default="5432")),
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "ai_service.sqlite3",
        }
    }

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "ai-service-cache",
    }
}

AUTH_PASSWORD_VALIDATORS = []

LANGUAGE_CODE = "fa-ir"
TIME_ZONE = "Asia/Tehran"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": [
        "knowledge.authentication.HasServiceAPIKey",
    ],
    "UNAUTHENTICATED_USER": None,
}

# ==============================================================================
# Service-to-Service Security & External AI Providers
# ==============================================================================
AI_SERVICE_API_KEY = os.getenv("AI_SERVICE_API_KEY", config("AI_SERVICE_API_KEY", default=""))

# LLM (for Phase 2 editor refinement / completion; runtime DB providers come from backend AIProviderConfig)
AI_API_KEY = os.getenv("AI_API_KEY", config("AI_API_KEY", default=""))
AI_API_BASE_URL = os.getenv(
    "AI_API_BASE_URL", config("AI_API_BASE_URL", default="https://api.avalai.ir/v1")
).rstrip("/")
AI_MODEL = os.getenv("AI_MODEL", config("AI_MODEL", default="gpt-4o-mini"))

# Embedding Provider (OpenAI-compatible /embeddings endpoint)
AI_EMBEDDING_API_KEY = os.getenv(
    "AI_EMBEDDING_API_KEY", config("AI_EMBEDDING_API_KEY", default=AI_API_KEY)
)
AI_EMBEDDING_API_BASE_URL = os.getenv(
    "AI_EMBEDDING_API_BASE_URL", config("AI_EMBEDDING_API_BASE_URL", default=AI_API_BASE_URL)
).rstrip("/")
AI_EMBEDDING_MODEL = os.getenv(
    "AI_EMBEDDING_MODEL", config("AI_EMBEDDING_MODEL", default="text-embedding-3-small")
)
AI_EMBEDDING_TIMEOUT = int(
    os.getenv("AI_EMBEDDING_TIMEOUT", config("AI_EMBEDDING_TIMEOUT", default="20"))
)

# Quran JSON Data Directory (mounted at /app/quran_data in Docker, or sibling backend path locally)
_DEFAULT_QURAN_DATA_DIR = (
    "/app/quran_data"
    if Path("/app/quran_data").exists()
    else str(BASE_DIR.parent / "backend" / "plugins" / "quran" / "data")
)
QURAN_DATA_DIR = os.getenv("QURAN_DATA_DIR", config("QURAN_DATA_DIR", default=_DEFAULT_QURAN_DATA_DIR))
