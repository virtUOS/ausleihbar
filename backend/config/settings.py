# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Django settings for the device lending system."""
from pathlib import Path
import os

from corsheaders.defaults import default_headers

BASE_DIR = Path(__file__).resolve().parent.parent


def _env_list(name, default):
    """Comma-separated env var → list, dropping blanks.

    An empty or trailing-comma value (e.g. CORS_ALLOWED_ORIGINS unset in
    docker-compose) yields [] rather than [''], which would otherwise fail
    Django's system checks (e.g. corsheaders.E013).
    """
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-insecure-secret-key-change-me")

DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"

ALLOWED_HOSTS = _env_list(
    "DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,0.0.0.0,backend"
)

INSTALLED_APPS = [
    # Must precede django.contrib.admin so the admin picks up the translated
    # field forms (django-modeltranslation requirement).
    "modeltranslation",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
    # Third-party
    "rest_framework",
    "corsheaders",
    "mozilla_django_oidc",
    "basicbar_auth",
    "basicbar_integrations",
    "basicbar_lti",
    # Local apps
    "common",
    "accounts",
    "catalog",
    "lending",
    "desksharing",
    "tenancy",
    "lti",
]

AUTH_USER_MODEL = "accounts.User"

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    # Activates the request language (?lang= → Accept-Language) so
    # django-modeltranslation serves the matching translation of catalog
    # content. Must run before the view/serializers read the active language.
    "config.middleware.ActiveLanguageMiddleware",
    # Refuses POST /django-admin/login/ after repeated failures (needs the
    # active language for its message).
    "accounts.admin_throttle.AdminLoginThrottleMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    # Swaps X-Frame-Options for a CSP frame-ancestors of the registered LMS
    # platforms on HTML under LTI_FRAME_PATH_PREFIXES; must sit above
    # XFrameOptionsMiddleware so its header wins.
    "basicbar_lti.middleware.LtiFrameAncestorsMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

# HTML surfaces the registered LMS platforms may embed in an iframe
# (basicbar_lti's frame-ancestors middleware): only the LTI launch pages.
LTI_FRAME_PATH_PREFIXES = ("/lti/",)

# LTI Dynamic Registration (basicbar-lti): what the tool announces to the LMS.
LTI_TOOL_REGISTRATION = {
    "client_name": "ausleihbar",
    "description": (
        "Geräteausleihe für Hochschulen: Kurse im LMS mit Ausleihpools "
        "verknüpfen."
    ),
    # Resource links only: the launch view rejects deep-linking requests.
    "messages": [{"type": "LtiResourceLinkRequest"}],
}

# Development only: without HTTPS (or the proxy's X-Forwarded-Proto header) the
# tool URLs are http:// and Dynamic Registration refuses them. Never set it in
# production (system check basicbar_lti.W001 warns when DEBUG is off).
LTI_REGISTRATION_ALLOW_HTTP = os.environ.get("LTI_REGISTRATION_ALLOW_HTTP", "0") == "1"

ROOT_URLCONF = "config.urls"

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

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("POSTGRES_DB", "ausleihbar"),
        "USER": os.environ.get("POSTGRES_USER", "ausleihbar"),
        "PASSWORD": os.environ.get("POSTGRES_PASSWORD", "ausleihbar"),
        "HOST": os.environ.get("POSTGRES_HOST", "localhost"),
        "PORT": os.environ.get("POSTGRES_PORT", "5432"),
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en"
TIME_ZONE = "Europe/Berlin"
USE_I18N = True
USE_TZ = True

# Supported languages for the UI and notification emails (concept: i18n).
LANGUAGES = [("en", "English"), ("de", "German")]
LOCALE_PATHS = [BASE_DIR / "locale"]

# --- Content translation (django-modeltranslation, issue #6) ---
# User-entered catalog content (product/product type/section/set/page/pool text) is
# translatable. The "default" language is the canonical one: it is required when
# creating content and is the first fallback the shop shows when another
# language has no value. It is configurable per deployment (CONTENT_DEFAULT_
# LANGUAGE) so an institution publishing this software can flip it to English —
# our instance keeps German because the existing data was entered in German and
# migration 0021 backfilled it into the `*_de` columns.
MODELTRANSLATION_LANGUAGES = tuple(code for code, _ in LANGUAGES)
MODELTRANSLATION_DEFAULT_LANGUAGE = os.environ.get("CONTENT_DEFAULT_LANGUAGE", "de")
if MODELTRANSLATION_DEFAULT_LANGUAGE not in MODELTRANSLATION_LANGUAGES:
    raise ValueError(
        f"CONTENT_DEFAULT_LANGUAGE={MODELTRANSLATION_DEFAULT_LANGUAGE!r} is not one "
        f"of the supported languages {MODELTRANSLATION_LANGUAGES}."
    )
# Try the default language first when a field is untranslated, then the rest.
MODELTRANSLATION_FALLBACK_LANGUAGES = (
    MODELTRANSLATION_DEFAULT_LANGUAGE,
    *(c for c in MODELTRANSLATION_LANGUAGES if c != MODELTRANSLATION_DEFAULT_LANGUAGE),
)

# Optional machine translation to pre-fill empty translations in the editor
# (issue #6 Phase 4). Off by default; set CONTENT_TRANSLATION_PROVIDER to
# "libretranslate" and point LIBRETRANSLATE_URL at a (self-hosted) instance.
# Only pre-fills an editable draft — it never overwrites a human translation.
CONTENT_TRANSLATION_PROVIDER = os.environ.get("CONTENT_TRANSLATION_PROVIDER", "none")
LIBRETRANSLATE_URL = os.environ.get("LIBRETRANSLATE_URL", "")
LIBRETRANSLATE_API_KEY = os.environ.get("LIBRETRANSLATE_API_KEY", "")

# Symmetric key (Fernet) for encrypting stored third-party secrets at rest —
# currently the per-pool GitLab access token. Prefer a dedicated, stable key in
# TOKEN_ENCRYPTION_KEY (generate one with
# `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`).
# If unset, a key is derived from DJANGO_SECRET_KEY so it works out of the box —
# but then rotating SECRET_KEY makes already-stored secrets undecryptable.
TOKEN_ENCRYPTION_KEY = os.environ.get("TOKEN_ENCRYPTION_KEY", "")

# Optional AI features via an OpenAI-compatible LiteLLM endpoint. Off by
# default; set AI_PROVIDER=litellm plus the URL/key/model to enable. Changing
# these requires recreating the container (env is read at startup).
AI_PROVIDER = os.environ.get("AI_PROVIDER", "none")   # none | litellm
AI_BASE_URL = os.environ.get("AI_BASE_URL", "")       # OpenAI-compatible, e.g. https://…/v1
AI_API_KEY = os.environ.get("AI_API_KEY", "")
AI_MODEL = os.environ.get("AI_MODEL", "")             # e.g. qwen-3.5


def _int_or_none(name):
    """Read a non-negative integer cap from the environment; blank/unset/invalid
    → ``None`` (meaning unlimited)."""
    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    try:
        value = int(raw)
    except ValueError:
        return None
    return value if value >= 0 else None


def _int_or_default(name, default):
    """Read an integer from the environment; blank/unset/invalid → ``default``.

    Unlike ``_int_or_none``, this is for settings that need a real numeric
    value (not "unlimited") — e.g. a request timeout — so a malformed env var
    doesn't crash Django at startup.
    """
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


AI_TIMEOUT = _int_or_default("AI_TIMEOUT", 30)
# Upper bound on the model's reply length. Generous by default so a reasoning
# model still has room for its answer after any hidden "thinking" tokens.
AI_MAX_TOKENS = _int_or_default("AI_MAX_TOKENS", 2000)
# Reasoning models (e.g. Qwen3) otherwise spend the whole token budget on
# hidden reasoning and return an empty answer. For our structured JSON calls we
# don't want that reasoning, so ask the backend to disable it. Harmless for
# models that don't support the flag; set AI_DISABLE_THINKING=0 to send it off.
AI_DISABLE_THINKING = os.environ.get("AI_DISABLE_THINKING", "1") == "1"

# Prometheus scrape endpoint /metrics (basicbar_integrations.metrics): scrapers
# send "Authorization: Bearer <token>". Unset = endpoint off (404).
METRICS_TOKEN = os.environ.get("METRICS_TOKEN", "")

# Optional per-deployment caps on how many can be created. Unset = unlimited.
# Enforced when creating via the API (products, resources) or on first OIDC
# login (users); bulk imports and the shell are not capped.
MAX_RESOURCES = _int_or_none("MAX_RESOURCES")
MAX_PRODUCTS = _int_or_none("MAX_PRODUCTS")
MAX_USERS = _int_or_none("MAX_USERS")

# Logging. Django's default config (django.utils.log.DEFAULT_LOGGING) sends
# unhandled-exception tracebacks (logger "django.request") only to mail_admins
# when DEBUG is off — its console handler requires DEBUG — so a 500 under
# gunicorn left no trace in `docker compose logs backend`. Keep those defaults
# and add:
# - a stderr handler for django.request ERRORs (500s with traceback), active
#   only when DEBUG is off (with DEBUG on Django's console handler already
#   prints them, so nothing is duplicated). django.server (runserver only) keeps
#   its default handler, which already writes to stderr regardless of DEBUG.
# - a stderr handler on the root logger for the project's own loggers, level
#   from LOG_LEVEL (default WARNING). The "django" logger stops propagating to
#   root so Django's records aren't printed twice and 4xx warnings stay off.
# Nothing new is logged: these are the records Django already produces.
LOG_LEVEL = os.environ.get("LOG_LEVEL", "WARNING").strip().upper() or "WARNING"
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {
        "require_debug_false": {"()": "django.utils.log.RequireDebugFalse"},
        "require_debug_true": {"()": "django.utils.log.RequireDebugTrue"},
    },
    "formatters": {
        "stderr": {
            "format": "{asctime} {levelname} {name} {message}",
            "style": "{",
        },
        "django.server": {
            "()": "django.utils.log.ServerFormatter",
            "format": "[{server_time}] {message}",
            "style": "{",
        },
    },
    "handlers": {
        # Django's defaults, redeclared because LOGGING replaces the handler set.
        "console": {
            "level": "INFO",
            "filters": ["require_debug_true"],
            "class": "logging.StreamHandler",
        },
        "django.server": {
            "level": "INFO",
            "class": "logging.StreamHandler",
            "formatter": "django.server",
        },
        "mail_admins": {
            "level": "ERROR",
            "filters": ["require_debug_false"],
            "class": "django.utils.log.AdminEmailHandler",
        },
        "stderr_errors": {
            "level": "ERROR",
            "filters": ["require_debug_false"],
            "class": "logging.StreamHandler",
            "stream": "ext://sys.stderr",
            "formatter": "stderr",
        },
        "stderr": {
            "class": "logging.StreamHandler",
            "stream": "ext://sys.stderr",
            "formatter": "stderr",
        },
    },
    "root": {"handlers": ["stderr"], "level": LOG_LEVEL},
    "loggers": {
        "django": {
            "handlers": ["console", "mail_admins"],
            "level": "INFO",
            "propagate": False,
        },
        "django.request": {"handlers": ["stderr_errors"], "propagate": True},
        "django.server": {
            "handlers": ["django.server"],
            "level": "INFO",
            "propagate": False,
        },
    },
}

STATIC_URL = "static/"
# Target for `collectstatic` in production (served by the reverse proxy).
STATIC_ROOT = BASE_DIR / "staticfiles"

# Uploaded media (product/product type/section/pool images).
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

# Behind a TLS-terminating reverse proxy (e.g. Caddy) in production: trust its
# forwarded host/scheme so absolute URLs use https, and require secure cookies.
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    USE_X_FORWARDED_HOST = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True

# LTI launches may run inside an LMS iframe; a session cookie set there needs
# SameSite=None (+ Secure, i.e. HTTPS). Default stays Lax — the launch pages
# send learners and lecturers on in a new tab anyway (docs/INSTALL.md).
def parse_samesite(raw):
    """``SESSION_COOKIE_SAMESITE`` env value → Django's spelling (any case;
    empty = ``Lax``). Unknown values fail loudly instead of silently
    sending an invalid cookie attribute."""
    value = (raw or "").strip() or "Lax"
    canonical = {"lax": "Lax", "strict": "Strict", "none": "None"}.get(value.lower())
    if canonical is None:
        from django.core.exceptions import ImproperlyConfigured

        raise ImproperlyConfigured(
            f"SESSION_COOKIE_SAMESITE must be Lax, Strict or None, not {raw!r}."
        )
    return canonical


SESSION_COOKIE_SAMESITE = parse_samesite(os.environ.get("SESSION_COOKIE_SAMESITE"))
if SESSION_COOKIE_SAMESITE == "None":
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SAMESITE = "None"
    CSRF_COOKIE_SECURE = True

# Caches. "default" is shared by all gunicorn workers (database table, created
# by the lti app's migration): pylti1p3 keeps the OIDC state/nonce there
# between /lti/login/ and /lti/launch/ (basicbar_lti.launch_storage() uses the
# "default" alias), and the two requests may hit different workers. MAX_ENTRIES
# is generous so a whole course launching at once never culls a pending state.
# The request throttles (admin login, CSP reports) keep a per-process LocMem
# alias: they rely on incr() keeping a fixed window (DatabaseCache.incr is
# get+set and would restart the timeout on every hit).
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.db.DatabaseCache",
        "LOCATION": "django_cache",
        "OPTIONS": {"MAX_ENTRIES": 50000},
    },
    "throttle": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "ausleihbar-throttle",
    },
}

# App-specific cookie names. Browsers share cookies per host regardless of
# port, so other Django apps on the same host (e.g. other tools on localhost
# during development) would otherwise overwrite "sessionid"/"csrftoken" and log
# the user out. Changing these signs everyone out once. The SPA reads the CSRF
# cookie by name (frontend/src/api.ts CSRF_COOKIE_NAME).
SESSION_COOKIE_NAME = "ausleihbar_sessionid"
CSRF_COOKIE_NAME = "ausleihbar_csrftoken"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Allow the React/Vite dev server to call the API during development.
CORS_ALLOWED_ORIGINS = _env_list(
    "CORS_ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
)
# The SPA calls the API with the session cookie (same-site localhost).
CORS_ALLOW_CREDENTIALS = True
# X-Pool-Scope: "all" widens an admin's default lending-area pool scope.
CORS_ALLOW_HEADERS = (*default_headers, "x-pool-scope", "if-none-match")
CORS_EXPOSE_HEADERS = ["ETag", "Retry-After"]
# Cross-origin POSTs from the SPA carry the CSRF token; trust its origin.
CSRF_TRUSTED_ORIGINS = _env_list(
    "CSRF_TRUSTED_ORIGINS", "http://localhost:5173,http://localhost:8000"
)

REST_FRAMEWORK = {
    # Session auth only. DRF's default also enables BasicAuthentication, which
    # would expose every endpoint to password guessing against the break-glass
    # superuser (ModelBackend) — without rate limiting and bypassing CSRF.
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PAGINATION_CLASS": "config.pagination.StandardPagination",
    "PAGE_SIZE": 25,
    # Turns an unhandled IntegrityError (e.g. a unique collision with a
    # trashed row the default manager can't see) into a clean 400.
    "EXCEPTION_HANDLER": "common.exceptions.exception_handler",
}

# --- Email / notifications (Roadmap area G) ---
# Console backend in dev prints mails to the backend log; set EMAIL_BACKEND to
# the SMTP backend plus the EMAIL_HOST/* vars in production. The test runner
# swaps in the locmem backend automatically.
EMAIL_BACKEND = os.environ.get(
    "EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend"
)
EMAIL_HOST = os.environ.get("EMAIL_HOST", "localhost")
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "25"))
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = os.environ.get("EMAIL_USE_TLS", "0") == "1"
# A hung SMTP connection would otherwise block a confirm/submit request (or
# the send_confirmation_mails command) indefinitely; a plain constant is
# enough here, so no new env var is needed (M2).
EMAIL_TIMEOUT = 15
DEFAULT_FROM_EMAIL = os.environ.get(
    "DEFAULT_FROM_EMAIL", "Ausleihbar <noreply@ausleihbar.local>"
)
# Public base URL of the shop, used for links inside notification emails.
SHOP_BASE_URL = os.environ.get("SHOP_BASE_URL", "http://localhost:5173")
# Local hour (Europe/Berlin) from which `desks_daily` sends the desksharing
# daily summary mails (once per person and day).
DESKS_SUMMARY_HOUR = int(os.environ.get("DESKS_SUMMARY_HOUR", "7"))

# --- Authentication / OIDC (ADR-0004) ---
# OIDC is the primary login; Django's ModelBackend stays as a local dev /
# break-glass fallback (e.g. the bootstrap superuser from `createsuperuser`).
AUTHENTICATION_BACKENDS = [
    "basicbar_auth.oidc.OIDCBackend",
    "django.contrib.auth.backends.ModelBackend",
]

# Brute-force throttle for the password login at /django-admin/login/
# (accounts.admin_throttle). After this many failures per (client IP, username)
# within the window, further attempts are refused until the window ends; the
# client IP alone gets a 4x larger budget. Counters live in the "throttle"
# cache (a per-gunicorn-worker LocMemCache), so the reverse proxy's
# IP allowlist for /django-admin/ stays the primary control.
ADMIN_LOGIN_MAX_ATTEMPTS = _int_or_default("ADMIN_LOGIN_MAX_ATTEMPTS", 5)
ADMIN_LOGIN_WINDOW_SECONDS = _int_or_default("ADMIN_LOGIN_WINDOW_SECONDS", 900)

OIDC_RP_CLIENT_ID = os.environ.get("OIDC_RP_CLIENT_ID", "")
OIDC_RP_CLIENT_SECRET = os.environ.get("OIDC_RP_CLIENT_SECRET", "")
OIDC_RP_SIGN_ALGO = "RS256"
# Keep the ID token in the session so logout can send it as id_token_hint.
OIDC_STORE_ID_TOKEN = True

# Endpoints: set them explicitly, or set OIDC_OP_ISSUER to derive them from the
# provider's discovery document. Explicit values always win (needed for the
# local browser/backchannel split). Switching provider = change these env vars.
OIDC_OP_ISSUER = os.environ.get("OIDC_OP_ISSUER", "")
OIDC_OP_AUTHORIZATION_ENDPOINT = os.environ.get("OIDC_OP_AUTHORIZATION_ENDPOINT", "")
OIDC_OP_TOKEN_ENDPOINT = os.environ.get("OIDC_OP_TOKEN_ENDPOINT", "")
OIDC_OP_USER_ENDPOINT = os.environ.get("OIDC_OP_USER_ENDPOINT", "")
OIDC_OP_JWKS_ENDPOINT = os.environ.get("OIDC_OP_JWKS_ENDPOINT", "")
OIDC_OP_LOGOUT_ENDPOINT = os.environ.get("OIDC_OP_LOGOUT_ENDPOINT", "")

if OIDC_OP_ISSUER and not OIDC_OP_AUTHORIZATION_ENDPOINT:
    from basicbar_auth.discovery import discover_endpoints

    _discovered = discover_endpoints(OIDC_OP_ISSUER)
    OIDC_OP_AUTHORIZATION_ENDPOINT = _discovered.get("authorization_endpoint", "")
    OIDC_OP_TOKEN_ENDPOINT = OIDC_OP_TOKEN_ENDPOINT or _discovered.get("token_endpoint", "")
    OIDC_OP_USER_ENDPOINT = OIDC_OP_USER_ENDPOINT or _discovered.get("userinfo_endpoint", "")
    OIDC_OP_JWKS_ENDPOINT = OIDC_OP_JWKS_ENDPOINT or _discovered.get("jwks_uri", "")
    OIDC_OP_LOGOUT_ENDPOINT = OIDC_OP_LOGOUT_ENDPOINT or _discovered.get("end_session_endpoint", "")

OIDC_OP_LOGOUT_URL_METHOD = "basicbar_auth.oidc.provider_logout_url"

# Claim mapping (provider-agnostic; defaults are standard OIDC claim names).
OIDC_CLAIM_USERNAME = os.environ.get("OIDC_CLAIM_USERNAME", "preferred_username")
OIDC_CLAIM_EMAIL = os.environ.get("OIDC_CLAIM_EMAIL", "email")
OIDC_CLAIM_FIRST_NAME = os.environ.get("OIDC_CLAIM_FIRST_NAME", "given_name")
OIDC_CLAIM_LAST_NAME = os.environ.get("OIDC_CLAIM_LAST_NAME", "family_name")
# Group/role claim, and the group that grants Django admin (empty = disabled,
# admins then managed manually via Django admin / a createsuperuser account).
OIDC_GROUPS_CLAIM = os.environ.get("OIDC_GROUPS_CLAIM", "groups")
OIDC_ADMIN_GROUP = os.environ.get("OIDC_ADMIN_GROUP", "")

# Where to send the browser after login/logout (the SPA).
LOGIN_REDIRECT_URL = os.environ.get("OIDC_LOGIN_REDIRECT_URL", "http://localhost:5173/")
LOGOUT_REDIRECT_URL = os.environ.get("OIDC_LOGOUT_REDIRECT_URL", "http://localhost:5173/")
# On a failed/declined login (incl. a silent prompt=none attempt with no IdP
# session) send the browser back to the SPA with a marker, so the landing page
# shows instead of erroring and does not retry the silent login.
LOGIN_REDIRECT_URL_FAILURE = LOGIN_REDIRECT_URL.rstrip("/") + "/?sso=failed"
