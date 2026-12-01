import re
from datetime import date, time
from uuid import uuid4

import pytest

from app import create_app
from app.extensions import db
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
    response = client.get("/")
    match = re.search(rb'name="csrf_token" value="([^"]+)"', response.data)
    assert match
    return match.group(1).decode()


def _login(client):
    client.post(
        "/",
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
    assert "استاد ترجیحی این درس".encode() in page.data
    assert "شنبه".encode() in page.data

    saved = client.post(
        "/planner",
        data={
            "csrf_token": _csrf_token(client),
            "offering_1234567": str(ids[0]),
            "offering_2345678": str(ids[1]),
            "preferred_1234567": "استاد الف",
            "preferred_2345678": "استاد ب",
        },
        follow_redirects=True,
    )
    assert saved.status_code == 200
    assert "هشدارهای تداخل".encode() in saved.data
    assert "از سقف واحد بیشتر است".encode() in saved.data
    assert "پیش‌نویس برنامه ذخیره شد".encode() in saved.data
    with scheduler_app.app_context():
        draft = DraftPlan.query.one()
        assert draft.plan_data == {
            "offering_ids": list(ids),
            "preferred_instructors": {
                "1234567": "استاد الف",
                "2345678": "استاد ب",
            },
        }

    printable = client.get("/planner/print")
    assert printable.status_code == 200
    assert b'<html lang="fa" dir="rtl">' in printable.data
    assert b"Vazirmatn-Regular.woff2" in printable.data
    assert b"window.print()" in printable.data
    assert "تداخل".encode() in printable.data
    assert "امتحان".encode() in printable.data
