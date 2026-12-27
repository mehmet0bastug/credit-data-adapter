import os

SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]
DEBUG = False
ALLOWED_HOSTS = ["*"]  # Only reachable through nginx or 127.0.0.1; the API key is the access control.

INSTALLED_APPS = ["api.ops"]
MIDDLEWARE = [
    "django.middleware.common.CommonMiddleware",
    "api.ops.http.ErrorMiddleware",
    "api.ops.auth.ApiKeyMiddleware",
]
ROOT_URLCONF = "api.config.urls"
WSGI_APPLICATION = "api.config.wsgi.application"
APPEND_SLASH = False

# The api service connects as api_user (RLS applies); migrate and worker connect as loader.
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "HOST": os.environ.get("DB_HOST", "127.0.0.1"),
        "PORT": os.environ.get("DB_PORT", "5432"),
        "NAME": os.environ.get("DB_NAME", "credit"),
        "USER": os.environ["DB_USER"],
        "PASSWORD": os.environ["DB_PASSWORD"],
        "CONN_MAX_AGE": 60,
        "CONN_HEALTH_CHECKS": True,
        "OPTIONS": {"options": "-c search_path=ops"},
    }
}

# Uploads always go to a temporary file on disk, whatever their size.
FILE_UPLOAD_HANDLERS = ["django.core.files.uploadhandler.TemporaryFileUploadHandler"]
BANK_URL = os.environ.get("BANK_URL", "")
BANK_KEYS = dict(item.split(":", 1) for item in os.environ.get("BANK_KEYS", "").split(",") if item)

USE_TZ = True
TIME_ZONE = "UTC"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"line": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "line"}},
    "root": {"handlers": ["console"], "level": "INFO"},
    # httpx logs every request at INFO, which is noise when polling.
    "loggers": {"httpx": {"level": "WARNING"}},
}
