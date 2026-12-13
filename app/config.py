import os


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY")
    # Serverless: use PostgreSQL (Neon/Supabase/Render). SQLite (default) does
    # not persist across serverless invocations — only use it for local dev.
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL", "sqlite:///app.db"
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    # Units of elective courses a student must pass (the rest are mandatory).
    ELECTIVE_UNITS_REQUIRED = int(os.environ.get("ELECTIVE_UNITS_REQUIRED", 22))
    # HTTPS rules (see app/security.py). Serverless platforms terminate TLS at
    # the edge, so trust the proxy and mark session cookies secure by default.
    FORCE_HTTPS = os.environ.get("FORCE_HTTPS", "").lower() in {"1", "true", "yes"}
    ADMIN_REQUIRE_HTTPS = os.environ.get("ADMIN_REQUIRE_HTTPS", "1").lower() not in {"0", "false", "no"}
    TRUST_PROXY = os.environ.get("TRUST_PROXY", "1").lower() in {"1", "true", "yes"}
    HSTS_SECONDS = int(os.environ.get("HSTS_SECONDS", 0))
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "1").lower() in {
        "1",
        "true",
        "yes",
    }
    WTF_CSRF_ENABLED = True
    MAX_CONTENT_LENGTH = int(os.environ.get("MAX_UPLOAD_SIZE", 5 * 1024 * 1024))
    ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME")
    ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD")
    ADMIN_PASSWORD_HASH = os.environ.get("ADMIN_PASSWORD_HASH")
    RATELIMIT_STORAGE_URI = os.environ.get("RATELIMIT_STORAGE_URI", "memory://")
