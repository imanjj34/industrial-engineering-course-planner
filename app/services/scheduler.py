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


_PARITY_LABELS = {"even": "زوج", "odd": "فرد"}

TIMELINE_DAYS = ("شنبه", "یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه")
TIMELINE_LANE_HEIGHT = 76          # minimum lane height in px
_HOUR_WIDTH_PX = 72                # assumed width of one hour column (print)
_LINE_PX = 15



def to_jalali(value):
    """``YYYY/MM/DD`` Jalali text of a date."""
    import jdatetime

    return jdatetime.date.fromgregorian(date=value).strftime("%Y/%m/%d")


def to_jalali_datetime(value, utc_offset_minutes=210):
    """Jalali ``YYYY/MM/DD HH:MM`` of a naive UTC datetime (Iran: UTC+03:30)."""
    import jdatetime
    from datetime import timedelta

    if value is None:
        return ""
    local = value + timedelta(minutes=utc_offset_minutes)
    return jdatetime.datetime.fromgregorian(datetime=local).strftime("%Y/%m/%d %H:%M")


def display_parity(parity):
    """Persian label of a stored week parity (``even``/``odd``/None)."""
    return _PARITY_LABELS.get(parity, parity) if parity else None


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


def build_timeline(offerings, days=TIMELINE_DAYS):
    """Rows = week days, columns = hours; used by the printable page.

    Every class session becomes a block positioned in percent of the time
    axis (right-to-left). Overlapping sessions get separate lanes and the
    sessions that really clash (same rule as :func:`find_conflicts`) are
    flagged. ``planner.js`` draws the same picture live in the browser.
    """
    entries = []
    for offering in offerings:
        for index, class_session in enumerate(_value(offering, "sessions", ())):
            start = _minutes(_value(class_session, "start_time"))
            end = _minutes(_value(class_session, "end_time"))
            entries.append(
                {
                    "offering": offering,
                    "index": index,
                    "day": _value(class_session, "day"),
                    "parity": _value(class_session, "week_parity"),
                    "start": start,
                    "end": end,
                }
            )

    if entries:
        axis_from = min(item["start"] for item in entries) // 60 * 60
        axis_to = -(-max(item["end"] for item in entries) // 60) * 60
    else:
        axis_from, axis_to = 8 * 60, 20 * 60
    axis_to = max(axis_to, axis_from + 60)
    span = axis_to - axis_from

    conflicted = set()
    for position, first in enumerate(entries):
        for second in entries[position + 1 :]:
            if first["offering"] is second["offering"]:
                continue
            if (
                _same_day(first["day"], second["day"])
                and _weeks_overlap(first["parity"], second["parity"])
                and max(first["start"], second["start"])
                < min(first["end"], second["end"])
            ):
                conflicted.add((id(first["offering"]), first["index"]))
                conflicted.add((id(second["offering"]), second["index"]))

    rows = {_day_key(day): {"label": day, "items": []} for day in days}
    for item in entries:
        key = _day_key(item["day"])
        rows.setdefault(key, {"label": _display_day(item["day"]), "items": []})
        rows[key]["items"].append(item)

    result_rows = []
    for row in rows.values():
        items = sorted(row["items"], key=lambda e: (e["start"], e["end"]))
        lane_height = max(
            [TIMELINE_LANE_HEIGHT]
            + [
                needed_height(
                    _value(item["offering"], "course_name"),
                    item["end"] - item["start"],
                    bool(item["parity"]),
                )
                for item in items
            ]
        )
        lane_ends = []
        blocks = []
        for item in items:
            lane = next((n for n, end in enumerate(lane_ends) if end <= item["start"]), None)
            if lane is None:
                lane = len(lane_ends)
                lane_ends.append(item["end"])
            else:
                lane_ends[lane] = item["end"]
            offering = item["offering"]
            blocks.append(
                {
                    "course_name": _value(offering, "course_name"),
                    "course_type": _value(offering, "course_type"),
                    "group": _value(offering, "group_number"),
                    "instructor": _value(offering, "instructor"),
                    "start": _clock(item["start"]),
                    "end": _clock(item["end"]),
                    "parity": display_parity(item["parity"]),
                    "right": round((item["start"] - axis_from) / span * 100, 3),
                    "width": round((item["end"] - item["start"]) / span * 100, 3),
                    "top": lane * lane_height + 2,
                    "height": lane_height - 4,
                    "conflict": (id(offering), item["index"]) in conflicted,
                }
            )
        result_rows.append(
            {
                "label": row["label"],
                "blocks": blocks,
                "height": max(1, len(lane_ends)) * lane_height,
            }
        )
    return {
        "hours": [_clock(axis_from + n * 60) for n in range((axis_to - axis_from) // 60)],
        "rows": result_rows,
        "has_blocks": bool(entries),
    }


def needed_height(name, minutes, has_parity, hour_width=_HOUR_WIDTH_PX):
    """Pixels a block needs to show its full text (name wraps, then 2-3 lines)."""
    width = max(30, minutes / 60 * hour_width - 14)
    per_line = max(4, int(width / 6.2))
    lines = -(-len(name) // per_line) + 2 + (1 if has_parity else 0)
    return lines * _LINE_PX + 10


def _minutes(value):
    value = _time_value(value)
    return value.hour * 60 + value.minute


def _clock(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"
