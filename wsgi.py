"""WSGI entry point for Railway deployment.

Creates the Flask app using the application factory and exposes
it as `application` (gunicorn's default callable name).
"""
import os

from app import create_app
from app.config import Config


class RailwayConfig(Config):
    """Railway-specific overrides.

    Railway injects $PORT and provides persistent disk via a mounted volume.
    """
    TRUST_PROXY = True
    SESSION_COOKIE_SECURE = True
    SESSION_COOKIE_SAMESITE = "Lax"
    # Railway provides DATABASE_URL if you attach a PostgreSQL service.
    # For SQLite on persistent disk, set DATABASE_URL=sqlite:////data/app.db
    # and mount a Railway Disk at /data.


application = create_app(RailwayConfig)
app = application  # alias for compatibility

if __name__ == "__main__":
    application.run()
