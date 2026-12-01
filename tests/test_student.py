from io import BytesIO
import re
import sqlite3
from uuid import uuid4

import pytest
from flask import request
from sqlalchemy import inspect

from app import create_app
from app.extensions import db
from app.models import (
    Course,
    Offering,
    PassedCourse,
    PreRegistered,
    PreRegisteredCourse,
    Student,
)
from app.services.golestan_parser import ParsedGolestanPdf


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

    yield application

    with application.app_context():
        db.session.remove()
        db.drop_all()


def csrf_token(client, url="/"):
    response = client.get(url)
    match = re.search(rb'name="csrf_token" value="([^"]+)"', response.data)
    assert match
    return match.group(1).decode()


def login(client, student_code="12345678"):
    return client.post(
        "/",
        data={"csrf_token": csrf_token(client), "student_code": student_code},
    )


def test_student_login_validates_code_and_uses_a_fresh_secure_session(student_app):
    client = student_app.test_client()
    invalid = client.post(
        "/",
        data={"csrf_token": csrf_token(client), "student_code": "1234"},
    )
    assert invalid.status_code == 200
    assert "۸ تا ۱۲ رقم".encode() in invalid.data

    response = login(client, "۱۲۳۴۵۶۷۸")
    assert response.status_code == 302
    assert response.location.endswith("/profile")
    assert "HttpOnly" in response.headers["Set-Cookie"]
    assert "SameSite=Lax" in response.headers["Set-Cookie"]
    with client.session_transaction() as browser_session:
        assert dict(browser_session) == {"student_code": "12345678"}
    with student_app.app_context():
        student = db.session.get(Student, "12345678")
        assert student.previous_gpa is None


def test_login_is_csrf_protected_and_rate_limited(student_app):
    client = student_app.test_client()
    assert client.post("/", data={"student_code": "12345678"}).status_code == 400
    token = csrf_token(client)
    for _ in range(5):
        response = client.post(
            "/", data={"csrf_token": token, "student_code": "invalid"}
        )
        assert response.status_code == 200
    assert (
        client.post("/", data={"csrf_token": token, "student_code": "invalid"}).status_code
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
    assert b'term-select-all' in response.data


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

    no_term = client.post(
        "/profile",
        data={
            "csrf_token": csrf_token(client, "/profile"),
            "completed_previous_term": "no",
            "previous_gpa": "10",
            "passed_course_codes": ["2345678"],
        },
        follow_redirects=True,
    )
    assert "انتخاب واحد از ترم دوم شروع می‌شود".encode() in no_term.data
    with student_app.app_context():
        assert db.session.get(Student, "12345678").previous_gpa is None
        assert PassedCourse.query.count() == 0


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
    assert b'name="course_codes" value="1234567"' in preview.data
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


def test_existing_stage_two_database_gets_term_column_without_data_loss(tmp_path):
    database_path = tmp_path / "stage-two.db"
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "CREATE TABLE courses ("
            "code VARCHAR(7) PRIMARY KEY, name VARCHAR(200) NOT NULL, "
            "total_units INTEGER NOT NULL, practical_units INTEGER NOT NULL, "
            "course_type VARCHAR(20) NOT NULL)"
        )
        connection.execute(
            "INSERT INTO courses VALUES ('1234567', 'ریاضی', 3, 0, 'پایه')"
        )

    application = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "migration-test-secret",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{database_path}",
        }
    )
    with application.app_context():
        assert "term_number" in {
            column["name"] for column in inspect(db.engine).get_columns("courses")
        }
        assert db.session.get(Course, "1234567").name == "ریاضی"
