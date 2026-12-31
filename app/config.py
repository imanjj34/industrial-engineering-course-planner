import os
from datetime import timedelta


def _env_bool(name, default=False):
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes"}


_ON_RAILWAY = bool(
    os.environ.get("RAILWAY_ENVIRONMENT")
    or os.environ.get("RAILWAY_PROJECT_ID")
    or os.environ.get("RAILWAY_PUBLIC_DOMAIN")
)


def _database_uri():
    url = os.environ.get("DATABASE_URL", "").strip()
    if url:
        return url
    if _ON_RAILWAY or os.path.isdir("/data"):
        return "sqlite:////data/app.db"
    return "sqlite:///app.db"


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY")
    SQLALCHEMY_DATABASE_URI = _database_uri()
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    # Units of elective courses a student must pass (the rest are mandatory).
    ELECTIVE_UNITS_REQUIRED = int(os.environ.get("ELECTIVE_UNITS_REQUIRED", 22))
    # HTTPS rules (see app/security.py)
    FORCE_HTTPS = _env_bool("FORCE_HTTPS", default=False)
    ADMIN_REQUIRE_HTTPS = _env_bool("ADMIN_REQUIRE_HTTPS", default=True)
    TRUST_PROXY = _env_bool("TRUST_PROXY", default=_ON_RAILWAY)
    HSTS_SECONDS = int(os.environ.get("HSTS_SECONDS", 0))
    # Student logins are permanent sessions (see student login): the cookie
    # survives closing the browser for this long. Admin and guest sessions
    # stay browser-session cookies.
    PERMANENT_SESSION_LIFETIME = timedelta(
        days=int(os.environ.get("SESSION_LIFETIME_DAYS", "30"))
    )
    # Guest accounts inactive for longer than this are removed (see
    # app/services/guest_cleanup.py). 0 or less disables the cleanup.
    GUEST_INACTIVE_DAYS = int(os.environ.get("GUEST_INACTIVE_DAYS", "90"))
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _env_bool("SESSION_COOKIE_SECURE", default=_ON_RAILWAY)
    WTF_CSRF_ENABLED = True
    MAX_CONTENT_LENGTH = int(os.environ.get("MAX_UPLOAD_SIZE", 5 * 1024 * 1024))
    ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME")
    ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD")
    ADMIN_PASSWORD_HASH = os.environ.get("ADMIN_PASSWORD_HASH")
    RATELIMIT_STORAGE_URI = os.environ.get("RATELIMIT_STORAGE_URI", "memory://")
