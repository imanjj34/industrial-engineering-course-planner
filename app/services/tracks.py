"""Tracks (گرایش): the common terms are shared; from the track on, roles differ.

A course has a base type (courses sheet). For a student who chose a track, the
``track_courses`` rows of that track override type and suggested term: the same
course can be required in one track, a specialised elective in another and a plain
elective in a third. Nothing is written to the Course rows themselves.
"""

from types import SimpleNamespace

from ..extensions import db
from ..models import Course, Track, TrackCourse

ROLE_REQUIRED = "اصلی"
ROLE_SPECIAL = "تخصصی-انتخابی"
ROLES = (ROLE_REQUIRED, ROLE_SPECIAL)


def chart_tracks(chart_id):
    if chart_id is None:
        return []
    return Track.query.filter_by(chart_id=chart_id).order_by(Track.id).all()


def student_track(student, chart_id):
    """The student's track when it belongs to the chart, else ``None``."""
    if student.track_id is None or chart_id is None:
        return None
    track = db.session.get(Track, student.track_id)
    return track if track is not None and track.chart_id == chart_id else None


def is_lab(course):
    """Laboratory courses are purely practical (e.g. 1 unit, 1 practical)."""
    return course.total_units > 0 and (course.practical_units or 0) >= course.total_units


def student_courses(student, chart_id):
    """Catalog of the chart as this student sees it (type/term of the chosen track)."""
    rows = Course.query.filter_by(chart_id=chart_id).all() if chart_id is not None else []
    track = student_track(student, chart_id)
    roles = {}
    if track is not None:
        roles = {
            item.course_code: item
            for item in TrackCourse.query.filter_by(track_id=track.id)
        }
    views = []
    for course in rows:
        data = {column.name: getattr(course, column.name) for column in Course.__table__.columns}
        override = roles.get(course.code)
        if override is not None:
            data["course_type"] = override.role
            if override.term_number is not None:
                data["term_number"] = override.term_number
        view = SimpleNamespace(**data)
        view.is_lab = is_lab(view)
        views.append(view)
    return views


def spec_requirement(track):
    """``{"courses": n, "labs": m}`` for the specialised electives of a track."""
    if track is None or not (track.min_courses or track.min_labs):
        return None
    return {"courses": track.min_courses or 0, "labs": track.min_labs or 0}
