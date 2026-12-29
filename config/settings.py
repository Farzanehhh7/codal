import os
from pathlib import Path
from urllib.parse import urlparse

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # pragma: no cover
    pass

BASE_DIR = Path(__file__).resolve().parent.parent

DEBUG = os.getenv("DJANGO_DEBUG", "1").strip().lower() in ("1", "true", "yes", "on")
SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "dev-only-insecure-key" if DEBUG else "")
ALLOWED_HOSTS = (
    ["*"] if DEBUG
    else [h.strip() for h in os.getenv("DJANGO_ALLOWED_HOSTS", "").split(",") if h.strip()]
)

if not DEBUG:
    # Fail closed: a production run must say who it is and who may call it.
    from django.core.exceptions import ImproperlyConfigured

    _missing = []
    if not SECRET_KEY or SECRET_KEY == "dev-only-insecure-key":
        _missing.append("DJANGO_SECRET_KEY")
    if not ALLOWED_HOSTS:
        _missing.append("DJANGO_ALLOWED_HOSTS")
    if not os.getenv("CODAL_API_KEY", "") and os.getenv("CODAL_API_ALLOW_OPEN", "0") != "1":
        _missing.append("CODAL_API_KEY")
    if _missing:
        raise ImproperlyConfigured(
            "DJANGO_DEBUG=0 requires " + ", ".join(_missing) + " to be set (see .env.example)"
        )

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "corsheaders",
    "rest_framework",
    "letters",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]

_db_url = os.getenv("DATABASE_URL", "")
if _db_url:
    u = urlparse(_db_url)
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": u.path.lstrip("/"),
            "USER": u.username,
            "PASSWORD": u.password,
            "HOST": u.hostname,
            "PORT": u.port or 5432,
        }
    }
else:
    DATABASES = {
        "default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}
    }

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LANGUAGE_CODE = "fa"
TIME_ZONE = "Asia/Tehran"
USE_I18N = True
USE_TZ = True
STATIC_URL = "static/"
MEDIA_ROOT = BASE_DIR / "media"

# --- Security (production) ---
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
if not DEBUG:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_SSL_REDIRECT = os.getenv("DJANGO_SECURE_SSL_REDIRECT", "1") == "1"
    SECURE_HSTS_SECONDS = int(os.getenv("DJANGO_HSTS_SECONDS", "31536000"))
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True

# --- Celery ---
CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL", "redis://localhost:6379/0")
CELERY_TIMEZONE = TIME_ZONE
CELERY_BEAT_SCHEDULE = {
    "codal-sync-latest": {
        "task": "letters.tasks.sync_latest",
        "schedule": 5 * 60,  # every 5 minutes
    },
    "codal-download-excel": {
        "task": "letters.tasks.download_pending_excels",
        "schedule": 10 * 60,
    },
}

# --- Codal ---
CODAL_SEARCH_URL = os.getenv("CODAL_SEARCH_URL", "https://search.codal.ir/api/search/v2/q")
CODAL_MIN_DELAY_SECONDS = float(os.getenv("CODAL_MIN_DELAY_SECONDS", "2.5"))
CODAL_PROXY = os.getenv("CODAL_PROXY", "")
CODAL_EXCEL_LETTER_CODES = [
    c.strip() for c in os.getenv("CODAL_EXCEL_LETTER_CODES", "ن-10,ن-30,ن-31").split(",") if c.strip()
]

# --- API ---
CODAL_API_KEY = os.getenv("CODAL_API_KEY", "")  # clients must send header X-API-Key
# Open API (no key) is for local development only; production requires a key
# unless CODAL_API_ALLOW_OPEN=1 is set explicitly.
CODAL_API_ALLOW_OPEN = os.getenv("CODAL_API_ALLOW_OPEN", "1" if DEBUG else "0") == "1"
CORS_ALLOWED_ORIGINS = [
    o.strip()
    for o in os.getenv("CORS_ALLOWED_ORIGINS", "http://localhost:5173,http://localhost:3000").split(",")
    if o.strip()
]
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": ["letters.api_support.ApiKeyOrOpen"],
    "DEFAULT_PAGINATION_CLASS": "letters.api_support.Pagination",
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"]
    + (["rest_framework.renderers.BrowsableAPIRenderer"] if DEBUG else []),
    "DEFAULT_THROTTLE_CLASSES": ["rest_framework.throttling.AnonRateThrottle"],
    "DEFAULT_THROTTLE_RATES": {"anon": "600/min"},
    "COERCE_DECIMAL_TO_STRING": False,   # numbers, not strings
}
