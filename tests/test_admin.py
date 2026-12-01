import re
from io import BytesIO
from uuid import uuid4

import pytest

from app import create_app
from app.extensions import db
from app.models import Course, Offering
from scripts.generate_sample_excel import generate_sample_excel


@pytest.fixture
def admin_app():
    application = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "ADMIN_USERNAME": "admin",
            "ADMIN_PASSWORD": "initial-secret",
            "MAX_CONTENT_LENGTH": 1024 * 1024,
            "RATELIMIT_KEY_PREFIX": uuid4().hex,
        }
    )
    with application.app_context():
        db.create_all()

    yield application

    with application.app_context():
        db.session.remove()
        db.drop_all()


def csrf_token(client, url="/admin/login"):
    response = client.get(url)
    match = re.search(rb'name="csrf_token" value="([^"]+)"', response.data)
    assert match
    return match.group(1).decode()


def login(client):
    token = csrf_token(client)
    return client.post(
        "/admin/login",
        data={
            "csrf_token": token,
            "username": "admin",
            "password": "initial-secret",
        },
        follow_redirects=True,
    )


def test_admin_password_from_environment_is_hashed_and_login_is_csrf_protected(
    admin_app,
):
    password_hash = admin_app.config["ADMIN_PASSWORD_HASH"]
    assert password_hash != "initial-secret"
    assert admin_app.config["ADMIN_PASSWORD"] is None

    client = admin_app.test_client()
    assert client.get("/admin/").status_code == 302
    assert client.post(
        "/admin/login",
        data={"username": "admin", "password": "initial-secret"},
    ).status_code == 400
    assert "با موفقیت وارد شدید".encode() in login(client).data
    assert client.get("/admin/").status_code == 200


def test_login_is_rate_limited(admin_app):
    client = admin_app.test_client()
    token = csrf_token(client)
    for _ in range(5):
        response = client.post(
            "/admin/login",
            data={"csrf_token": token, "username": "admin", "password": "wrong"},
        )
        assert response.status_code == 200

    response = client.post(
        "/admin/login",
        data={"csrf_token": token, "username": "admin", "password": "wrong"},
    )
    assert response.status_code == 429


def test_upload_rejects_non_xlsx_and_renders_validation_errors_as_persian_table(
    admin_app,
):
    client = admin_app.test_client()
    login(client)
    token = csrf_token(client, "/admin/")

    wrong_extension = client.post(
        "/admin/",
        data={
            "csrf_token": token,
            "workbook": (BytesIO(b"content"), "term.xls"),
        },
        content_type="multipart/form-data",
    )
    assert wrong_extension.status_code == 200
    assert "فقط فایل".encode() in wrong_extension.data
    assert b"<table" in wrong_extension.data

    invalid_workbook = client.post(
        "/admin/",
        data={
            "csrf_token": token,
            "workbook": (BytesIO(b"not an xlsx"), "term.xlsx"),
        },
        content_type="multipart/form-data",
    )
    assert invalid_workbook.status_code == 200
    assert "خواندن فایل Excel ناموفق بود".encode() in invalid_workbook.data
    assert "شرح خطا".encode() in invalid_workbook.data


def test_upload_size_limit_and_sample_download(admin_app):
    client = admin_app.test_client()
    login(client)

    too_large = client.post(
        "/admin/",
        data={
            "csrf_token": csrf_token(client, "/admin/"),
            "workbook": (BytesIO(b"x" * (1024 * 1024 + 1)), "term.xlsx"),
        },
        content_type="multipart/form-data",
    )
    assert too_large.status_code == 413
    assert "حجم فایل".encode() in too_large.data

    sample = client.get("/admin/sample.xlsx")
    assert sample.status_code == 200
    assert sample.mimetype == (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert sample.data.startswith(b"PK")


def test_admin_stats_count_courses_groups_and_unique_instructors(admin_app):
    client = admin_app.test_client()
    login(client)
    with admin_app.app_context():
        db.session.add_all(
            [
                Course(code="1234567", name="ریاضی", total_units=3, course_type="پایه"),
                Course(code="2345678", name="آمار", total_units=3, course_type="اصلی"),
            ]
        )
        db.session.add_all(
            [
                Offering(course_code="1234567", group_number="01", instructor="دکتر الف"),
                Offering(course_code="1234567", group_number="02", instructor="دکتر الف"),
                Offering(course_code="2345678", group_number="01", instructor="دکتر ب"),
            ]
        )
        db.session.commit()

    response = client.get("/admin/stats")
    assert response.status_code == 200
    assert re.findall(rb'<div class="display-6">(\d+)</div>', response.data) == [
        b"2",
        b"3",
        b"2",
    ]


def test_generated_sample_workbook_uploads_successfully(admin_app, tmp_path):
    sample_path = generate_sample_excel(tmp_path / "term.xlsx")
    client = admin_app.test_client()
    login(client)
    with sample_path.open("rb") as source:
        response = client.post(
            "/admin/",
            data={
                "csrf_token": csrf_token(client, "/admin/"),
                "workbook": (source, "term.xlsx"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )

    assert response.status_code == 200
    assert "ورود اطلاعات انجام شد".encode() in response.data
    with admin_app.app_context():
        assert Course.query.count() == 15
        assert Offering.query.count() == 8
