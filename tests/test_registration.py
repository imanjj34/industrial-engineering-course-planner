from datetime import time

from app.extensions import db
from app.models import (
    Chart, Course, CourseAlternative, CourseCondition, CourseEquivalent, Dependency,
    Offering, PassedCourse, PreliminaryPlan, Session, Student,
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


def save_current(client, current=()):
    return client.post("/preliminary", data={
        "csrf_token": token(client, "/home"), "action": "save_current",
        "current": list(current)}, follow_redirects=True)


def save(client, courses, current=()):
    save_current(client, current)
    return client.post("/preliminary", data={
        "csrf_token": token(client, "/home"), "action": "save_list",
        "course": list(courses)}, follow_redirects=True)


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


def test_current_courses_are_asked_first_then_editable(app):
    site(app)
    student = student_session(app)
    page = student.get("/preliminary").get_data(as_text=True)
    # step 1 only: current-course cards, no eligible list yet
    assert "گام ۱: درس‌هایی که این ترم می‌گذرانم" in page
    assert 'name="current" value="1000001"' in " ".join(page.split())
    assert "ذخیره و ادامه" in page and "ذخیرهٔ فهرست" not in page
    assert "ویرایش دروس در حال گذراندن" not in page
    # saving no current course is a valid answer and is not asked again
    page = save_current(student, []).get_data(as_text=True)
    assert "ویرایش دروس در حال گذراندن" in page and "ذخیرهٔ فهرست" in page
    assert "گام ۱" not in student.get("/preliminary").get_data(as_text=True)
    # editing reopens the cards with the saved choice checked
    save_current(student, ["1000001"])
    page = student.get("/preliminary?edit_current=1").get_data(as_text=True)
    assert "ویرایش دروس در حال گذراندن" in page and "انصراف" in page
    assert 'name="current" value="1000001" data-units="3" checked' in " ".join(page.split())


def test_editing_current_courses_marks_now_ineligible_picks(app):
    site(app)
    student = student_session(app)
    save(student, ["1000002"], current=["1000001"])     # ریاضی ۲ unlocked by ریاضی ۱
    assert codes(app) == ["1000002"]
    page = save_current(student, []).get_data(as_text=True)
    assert "هشدار" in page and "علامت زده شدند" in page and "ریاضی ۲" in page
    assert "دیگر قابل اخذ نیست" in page
    assert codes(app) == ["1000002"]                    # kept, marked, not dropped
    # the student removes it by unchecking and saving the list
    save(student, [], current=[])
    assert codes(app) == []


def test_current_choices_respect_equivalents_prereqs_and_min_term(app):
    site(app)
    student = student_session(app)
    with app.app_context():
        # قرآن passed: نهج (its substitute) must not be offered as current,
        # and درس سنگین counts as passed through its equivalent قرآن.
        db.session.add(PassedCourse(student_code="40312345", course_code="1000004"))
        db.session.add(CourseEquivalent(
            chart_id=1, course_code="1000006", equivalent_codes="1000004"))
        # ریاضی ۱ needs term 5; the student is in term 2.
        db.session.add(CourseCondition(
            chart_id=1, course_code="1000001", kind="min_term", value=5, mandatory=True))
        db.session.get(Student, "40312345").current_term = 2
        db.session.commit()
    page = " ".join(student.get("/preliminary").get_data(as_text=True).split())
    for code in ("1000001", "1000002", "1000003", "1000004", "1000005", "1000006"):
        assert f'name="current" value="{code}"' not in page
    with app.app_context():
        db.session.get(Student, "40312345").current_term = 5
        db.session.commit()
    page = " ".join(student.get("/preliminary").get_data(as_text=True).split())
    assert 'name="current" value="1000001"' in page          # minimum term now met
    assert 'name="current" value="1000002"' not in page      # prerequisite not passed
    assert 'name="current" value="1000005"' not in page      # substitute already passed
    assert 'name="current" value="1000006"' not in page      # equivalent already passed
    # the server rejects ineligible current courses even if submitted directly
    page = save_current(student, ["1000001", "1000002", "1000005"]).get_data(as_text=True)
    assert "ذخیره نشدند" in page
    with app.app_context():
        assert db.session.get(PreliminaryPlan, "40312345").current_codes == ["1000001"]


def test_planner_and_generator_assume_current_courses_are_passed(app):
    site(app)
    student = student_session(app)
    # ریاضی ۱ is being taken now, so ریاضی ۲ (its dependent) is plannable
    save(student, ["1000002"], current=["1000001"])
    page = student.get("/planner").get_data(as_text=True)
    assert "درس‌های فهرست مقدماتی شما" in page and "ریاضی ۲" in page
    assert "پیش‌نیازهای گذرانده‌نشده: ریاضی ۱" not in page
    assert "این ترم در حال گذراندن آن هستید" in page     # ریاضی ۱ itself, with reason
    page = student.get("/planner/generate").get_data(as_text=True)
    assert 'name="course" value="1000002"' in " ".join(page.split())
