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
        b"0",
        b"0",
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
    assert "بارگذاری شد".encode() in response.data
    with admin_app.app_context():
        assert Course.query.count() == 15
        assert Offering.query.count() == 8


# ---- charts per entry year, guest switch, Markdown help ----

def _upload(client, path, **fields):
    with path.open("rb") as source:
        return client.post(
            "/admin/",
            data={"csrf_token": csrf_token(client, "/admin/"), "workbook": (source, "t.xlsx"), **fields},
            content_type="multipart/form-data",
            follow_redirects=True,
        )


def test_each_chart_has_its_own_workbook_and_replacing_one_keeps_the_other(admin_app, tmp_path):
    from app.models import Chart

    sample = generate_sample_excel(tmp_path / "term.xlsx")
    client = admin_app.test_client()
    login(client)
    _upload(client, sample, chart_id="new", entry_prefix="403", title="ورودی ۱۴۰۳")
    _upload(client, sample, chart_id="new", entry_prefix="404", title="ورودی ۱۴۰۴")
    with admin_app.app_context():
        charts = {c.entry_prefix: c.id for c in Chart.query.all()}
        assert set(charts) == {"403", "404"}
        assert Course.query.filter_by(chart_id=charts["403"]).count() == 15
        assert Course.query.filter_by(chart_id=charts["404"]).count() == 15
        victim = Course.query.filter_by(chart_id=charts["404"]).first()
        db.session.delete(victim)                      # a marker only chart 404 has
        db.session.commit()
        assert Course.query.filter_by(chart_id=charts["404"]).count() == 14
    # re-uploading chart 403 replaces only that chart
    _upload(client, sample, chart_id=str(charts["403"]))
    with admin_app.app_context():
        assert Course.query.filter_by(chart_id=charts["403"]).count() == 15
        assert Offering.query.filter_by(chart_id=charts["403"]).count() == 8
        assert Course.query.filter_by(chart_id=charts["404"]).count() == 14   # untouched


def test_prefix_must_be_three_digits_and_unique(admin_app, tmp_path):
    sample = generate_sample_excel(tmp_path / "term.xlsx")
    client = admin_app.test_client()
    login(client)
    bad = _upload(client, sample, chart_id="new", entry_prefix="40")
    assert "سه رقم".encode() in bad.data
    _upload(client, sample, chart_id="new", entry_prefix="403", title="الف")
    clash = _upload(client, sample, chart_id="new", entry_prefix="403", title="ب")
    assert "قبلاً چارت دیگری".encode() in clash.data
    from app.models import Chart

    with admin_app.app_context():
        assert Chart.query.count() == 1


def test_a_failed_upload_does_not_leave_an_empty_chart(admin_app, tmp_path):
    from openpyxl import Workbook

    from app.models import Chart

    path = tmp_path / "broken.xlsx"
    Workbook().save(path)                      # no required sheets
    client = admin_app.test_client()
    login(client)
    response = _upload(client, path, chart_id="new", entry_prefix="405", title="خراب")
    assert "شیت".encode() in response.data
    with admin_app.app_context():
        assert Chart.query.count() == 0


def test_deleting_a_chart_removes_its_catalog_and_unlinks_students(admin_app, tmp_path):
    from app.models import Chart, Student

    sample = generate_sample_excel(tmp_path / "term.xlsx")
    client = admin_app.test_client()
    login(client)
    _upload(client, sample, chart_id="new", entry_prefix="403", title="ورودی ۱۴۰۳")
    with admin_app.app_context():
        chart = Chart.query.one()
        db.session.add(Student(student_code="40343363", chart_id=chart.id))
        db.session.commit()
        chart_id = chart.id
    client.post(f"/admin/charts/{chart_id}/delete",
                data={"csrf_token": csrf_token(client, "/admin/")})
    with admin_app.app_context():
        assert Chart.query.count() == 0 and Course.query.count() == 0 and Offering.query.count() == 0
        assert db.session.get(Student, "40343363").chart_id is None


def test_guest_mode_switch_in_the_admin_panel(admin_app):
    from app.services.charts import guest_mode_enabled

    client = admin_app.test_client()
    login(client)
    with admin_app.app_context():
        assert guest_mode_enabled() is False
    client.post("/admin/settings", data={"csrf_token": csrf_token(client, "/admin/settings"), "guest_mode": "on", "autosave_seconds": "5"})
    with admin_app.app_context():
        assert guest_mode_enabled() is True
    client.post("/admin/settings", data={"csrf_token": csrf_token(client, "/admin/settings"), "autosave_seconds": "5"})
    with admin_app.app_context():
        assert guest_mode_enabled() is False


def test_admin_pages_require_login(admin_app):
    client = admin_app.test_client()
    for url in ("/admin/settings", "/admin/help"):
        assert client.get(url).status_code == 302


def test_help_markdown_is_edited_in_admin_and_shown_to_students_without_raw_html(admin_app):
    client = admin_app.test_client()
    login(client)
    default_page = admin_app.test_client().get("/help")
    assert default_page.status_code == 200 and "راهنمای دریافت اطلاعات از گلستان".encode() in default_page.data

    text = "# عنوان من\n\n1. مرحلهٔ **اول**\n\n<script>alert(1)</script>\n\n![شکل](/static/help/a.png)\n"
    client.post("/admin/help", data={"csrf_token": csrf_token(client, "/admin/help"),
                                      "markdown": text, "action": "save"})
    page = admin_app.test_client().get("/help").get_data(as_text=True)
    assert "<h1>عنوان من</h1>" in page and "<strong>اول</strong>" in page
    assert "<script>alert(1)</script>" not in page and "&lt;script&gt;" in page
    assert '<img src="/static/help/a.png"' in page


def test_help_markdown_can_be_uploaded_previewed_and_reset(admin_app):
    client = admin_app.test_client()
    login(client)
    token = csrf_token(client, "/admin/help")
    client.post("/admin/help", data={"csrf_token": token, "action": "save",
                                      "markdown_file": (BytesIO("# از فایل".encode("utf-8")), "g.md")},
                content_type="multipart/form-data")
    assert "<h1>از فایل</h1>" in admin_app.test_client().get("/help").get_data(as_text=True)
    preview = client.post("/admin/help", data={"csrf_token": token, "action": "preview", "markdown": "## فقط پیش‌نمایش"})
    assert "<h2>فقط پیش‌نمایش</h2>" in preview.get_data(as_text=True)
    assert "فقط پیش‌نمایش" not in admin_app.test_client().get("/help").get_data(as_text=True)
    wrong = client.post("/admin/help", data={"csrf_token": token, "action": "save",
                                              "markdown_file": (BytesIO(b"x"), "g.exe")},
                        content_type="multipart/form-data")
    assert "فقط فایل".encode() in wrong.data
    client.post("/admin/help", data={"csrf_token": token, "action": "reset"})
    assert "از فایل" not in admin_app.test_client().get("/help").get_data(as_text=True)


def test_autosave_interval_is_an_admin_setting_with_limits(admin_app):
    from app.services.charts import autosave_seconds

    client = admin_app.test_client()
    login(client)
    token = csrf_token(client, "/admin/settings")
    with admin_app.app_context():
        assert autosave_seconds() == 1                      # default
    client.post("/admin/settings", data={"csrf_token": token, "autosave_seconds": "7"})
    with admin_app.app_context():
        assert autosave_seconds() == 7
    for bad in ("0", "31", "abc", ""):
        rejected = client.post("/admin/settings", data={"csrf_token": token, "autosave_seconds": bad}, follow_redirects=True)
        assert "بین 1 تا 30".encode() in rejected.data
    with admin_app.app_context():
        assert autosave_seconds() == 7                      # unchanged by invalid input


def test_elective_units_are_stored_per_chart_and_validated(admin_app, tmp_path):
    from app.models import Chart

    sample = generate_sample_excel(tmp_path / "term.xlsx")
    client = admin_app.test_client()
    login(client)
    _upload(client, sample, chart_id="new", entry_prefix="403", title="الف", elective_units="18")
    _upload(client, sample, chart_id="new", entry_prefix="404", title="ب")
    bad = _upload(client, sample, chart_id="new", entry_prefix="405", title="ج", elective_units="999")
    assert "بین ۰ تا ۸۰".encode() in bad.data
    with admin_app.app_context():
        values = {c.entry_prefix: c.elective_units for c in Chart.query.all()}
    assert values == {"403": 18, "404": None}
