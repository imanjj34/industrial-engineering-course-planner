from collections.abc import Mapping
from datetime import date, datetime, time


_DAY_NAMES = {
    "saturday": "شنبه",
    "sunday": "یکشنبه",
    "monday": "دوشنبه",
    "tuesday": "سه‌شنبه",
    "wednesday": "چهارشنبه",
    "thursday": "پنجشنبه",
    "friday": "جمعه",
}


def find_conflicts(offerings):
    """Return class-time conflicts first, followed by exam-time conflicts."""
    offerings = list(offerings)
    class_conflicts = []
    exam_conflicts = []

    for index, first in enumerate(offerings):
        for second in offerings[index + 1 :]:
            for first_session in _value(first, "sessions", ()):
                for second_session in _value(second, "sessions", ()):
                    if not _same_day(
                        _value(first_session, "day"), _value(second_session, "day")
                    ):
                        continue
                    if not _weeks_overlap(
                        _value(first_session, "week_parity"),
                        _value(second_session, "week_parity"),
                    ):
                        continue
                    overlap = _overlap(
                        _value(first_session, "start_time"),
                        _value(first_session, "end_time"),
                        _value(second_session, "start_time"),
                        _value(second_session, "end_time"),
                    )
                    if overlap is not None:
                        class_conflicts.append(
                            {
                                "kind": "class",
                                "course_a": _value(first, "course_name")
                                or _value(first, "course_code"),
                                "group_a": _value(first, "group_number"),
                                "course_b": _value(second, "course_name")
                                or _value(second, "course_code"),
                                "group_b": _value(second, "group_number"),
                                "day": _display_day(_value(first_session, "day")),
                                "date": None,
                                "start_time": overlap[0],
                                "end_time": overlap[1],
                            }
                        )

            for first_exam in _value(first, "exams", ()):
                for second_exam in _value(second, "exams", ()):
                    if _date_value(_value(first_exam, "date")) != _date_value(
                        _value(second_exam, "date")
                    ):
                        continue
                    overlap = _overlap(
                        _value(first_exam, "start_time"),
                        _value(first_exam, "end_time"),
                        _value(second_exam, "start_time"),
                        _value(second_exam, "end_time"),
                    )
                    if overlap is not None:
                        exam_conflicts.append(
                            {
                                "kind": "exam",
                                "course_a": _value(first, "course_name")
                                or _value(first, "course_code"),
                                "group_a": _value(first, "group_number"),
                                "course_b": _value(second, "course_name")
                                or _value(second, "course_code"),
                                "group_b": _value(second, "group_number"),
                                "day": None,
                                "date": _date_value(_value(first_exam, "date")),
                                "start_time": overlap[0],
                                "end_time": overlap[1],
                            }
                        )

    return class_conflicts + exam_conflicts


def display_day(day):
    return _display_day(day)


def _overlap(first_start, first_end, second_start, second_end):
    first_start = _time_value(first_start)
    first_end = _time_value(first_end)
    second_start = _time_value(second_start)
    second_end = _time_value(second_end)
    if first_start >= first_end or second_start >= second_end:
        raise ValueError("Schedule intervals must end after they start")
    start = max(first_start, second_start)
    end = min(first_end, second_end)
    return (start, end) if start < end else None


def _time_value(value):
    if isinstance(value, datetime):
        return value.time()
    if isinstance(value, time):
        return value
    if isinstance(value, str):
        try:
            return time.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"Invalid schedule time: {value}") from exc
    raise ValueError("Schedule times must be time values or ISO time strings")


def _date_value(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"Invalid exam date: {value}") from exc
    raise ValueError("Exam dates must be date values or ISO date strings")


def _weeks_overlap(first, second):
    return first is None or second is None or first == second


def _same_day(first, second):
    return _day_key(first) == _day_key(second)


def _display_day(day):
    value = str(day).strip()
    return _DAY_NAMES.get(value.casefold(), value)


def _day_key(day):
    value = str(day).strip().casefold().replace("\u200c", "").replace(" ", "")
    english_day = value
    for english, persian in _DAY_NAMES.items():
        if english == value:
            return persian.replace("\u200c", "")
    return english_day


def _value(item, key, default=None):
    if isinstance(item, Mapping):
        return item.get(key, default)
    return getattr(item, key, default)
