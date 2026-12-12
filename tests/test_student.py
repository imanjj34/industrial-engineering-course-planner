from io import BytesIO
import re
import sqlite3
from uuid import uuid4

import pytest
from flask import request
from sqlalchemy import inspect

from app import create_app
from app.extensions import db
from app.models import Chart
from app.models import (
    Chart,
    Course,
    Offering,
    PassedCourse,
    PreRegistered,
    PreRegisteredCourse,
    Student,
)
from app.services.golestan_parser import GolestanParseError, ParsedGolestanPdf


@pytest.fixture
def student_app():
    application = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "student-test-secret",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "RATELIMIT_KEY_PREFIX": uuid4().hex,
        }
    )
    with application.app_context():
        db.create_all()
        db.session.add(Chart(id=1, title="چارت آزمایشی", entry_prefix="123"))
        db.session.commit()

    yield application

    with application.app_context():
        db.session.remove()
        db.drop_all()


def csrf_token(client, url="/login"):
    response = client.get(url, follow_redirects=True)   # logged-in clients are sent home
    match = re.search(rb'name="csrf_token" value="([^"]+)"', response.data)
    assert match
    return match.group(1).decode()


def login(client, student_code="12345678"):
    return client.post(
        "/login",
        data={"csrf_token": csrf_token(client), "student_code": student_code},
    )


def test_student_login_validates_code_and_uses_a_fresh_secure_session(student_app):
    client = student_app.test_client()
    invalid = client.post(
        "/login",
        data={"csrf_token": csrf_token(client), "student_code": "1234"},
    )
    assert invalid.status_code == 200
    assert "دقیقاً ۸ رقم".encode() in invalid.data

    response = login(client, "۱۲۳۴۵۶۷۸")
    assert response.status_code == 302
    assert response.location.endswith("/home")
    assert "HttpOnly" in response.headers["Set-Cookie"]
    assert "SameSite=Lax" in response.headers["Set-Cookie"]
    with client.session_transaction() as browser_session:
        assert dict(browser_session) == {"student_code": "12345678"}
    with student_app.app_context():
        student = db.session.get(Student, "12345678")
        assert student.previous_gpa is None


def test_login_is_csrf_protected_and_rate_limited(student_app):
    client = student_app.test_client()
    assert client.post("/login", data={"student_code": "12345678"}).status_code == 400
    token = csrf_token(client)
    for _ in range(5):
        response = client.post(
            "/login", data={"csrf_token": token, "student_code": "invalid"}
        )
        assert response.status_code == 200
    assert (
        client.post("/login", data={"csrf_token": token, "student_code": "invalid"}).status_code
        == 429
    )


def test_profile_requires_login_and_displays_courses_grouped_by_term(student_app):
    client = student_app.test_client()
    assert client.get("/profile").status_code == 302
    login(client)
    with student_app.app_context():
        db.session.add_all(
            [
                Course(
                    code="1234567",
                    name="ریاضی",
                    total_units=3,
                    course_type="پایه",
                    term_number=1,
                ),
                Course(
                    code="2345678",
                    name="فیزیک",
                    total_units=3,
                    course_type="پایه",
                    term_number=2,
                ),
                Course(
                    code="3456789",
                    name="آمار",
                    total_units=2,
                    course_type="اصلی",
                ),
            ]
        )
        db.session.commit()

    response = client.get("/profile")
    assert response.status_code == 200
    assert "ترم 1".encode() in response.data
    assert "ترم 2".encode() in response.data
    assert "ترم نامشخص".encode() in response.data
    assert b'type="search"' in response.data
    assert b'group-select-all' in response.data


def test_profile_saves_only_valid_gpa_and_passed_course_codes(student_app):
    client = student_app.test_client()
    login(client)
    with student_app.app_context():
        db.session.add_all(
            [
                Course(code="1234567", name="ریاضی", total_units=3, course_type="پایه"),
                Course(code="2345678", name="فیزیک", total_units=3, course_type="پایه"),
            ]
        )
        db.session.commit()

    token = csrf_token(client, "/profile")
    invalid_gpa = client.post(
        "/profile",
        data={
            "csrf_token": token,
            "completed_previous_term": "yes",
            "previous_gpa": "20.1",
            "passed_course_codes": ["1234567"],
        },
        follow_redirects=True,
    )
    assert "بین ۰ تا ۲۰".encode() in invalid_gpa.data
    with student_app.app_context():
        assert db.session.get(Student, "12345678").previous_gpa is None
        assert PassedCourse.query.count() == 0

    saved = client.post(
        "/profile",
        data={
            "csrf_token": csrf_token(client, "/profile"),
            "completed_previous_term": "yes",
            "previous_gpa": "0",
            "passed_course_codes": ["1234567"],
        },
        follow_redirects=True,
    )
    assert "اطلاعات دروس گذرانده و معدل ذخیره شد".encode() in saved.data
    with student_app.app_context():
        student = db.session.get(Student, "12345678")
        assert student.previous_gpa == 0
        assert [row.course_code for row in PassedCourse.query.all()] == ["1234567"]

    upper_boundary = client.post(
        "/profile",
        data={
            "csrf_token": csrf_token(client, "/profile"),
            "completed_previous_term": "yes",
            "previous_gpa": "20",
            "passed_course_codes": ["1234567"],
        },
        follow_redirects=True,
    )
    assert "اطلاعات دروس گذرانده و معدل ذخیره شد".encode() in upper_boundary.data
    with student_app.app_context():
        assert db.session.get(Student, "12345678").previous_gpa == 20

    # the GPA is always required now (course selection starts from the second term)
    missing = client.post(
        "/profile",
        data={"csrf_token": csrf_token(client, "/profile"), "previous_gpa": "",
              "passed_course_codes": ["2345678"]},
        follow_redirects=True,
    )
    assert "بین ۰ تا ۲۰".encode() in missing.data
    with student_app.app_context():
        assert db.session.get(Student, "12345678").previous_gpa == 20      # unchanged
        assert [row.course_code for row in PassedCourse.query.all()] == ["1234567"]
        assert db.session.get(Student, "12345678").profile_at is not None


def test_profile_page_no_longer_asks_whether_a_term_was_finished(student_app):
    client = student_app.test_client()
    login(client)
    html = client.get("/profile").get_data(as_text=True)
    assert "completed_previous_term" not in html and "ترمی را به پایان رسانده" not in html


def test_saving_shows_a_next_step_button_in_the_status_bar(student_app):
    client = student_app.test_client()
    login(client)
    with student_app.app_context():
        db.session.add(Course(code="1234567", name="ریاضی", total_units=3, course_type="پایه"))
        db.session.commit()
    saved = client.post(
        "/profile",
        data={"csrf_token": csrf_token(client, "/profile"), "previous_gpa": "17", "passed_course_codes": ["1234567"]},
        follow_redirects=True,
    ).get_data(as_text=True)
    assert 'href="/courses"' in saved and "مرحلهٔ بعد: دروس قابل اخذ" in saved
    failed = client.post(
        "/profile",
        data={"csrf_token": csrf_token(client, "/profile"), "previous_gpa": "99"},
        follow_redirects=True,
    ).get_data(as_text=True)
    assert "مرحلهٔ بعد" not in failed             # only a successful save offers the next step


def test_pdf_hint_is_hidden_after_a_golestan_import_and_data_page_shows_the_summary(student_app):
    from datetime import datetime

    client = student_app.test_client()
    login(client)
    assert "می‌خواهید اطلاعات را از PDF گلستان وارد کنید" in client.get("/profile").get_data(as_text=True)
    assert "اطلاعات واردشدهٔ شما" not in client.get("/data").get_data(as_text=True)
    with student_app.app_context():
        student = db.session.get(Student, "12345678")
        student.transcript_at = datetime(2026, 12, 7, 10, 10)     # 13:40 in Iran (UTC+03:30)
        student.previous_gpa = 17.09
        student.current_term = 5
        db.session.add(PassedCourse(student_code="12345678", course_code="1234567"))
        db.session.commit()
    profile = client.get("/profile").get_data(as_text=True)
    assert "می‌خواهید اطلاعات را از PDF گلستان وارد کنید" not in profile
    data = client.get("/data").get_data(as_text=True)
    assert "اطلاعات واردشدهٔ شما" in data
    assert "1405/09/16 13:40" in data                # last update (Jalali, Tehran time)
    assert "1 درس گذرانده" in data and "ترم 4" in data and "17.09" in data

def test_profile_rejects_unknown_passed_course_codes_without_overwriting_data(
    student_app,
):
    client = student_app.test_client()
    login(client)
    with student_app.app_context():
        course = Course(
            code="1234567", name="ریاضی", total_units=3, course_type="پایه"
        )
        db.session.add(course)
        student = db.session.get(Student, "12345678")
        student.previous_gpa = 15
        db.session.add(
            PassedCourse(student_code="12345678", course_code=course.code)
        )
        db.session.commit()

    response = client.post(
        "/profile",
        data={
            "csrf_token": csrf_token(client, "/profile"),
            "completed_previous_term": "yes",
            "previous_gpa": "16",
            "passed_course_codes": ["7654321"],
        },
        follow_redirects=True,
    )
    assert "کد درس انتخاب‌شده معتبر نیست".encode() in response.data
    with student_app.app_context():
        assert db.session.get(Student, "12345678").previous_gpa == 15
        assert [row.course_code for row in PassedCourse.query.all()] == ["1234567"]


def test_transcript_import_previews_in_memory_and_saves_only_confirmed_codes_and_gpa(
    student_app, monkeypatch
):
    client = student_app.test_client()
    login(client)
    with student_app.app_context():
        db.session.add_all(
            [
                Course(code="1234567", name="ریاضی", total_units=3, course_type="پایه"),
                Course(code="2345678", name="فیزیک", total_units=4, course_type="پایه"),
            ]
        )
        db.session.commit()

    def parse_uploaded_pdf(pdf_bytes):
        assert pdf_bytes == b"%PDF-memory-only"
        assert isinstance(request.files["pdf"].stream, BytesIO)
        return ParsedGolestanPdf(
            source="transcript",
            student_code="12345678",
            course_codes=("1234567", "2345678"),
            gpa=16.25,
            units=7,
            reported_units=7,
            warnings=(),
        )

    monkeypatch.setattr(
        "app.blueprints.student.views.parse_transcript_pdf", parse_uploaded_pdf
    )
    preview = client.post(
        "/profile/import",
        data={
            "csrf_token": csrf_token(client, "/profile"),
            "source": "transcript",
            "pdf": (BytesIO(b"%PDF-memory-only"), "transcript.pdf"),
        },
        content_type="multipart/form-data",
    )
    assert preview.status_code == 200
    assert "منبع: کارنامه دانشجو".encode() in preview.data
    assert "معدل ترم قبلت 16.25".encode() in preview.data
    assert b'name="transcript_course_codes" value="1234567"' in preview.data
    with student_app.app_context():
        assert PassedCourse.query.count() == 0
        assert db.session.get(Student, "12345678").previous_gpa is None

    saved = client.post(
        "/profile/import/confirm",
        data={
            "csrf_token": csrf_token(client, "/profile"),
            "source": "transcript",
            "course_codes": ["2345678", ""],
            "previous_gpa": "16.25",
        },
        follow_redirects=True,
    )
    assert "کد درس‌های گذرانده و معدل ذخیره شد".encode() in saved.data
    with student_app.app_context():
        assert db.session.get(Student, "12345678").previous_gpa == 16.25
        assert [row.course_code for row in PassedCourse.query.order_by(PassedCourse.course_code)] == [
            "2345678",
        ]


def test_preregistration_import_saves_course_codes_without_overwriting_profile(
    student_app, monkeypatch
):
    client = student_app.test_client()
    login(client)
    with student_app.app_context():
        db.session.add(
            Course(code="1234567", name="ریاضی", total_units=3, course_type="پایه")
        )
        student = db.session.get(Student, "12345678")
        student.previous_gpa = 15
        db.session.commit()

    def parse_uploaded_pdf(_pdf_bytes):
        assert isinstance(request.files["pdf"].stream, BytesIO)
        return ParsedGolestanPdf(
            source="preregistration",
            student_code=None,
            course_codes=("1234567",),
            gpa=None,
            units=3,
            reported_units=3,
            warnings=(),
        )

    monkeypatch.setattr(
        "app.blueprints.student.views.parse_preregistration_pdf", parse_uploaded_pdf
    )
    preview = client.post(
        "/profile/import",
        data={
            "csrf_token": csrf_token(client, "/profile"),
            "source": "preregistration",
            "pdf": (BytesIO(b"%PDF-memory-only"), "preregistration.pdf"),
        },
        content_type="multipart/form-data",
    )
    assert preview.status_code == 200
    assert "منبع: نتیجه ثبت‌نام مقدماتی".encode() in preview.data

    saved = client.post(
        "/profile/import/confirm",
        data={
            "csrf_token": csrf_token(client, "/profile"),
            "source": "preregistration",
            "course_codes": ["1234567"],
        },
        follow_redirects=True,
    )
    assert "کد درس‌های پیش‌ثبت‌نامی ذخیره شد".encode() in saved.data
    with student_app.app_context():
        assert db.session.get(Student, "12345678").previous_gpa == 15
        assert PassedCourse.query.count() == 0
        assert [row.course_code for row in PreRegisteredCourse.query.all()] == [
            "1234567"
        ]
    assert "پیش‌ثبت‌نام‌شده".encode() in client.get("/courses").data


def test_both_pdfs_preview_and_save_with_one_confirmation(student_app, monkeypatch):
    client = student_app.test_client()
    login(client)
    with student_app.app_context():
        db.session.add_all(
            [
                Course(code="1234567", name="ریاضی", total_units=3, course_type="پایه"),
                Course(code="2345678", name="فیزیک", total_units=4, course_type="پایه"),
            ]
        )
        db.session.commit()

    monkeypatch.setattr(
        "app.blueprints.student.views.parse_transcript_pdf",
        lambda _content: ParsedGolestanPdf(
            source="transcript",
            student_code="12345678",
            course_codes=("1234567",),
            gpa=16.25,
            units=3,
            reported_units=3,
            warnings=(),
            completed_terms=5,
        ),
    )
    monkeypatch.setattr(
        "app.blueprints.student.views.parse_preregistration_pdf",
        lambda _content: ParsedGolestanPdf(
            source="preregistration",
            student_code=None,
            course_codes=("2345678",),
            gpa=None,
            units=4,
            reported_units=4,
            warnings=(),
        ),
    )
    preview = client.post(
        "/profile/import",
        data={
            "csrf_token": csrf_token(client, "/profile"),
            "transcript_pdf": (BytesIO(b"%PDF-transcript"), "transcript.pdf"),
            "preregistration_pdf": (
                BytesIO(b"%PDF-preregistration"),
                "preregistration.pdf",
            ),
        },
        content_type="multipart/form-data",
    )
    assert preview.status_code == 200
    assert "پیش‌نمایش · منبع: کارنامه دانشجو".encode() in preview.data
    assert "پیش‌نمایش · منبع: نتیجه ثبت‌نام مقدماتی".encode() in preview.data
    assert "این‌ها را در 5 ترم گذرانده‌ای".encode() in preview.data
    assert preview.data.count("تأیید و ذخیره".encode()) == 1
    with student_app.app_context():
        assert PassedCourse.query.count() == 0
        assert PreRegisteredCourse.query.count() == 0

    saved = client.post(
        "/profile/import/confirm",
        data={
            "csrf_token": csrf_token(client, "/profile"),
            "source": ["transcript", "preregistration"],
            "transcript_course_codes": ["1234567"],
            "preregistration_course_codes": ["2345678"],
            "previous_gpa": "16.25",
            "current_term": "6",
            "passed_units": "3",
        },
        follow_redirects=True,
    )
    assert "کد درس‌های گذرانده و معدل ذخیره شد".encode() in saved.data
    assert "کد درس‌های پیش‌ثبت‌نامی ذخیره شد".encode() in saved.data
    with student_app.app_context():
        student = db.session.get(Student, "12345678")
        assert student.previous_gpa == 16.25 and student.current_term == 6
        assert [row.course_code for row in PassedCourse.query.all()] == ["1234567"]
        assert [row.course_code for row in PreRegisteredCourse.query.all()] == ["2345678"]


def test_partial_pdf_failure_keeps_successful_preview_and_existing_failed_source(
    student_app, monkeypatch
):
    from datetime import datetime

    client = student_app.test_client()
    login(client)
    with student_app.app_context():
        db.session.add(Course(code="1234567", name="ریاضی", total_units=3, course_type="پایه"))
        student = db.session.get(Student, "12345678")
        student.prereg_at = datetime(2026, 1, 1)
        db.session.add(
            PreRegisteredCourse(student_code="12345678", course_code="1234567")
        )
        db.session.commit()

    monkeypatch.setattr(
        "app.blueprints.student.views.parse_transcript_pdf",
        lambda _content: ParsedGolestanPdf(
            source="transcript",
            student_code="12345678",
            course_codes=("2345678",),
            gpa=17,
            units=3,
            reported_units=3,
            warnings=(),
        ),
    )

    def reject_preregistration(_content):
        raise GolestanParseError("نتیجه ثبت‌نام مقدماتی خوانده نشد.")

    monkeypatch.setattr(
        "app.blueprints.student.views.parse_preregistration_pdf",
        reject_preregistration,
    )
    preview = client.post(
        "/profile/import",
        data={
            "csrf_token": csrf_token(client, "/profile"),
            "transcript_pdf": (BytesIO(b"%PDF-transcript"), "transcript.pdf"),
            "preregistration_pdf": (
                BytesIO(b"%PDF-preregistration"),
                "preregistration.pdf",
            ),
        },
        content_type="multipart/form-data",
    )
    assert "نتیجه ثبت‌نام مقدماتی خوانده نشد.".encode() in preview.data
    assert "پیش‌نمایش · منبع: کارنامه دانشجو".encode() in preview.data
    assert preview.data.count("تأیید و ذخیره".encode()) == 1

    saved = client.post(
        "/profile/import/confirm",
        data={
            "csrf_token": csrf_token(client, "/profile"),
            "source": "transcript",
            "transcript_course_codes": ["2345678"],
            "previous_gpa": "17",
            "current_term": "",
            "passed_units": "3",
        },
        follow_redirects=True,
    )
    assert "کد درس‌های گذرانده و معدل ذخیره شد".encode() in saved.data
    with student_app.app_context():
        student = db.session.get(Student, "12345678")
        assert student.previous_gpa == 17
        assert student.prereg_at == datetime(2026, 1, 1)
        assert [row.course_code for row in PreRegisteredCourse.query.all()] == ["1234567"]
        assert [row.course_code for row in PassedCourse.query.all()] == ["2345678"]


def test_one_pdf_confirmation_preserves_the_other_import(student_app):
    from datetime import datetime

    client = student_app.test_client()
    login(client)
    with student_app.app_context():
        student = db.session.get(Student, "12345678")
        student.prereg_at = datetime(2026, 1, 1)
        db.session.add(
            PreRegisteredCourse(student_code="12345678", course_code="1234567")
        )
        db.session.commit()

    client.post(
        "/profile/import/confirm",
        data={
            "csrf_token": csrf_token(client, "/profile"),
            "source": "transcript",
            "transcript_course_codes": ["2345678"],
            "previous_gpa": "17",
            "current_term": "",
            "passed_units": "3",
        },
    )
    with student_app.app_context():
        student = db.session.get(Student, "12345678")
        assert student.prereg_at == datetime(2026, 1, 1)
        assert [row.course_code for row in PreRegisteredCourse.query.all()] == ["1234567"]


def test_invalid_combined_confirmation_saves_neither_source(student_app):
    client = student_app.test_client()
    login(client)
    with student_app.app_context():
        db.session.add(Course(code="1234567", name="ریاضی", total_units=3, course_type="پایه"))
        db.session.commit()

    response = client.post(
        "/profile/import/confirm",
        data={
            "csrf_token": csrf_token(client, "/profile"),
            "source": ["transcript", "preregistration"],
            "transcript_course_codes": ["1234567"],
            "preregistration_course_codes": ["7654321"],
            "previous_gpa": "17",
            "current_term": "",
            "passed_units": "3",
        },
        follow_redirects=True,
    )
    assert "یک یا چند کد درس در فهرست دروس پیدا نشد".encode() in response.data
    with student_app.app_context():
        student = db.session.get(Student, "12345678")
        assert student.previous_gpa is None
        assert PassedCourse.query.count() == 0
        assert PreRegisteredCourse.query.count() == 0


def test_courses_page_marks_preregistration_and_warns_above_unit_limit(student_app):
    client = student_app.test_client()
    login(client)
    with student_app.app_context():
        db.session.add_all(
            [
                Course(
                    code="1234567",
                    name="درس پیش‌ثبت‌نام",
                    total_units=8,
                    course_type="اصلی",
                ),
                Course(
                    code="2345678",
                    name="درس دیگر",
                    total_units=7,
                    course_type="اصلی",
                ),
            ]
        )
        student = db.session.get(Student, "12345678")
        student.previous_gpa = 11.99
        offering = Offering(
            course_code="1234567",
            group_number="1",
            instructor="استاد",
        )
        db.session.add(offering)
        db.session.flush()
        db.session.add(PreRegistered(student_code=student.student_code, offering_id=offering.id))
        db.session.commit()

    response = client.get("/courses")
    assert response.status_code == 200
    assert response.data.index("درس پیش‌ثبت‌نام".encode()) < response.data.index(
        "درس دیگر".encode()
    )
    assert "پیش‌ثبت‌نام‌شده".encode() in response.data

    submitted = client.post(
        "/courses",
        data={
            "csrf_token": csrf_token(client, "/courses"),
            "course_codes": ["1234567", "2345678"],
        },
    )
    assert submitted.status_code == 200
    assert "مجموع انتخاب نهایی: 15 واحد".encode() in submitted.data
    assert "از سقف 14 واحد بیشتر است".encode() in submitted.data


def test_old_database_is_rebuilt_for_per_chart_catalogs_but_students_are_kept(tmp_path):
    database_path = tmp_path / "old.db"
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "CREATE TABLE courses ("
            "code VARCHAR(7) PRIMARY KEY, name VARCHAR(200) NOT NULL, "
            "total_units INTEGER NOT NULL, practical_units INTEGER NOT NULL, "
            "course_type VARCHAR(20) NOT NULL)"
        )
        connection.execute("INSERT INTO courses VALUES ('1234567', 'ریاضی', 3, 0, 'پایه')")
        connection.execute(
            "CREATE TABLE students (student_code VARCHAR(30) PRIMARY KEY, previous_gpa FLOAT)"
        )
        connection.execute("INSERT INTO students VALUES ('40343363', 17.5)")

    application = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "migration-test-secret",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{database_path}",
        }
    )
    with application.app_context():
        columns = {column["name"] for column in inspect(db.engine).get_columns("courses")}
        assert {"chart_id", "term_number", "note"} <= columns
        assert Course.query.count() == 0                     # catalog is re-uploaded per chart
        student = db.session.get(Student, "40343363")        # student data survives
        assert student.previous_gpa == 17.5 and student.is_guest is False and student.chart_id is None


def test_preview_names_old_codes_through_the_equivalents_sheet(student_app):
    app = student_app
    from app.blueprints.student.views import _preview_course_names
    from app.extensions import db
    from app.models import Course, CourseEquivalent

    with app.app_context():
        db.session.add_all([
            Course(code="2214362", name="اقتصاد کلان", total_units=2, practical_units=0, course_type="اصلی"),
            CourseEquivalent(course_code="2214362", equivalent_codes="2214342"),
        ])
        db.session.commit()
        names = _preview_course_names(("2214362", "2214342", "9999999"), 1)
        assert names["2214362"] == "اقتصاد کلان"
        assert names["2214342"] == "معادل «اقتصاد کلان»"
        assert "9999999" not in names


# ---- home / data entry / academic info are separate pages ----

def _add_typed_courses(student_app):
    with student_app.app_context():
        db.session.add_all([
            Course(code="1111111", name="ریاضی ۱", total_units=3, course_type="پایه", term_number=1),
            Course(code="2222222", name="کنترل کیفیت", total_units=3, course_type="اصلی", term_number=5),
            Course(code="3333333", name="مدیریت مالی", total_units=2, course_type="اختیاری"),
        ])
        db.session.commit()


def test_home_requires_login_and_shows_summary_and_links(student_app):
    client = student_app.test_client()
    assert client.get("/home").status_code == 302
    login(client)
    response = client.get("/home")
    assert response.status_code == 200
    for target in ("/data", "/profile", "/courses", "/planner"):
        assert f'href="{target}"'.encode() in response.data
    assert "سقف واحد مجاز".encode() in response.data


def test_data_entry_has_the_pdf_forms_and_profile_does_not(student_app):
    client = student_app.test_client()
    login(client)
    data_page = client.get("/data")
    profile_page = client.get("/profile")
    assert data_page.status_code == 200 and profile_page.status_code == 200
    assert b'name="transcript_pdf"' in data_page.data
    assert b'name="preregistration_pdf"' in data_page.data
    assert b'name="transcript_pdf"' not in profile_page.data
    assert b'name="previous_gpa"' in profile_page.data
    assert b'name="previous_gpa"' not in data_page.data


def test_passed_courses_can_be_listed_by_term_or_by_course_type(student_app):
    _add_typed_courses(student_app)
    client = student_app.test_client()
    login(client)
    with student_app.app_context():
        db.session.add(PassedCourse(student_code="12345678", course_code="1111111"))
        db.session.commit()
    html = client.get("/profile").get_data(as_text=True)
    assert 'id="view-term"' in html and 'id="view-type"' in html
    assert 'id="panel-term"' in html and 'id="panel-type"' in html
    # type view: grouped with colour classes, the same passed course is checked in both
    assert "اجباری (اصلی)" in html and "type-main" in html and "type-elective" in html
    checked = re.findall(r'<input[^>]*value="1111111"[^>]*>', html)
    assert len(checked) == 2 and all(" checked" in tag for tag in checked)
    # the hidden type panel is disabled so only one copy is submitted
    type_panel = html[html.index('id="panel-type"'):]
    assert "disabled" in type_panel


def test_courses_page_does_not_list_passed_courses_as_unavailable(student_app):
    from app.models import Dependency

    _add_typed_courses(student_app)
    client = student_app.test_client()
    login(client)
    with student_app.app_context():
        db.session.add(PassedCourse(student_code="12345678", course_code="1111111"))
        db.session.add(Dependency(course_code="2222222", related_code="3333333", type="prereq"))
        db.session.commit()
    html = client.get("/courses").get_data(as_text=True)
    unavailable = html[html.index("درس‌های غیرقابل اخذ"):]
    assert "ریاضی ۱" not in unavailable          # passed: hidden
    assert "قبلاً گذرانده" not in unavailable.replace("که قبلاً گذرانده‌اید در این فهرست", "")
    assert "کنترل کیفیت" in unavailable           # real reason is still shown
    assert "راهنمای رنگ‌ها" in html


def test_course_type_info_has_a_fallback():
    from app.services.course_types import course_type_info

    assert course_type_info("اصلی")["label"] == "اجباری (اصلی)"
    assert course_type_info("ناشناخته")["css"] == "unknown"


# ---- saved course selection, term groups, planner priority, live data ----

def _term_courses(student_app):
    from datetime import date, time

    from app.models import Exam, Offering, Session

    with student_app.app_context():
        db.session.add_all([
            Course(code="1111111", name="الف", total_units=3, course_type="اصلی", term_number=2),
            Course(code="2222222", name="ب", total_units=3, course_type="اصلی", term_number=2),
            Course(code="3333333", name="ج", total_units=2, course_type="اختیاری", term_number=4),
        ])
        db.session.flush()
        for code, group, day, start, end in [
            ("1111111", "01", "شنبه", time(8), time(10)),
            ("2222222", "01", "شنبه", time(9), time(11)),
            ("3333333", "01", "یکشنبه", time(8), time(10)),
        ]:
            offering = Offering(course_code=code, group_number=group, instructor="استاد")
            db.session.add(offering)
            db.session.flush()
            db.session.add(Session(offering_id=offering.id, day=day, start_time=start, end_time=end))
            db.session.add(Exam(offering_id=offering.id, date=date(2027, 1, 14),
                                start_time=time(8), end_time=time(10)))
        db.session.commit()


def test_courses_page_groups_by_term_and_saves_the_selection(student_app):
    from app.models import SelectedCourse

    _term_courses(student_app)
    client = student_app.test_client()
    login(client)
    html = client.get("/courses").get_data(as_text=True)
    assert "ترم پیشنهادی 2" in html and "ترم پیشنهادی 4" in html
    assert 'id="unit-count"' in html and "live-bar" in html

    response = client.post(
        "/courses",
        data={"csrf_token": csrf_token(client, "/courses"), "course_codes": ["3333333"]},
    )
    assert response.status_code == 200
    with student_app.app_context():
        assert [r.course_code for r in SelectedCourse.query.all()] == ["3333333"]
    # the saved choice is checked again on the next visit
    again = client.get("/courses").get_data(as_text=True)
    assert re.search(r'data-code="3333333"[^>]*checked', again, re.S)
    assert not re.search(r'data-code="1111111"[^>]*checked', again, re.S)


def test_invalid_course_submission_keeps_the_saved_selection(student_app):
    from app.models import SelectedCourse

    _term_courses(student_app)
    client = student_app.test_client()
    login(client)
    token = csrf_token(client, "/courses")
    client.post("/courses", data={"csrf_token": token, "course_codes": ["1111111"]})
    client.post("/courses", data={"csrf_token": token, "course_codes": ["9999999"]})
    with student_app.app_context():
        assert [r.course_code for r in SelectedCourse.query.all()] == ["1111111"]


def test_planner_lists_saved_courses_first_and_exposes_live_data(student_app):
    import json

    _term_courses(student_app)
    client = student_app.test_client()
    login(client)
    client.post(
        "/courses",
        data={"csrf_token": csrf_token(client, "/courses"), "course_codes": ["3333333"]},
    )
    html = client.get("/planner").get_data(as_text=True)
    names = [n.strip() for n in re.findall(r'<h3 class="h6 mb-1">([^<]+?)\s*<span', html)]
    assert names[0] == "ج" and set(names) == {"ج", "الف", "ب"}   # saved course first
    assert "درس‌های ذخیره‌شدهٔ شما" in html and 'id="panel-schedule"' in html and 'id="exam-body"' in html and 'role="tab"' not in html
    blob = re.search(r'<script type="application/json" id="planner-data">(.*?)</script>', html, re.S)
    data = json.loads(blob.group(1))
    assert data["days"][0] == "شنبه" and len(data["offerings"]) == 3
    first = next(iter(data["offerings"].values()))
    assert {"sessions", "exams", "css", "units", "group"} <= set(first)
    assert first["exams"][0]["date_fa"] == "1405/10/24"          # 2027-01-14 in Jalali


def test_home_shows_degree_progress_with_the_elective_requirement(student_app):
    _term_courses(student_app)
    client = student_app.test_client()
    login(client)
    with student_app.app_context():
        db.session.add(PassedCourse(student_code="12345678", course_code="1111111"))
        db.session.commit()
    html = client.get("/home").get_data(as_text=True)
    assert "پیشرفت تحصیلی" in html
    assert "فقط 22 واحد اختیاری لازم است" in html
    assert "3 از 6 واحد" in html            # mandatory: passed الف of الف+ب
    assert "دروس اجباری باقی‌مانده" in html and "<caption" in html
    table = html[html.index("<table"):html.index("</table>")]
    assert "<td>ب</td>" in table and "<td>الف</td>" not in table      # passed course is not listed
    assert "1 درس · 3 واحد" in table


def test_planner_orders_saved_courses_first_then_by_suggested_term(student_app):
    _term_courses(student_app)
    with student_app.app_context():
        db.session.add_all([
            Course(code="4444444", name="د", total_units=3, course_type="اصلی", term_number=1),
            Course(code="5555555", name="ه", total_units=3, course_type="اصلی"),
        ])
        db.session.flush()
        for code in ("4444444", "5555555"):
            db.session.add(Offering(course_code=code, group_number="01", instructor="استاد"))
        db.session.commit()
    client = student_app.test_client()
    login(client)
    client.post(
        "/courses",
        data={"csrf_token": csrf_token(client, "/courses"), "course_codes": ["3333333"]},
    )
    html = client.get("/planner").get_data(as_text=True)
    names = [n.strip() for n in re.findall(r'<h3 class="h6 mb-1">([^<]+?)\s*<span', html)]
    # saved course, then term 1, term 2 (by name), term 4 is saved already, unknown term last
    assert names == ["ج", "د", "الف", "ب", "ه"]
    assert html.index("ترم پیشنهادی 1") < html.index("ترم پیشنهادی 2") < html.index("بدون ترم پیشنهادی")


def test_week_parity_is_shown_in_persian_not_as_even_odd(student_app):
    from datetime import time

    from app.models import Offering, Session

    _term_courses(student_app)
    with student_app.app_context():
        offering = Offering.query.filter_by(course_code="1111111").one()
        db.session.get(Session, offering.sessions[0].id).week_parity = "even"
        db.session.commit()
    client = student_app.test_client()
    login(client)
    html = client.get("/planner").get_data(as_text=True)
    assert "(زوج)" in html and "(even)" not in html
    import json

    blob = re.search(r'<script type="application/json" id="planner-data">(.*?)</script>', html, re.S)
    sessions = [s for o in json.loads(blob.group(1))["offerings"].values() for s in o["sessions"]]
    assert "زوج" in {item["parity"] for item in sessions}


# ---- 8-digit login, charts by entry prefix, guest mode ----

def test_student_code_must_be_exactly_eight_digits(student_app):
    client = student_app.test_client()
    for bad in ("1234567", "123456789", "abcdefgh", "1234 567"):
        response = client.post("/login", data={"csrf_token": csrf_token(client), "student_code": bad})
        assert response.status_code == 200 and "دقیقاً ۸ رقم".encode() in response.data
    assert login(client, "12345678").status_code == 302


def test_chart_is_detected_from_the_first_three_digits_of_the_code(student_app):
    with student_app.app_context():
        db.session.add(Chart(id=2, title="ورودی ۱۴۰۳", entry_prefix="403"))
        db.session.commit()
    client = student_app.test_client()
    login(client, "40343363")
    with student_app.app_context():
        assert db.session.get(Student, "40343363").chart_id == 2
    other = student_app.test_client()
    login(other, "50043363")                     # no chart for 500 -> must be chosen manually
    with student_app.app_context():
        assert db.session.get(Student, "50043363").chart_id is None


def test_student_without_a_chart_is_sent_to_choose_one_when_several_exist(student_app):
    with student_app.app_context():
        db.session.add(Chart(id=2, title="ورودی ۱۴۰۳", entry_prefix="403"))
        db.session.commit()
    client = student_app.test_client()
    login(client, "50043363")
    response = client.get("/courses")
    assert response.status_code == 302 and response.location.endswith("/profile")
    chosen = client.post(
        "/profile/chart", data={"csrf_token": csrf_token(client, "/profile"), "chart_id": "2"}
    )
    assert chosen.status_code == 302
    assert client.get("/courses").status_code == 200


def test_each_chart_only_shows_its_own_courses(student_app):
    with student_app.app_context():
        db.session.add(Chart(id=2, title="ورودی ۱۴۰۳", entry_prefix="403"))
        db.session.add_all([
            Course(chart_id=1, code="1111111", name="فقط چارت یک", total_units=3, course_type="اصلی", term_number=1),
            Course(chart_id=2, code="1111111", name="همان کد در چارت دو", total_units=2, course_type="پایه", term_number=1),
        ])
        db.session.commit()
    first = student_app.test_client()
    login(first, "12345678")                      # prefix 123 -> chart 1
    second = student_app.test_client()
    login(second, "40343363")                     # prefix 403 -> chart 2
    assert "فقط چارت یک" in first.get("/profile").get_data(as_text=True)
    page = second.get("/profile").get_data(as_text=True)
    assert "همان کد در چارت دو" in page and "فقط چارت یک" not in page


def test_guest_mode_is_off_by_default_and_creates_a_temporary_account(student_app):
    from app.services.charts import set_setting

    client = student_app.test_client()
    assert "ورود به‌عنوان مهمان" not in client.get("/login").get_data(as_text=True)
    denied = client.post("/guest", data={"csrf_token": csrf_token(client)})
    assert denied.status_code == 302 and denied.location.endswith("/login")
    with student_app.app_context():
        set_setting("guest_mode", "1")
    assert "ورود به‌عنوان مهمان" in client.get("/login").get_data(as_text=True)
    ok = client.post("/guest", data={"csrf_token": csrf_token(client)})
    assert ok.status_code == 302
    with student_app.app_context():
        guest = Student.query.filter_by(is_guest=True).one()
        assert guest.student_code.startswith("guest-")
    assert "حالت مهمان" in client.get("/profile").get_data(as_text=True)
    client.post("/logout", data={"csrf_token": csrf_token(client, "/profile")})
    with student_app.app_context():
        assert Student.query.filter_by(is_guest=True).count() == 0   # deleted on logout


def test_old_guest_accounts_are_purged_on_the_next_guest_login(student_app):
    from datetime import datetime, timedelta

    from app.services.charts import set_setting

    with student_app.app_context():
        set_setting("guest_mode", "1")
        db.session.add(Student(student_code="guest-old", is_guest=True,
                               created_at=datetime.utcnow() - timedelta(hours=30)))
        db.session.add(PassedCourse(student_code="guest-old", course_code="1111111"))
        db.session.commit()
    client = student_app.test_client()
    client.post("/guest", data={"csrf_token": csrf_token(client)})
    with student_app.app_context():
        assert db.session.get(Student, "guest-old") is None
        assert PassedCourse.query.filter_by(student_code="guest-old").count() == 0


# ---- /login, "/" redirect, next=, unknown addresses ----

def test_root_goes_to_login_without_a_cookie_and_home_with_one(student_app):
    client = student_app.test_client()
    first = client.get("/")
    assert first.status_code == 302 and first.location.endswith("/login")
    login(client)
    again = client.get("/")
    assert again.status_code == 302 and again.location.endswith("/home")
    assert client.get("/login").location.endswith("/home")             # already signed in


def test_unknown_addresses_without_a_cookie_land_on_the_login_page(student_app):
    client = student_app.test_client()
    for url in ("/no-such-page", "/courses/../x", "/planner/anything"):
        response = client.get(url)
        assert response.status_code == 302 and response.location.endswith("/login")
    login(client)
    assert client.get("/no-such-page").status_code == 404                  # signed in: a real 404 page


def test_login_returns_to_the_page_that_was_asked_for_but_never_to_another_site(student_app):
    client = student_app.test_client()
    first = client.get("/planner")
    assert first.location.endswith("/login?next=/planner")
    token = csrf_token(client)
    done = client.post("/login?next=/planner", data={"csrf_token": token, "student_code": "12345678"})
    assert done.location.endswith("/planner")
    other = student_app.test_client()
    result = other.post("/login", query_string={"next": "https://evil.example/"},
                        data={"csrf_token": csrf_token(other), "student_code": "12345678"})
    assert result.location.endswith("/home")


def test_safe_next_only_accepts_same_site_paths():
    from app.blueprints.student.views import _safe_next

    for evil in ("https://evil.example/", "//evil.example", "/\\evil.example", "/login", "/logout",
                 "javascript:alert(1)", "evil.example", "", None):
        assert _safe_next(evil) is None, evil
    assert _safe_next("/planner") == "/planner"
    assert _safe_next("/courses?x=1") == "/courses?x=1"


def test_login_page_has_no_helper_text_under_the_code_field(student_app):
    html = student_app.test_client().get("/login").get_data(as_text=True)
    assert "مثل 40343363" not in html and 'maxlength="8"' in html


# ---- addresses: / and /login, ?next=, unknown URLs ----

def test_root_address_sends_visitors_to_login_or_home(student_app):
    client = student_app.test_client()
    first = client.get("/")
    assert first.status_code == 302 and first.location.endswith("/login")
    login(client)
    again = client.get("/")
    assert again.status_code == 302 and again.location.endswith("/home")
    assert client.get("/login").location.endswith("/home")          # already logged in


def test_protected_page_without_cookie_goes_to_login_and_comes_back_after_it(student_app):
    client = student_app.test_client()
    moved = client.get("/courses")
    assert moved.status_code == 302 and moved.location.endswith("/login?next=/courses")
    token = csrf_token(client)
    done = client.post("/login?next=/courses", data={"csrf_token": token, "student_code": "12345678"})
    assert done.status_code == 302 and done.location.endswith("/courses")


@pytest.mark.parametrize("bad", ["https://evil.example/", "//evil.example", "/\\evil", "/logout", "javascript:alert(1)"])
def test_next_parameter_cannot_redirect_off_site(student_app, bad):
    client = student_app.test_client()
    token = csrf_token(client)
    done = client.post("/login", query_string={"next": bad}, data={"csrf_token": token, "student_code": "12345678"})
    assert done.status_code == 302 and done.location.endswith("/home")


def test_unknown_address_without_cookie_lands_on_login_and_with_cookie_shows_404(student_app):
    client = student_app.test_client()
    nowhere = client.get("/no/such/page")
    assert nowhere.status_code == 302 and nowhere.location.endswith("/login")
    login(client)
    page = client.get("/no/such/page")
    assert page.status_code == 404 and "صفحه پیدا نشد".encode() in page.data


def test_login_page_has_no_helper_text_under_the_code_field(student_app):
    html = student_app.test_client().get("/login").get_data(as_text=True)
    assert "مثل 40343363" not in html and "کد باید دقیقاً" not in html
    assert 'maxlength="8"' in html                      # the limit itself stays


def test_every_page_has_theme_toggle_footer_and_mobile_menu(student_app):
    client = student_app.test_client()
    login(client)
    for url in ("/home", "/data", "/profile", "/help", "/login"):
        html = client.get(url, follow_redirects=True).get_data(as_text=True)
        assert "data-theme-toggle" in html and 'class="app-footer"' in html
        assert 'data-bs-theme="' in html and 'name="color-scheme"' in html
    assert "data-nav-toggle" in client.get("/home").get_data(as_text=True)


# ---- data page summary, elective units from the database, chart override ----

def _transcript_imported(student_app, code="12345678"):
    from datetime import datetime

    with student_app.app_context():
        db.session.add_all([
            Course(code="1111111", name="ریاضی", total_units=3, course_type="پایه", term_number=1),
            Course(code="2222222", name="اختیاری الف", total_units=2, course_type="اختیاری"),
        ])
        student = db.session.get(Student, code)
        student.transcript_at = datetime(2026, 12, 7, 10, 10)
        student.previous_gpa = 17.5
        student.current_term = 3
        student.passed_units = 5
        db.session.add_all([PassedCourse(student_code=code, course_code="1111111"),
                            PassedCourse(student_code=code, course_code="2222222")])
        db.session.commit()


def test_data_page_summary_is_below_the_upload_forms_and_shows_units_with_a_breakdown(student_app):
    client = student_app.test_client()
    login(client)
    _transcript_imported(student_app)
    html = client.get("/data").get_data(as_text=True)
    assert html.index('name="transcript_pdf"') < html.index('id="entered-title"')  # moved to the bottom
    table = html[html.index('id="entered-title"'):]
    table = table[: table.index("</section>")]
    assert "واحد گذرانده" in table and "5 واحد" in table
    assert "پایه 3/3" in table and "اختیاری 2/22" in table


def test_elective_requirement_comes_from_the_chart_row_in_the_database(student_app):
    client = student_app.test_client()
    login(client)
    _transcript_imported(student_app)
    with student_app.app_context():
        db.session.get(Chart, 1).elective_units = 18
        db.session.commit()
    assert "اختیاری 2/18" in client.get("/data").get_data(as_text=True)
    assert "2 از 18" in client.get("/home").get_data(as_text=True).replace("  ", " ")


def test_home_shows_the_catalog_update_date_set_by_the_admin_upload(student_app):
    from datetime import datetime

    client = student_app.test_client()
    login(client)
    _transcript_imported(student_app)
    with student_app.app_context():
        db.session.get(Chart, 1).updated_at = datetime(2026, 12, 7, 10, 10)
        db.session.commit()
    html = client.get("/home").get_data(as_text=True)
    assert "آخرین به‌روزرسانی فهرست دروس و گروه‌ها" in html and "1405/09/16 13:40" in html
    assert html.index('aria-label="مراحل کار"') < html.index('aria-labelledby="progress-title"') < html.index('aria-label="وضعیت تحصیلی"')


def test_a_chosen_chart_can_be_overridden_and_reset_to_the_automatic_one(student_app):
    with student_app.app_context():
        db.session.add(Chart(id=2, title="ورودی ۱۴۰۳", entry_prefix="403"))
        db.session.commit()
    client = student_app.test_client()
    login(client, "40343363")                                   # auto -> chart 2
    token = csrf_token(client, "/profile")
    client.post("/profile/chart", data={"csrf_token": token, "chart_id": "1"})
    with student_app.app_context():
        assert db.session.get(Student, "40343363").chart_id == 1       # manual override wins
    page = client.get("/profile").get_data(as_text=True)
    assert "بازگشت به چارت خودکار" in page                              # offered while it differs
    client.post("/profile/chart", data={"csrf_token": token, "action": "auto"})
    with student_app.app_context():
        assert db.session.get(Student, "40343363").chart_id == 2
    assert "بازگشت به چارت خودکار" not in client.get("/profile").get_data(as_text=True)


def test_reset_to_automatic_without_a_matching_chart_explains_why(student_app):
    client = student_app.test_client()
    login(client, "50043363")                                           # nothing for 500
    response = client.post("/profile/chart", data={"csrf_token": csrf_token(client, "/profile"), "action": "auto"},
                           follow_redirects=True)
    assert "چارتی ثبت نشده" in response.get_data(as_text=True)
