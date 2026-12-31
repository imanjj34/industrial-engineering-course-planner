import re
from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from app import create_app
from app.extensions import db
from app.models import Chart, DraftPlan, PassedCourse, PreliminaryPlan, Student
from app.services.charts import set_setting
from app.services.guest_cleanup import purge_stale_guests

NOW = datetime(2026, 12, 31, 12, 0, 0)


@pytest.fixture
def cleanup_app():
    application = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "guest-cleanup-test-secret",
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


def _add_guest(code, *, last_seen_days_ago=None, created_days_ago=None):
    db.session.add(
        Student(
            student_code=code,
            is_guest=True,
            last_seen_at=(
                None
                if last_seen_days_ago is None
                else NOW - timedelta(days=last_seen_days_ago)
            ),
            created_at=(
                None
                if created_days_ago is None
                else NOW - timedelta(days=created_days_ago)
            ),
        )
    )


def _add_guest_data(code):
    db.session.add(PassedCourse(student_code=code, course_code="1111111"))
    db.session.add(DraftPlan(student_code=code, name="پیش‌نویس", plan_data=[]))
    db.session.add(PreliminaryPlan(student_code=code, course_codes=["1111111"]))


def test_purges_only_guests_inactive_past_90_days(cleanup_app):
    with cleanup_app.app_context():
        _add_guest("guest-stale", last_seen_days_ago=91, created_days_ago=200)
        _add_guest_data("guest-stale")
        _add_guest("guest-boundary", last_seen_days_ago=90, created_days_ago=200)
        _add_guest("guest-active", last_seen_days_ago=1, created_days_ago=200)
        _add_guest_data("guest-active")
        # Old account, but a plan was saved recently: still active.
        _add_guest("guest-recent-plan", last_seen_days_ago=200, created_days_ago=200)
        db.session.add(
            DraftPlan(
                student_code="guest-recent-plan",
                name="پیش‌نویس",
                plan_data=[],
                updated_at=NOW - timedelta(days=2),
            )
        )
        # No saved timestamp at all: age unknown, kept.
        _add_guest("guest-unknown-age")
        db.session.commit()
        # DraftPlan/PreliminaryPlan rows above default to "now" in real
        # time; age the stale guest's rows to match its inactivity.
        old = NOW - timedelta(days=91)
        DraftPlan.query.filter_by(student_code="guest-stale").update(
            {"updated_at": old}
        )
        PreliminaryPlan.query.filter_by(student_code="guest-stale").update(
            {"updated_at": old}
        )
        db.session.commit()

        assert purge_stale_guests(now=NOW) == 1

        assert db.session.get(Student, "guest-stale") is None
        assert PassedCourse.query.filter_by(student_code="guest-stale").count() == 0
        assert DraftPlan.query.filter_by(student_code="guest-stale").count() == 0
        assert (
            PreliminaryPlan.query.filter_by(student_code="guest-stale").count() == 0
        )
        for kept in (
            "guest-boundary",
            "guest-active",
            "guest-recent-plan",
            "guest-unknown-age",
        ):
            assert db.session.get(Student, kept) is not None
        assert PassedCourse.query.filter_by(student_code="guest-active").count() == 1


def test_student_records_are_never_purged(cleanup_app):
    with cleanup_app.app_context():
        db.session.add(
            Student(
                student_code="12345678",
                is_guest=False,
                last_seen_at=NOW - timedelta(days=1000),
                created_at=NOW - timedelta(days=1000),
            )
        )
        db.session.add(PassedCourse(student_code="12345678", course_code="1111111"))
        db.session.add(
            DraftPlan(student_code="12345678", name="پیش‌نویس", plan_data=[])
        )
        db.session.add(
            PreliminaryPlan(student_code="12345678", course_codes=["1111111"])
        )
        db.session.commit()

        assert purge_stale_guests(now=NOW) == 0

        assert db.session.get(Student, "12345678") is not None
        assert PassedCourse.query.filter_by(student_code="12345678").count() == 1
        assert DraftPlan.query.filter_by(student_code="12345678").count() == 1
        assert PreliminaryPlan.query.filter_by(student_code="12345678").count() == 1


def test_threshold_is_configurable_and_can_be_disabled(cleanup_app):
    with cleanup_app.app_context():
        _add_guest("guest-100d", last_seen_days_ago=100, created_days_ago=100)
        db.session.commit()

        assert purge_stale_guests(inactive_days=0, now=NOW) == 0
        assert purge_stale_guests(inactive_days=180, now=NOW) == 0
        assert db.session.get(Student, "guest-100d") is not None
        assert purge_stale_guests(inactive_days=90, now=NOW) == 1
        assert db.session.get(Student, "guest-100d") is None


def test_guest_visit_refreshes_last_seen(cleanup_app):
    with cleanup_app.app_context():
        set_setting("guest_mode", "1")
    client = cleanup_app.test_client()
    page = client.get("/login").get_data(as_text=True)
    token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    client.post("/guest", data={"csrf_token": token})
    with cleanup_app.app_context():
        guest = Student.query.filter_by(is_guest=True).one()
        code = guest.student_code
        guest.last_seen_at = datetime.utcnow() - timedelta(days=80)
        db.session.commit()

    client.get("/home")

    with cleanup_app.app_context():
        guest = db.session.get(Student, code)
        assert guest.last_seen_at > datetime.utcnow() - timedelta(days=1)
