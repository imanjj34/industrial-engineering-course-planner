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
        names = _preview_course_names(("2214362", "2214342", "9999999"))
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
    assert b'name="pdf"' in data_page.data
    assert b'name="pdf"' not in profile_page.data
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
    assert html.count('value="1111111"\n           checked') == 2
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
    assert "درس‌های ذخیره‌شدهٔ شما" in html and 'id="tab-schedule"' in html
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
    assert "دروس اجباری باقی‌مانده" in html and "ب · 3 واحد" in html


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
