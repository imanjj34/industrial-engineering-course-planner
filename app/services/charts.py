"""Curriculum charts (one catalog per entry year) and small admin settings."""

import re

from ..extensions import db
from ..models import Chart, Setting

_PREFIX = re.compile(r"^[0-9]{3}$")
GUEST_MODE_KEY = "guest_mode"
HELP_KEY = "golestan_help_md"


def get_or_create_default_chart():
    chart = Chart.query.order_by(Chart.id).first()
    if chart is None:
        chart = Chart(title="چارت پیش‌فرض")
        db.session.add(chart)
        db.session.commit()
    return chart


def normalize_prefix(value):
    """Three-digit entry prefix from user input, or ``None`` when invalid."""
    text = (value or "").strip().translate(
        str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
    )
    return text if _PREFIX.fullmatch(text) else None


def detect_chart(student_code):
    """Chart whose entry prefix equals the first three digits of the code."""
    prefix = (student_code or "")[:3]
    if not _PREFIX.fullmatch(prefix):
        return None
    return Chart.query.filter_by(entry_prefix=prefix).first()


def student_chart(student):
    """The chart a student works with, or ``None`` when one must be chosen.

    An explicit choice wins; with a single chart everyone uses it.
    """
    if student.chart_id is not None:
        chart = db.session.get(Chart, student.chart_id)
        if chart is not None:
            return chart
    charts = Chart.query.limit(2).all()
    return charts[0] if len(charts) == 1 else None


def get_setting(key, default=""):
    row = db.session.get(Setting, key)
    return row.value if row is not None else default


def set_setting(key, value):
    row = db.session.get(Setting, key)
    if row is None:
        db.session.add(Setting(key=key, value=value))
    else:
        row.value = value
    db.session.commit()


AUTOSAVE_KEY = "autosave_seconds"
DEFAULT_AUTOSAVE_SECONDS = 1
MAX_AUTOSAVE_SECONDS = 30


def autosave_seconds():
    """Delay before the planner saves a change (admin setting, 1-30 seconds)."""
    try:
        value = int(get_setting(AUTOSAVE_KEY, str(DEFAULT_AUTOSAVE_SECONDS)))
    except ValueError:
        return DEFAULT_AUTOSAVE_SECONDS
    return min(max(value, 1), MAX_AUTOSAVE_SECONDS)


def elective_required(chart, default):
    """Elective units the chart needs: its own value from the database, else the default."""
    if chart is not None and chart.elective_units:
        return chart.elective_units
    return default


AUTOSAVE_KEY = "autosave_seconds"
AUTOSAVE_DEFAULT, AUTOSAVE_MIN, AUTOSAVE_MAX = 1, 1, 30


def autosave_seconds():
    """Seconds the planner waits after the last change before saving (admin setting)."""
    try:
        value = int(get_setting(AUTOSAVE_KEY, str(AUTOSAVE_DEFAULT)))
    except ValueError:
        value = AUTOSAVE_DEFAULT
    return min(max(value, AUTOSAVE_MIN), AUTOSAVE_MAX)


def elective_required(chart, default):
    """Elective units a chart needs: its own value from the database, else the default."""
    if chart is not None and chart.elective_units is not None:
        return chart.elective_units
    return default


def guest_mode_enabled():
    return get_setting(GUEST_MODE_KEY, "0") == "1"
