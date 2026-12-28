from datetime import time

from app.extensions import db
from app.models import (
    Chart, Course, CourseAlternative, Dependency, Offering, PreliminaryPlan, Session, Student,
)
from tests.test_tracks import admin, app, student_session, token  # noqa: F401


def site(app):
    with app.app_context():
        db.session.add(Chart(id=1, title="ورودی ۱۴۰۳", entry_prefix="403"))
        for code, name, units, term in (
            ("1000001", "ریاضی ۱", 3, 1), ("1000002", "ریاضی ۲", 3, 2),
            ("1000003", "ریاضی ۳", 3, 3), ("1000004", "قرآن", 2, 1), ("1000005", "نهج", 2, 1),
            ("1000006", "درس سنگین", 22, 4),
        ):
            db.session.add(Course(chart_id=1, code=code, name=name, total_units=units,
                                  course_type="پایه", term_number=term))
        for code, related in (("1000002", "1000001"), ("1000003", "1000002")):
            db.session.add(Dependency(chart_id=1, course_code=code, related_code=related, type="prereq"))
        for code in ("1000004", "1000005"):
            db.session.add(CourseAlternative(chart_id=1, group_name="ق", course_code=code))
        offering = Offering(chart_id=1, course_code="1000002", group_number="01", instructor="استاد")
        offering.sessions.append(Session(day="شنبه", start_time=time(8), end_time=time(10), kind="نظری"))
        db.session.add(offering)
        db.session.commit()


def set_main_open(client, is_open):
    data = {"csrf_token": token(client, "/admin/settings"), "autosave_seconds": "1"}
    if is_open:
        data["main_registration_open"] = "on"
    client.post("/admin/settings", data=data)


def save(client, courses, current=()):
    return client.post("/preliminary", data={
        "csrf_token": token(client, "/home"), "course": list(courses), "current": list(current)},
        follow_redirects=True)


def codes(app):
    with app.app_context():
        return db.session.get(PreliminaryPlan, "40312345").course_codes


def test_preliminary_is_always_open_and_main_is_toggled_by_admin(app):
    site(app)
    boss, student = admin(app), student_session(app)
    # main registration is open by default, and preliminary is open too
    assert student.get("/preliminary").status_code == 200
    assert student.get("/planner").status_code == 200
    set_main_open(boss, False)
    assert student.get("/preliminary").status_code == 200     # still open
    assert student.get("/planner").location.endswith("/preliminary")
    assert "ثبت‌نام اصلی (بسته)" in student.get("/home").get_data(as_text=True)
    set_main_open(boss, True)
    assert student.get("/preliminary").status_code == 200
    assert student.get("/planner").status_code == 200


def test_courses_being_taken_unlock_next_term_and_order_is_by_term(app):
    site(app)
    student = student_session(app)
    save(student, ["1000002"])                              # prerequisite not met
    assert codes(app) == []
    page = save(student, ["1000002", "1000004"], current=["1000001"]).get_data(as_text=True)
    assert codes(app) == ["1000002", "1000004"]
    assert page.index('value="1000004"') < page.index('value="1000002"')    # term 1 before term 2
    assert "در حال گذراندن" in page and "پیش‌نیازهای گذرانده‌نشده" in page


def test_substitutes_and_unit_limit(app):
    site(app)
    student = student_session(app)
    save(student, ["1000004", "1000005"])
    assert codes(app) == ["1000004"]
    page = save(student, ["1000006", "1000001"]).get_data(as_text=True)    # 25 units
    assert "ذخیره نشد" in page and codes(app) == ["1000004"]


def test_main_registration_puts_the_preliminary_list_first_and_list_persists(app):
    site(app)
    boss = admin(app)
    set_main_open(boss, False)
    student = student_session(app)
    save(student, ["1000002", "1000004"], current=["1000001"])
    set_main_open(boss, True)
    with app.app_context():
        from app.models import PassedCourse
        db.session.add(PassedCourse(student_code="40312345", course_code="1000001"))
        db.session.commit()
    page = student.get("/planner").get_data(as_text=True)
    assert "درس‌های فهرست مقدماتی شما" in page
    assert "قرآن: این ترم گروهی برای آن ارائه نشده است" in page
    # closing main again does not clear the preliminary list
    set_main_open(boss, False)
    assert 'value="1000004" data-units="2" checked' in " ".join(
        student.get("/preliminary").get_data(as_text=True).split())


def test_welcome_window_is_shown_once_per_student_code(app):
    client = app.test_client()
    client.post("/login", data={"csrf_token": token(client, "/login"), "student_code": "40300009"})
    page = client.get("/home").get_data(as_text=True)
    assert "متوجه شدم، ورود به برنامه" in page and "روی سرور ذخیره می‌شود" in page
    response = client.post("/welcome", data={"csrf_token": token(client, "/home"),
                                              "next": "https://evil.example/x"})
    assert response.location.endswith("/home") and "evil" not in response.location
    assert "متوجه شدم" not in client.get("/home").get_data(as_text=True)
    # also on another device
    other = app.test_client()
    other.post("/login", data={"csrf_token": token(other, "/login"), "student_code": "40300009"})
    assert "متوجه شدم" not in other.get("/home").get_data(as_text=True)
    with app.app_context():
        assert db.session.get(Student, "40300009").welcomed_at is not None
