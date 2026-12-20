"""Majors (رشته‌ها): which one a student studies and how switching works."""

from ..extensions import db
from ..models import Chart, DraftPlan, Major, PassedCourse, Student
from .charts import detect_chart

DEFAULT_MAJOR_TITLE = "مهندسی صنایع"


def all_majors():
    return Major.query.order_by(Major.title).all()


def student_major(student):
    """The student's major; with a single major on the site it is picked automatically.

    Returns ``None`` when the student still has to choose one.
    """
    if student.major_id is not None:
        major = db.session.get(Major, student.major_id)
        if major is not None:
            return major
    majors = Major.query.limit(2).all()
    if len(majors) == 1:
        apply_major(student, majors[0], reset=False)
        db.session.commit()
        return majors[0]
    return None


def needs_major_choice(student):
    """True when several majors exist and this student has not chosen yet."""
    return student_major(student) is None and Major.query.count() > 1


def apply_major(student, major, reset=True):
    """Put a student in a major and pick the chart that matches the entry code.

    Switching to a different major drops what belonged to the old catalog (passed
    courses and drafts); the first choice keeps anything already saved.
    """
    changed = student.major_id is not None and student.major_id != major.id
    student.major_id = major.id
    if changed and reset:
        for model in (PassedCourse, DraftPlan):
            model.query.filter_by(student_code=student.student_code).delete(
                synchronize_session=False
            )
        student.passed_units = None
    chart = db.session.get(Chart, student.chart_id) if student.chart_id else None
    if chart is None or chart.major_id != major.id:
        student.chart_id = None
        chart = None if student.is_guest else detect_chart(student.student_code, major.id)
        if chart is None:
            in_major = Chart.query.filter_by(major_id=major.id).limit(2).all()
            chart = in_major[0] if len(in_major) == 1 else None
        if chart is not None:
            student.chart_id = chart.id
    return changed


def backfill_majors():
    """Old databases: give every chart without a major the default one."""
    orphans = Chart.query.filter(Chart.major_id.is_(None)).all()
    if orphans:
        major = Major.query.order_by(Major.id).first()
        if major is None:
            major = Major(title=DEFAULT_MAJOR_TITLE)
            db.session.add(major)
            db.session.flush()
        for chart in orphans:
            chart.major_id = major.id
    for student in Student.query.filter(
        Student.major_id.is_(None), Student.chart_id.isnot(None)
    ):
        chart = db.session.get(Chart, student.chart_id)
        if chart is not None and chart.major_id is not None:
            student.major_id = chart.major_id
    db.session.commit()
