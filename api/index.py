"""Serverless entry point for Vercel / Netlify Python runtimes.

Exposes the Flask app as a WSGI callable named `app`.
Set DATABASE_URL to a PostgreSQL connection string (Neon, Supabase, Railway, etc.)
and SECRET_KEY / ADMIN_* via platform environment variables.
"""
from app import create_app

app = create_app()

# Export for WSGI-compatible serverless platforms
application = app

if __name__ == "__main__":
    app.run()
