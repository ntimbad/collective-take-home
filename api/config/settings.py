import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = "exercise-only-not-a-secret"
DEBUG = True
ALLOWED_HOSTS = ["*"]

VENDOR_URL = os.environ.get("VENDOR_URL", "http://vendor:8080")
# Tier 3 of the category suggester (plan 4). Off by default: it costs money and sends merchant data out.
# Hour (UTC) of the nightly full crawl. 8 is midnight Pacific, 3am Eastern.
NIGHTLY_SYNC_HOUR_UTC = int(os.environ.get("NIGHTLY_SYNC_HOUR_UTC", "8"))
SUGGEST_LLM_ENABLED = os.environ.get("SUGGEST_LLM_ENABLED", "false").lower() == "true"

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "rest_framework",
    "transactions",
]

MIDDLEWARE = [
    "django.middleware.common.CommonMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("POSTGRES_DB", "ledger"),
        "USER": os.environ.get("POSTGRES_USER", "ledger"),
        "PASSWORD": os.environ.get("POSTGRES_PASSWORD", "ledger"),
        "HOST": os.environ.get("POSTGRES_HOST", "db"),
        "PORT": os.environ.get("POSTGRES_PORT", "5432"),
    }
}

USE_TZ = True
TIME_ZONE = "UTC"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": [],
    "UNAUTHENTICATED_USER": None,
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
}
