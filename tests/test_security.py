import re
from pathlib import Path
from uuid import uuid4

import pytest

from app import create_app
from app.extensions import db

REMOTE = {"REMOTE_ADDR": "192.168.1.20"}          # another machine on the LAN


def make_app(**overrides):
    config = {
        "TESTING": True,
        "SECRET_KEY": "security-test-secret",
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
        "ADMIN_USERNAME": "admin",
        "ADMIN_PASSWORD": "a-long-admin-password",
        # a fresh key prefix isolates this app from the shared limiter; never switch it off
        "RATELIMIT_KEY_PREFIX": uuid4().hex,
        **overrides,
    }
    application = create_app(config)
    with application.app_context():
        db.create_all()
    return application


def csrf(client, url="/admin/login", **kwargs):
    html = client.get(url, **kwargs).get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def test_security_headers_and_nonce_csp_on_every_page():
    client = make_app().test_client()
    response = client.get("/login")
    headers = response.headers
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["X-Frame-Options"] == "DENY"
    assert headers["Referrer-Policy"] == "same-origin"
    assert headers["Cache-Control"] == "no-store"
    csp = headers["Content-Security-Policy"]
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp and "object-src 'none'" in csp
    assert "'unsafe-inline'" not in csp.split("script-src")[1].split(";")[0]      # scripts: nonce only
    assert "Strict-Transport-Security" not in headers                            # plain http, HSTS off


def test_local_font_is_preloaded_and_cached_for_its_version():
    client = make_app().test_client()
    page = client.get("/login").get_data(as_text=True)
    font_url = "/static/fonts/Vazirmatn-Regular.woff2?v=1"
    assert f'href="{font_url}"' in page
    assert 'as="font" type="font/woff2" crossorigin' in page

    css = client.get("/static/css/app.css").get_data(as_text=True)
    assert 'url("../fonts/Vazirmatn-Regular.woff2?v=1")' in css
    assert "font-display: optional" in css

    font = client.get(font_url)
    assert font.status_code == 200
    assert font.headers["Cache-Control"] == "public, max-age=31536000, immutable"


def test_each_response_gets_a_fresh_nonce_that_inline_scripts_use():
    client = make_app().test_client()
    first = client.get("/login").headers["Content-Security-Policy"]
    second = client.get("/login").headers["Content-Security-Policy"]
    assert re.search(r"'nonce-([\w-]+)'", first).group(1) != re.search(r"'nonce-([\w-]+)'", second).group(1)


def test_templates_have_no_inline_event_handlers_and_inline_scripts_carry_a_nonce():
    for path in Path("app/templates").rglob("*.html"):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"\son(click|submit|change|load|error|input)=", text), path
        assert "javascript:" not in text, path
        for tag in re.findall(r"<script(?![^>]*\bsrc=)([^>]*)>", text):
            assert "application/json" in tag or "nonce=" in tag, (path, tag)


def test_admin_login_is_refused_over_plain_http_from_another_machine():
    client = make_app().test_client()
    page = client.get("/admin/login", environ_overrides=REMOTE)
    assert page.status_code == 403
    assert "HTTPS".encode() in page.data and b"https://" in page.data
    blocked = client.post(
        "/admin/login",
        data={"username": "admin", "password": "a-long-admin-password"},
        environ_overrides=REMOTE,
    )
    assert blocked.status_code == 403                       # the password is never even read


def test_admin_works_over_https_even_from_another_machine_and_from_localhost_over_http():
    client = make_app().test_client()
    secure = client.get("/admin/login", environ_overrides=REMOTE, base_url="https://planner.example")
    assert secure.status_code == 200
    assert client.get("/admin/login").status_code == 200       # loopback (the server itself)


def test_behind_a_proxy_x_forwarded_proto_https_counts_as_secure_only_when_trusted():
    trusted = make_app(TRUST_PROXY=True).test_client()
    headers = {"X-Forwarded-Proto": "https"}
    assert trusted.get("/admin/login", environ_overrides=REMOTE, headers=headers).status_code == 200
    untrusted = make_app().test_client()
    assert untrusted.get("/admin/login", environ_overrides=REMOTE, headers=headers).status_code == 403


def test_admin_https_requirement_can_be_switched_off_explicitly():
    client = make_app(ADMIN_REQUIRE_HTTPS=False).test_client()
    assert client.get("/admin/login", environ_overrides=REMOTE).status_code == 200


def test_force_https_redirects_remote_plain_http_but_not_localhost():
    client = make_app(FORCE_HTTPS=True).test_client()
    moved = client.get("/login", environ_overrides=REMOTE)
    assert moved.status_code == 308 and moved.location.startswith("https://")
    assert client.get("/login").status_code == 200


def test_hsts_is_sent_only_over_https_and_when_enabled():
    client = make_app(HSTS_SECONDS=31536000).test_client()
    assert client.get("/login", base_url="https://planner.example").headers["Strict-Transport-Security"] == "max-age=31536000"
    assert "Strict-Transport-Security" not in client.get("/login").headers


def test_admin_login_checks_name_and_password_and_the_plain_password_is_not_kept(monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "a-long-admin-password")
    application = make_app()
    assert application.config["ADMIN_PASSWORD"] is None             # only the hash is kept
    import os

    assert "ADMIN_PASSWORD" not in os.environ
    client = application.test_client()
    token = csrf(client)
    wrong_name = client.post("/admin/login", data={"csrf_token": token, "username": "root", "password": "a-long-admin-password"})
    wrong_pass = client.post("/admin/login", data={"csrf_token": token, "username": "admin", "password": "nope"})
    assert wrong_name.status_code == 200 and wrong_pass.status_code == 200      # same answer for both
    good = client.post("/admin/login", data={"csrf_token": token, "username": "admin", "password": "a-long-admin-password"})
    assert good.status_code == 302


def test_session_cookie_flags():
    application = make_app()
    assert application.config["SESSION_COOKIE_HTTPONLY"] is True
    assert application.config["SESSION_COOKIE_SAMESITE"] in {"Lax", "Strict"}


def test_server_errors_do_not_echo_posted_passwords(caplog):
    client = make_app().test_client()
    token = csrf(client)
    client.post("/admin/login", data={"csrf_token": token, "username": "admin", "password": "super-secret-pass"})
    assert "super-secret-pass" not in caplog.text
