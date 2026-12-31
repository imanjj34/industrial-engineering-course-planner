"""Remove guest accounts that have been inactive for a long time.

Only rows with ``is_guest`` set are ever considered, so student accounts
and their data are untouched. A guest counts as active at the latest of
the timestamps saved for them (last visit, profile save, plan saves), so
any recent use keeps the account. Guests with no saved timestamp at all
are kept: their age is unknown.
"""

from datetime import datetime, timedelta, timezone

from flask import current_app

from ..extensions import db
from ..models import DraftPlan, PassedCourse, PreliminaryPlan, Student

# Proposed/confirmed threshold: guests inactive for longer than this go.
DEFAULT_GUEST_INACTIVE_DAYS = 90


def _latest_activity(student):
    stamps = [student.last_seen_at, student.created_at, student.profile_at]
    for model in (DraftPlan, PreliminaryPlan):
        stamps.append(
            db.session.query(db.func.max(model.updated_at))
            .filter_by(student_code=student.student_code)
            .scalar()
        )
    known = [stamp for stamp in stamps if stamp is not None]
    return max(known) if known else None


def purge_stale_guests(inactive_days=None, now=None):
    """Delete guests inactive for more than ``inactive_days``; return the count.

    ``inactive_days`` defaults to the ``GUEST_INACTIVE_DAYS`` config value
    (90 unless the environment overrides it). A value of 0 or less disables
    the cleanup. A guest last active exactly at the cutoff is kept.
    """
    if inactive_days is None:
        inactive_days = current_app.config.get(
            "GUEST_INACTIVE_DAYS", DEFAULT_GUEST_INACTIVE_DAYS
        )
    if inactive_days <= 0:
        return 0
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    cutoff = now - timedelta(days=inactive_days)

    stale_codes = [
        guest.student_code
        for guest in Student.query.filter_by(is_guest=True).all()
        if (activity := _latest_activity(guest)) is not None and activity < cutoff
    ]
    if not stale_codes:
        db.session.rollback()  # release the read transaction
        return 0
    for model in (PassedCourse, DraftPlan, PreliminaryPlan):
        model.query.filter(model.student_code.in_(stale_codes)).delete(
            synchronize_session=False
        )
    Student.query.filter(
        Student.student_code.in_(stale_codes), Student.is_guest.is_(True)
    ).delete(synchronize_session=False)
    db.session.commit()
    return len(stale_codes)
