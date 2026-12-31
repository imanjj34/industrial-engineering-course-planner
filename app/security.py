"""HTTP security: HTTPS rules, response headers and a nonce-based CSP.

A password can only be protected on the wire by TLS: the server has to see it
to check it, so the rule here is "never accept the admin login over plain HTTP
from another machine". Requests from the server itself (loopback) stay allowed
for local development.
"""

import ipaddress
import secrets

from flask import abort, current_app, g, redirect, render_template, request, session, url_for
from werkzeug.middleware.proxy_fix import ProxyFix

_PERMISSIONS = "camera=(), microphone=(), geolocation=(), payment=()"


def init_security(app):
    if app.config.get("TRUST_PROXY"):
        # behind Nginx/Railway/Gunicorn: believe X-Forwarded-Proto / -For / -Host once
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    app.jinja_env.globals["csp_nonce"] = lambda: g.get("csp_nonce", "")
    app.before_request(_guard_transport)
    app.register_error_handler(403, _forbidden)
    app.register_error_handler(404, _not_found)
    app.after_request(_add_headers)


def is_loopback(address):
    try:
        return ipaddress.ip_address(address or "").is_loopback
    except ValueError:
        return False


def _guard_transport():
    g.csp_nonce = secrets.token_urlsafe(16)
    if request.endpoint == "static" or request.path == "/health":
        return None
    secure = request.is_secure or is_loopback(request.remote_addr)
    if secure:
        return None
    if current_app.config.get("FORCE_HTTPS"):
        return redirect(request.url.replace("http://", "https://", 1), code=308)
    if request.blueprint == "admin" and current_app.config.get("ADMIN_REQUIRE_HTTPS", True):
        abort(403, description="admin-needs-https")
    return None


def _csp(nonce):
    return "; ".join(
        (
            "default-src 'self'",
            f"script-src 'self' 'nonce-{nonce}'",
            "style-src 'self' 'unsafe-inline'",
            "img-src 'self' data:",
            "font-src 'self'",
            "connect-src 'self'",
            "object-src 'none'",
            "base-uri 'self'",
            "form-action 'self'",
            "frame-ancestors 'none'",
        )
    )


def _add_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("Permissions-Policy", _PERMISSIONS)
    response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    response.headers.setdefault("Content-Security-Policy", _csp(g.get("csp_nonce", "")))
    if (
        request.endpoint == "static"
        and request.path == "/static/fonts/Vazirmatn-Regular.woff2"
    ):
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    if response.mimetype in {"text/html", "application/json"} and request.endpoint != "static":
        # pages show personal study data: never keep them in a shared cache
        response.headers["Cache-Control"] = "no-store"
    seconds = int(current_app.config.get("HSTS_SECONDS") or 0)
    if seconds and request.is_secure:
        response.headers.setdefault("Strict-Transport-Security", f"max-age={seconds}")
    return response


def _forbidden(error):
    https_only = getattr(error, "description", "") == "admin-needs-https"
    return (
        render_template(
            "errors/403.html",
            https_only=https_only,
            https_url=request.url.replace("http://", "https://", 1),
        ),
        403,
    )


def _not_found(error):
    """Unknown address: without a login cookie people land on the login page."""
    path = request.path
    if path.startswith("/admin"):
        if not session.get("admin_authenticated"):
            return redirect(url_for("admin.login"))
    elif not session.get("student_code") and not path.startswith("/static"):
        return redirect(url_for("student.login"))
    return render_template("errors/404.html"), 404
