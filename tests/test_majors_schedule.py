import re
import sqlite3
from datetime import date, time
from io import BytesIO
from uuid import uuid4

import pytest
from openpyxl import Workbook

from app import create_app
from app.extensions import db
from app.models import (
    Chart, Course, DraftPlan, Exam, Major, Offering, PassedCourse, Session, Student,
)
from app.services.schedule_import import parse_exams, parse_sessions
from scripts.generate_sample_excel import generate_sample_excel


def make_app(uri="sqlite://", **extra):
    return create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "SQLALCHEMY_DATABASE_URI": uri,
            "ADMIN_USERNAME": "admin",
            "ADMIN_PASSWORD": "initial-secret",
            "RATELIMIT_KEY_PREFIX": uuid4().hex,
            **extra,
        }
    )


@pytest.fixture
def app():
    application = make_app()
    with application.app_context():
        db.create_all()
    yield application
    with application.app_context():
        db.session.remove()
        db.drop_all()


def token(client, url):
    response = client.get(url, follow_redirects=True)
    return re.search(rb'name="csrf_token" value="([^"]+)"', response.data).group(1).decode()


def admin_client(app):
    client = app.test_client()
    client.post("/admin/login", data={
        "csrf_token": token(client, "/admin/login"),
        "username": "admin", "password": "initial-secret"})
    return client


def sample_bytes(tmp_path):
    path = tmp_path / "sample.xlsx"
    generate_sample_excel(path)
    return path.read_bytes()


def upload_chart(client, data, **form):
    return client.post(
        "/admin/",
        data={"csrf_token": token(client, "/admin/"), "workbook": (BytesIO(data), "c.xlsx"), **form},
        content_type="multipart/form-data",
        follow_redirects=True,
    )


def golestan(rows):
    """A minimal copy of the education system's export (21 columns)."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.append([f"c{i}" for i in range(21)])
    for key, name, gender, instructor, sessions, exam, desc in rows:
        row = [None] * 21
        row[4], row[5], row[11], row[12] = key, name, gender, instructor
        row[13], row[14], row[20] = sessions, exam, desc
        sheet.append(row)
    stream = BytesIO()
    workbook.save(stream)
    return stream.getvalue()


def post_schedule(client, data, **form):
    form.setdefault("action", "apply")
    form.setdefault("use_desc", "on")
    return client.post(
        "/admin/schedule",
        data={"csrf_token": token(client, "/admin/schedule"),
              "schedule": (BytesIO(data), "input_data.xlsx"), **form},
        content_type="multipart/form-data",
        follow_redirects=True,
    )


# ---------------------------------------------------------------- parsing ---
def test_parse_sessions_and_exams():
    sessions, bad = parse_sessions(
        "درس(ت): سه شنبه 08:00-10:00 ف مکان: کلاس 1، درس(ع): شنبه 10:00-12:00 ز، درس(ت): خراب"
    )
    assert [(s["kind"], s["day"], s["start"], s["parity"]) for s in sessions] == [
        ("نظری", "سه\u200cشنبه", "08:00", "odd"),
        ("عملی", "شنبه", "10:00", "even"),
    ]
    assert sessions[0]["location"] == "کلاس 1" and len(bad) == 1

    group = {"exam_text": "تاریخ: 1405/10/24 ساعت: 08:00-10:00",
             "desc": "امتحان میان ترم شنبه 1405/9/8 ساعت 12"}
    exams, _notes = parse_exams(group)
    assert [(e["type"], e["date"], e["start"], e["end"]) for e in exams] == [
        ("پایان\u200cترم", "1405/10/24", "08:00", "10:00"),
        ("میان\u200cترم", "1405/09/08", "12:00", "14:00"),
    ]


# ----------------------------------------------------------- admin: majors ---
def test_admin_can_create_majors_with_charts_for_several_entries(app, tmp_path):
    client = admin_client(app)
    data = sample_bytes(tmp_path)
    response = client.post("/admin/majors", data={
        "csrf_token": token(client, "/admin/majors"), "title": "مهندسی کامپیوتر"})
    assert response.status_code == 302 and "/admin/" in response.location

    with app.app_context():
        cs = Major.query.filter_by(title="مهندسی کامپیوتر").one().id
    assert "بارگذاری شد".encode() in upload_chart(
        client, data, chart_id="new", major_id=str(cs), entry_prefix="403", title="ورودی ۱۴۰۳").data
    assert "بارگذاری شد".encode() in upload_chart(
        client, data, chart_id="new", major_id=str(cs), entry_prefix="404", title="ورودی ۱۴۰۴").data
    # the same prefix again in the same major is refused ...
    assert "قبلاً چارت دیگری".encode() in upload_chart(
        client, data, chart_id="new", major_id=str(cs), entry_prefix="403").data
    # ... but another major may use it, and can be created on the fly
    assert "بارگذاری شد".encode() in upload_chart(
        client, data, chart_id="new", major_id="new", new_major_title="مهندسی صنایع",
        entry_prefix="403", title="ورودی ۱۴۰۳").data

    with app.app_context():
        assert Major.query.count() == 2
        assert Chart.query.filter_by(major_id=cs).count() == 2
        assert Chart.query.filter_by(entry_prefix="403").count() == 2
    page = client.get("/admin/majors").get_data(as_text=True)
    assert "مهندسی کامپیوتر" in page and "مهندسی صنایع" in page


def test_deleting_a_major_removes_its_charts_and_resets_students(app, tmp_path):
    client = admin_client(app)
    upload_chart(client, sample_bytes(tmp_path), chart_id="new", major_id="new",
                 new_major_title="ریاضی", entry_prefix="403")
    with app.app_context():
        major = Major.query.one()
        chart = Chart.query.one()
        db.session.add(Student(student_code="40300001", major_id=major.id, chart_id=chart.id))
        db.session.add(PassedCourse(student_code="40300001", course_code="1400001"))
        db.session.commit()
        major_id = major.id
    client.post(f"/admin/majors/{major_id}/delete",
                data={"csrf_token": token(client, "/admin/majors")})
    with app.app_context():
        assert Major.query.count() == Chart.query.count() == Course.query.count() == 0
        student = db.session.get(Student, "40300001")
        assert student.major_id is None and student.chart_id is None
        assert PassedCourse.query.count() == 0


# --------------------------------------------------- admin: schedule import ---
def _site_with_chart(app, tmp_path):
    client = admin_client(app)
    upload_chart(client, sample_bytes(tmp_path), chart_id="new", major_id="new",
                 new_major_title="صنایع", entry_prefix="403")
    return client


def test_schedule_import_updates_groups_in_place_and_previews_first(app, tmp_path):
    client = _site_with_chart(app, tmp_path)
    with app.app_context():
        group_1 = Offering.query.filter_by(course_code="1400001", group_number="01").one().id
        before = Offering.query.count()

    export = golestan([
        ("1400001_01", "ریاضی ۱", "مختلط", "دکتر جدید",
         "درس(ت): شنبه 08:00-10:00، درس(ت): دوشنبه 08:00-10:00 ف مکان: ساختمان ۱",
         "تاریخ: 1405/10/24 ساعت: 08:00-10:00", ""),
        (None, None, None, "دکتر دوم", None, "سالن غدیر", None),       # continuation row
        ("1400001_03", "ریاضی ۱", "مختلط", "دکتر سوم", "درس(ت): یک شنبه 10:00-12:00", "",
         "امتحان میان ترم شنبه 1405/9/8 ساعت 12"),
        ("9999999_01", "درس ناشناس", "مختلط", "کسی", "درس(ت): شنبه 08:00-10:00", "", ""),
    ])

    preview = post_schedule(client, export, action="preview", mode="replace", chart_ids="1")
    assert "فقط پیش‌نمایش".encode() in preview.data
    with app.app_context():
        assert Offering.query.count() == before                  # nothing saved

    done = post_schedule(client, export, action="apply", mode="replace", chart_ids="1")
    assert "اعمال شد".encode() in done.data
    with app.app_context():
        kept = db.session.get(Offering, group_1)
        assert kept.instructor == "دکتر جدید / دکتر دوم"          # same row, new data
        assert [(s.day, s.week_parity) for s in kept.sessions] == [
            ("شنبه", None), ("دوشنبه", "odd")]
        assert kept.exams[0].date == date(2027, 1, 14) and kept.exams[0].start_time == time(8)
        new = Offering.query.filter_by(course_code="1400001", group_number="03").one()
        assert new.exams[0].exam_type == "میان\u200cترم" and new.exams[0].end_time == time(14)
        assert Offering.query.filter_by(course_code="1400001", group_number="02").count() == 0
        assert Offering.query.filter_by(course_code="1400006").count() == 0   # absent → rebuilt
        assert Offering.query.filter_by(course_code="9999999").count() == 0   # not in the chart
        assert Chart.query.one().updated_at is not None


def test_merge_mode_keeps_courses_missing_from_the_export(app, tmp_path):
    client = _site_with_chart(app, tmp_path)
    export = golestan([
        ("1400001_01", "ریاضی ۱", "مختلط", "دکتر جدید", "درس(ت): شنبه 08:00-10:00", "", ""),
    ])
    post_schedule(client, export, action="apply", mode="merge", chart_ids="1")
    with app.app_context():
        assert Offering.query.filter_by(course_code="1400006").count() == 1   # kept
        assert Offering.query.filter_by(course_code="1400001").count() == 1   # group 02 is gone


def test_schedule_import_validates_input(app, tmp_path):
    client = _site_with_chart(app, tmp_path)
    assert "قالب".encode() in post_schedule(client, golestan([]), chart_ids="1").data
    assert "دست‌کم یک چارت".encode() in post_schedule(
        client, golestan([("1400001_01", "x", "", "a", "", "", "")])).data
    assert "ناموفق".encode() in post_schedule(client, b"not a workbook", chart_ids="1").data


def test_schedule_page_requires_admin(app):
    assert app.test_client().get("/admin/schedule").status_code == 302


# ------------------------------------------------------------- student side ---
@pytest.fixture
def two_majors(app):
    with app.app_context():
        ind, cs = Major(id=1, title="صنایع"), Major(id=2, title="کامپیوتر")
        db.session.add_all([ind, cs])
        db.session.add_all([
            Chart(id=1, major_id=1, title="صنایع ۱۴۰۳", entry_prefix="403"),
            Chart(id=2, major_id=2, title="کامپیوتر ۱۴۰۳", entry_prefix="403"),
            Chart(id=3, major_id=2, title="کامپیوتر ۱۴۰۴", entry_prefix="404"),
        ])
        db.session.add(Course(chart_id=1, code="1400001", name="ریاضی", total_units=3,
                              course_type="پایه", term_number=1))
        db.session.commit()
    return app


def student_login(client, code):
    client.post("/login", data={"csrf_token": token(client, "/login"), "student_code": code})


def test_first_visit_asks_for_the_major_and_picks_the_chart_by_entry_code(two_majors):
    client = two_majors.test_client()
    student_login(client, "40412345")
    home = client.get("/home").get_data(as_text=True)
    assert "رشته و جنسیت شما" in home
    with two_majors.app_context():
        assert db.session.get(Student, "40412345").chart_id is None   # waits for the major
    # the other pages send the student back to the question
    assert client.get("/planner").location.endswith("/home")
    assert client.get("/profile").location.endswith("/home")

    client.post("/major", data={"csrf_token": token(client, "/home"), "major_id": "2", "gender": "زن"})
    with two_majors.app_context():
        student = db.session.get(Student, "40412345")
        assert (student.major_id, student.chart_id) == (2, 3)          # 404 → کامپیوتر ۱۴۰۴
    home = client.get("/home").get_data(as_text=True)
    assert "رشته و جنسیت شما" not in home and "ذخیره تغییرات" in home


def test_changing_major_resets_the_old_catalog_data(two_majors):
    client = two_majors.test_client()
    student_login(client, "40312345")
    client.post("/major", data={"csrf_token": token(client, "/home"), "major_id": "1", "gender": "مرد"})
    with two_majors.app_context():
        db.session.add(PassedCourse(student_code="40312345", course_code="1400001"))
        db.session.add(DraftPlan(student_code="40312345", plan_data={"offering_ids": [1]}))
        db.session.commit()

    client.post("/major", data={"csrf_token": token(client, "/home"), "major_id": "2", "gender": "مرد"})
    with two_majors.app_context():
        student = db.session.get(Student, "40312345")
        assert (student.major_id, student.chart_id) == (2, 2)
        assert PassedCourse.query.count() == DraftPlan.query.count() == 0
    # an unknown major is refused
    client.post("/major", data={"csrf_token": token(client, "/home"), "major_id": "99", "gender": "مرد"})
    with two_majors.app_context():
        assert db.session.get(Student, "40312345").major_id == 2


def test_profile_only_offers_charts_of_the_students_major(two_majors):
    client = two_majors.test_client()
    student_login(client, "99912345")
    client.post("/major", data={"csrf_token": token(client, "/home"), "major_id": "2", "gender": "زن"})
    page = client.get("/profile").get_data(as_text=True)
    assert "کامپیوتر ۱۴۰۳" in page and "کامپیوتر ۱۴۰۴" in page and "صنایع ۱۴۰۳" not in page
    other = client.post("/profile/chart", data={"csrf_token": token(client, "/profile"),
                                                "chart_id": "1"}, follow_redirects=True)
    assert "معتبر نیست".encode() in other.data


def test_single_major_site_does_not_ask(app):
    with app.app_context():
        db.session.add(Major(id=1, title="صنایع"))
        db.session.add(Chart(id=1, major_id=1, title="ورودی ۱۴۰۳", entry_prefix="403"))
        db.session.commit()
    client = app.test_client()
    student_login(client, "40312345")
    page = client.get("/home").get_data(as_text=True)
    assert "رشتهٔ تحصیلی" not in page and "جنسیت شما" in page      # only the gender is asked
    with app.app_context():
        student = db.session.get(Student, "40312345")
        assert (student.major_id, student.chart_id) == (1, 1)
    client.post("/major", data={"csrf_token": token(client, "/home"), "gender": "زن"})
    assert "جنسیت شما" not in client.get("/home").get_data(as_text=True)


# --------------------------------------------------------------- migration ---
def test_old_database_is_migrated_to_majors(tmp_path):
    path = tmp_path / "old.db"
    connection = sqlite3.connect(path)
    connection.executescript("""
        CREATE TABLE charts (id INTEGER PRIMARY KEY, title VARCHAR(200) NOT NULL,
            entry_prefix VARCHAR(3) UNIQUE, elective_units INTEGER, updated_at DATETIME NOT NULL);
        INSERT INTO charts VALUES (1, 'ورودی ۱۴۰۳', '403', 22, '2026-01-01 00:00:00');
        CREATE TABLE students (student_code VARCHAR(30) PRIMARY KEY, current_term INTEGER,
            passed_units INTEGER, chart_id INTEGER, is_guest BOOLEAN NOT NULL DEFAULT 0,
            created_at DATETIME, profile_at DATETIME, last_seen_at DATETIME);
        INSERT INTO students (student_code, chart_id) VALUES ('40312345', 1);
    """)
    connection.commit()
    connection.close()

    application = make_app(f"sqlite:///{path}")
    with application.app_context():
        major = Major.query.one()
        chart = Chart.query.one()
        assert chart.major_id == major.id and chart.entry_prefix == "403"
        assert db.session.get(Student, "40312345").major_id == major.id
        # the old "unique prefix" rule is gone: another major can reuse 403
        other = Major(title="کامپیوتر")
        db.session.add(other)
        db.session.flush()
        db.session.add(Chart(major_id=other.id, title="x", entry_prefix="403"))
        db.session.commit()
        with pytest.raises(Exception):
            db.session.add(Chart(major_id=other.id, title="y", entry_prefix="403"))
            db.session.commit()
        db.session.rollback()
        db.session.remove()
        db.engine.dispose()


# ------------------------------------------------- gender & substitute courses ---
def test_setup_needs_both_major_and_gender_in_one_submit(two_majors):
    client = two_majors.test_client()
    student_login(client, "40312345")
    page = client.get("/home").get_data(as_text=True)
    assert 'name="major_id"' in page and 'name="gender"' in page
    t = token(client, "/home")
    for data in ({"gender": "مرد"}, {"major_id": "1"}, {"major_id": "1", "gender": "x"}):
        client.post("/major", data={"csrf_token": t, **data})
        with two_majors.app_context():
            student = db.session.get(Student, "40312345")
            assert student.major_id is None and student.gender is None   # nothing half-saved
    client.post("/major", data={"csrf_token": t, "major_id": "1", "gender": "زن"})
    with two_majors.app_context():
        student = db.session.get(Student, "40312345")
        assert (student.major_id, student.gender) == (1, "زن")


def _planner_site(app):
    with app.app_context():
        db.session.add(Chart(id=1, title="چارت", entry_prefix="403"))
        db.session.add(Course(chart_id=1, code="1000001", name="تربیت بدنی", total_units=1,
                              course_type="عمومی", term_number=1))
        for number, gender in (("01", "مرد"), ("02", "زن"), ("03", "مختلط")):
            offering = Offering(chart_id=1, course_code="1000001", group_number=number,
                                instructor=f"استاد {number}", gender=gender)
            db.session.add(offering)
            offering.sessions.append(Session(day="شنبه", start_time=time(8), end_time=time(10),
                                             kind="نظری"))
        db.session.commit()


def test_planner_hides_groups_of_the_other_gender_and_follows_a_change(app):
    _planner_site(app)
    client = app.test_client()
    student_login(client, "40312345")
    client.post("/major", data={"csrf_token": token(client, "/home"), "gender": "زن"})
    page = client.get("/planner").get_data(as_text=True)
    assert "استاد 02" in page and "استاد 03" in page and "استاد 01" not in page
    assert "مخصوص بانوان" in page

    client.post("/major", data={"csrf_token": token(client, "/home"), "gender": "مرد"})
    page = client.get("/planner").get_data(as_text=True)
    assert "استاد 01" in page and "استاد 03" in page and "استاد 02" not in page


def test_a_group_already_chosen_stays_visible_with_a_warning_after_a_gender_change(app):
    _planner_site(app)
    client = app.test_client()
    student_login(client, "40312345")
    client.post("/major", data={"csrf_token": token(client, "/home"), "gender": "مرد"})
    with app.app_context():
        group = Offering.query.filter_by(group_number="01").one().id
        db.session.add(DraftPlan(student_code="40312345", name="x",
                                 plan_data={"offering_ids": [group], "preferred_instructors": {}}))
        db.session.commit()
    client.post("/major", data={"csrf_token": token(client, "/home"), "gender": "زن"})
    page = client.get("/planner").get_data(as_text=True)
    assert "مخصوص آقایان است و با جنسیت" in page                  # warned, not dropped
    assert "استاد 01" in page and "استاد 02" in page


def test_substitute_courses_are_marked_for_the_browser_to_lock(app):
    from app.models import CourseAlternative

    _planner_site(app)
    with app.app_context():
        db.session.add(Course(chart_id=1, code="1000002", name="قرآن", total_units=2,
                              course_type="عمومی", term_number=1))
        db.session.add(Course(chart_id=1, code="1000003", name="نهج البلاغه", total_units=2,
                              course_type="عمومی", term_number=1))
        db.session.add_all([CourseAlternative(chart_id=1, group_name="قرآن/نهج", course_code=code)
                            for code in ("1000002", "1000003")])
        for code in ("1000002", "1000003"):
            db.session.add(Offering(chart_id=1, course_code=code, group_number="01",
                                    instructor="استاد", gender="مختلط"))
        db.session.commit()
    client = app.test_client()
    student_login(client, "40312345")
    client.post("/major", data={"csrf_token": token(client, "/home"), "gender": "مرد"})
    page = client.get("/planner").get_data(as_text=True)
    assert page.count('data-alt="قرآن/نهج"') == 2
    assert 'data-alt=""' in page                                   # the PE course has none
    profile = client.get("/profile").get_data(as_text=True)
    assert profile.count('data-alt="قرآن/نهج"') >= 2


def test_gender_values_of_the_education_system_are_understood():
    from app.services.majors import gender_allows, offering_gender

    assert [offering_gender(x) for x in ("مرد", "زن", "مختلط", None, "آقایان", "بانوان")] == [
        "مرد", "زن", None, None, "مرد", "زن"]
    assert gender_allows("مختلط", "زن") and gender_allows("زن", "زن")
    assert not gender_allows("مرد", "زن") and gender_allows("مرد", None)
