import re
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from openpyxl import load_workbook

from app import create_app
from app.extensions import db
from app.models import Chart, Course, CourseAlternative, PassedCourse, Student, Track, TrackCourse
from app.services.progress import degree_progress
from app.services.tracks import student_courses, spec_requirement

SAMPLES = Path(__file__).resolve().parents[1] / "samples"


@pytest.fixture
def app():
    application = create_app(
        {"TESTING": True, "SECRET_KEY": "t", "SQLALCHEMY_DATABASE_URI": "sqlite://",
         "ADMIN_USERNAME": "admin", "ADMIN_PASSWORD": "initial-secret",
         "RATELIMIT_KEY_PREFIX": uuid4().hex})
    with application.app_context():
        db.create_all()
    yield application
    with application.app_context():
        db.session.remove()
        db.drop_all()


def token(client, url):
    page = client.get(url, follow_redirects=True).data
    return re.search(rb'name="csrf_token" value="([^"]+)"', page).group(1).decode()


def admin(app):
    client = app.test_client()
    client.post("/admin/login", data={"csrf_token": token(client, "/admin/login"),
                                      "username": "admin", "password": "initial-secret"})
    return client


def upload(client, data, **form):
    return client.post("/admin/", data={
        "csrf_token": token(client, "/admin/"), "workbook": (BytesIO(data), "c.xlsx"), **form},
        content_type="multipart/form-data", follow_redirects=True)


def electrical(client, entry=403, **form):
    form = {"chart_id": "new", "major_id": "new", "new_major_title": "مهندسی برق",
            "entry_prefix": str(entry), **form}
    return upload(client, (SAMPLES / f"electrical_{entry}.xlsx").read_bytes(), **form)


def student_session(app, code="40312345"):
    client = app.test_client()
    client.post("/login", data={"csrf_token": token(client, "/login"), "student_code": code})
    client.post("/major", data={"csrf_token": token(client, "/home"), "gender": "مرد"})
    return client


def track_id(app, name):
    with app.app_context():
        return Track.query.filter_by(name=name).one().id


def test_electrical_chart_imports_with_its_tracks_and_elective_units(app):
    client = admin(app)
    page = electrical(client).get_data(as_text=True)
    assert "4 گرایش" in page or "۴ گرایش" in page or "(4 گرایش)" in page
    with app.app_context():
        chart = Chart.query.one()
        assert chart.elective_units == 13            # from the workbook's settings sheet
        assert {t.name for t in Track.query.all()} == {"الکترونیک", "مخابرات", "قدرت", "کنترل"}
        control = Track.query.filter_by(name="کنترل").one()
        assert (control.min_courses, control.min_labs) == (1, 3)
    # an elective-units value typed in the form wins over the workbook
    upload(client, (SAMPLES / "electrical_403.xlsx").read_bytes(), chart_id="1", elective_units="20")
    with app.app_context():
        assert Chart.query.one().elective_units == 20


def test_every_track_totals_140_units(app):
    admin_client = admin(app)
    for entry in (401, 402, 403):
        electrical(admin_client, entry)
    with app.app_context():
        for chart in Chart.query.all():
            for track in Track.query.filter_by(chart_id=chart.id):
                student = Student(student_code="x", chart_id=chart.id, track_id=track.id)
                courses = student_courses(student, chart.id)
                alternatives = [(a.group_name, a.course_code)
                                for a in CourseAlternative.query.filter_by(chart_id=chart.id)]
                progress = degree_progress(courses, set(), alternatives, chart.elective_units,
                                           spec_requirement(track))
                assert progress["required_total"] == 140, (chart.title, track.name)


def test_track_decides_the_role_of_a_course(app):
    electrical(admin(app))
    with app.app_context():
        chart = Chart.query.one()
        roles = {}
        for name in ("الکترونیک", "مخابرات", "قدرت"):
            student = Student(student_code="x", chart_id=chart.id, track_id=track_id(app, name))
            roles[name] = {c.code: c for c in student_courses(student, chart.id)}
        micro = "2222232"                                   # microprocessor design
        assert roles["الکترونیک"][micro].course_type == "اصلی"
        assert roles["الکترونیک"][micro].term_number == 6
        assert roles["مخابرات"][micro].course_type == "اختیاری"     # free elective elsewhere
        assert roles["مخابرات"]["2222231"].course_type == "اصلی"
        assert roles["قدرت"]["2222059"].course_type == "تخصصی-انتخابی"
        # the power track takes the machines lab in term 6, the others in term 7
        assert roles["قدرت"]["2222168"].term_number == 6
        assert roles["الکترونیک"]["2222168"].term_number == 7
        # no track chosen: the plain catalog
        plain = {c.code: c for c in student_courses(Student(student_code="y", chart_id=chart.id), chart.id)}
        assert plain[micro].course_type == "اختیاری"


def test_specialised_electives_count_to_the_minimum_then_overflow_to_electives(app):
    electrical(admin(app))
    with app.app_context():
        chart = Chart.query.one()
        track = Track.query.filter_by(name="الکترونیک").one()
        courses = student_courses(Student(student_code="x", chart_id=chart.id, track_id=track.id), chart.id)
        passed = {"2222469", "2222237", "2222191", "2222233",        # 4 courses (3 needed)
                  "2222165"}                                          # 1 lab (3 needed)
        progress = degree_progress(courses, passed, [], chart.elective_units, spec_requirement(track))
        spec = progress["spec"]
        assert (spec["passed_courses"], spec["passed_labs"]) == (4, 1)
        assert spec["required_units"] == 12 and spec["counted_units"] == 9 + 1
        assert spec["overflow_units"] == 3                            # the 4th course
        assert progress["elective"]["passed_units"] == 3              # … counts as an elective


def test_student_picks_a_track_and_the_home_page_follows(app):
    electrical(admin(app))
    client = student_session(app)
    home = client.get("/home").get_data(as_text=True)
    assert "گرایش" in home and "هنوز انتخاب نکرده‌ام" in home
    assert "تخصصی انتخابی" not in home                              # needs a track first

    client.post("/track", data={"csrf_token": token(client, "/home"),
                                "track_id": str(track_id(app, "کنترل"))})
    home = client.get("/home").get_data(as_text=True)
    assert "تخصصی انتخابی" in home and "از ۱ درس".replace("۱", "1") in home.replace("۱", "1")
    with app.app_context():
        assert db.session.get(Student, "40312345").track_id == track_id(app, "کنترل")

    # nonsense and other charts' tracks are refused, clearing works
    client.post("/track", data={"csrf_token": token(client, "/home"), "track_id": "999"})
    with app.app_context():
        assert db.session.get(Student, "40312345").track_id == track_id(app, "کنترل")
    client.post("/track", data={"csrf_token": token(client, "/home"), "track_id": ""})
    with app.app_context():
        assert db.session.get(Student, "40312345").track_id is None


def test_profile_shows_track_courses_with_the_chosen_role(app):
    electrical(admin(app))
    client = student_session(app)
    client.post("/track", data={"csrf_token": token(client, "/profile"),
                                "track_id": str(track_id(app, "قدرت")), "back": "profile"})
    page = client.get("/profile").get_data(as_text=True)
    assert 'name="track_id"' in page and "ماشین مخصوص" in page
    assert 'data-lab="1"' in page                                    # labs are marked for the counter
    assert "تخصصی-انتخابی" in page                                   # side-panel row for the track


def test_a_track_survives_a_new_upload_of_the_chart(app):
    client = admin(app)
    electrical(client)
    student_client = student_session(app)
    student_client.post("/track", data={"csrf_token": token(student_client, "/home"),
                                        "track_id": str(track_id(app, "مخابرات"))})
    upload(client, (SAMPLES / "electrical_403.xlsx").read_bytes(), chart_id="1")
    with app.app_context():
        student = db.session.get(Student, "40312345")
        assert student.track_id == track_id(app, "مخابرات")          # matched by name


def test_deleting_the_chart_removes_its_tracks(app):
    client = admin(app)
    electrical(client)
    student_session(app)
    client.post("/admin/charts/1/delete", data={"csrf_token": token(client, "/admin/")})
    with app.app_context():
        assert Track.query.count() == TrackCourse.query.count() == Course.query.count() == 0


def test_track_sheets_are_validated(app, tmp_path):
    workbook = load_workbook(SAMPLES / "electrical_403.xlsx")
    sheet = workbook["دروس گرایش‌ها"]
    sheet.append(["2222232", "ناشناس", "اصلی", 6, None])          # unknown track
    sheet.append(["2222232", "قدرت", "نامعتبر", 6, None])         # bad role
    sheet.append(["1111111", "قدرت", "اصلی", 6, None])            # unknown course
    path = tmp_path / "bad.xlsx"
    workbook.save(path)
    page = upload(admin(app), path.read_bytes(), chart_id="new", major_id="new",
                  new_major_title="برق", entry_prefix="403").get_data(as_text=True)
    assert "تعریف نشده" in page and "نقش باید" in page and "در شیت دروس وجود ندارد" in page
    with app.app_context():
        assert Track.query.count() == 0
