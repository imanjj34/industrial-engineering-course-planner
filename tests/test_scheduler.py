import re
from datetime import date, time
from uuid import uuid4

import pytest

from app import create_app
from app.extensions import db
from app.models import Chart
from app.models import Course, DraftPlan, Exam, Offering, Session
from app.services.scheduler import find_conflicts


@pytest.fixture
def scheduler_app():
    application = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "scheduler-test-secret",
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


def _session(day, start, end, parity=None):
    return {
        "day": day,
        "start_time": time.fromisoformat(start),
        "end_time": time.fromisoformat(end),
        "week_parity": parity,
    }


def _offering(name, group, sessions=(), exams=()):
    return {
        "course_name": name,
        "course_code": name,
        "group_number": group,
        "sessions": list(sessions),
        "exams": list(exams),
    }


def test_class_conflicts_use_half_open_time_intervals():
    first = _offering("ریاضی", "۱", [_session("شنبه", "08:00", "10:00", "odd")])
    adjacent = _offering("فیزیک", "۲", [_session("شنبه", "10:00", "11:00")])
    overlapping = _offering(
        "شیمی", "۳", [_session("شنبه", "09:30", "11:00", "odd")]
    )
    different_week = _offering(
        "زیست", "۴", [_session("شنبه", "09:00", "10:30", "even")]
    )

    assert find_conflicts([first, adjacent]) == []
    assert find_conflicts([first, different_week]) == []
    conflicts = find_conflicts([first, overlapping])

    assert len(conflicts) == 1
    assert conflicts[0]["kind"] == "class"
    assert (conflicts[0]["course_a"], conflicts[0]["group_a"]) == ("ریاضی", "۱")
    assert (conflicts[0]["course_b"], conflicts[0]["group_b"]) == ("شیمی", "۳")
    assert conflicts[0]["day"] == "شنبه"
    assert conflicts[0]["start_time"] == time(9, 30)
    assert conflicts[0]["end_time"] == time(10)


def test_exam_conflicts_include_date_and_are_returned_after_class_conflicts():
    exam_date = date(2026, 12, 20)
    first = _offering(
        "آمار",
        "۱",
        [_session("دوشنبه", "08:00", "10:00")],
        [{"date": exam_date, "start_time": time(9), "end_time": time(11)}],
    )
    second = _offering(
        "برنامه‌نویسی",
        "۲",
        [_session("دوشنبه", "09:00", "11:00")],
        [{"date": exam_date, "start_time": time(10), "end_time": time(12)}],
    )
    other_date = _offering(
        "تاریخ",
        "۳",
        exams=[{"date": date(2026, 12, 21), "start_time": time(9), "end_time": time(12)}],
    )

    conflicts = find_conflicts([first, second, other_date])

    assert [conflict["kind"] for conflict in conflicts] == ["class", "exam"]
    exam_conflict = conflicts[1]
    assert exam_conflict["date"] == exam_date
    assert exam_conflict["start_time"] == time(10)
    assert exam_conflict["end_time"] == time(11)


def _csrf_token(client):
    # a logged-in client is redirected home; every logged-in page has a form with the token
    response = client.get("/login", follow_redirects=True)
    match = re.search(rb'name="csrf_token" value="([^"]+)"', response.data)
    assert match
    return match.group(1).decode()


def _login(client):
    client.post(
        "/login",
        data={"csrf_token": _csrf_token(client), "student_code": "12345678"},
    )


def test_planner_saves_groups_and_preferences_even_with_conflict_warnings(scheduler_app):
    client = scheduler_app.test_client()
    _login(client)
    with scheduler_app.app_context():
        courses = [
            Course(
                code="1234567",
                name="ریاضی",
                total_units=12,
                course_type="اصلی",
            ),
            Course(
                code="2345678",
                name="فیزیک",
                total_units=12,
                course_type="اصلی",
            ),
        ]
        db.session.add_all(courses)
        db.session.flush()
        first = Offering(
            course_code=courses[0].code,
            group_number="۱",
            instructor="استاد الف",
        )
        second = Offering(
            course_code=courses[1].code,
            group_number="۲",
            instructor="استاد ب",
        )
        db.session.add_all([first, second])
        db.session.flush()
        db.session.add_all(
            [
                Session(
                    offering_id=first.id,
                    day="شنبه",
                    start_time=time(8),
                    end_time=time(10),
                ),
                Session(
                    offering_id=second.id,
                    day="شنبه",
                    start_time=time(9),
                    end_time=time(11),
                ),
                Exam(
                    offering_id=first.id,
                    date=date(2026, 12, 20),
                    start_time=time(8),
                    end_time=time(10),
                ),
                Exam(
                    offering_id=second.id,
                    date=date(2026, 12, 20),
                    start_time=time(9),
                    end_time=time(11),
                ),
            ]
        )
        db.session.commit()
        ids = (first.id, second.id)

    page = client.get("/planner")
    assert page.status_code == 200
    assert "استاد الف".encode() in page.data
    assert "فقط یک گروه".encode() in page.data            # single-group courses are an on/off switch
    assert b'type="checkbox" role="switch"' in page.data
    assert "استاد ترجیحی این درس".encode() not in page.data  # nothing to choose between
    assert "شنبه".encode() in page.data

    saved = client.post(
        "/planner",
        data={
            "csrf_token": _csrf_token(client),
            "offering_1234567": str(ids[0]),
            "offering_2345678": str(ids[1]),
        },
        follow_redirects=True,
    )
    assert saved.status_code == 200
    assert "هشدارهای تداخل".encode() in saved.data
    assert "از سقف واحد بیشتر است".encode() in saved.data
    assert "برنامه ذخیره شد".encode() in saved.data
    with scheduler_app.app_context():
        draft = DraftPlan.query.one()
        assert draft.plan_data == {
            "offering_ids": list(ids),
            "preferred_instructors": {},
        }

    printable = client.get("/planner/print")
    assert printable.status_code == 200
    assert b'<html lang="fa" dir="rtl">' in printable.data
    assert b"Vazirmatn-Regular.woff2" in printable.data
    assert b"data-print" in printable.data and b"js/common.js" in printable.data
    assert "تداخل".encode() in printable.data
    assert "امتحان".encode() in printable.data


# ---- exams that must NOT be reported as conflicts ----

def _exam(day, start, end):
    return {"date": day, "start_time": start, "end_time": end}


def _exam_conflicts(first, second):
    return [
        item
        for item in find_conflicts([
            _offering("الف", "01", exams=first),
            _offering("ب", "01", exams=second),
        ])
        if item["kind"] == "exam"
    ]


def test_exams_on_different_dates_never_conflict_even_at_the_same_time():
    assert not _exam_conflicts(
        [_exam(date(2027, 1, 14), time(9), time(11))],
        [_exam(date(2027, 1, 15), time(9), time(11))],
    )


def test_back_to_back_exams_on_the_same_day_do_not_conflict():
    assert not _exam_conflicts(
        [_exam(date(2027, 1, 14), time(9), time(11))],
        [_exam(date(2027, 1, 14), time(11), time(13))],        # starts exactly when the first ends
    )


def test_exams_in_separate_parts_of_the_same_day_do_not_conflict():
    assert not _exam_conflicts(
        [_exam(date(2027, 1, 14), time(8), time(10))],
        [_exam(date(2027, 1, 14), time(15), time(17))],
    )


def test_a_course_without_an_exam_never_conflicts_on_exams():
    assert not _exam_conflicts([_exam(date(2027, 1, 14), time(9), time(11))], [])


def test_one_course_with_two_exams_only_clashes_with_the_matching_one():
    first = [_exam(date(2027, 1, 14), time(9), time(11)), _exam(date(2027, 1, 20), time(9), time(11))]
    second = [_exam(date(2027, 1, 20), time(10), time(12))]
    clashes = _exam_conflicts(first, second)
    assert len(clashes) == 1 and clashes[0]["date"] == date(2027, 1, 20)


def test_midterm_and_final_of_the_same_course_are_not_compared_with_each_other():
    midterm = _exam(date(2027, 1, 14), time(9), time(11))
    final = _exam(date(2027, 1, 14), time(9), time(11))        # same slot, but same offering
    assert not [item for item in find_conflicts([_offering("الف", "01", exams=[midterm, final])])
                if item["kind"] == "exam"]


def test_exam_conflict_dates_are_shown_in_jalali_on_the_planner_pages():
    from app.services.scheduler import to_jalali

    assert to_jalali(date(2027, 1, 14)) == "1405/10/24"


# ---- planner UI contract: switches, autosave, save+print, bar placement ----

def _two_group_course(app):
    from app.models import Offering, Session

    with app.app_context():
        db.session.add(Course(code="7777777", name="دو گروهی", total_units=3, course_type="اصلی", term_number=1))
        db.session.flush()
        ids = []
        for group, instructor, day in (("01", "استاد یک", "شنبه"), ("02", "استاد دو", "دوشنبه")):
            offering = Offering(course_code="7777777", group_number=group, instructor=instructor)
            db.session.add(offering)
            db.session.flush()
            db.session.add(Session(offering_id=offering.id, day=day, start_time=time(8), end_time=time(10)))
            ids.append(offering.id)
        db.session.commit()
    return ids


def test_multi_group_courses_get_a_menu_and_a_per_course_clash_filter(scheduler_app):
    _two_group_course(scheduler_app)
    client = scheduler_app.test_client()
    _login(client)
    html = client.get("/planner").get_data(as_text=True)
    card = html[html.index('data-course="7777777"'):]
    card = card[:card.index("</section>")]
    assert 'class="group-menu' in card and "course-hide-conflicts" in card
    assert "استاد ترجیحی این درس" in card and 'type="radio"' in card
    assert 'role="switch"' not in card
    assert 'id="clear-filters"' in html and "حذف همهٔ فیلترها" in html


def test_bar_is_in_the_schedule_column_and_print_saves(scheduler_app):
    _two_group_course(scheduler_app)
    client = scheduler_app.test_client()
    _login(client)
    html = client.get("/planner").get_data(as_text=True)
    assert "ذخیره پیش‌نویس" not in html and "ذخیره و چاپ" in html
    assert html.index('id="panel-schedule"') < html.index('id="unit-count"') < html.index('id="timeline"')
    assert 'id="schedule-empty"' not in html and "هنوز گروهی انتخاب نشده است" not in html


def test_saving_with_the_print_button_redirects_to_the_print_page(scheduler_app):
    ids = _two_group_course(scheduler_app)
    client = scheduler_app.test_client()
    _login(client)
    response = client.post(
        "/planner",
        data={"csrf_token": _csrf_token(client), "offering_7777777": str(ids[1]), "after": "print"},
    )
    assert response.status_code == 302 and response.location.endswith("/planner/print")
    with scheduler_app.app_context():
        assert DraftPlan.query.one().plan_data["offering_ids"] == [ids[1]]
    assert "دو گروهی".encode() in client.get("/planner/print").data


def test_autosave_returns_json_and_leaves_no_flash_message_behind(scheduler_app):
    ids = _two_group_course(scheduler_app)
    client = scheduler_app.test_client()
    _login(client)
    token = _csrf_token(client)
    ok = client.post(
        "/planner",
        data={"csrf_token": token, "offering_7777777": str(ids[0])},
        headers={"X-Requested-With": "fetch"},
    )
    assert ok.status_code == 200 and ok.get_json()["ok"] is True and ok.get_json()["saved"] == 1
    bad = client.post(
        "/planner",
        data={"csrf_token": token, "offering_7777777": "999999"},
        headers={"X-Requested-With": "fetch"},
    )
    assert bad.status_code == 400 and bad.get_json()["ok"] is False
    page = client.get("/planner").get_data(as_text=True)
    assert "پیش‌نویس" not in page and "ذخیره نشد" not in page          # nothing queued for the next page
    with scheduler_app.app_context():
        assert DraftPlan.query.one().plan_data["offering_ids"] == [ids[0]]


# ---- planner details: switch layout, chevron/count, unoffered courses, autosave delay ----

def _single_group_course(app, code="6666666"):
    with app.app_context():
        db.session.add(Course(code=code, name="تک گروهی", total_units=2, course_type="اصلی", term_number=1))
        db.session.flush()
        offering = Offering(course_code=code, group_number="01", instructor="استاد تک")
        db.session.add(offering)
        db.session.flush()
        db.session.add(Session(offering_id=offering.id, day="شنبه", start_time=time(8), end_time=time(10)))
        db.session.commit()


def test_single_group_switch_sits_last_in_its_box_with_no_explanation_text(scheduler_app):
    _single_group_course(scheduler_app)
    client = scheduler_app.test_client()
    _login(client)
    html = client.get("/planner").get_data(as_text=True)
    box = html[html.index('class="single-group offering-choice"'):]
    box = box[: box.index("</label>") + len("</label>")]
    assert box.index('class="single-text"') < box.index('class="course-switch"')     # switch after the text -> left in RTL
    assert 'role="switch"' in box and 'class="switch-ui"' in box
    assert "روشن =" not in html and "این درس در برنامه باشد" not in html


def test_group_menu_shows_how_many_groups_it_holds(scheduler_app):
    _two_group_course(scheduler_app)
    client = scheduler_app.test_client()
    _login(client)
    html = client.get("/planner").get_data(as_text=True)
    card = html[html.index('data-course="7777777"'):]
    card = card[: card.index("</summary>")]
    assert 'class="menu-text"' in card and "2 گروه" in card


def test_saved_course_without_any_group_is_listed_with_an_explanation(scheduler_app):
    from app.models import SelectedCourse

    client = scheduler_app.test_client()
    _login(client)                                          # creates the student
    with scheduler_app.app_context():
        db.session.add(Course(code="8888888", name="درس بدون گروه", total_units=2, course_type="اصلی", term_number=3))
        db.session.commit()
        db.session.add(SelectedCourse(student_code="12345678", course_code="8888888"))
        db.session.commit()
    html = client.get("/planner").get_data(as_text=True)
    card = html[html.index('data-course="8888888"'):]
    card = card[: card.index("</section>")]
    assert "درس بدون گروه" in card
    assert "هیچ گروه درسی برای این درس در این ترم در نظر گرفته نشده است" in card
    assert 'type="radio"' not in card and 'type="checkbox"' not in card      # nothing to choose


def test_unsaved_courses_without_groups_are_not_listed(scheduler_app):
    with scheduler_app.app_context():
        db.session.add(Course(code="8888888", name="درس بدون گروه", total_units=2, course_type="اصلی", term_number=3))
        db.session.commit()
    client = scheduler_app.test_client()
    _login(client)
    assert "درس بدون گروه" not in client.get("/planner").get_data(as_text=True)


def test_planner_autosave_delay_comes_from_the_admin_setting(scheduler_app):
    import json
    import re

    from app.services.charts import set_setting

    client = scheduler_app.test_client()
    _login(client)

    def delay():
        html = client.get("/planner").get_data(as_text=True)
        blob = re.search(r'id="planner-data">(.*?)</script>', html, re.S).group(1)
        return json.loads(blob)["autosave_ms"]

    assert delay() == 1000
    with scheduler_app.app_context():
        set_setting("autosave_seconds", "5")
    assert delay() == 5000
