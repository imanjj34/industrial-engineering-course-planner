"""Update the whole timetable (groups, class times, exams) from the Golestan export.

The education system exports one big sheet (``input_data.xlsx``) for the whole
department. Every course-group is one main row (``1614280_02``) followed by
optional continuation rows (second instructor, exam place). This module reads
that sheet and applies it to the catalog of every chart: only courses that the
chart defines are touched, so one upload can refresh all majors and entry years.

Groups are updated in place (same database id), so the drafts that students
already saved keep pointing at the right group.
"""

import collections
import re
from datetime import datetime, time
from zipfile import BadZipFile

import jdatetime
from openpyxl import load_workbook

from ..extensions import db
from ..models import Chart, Course, Exam, Major, Offering, Session

FINAL = "پایان\u200cترم"
MIDTERM = "میان\u200cترم"
UNKNOWN_INSTRUCTOR = "نامشخص"
MODE_REPLACE = "replace"
MODE_MERGE = "merge"

_AR2FA = str.maketrans(
    {"ي": "ی", "ك": "ک", "ى": "ی", "ة": "ه", "ۀ": "ه", "\u200c": " ", "\u00a0": " "}
)
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")

_DAYS = {
    "شنبه": "شنبه",
    "یک شنبه": "یکشنبه", "یکشنبه": "یکشنبه",
    "دو شنبه": "دوشنبه", "دوشنبه": "دوشنبه",
    "سه شنبه": "سه\u200cشنبه", "سهشنبه": "سه\u200cشنبه",
    "چهار شنبه": "چهارشنبه", "چهارشنبه": "چهارشنبه",
    "پنج شنبه": "پنج\u200cشنبه", "پنجشنبه": "پنج\u200cشنبه",
    "جمعه": "جمعه",
}

# درس(ت): سه شنبه 08:00-10:00 [ف|ز] [مکان: ...]
_SESSION_RE = re.compile(
    r"^درس\((?P<kind>ت|ع)\):\s*(?P<day>[^\d]+?)\s*"
    r"(?P<s>\d{1,2}:\d{2})\s*-\s*(?P<e>\d{1,2}:\d{2})\s*"
    r"(?P<w>[فز])?\s*(?:مکان:\s*(?P<loc>.*))?$"
)
# تاریخ: 1405/10/24 ساعت: 08:00-10:00
_EXAM_RE = re.compile(
    r"تاریخ:\s*(?P<d>\d{4}/\d{1,2}/\d{1,2})\s*ساعت:\s*"
    r"(?P<s>\d{1,2}:\d{2})\s*-\s*(?P<e>\d{1,2}:\d{2})"
)
# توضیحات: «امتحان پایان ترم سه شنبه 1405/10/08 ساعت 12 سالن غدیر»
_DESC_EXAM_RE = re.compile(
    r"امتحان\s*(?P<kind>پایان\s*ترم|میان\s*ترم)\D*?(?P<d>\d{4}/\d{1,2}/\d{1,2})\D*?ساعت\s*"
    r"(?P<s>\d{1,2}(?::\d{2})?)(?:\s*-\s*(?P<e>\d{1,2}(?::\d{2})?))?"
)
_GROUP_KEY = re.compile(r"\d+_\d+")


class ScheduleImportError(ValueError):
    pass


# --------------------------------------------------------------------------- #
# text helpers
# --------------------------------------------------------------------------- #
def norm(value):
    """Arabic letters → Persian, ZWNJ / repeated spaces → one space."""
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value).translate(_AR2FA)).strip()


def _hhmm(value):
    hour, minute = value.split(":")
    return f"{int(hour):02d}:{minute}"


def _to_min(value):
    return int(value[:2]) * 60 + int(value[3:])


def _from_min(value):
    return f"{value // 60:02d}:{value % 60:02d}"


def _clock(value):
    """'12' → '12:00', '8:30' → '08:30'."""
    return _hhmm(value if ":" in value else value + ":00")


def _as_time(value):
    hour, minute = value.split(":")
    return time(int(hour), int(minute))


def _fix_date(value):
    year, month, day = value.translate(_DIGITS).split("/")
    return f"{year}/{int(month):02d}/{int(day):02d}"


def _to_gregorian(value):
    year, month, day = (int(part) for part in value.split("/"))
    return jdatetime.date(year, month, day).togregorian()


# --------------------------------------------------------------------------- #
# reading the export
# --------------------------------------------------------------------------- #
def read_groups(source):
    """Course-groups of the export (a path or a binary file object)."""
    try:
        workbook = load_workbook(source, read_only=True, data_only=True)
    except (BadZipFile, OSError, ValueError, KeyError) as exc:
        raise ScheduleImportError("خواندن فایل Excel ناموفق بود.") from exc
    try:
        sheet = workbook.active
        groups, current = [], None
        for row in sheet.iter_rows(min_row=2, max_col=21, values_only=True):
            values = list(row) + [None] * (21 - len(row))
            key = str(values[4]).strip() if values[4] is not None else ""
            if _GROUP_KEY.fullmatch(key):
                code, group = key.split("_")
                current = {
                    "code": code,
                    "group": group,
                    "name": norm(values[5]),
                    "gender": norm(values[11]),
                    "instructors": [norm(values[12])] if values[12] else [],
                    "sessions_text": norm(values[13]),
                    "exam_text": norm(values[14]),
                    "desc": norm(values[20]),
                }
                groups.append(current)
            elif current is not None:
                if values[12]:
                    current["instructors"].append(norm(values[12]))
        if not groups:
            raise ScheduleImportError(
                "در فایل هیچ ردیفی با قالب «شمارهٔ درس_گروه» (مثل 1614280_02) پیدا نشد؛ "
                "فایل خروجی سامانهٔ آموزش را بارگذاری کنید."
            )
        return groups
    finally:
        workbook.close()


def parse_sessions(text):
    """Text of the «زمان و مکان ارائه» column → (sessions, unreadable parts)."""
    sessions, bad = [], []
    for segment in re.split(r"،\s*(?=درس\()", text):
        segment = segment.strip()
        if not segment:
            continue
        match = _SESSION_RE.match(segment)
        day = _DAYS.get(norm(match["day"])) if match else None
        if not match or not day:
            bad.append(segment)
            continue
        sessions.append(
            {
                "kind": "عملی" if match["kind"] == "ع" else "نظری",
                "day": day,
                "start": _hhmm(match["s"]),
                "end": _hhmm(match["e"]),
                "parity": {"ف": "odd", "ز": "even"}.get(match["w"] or ""),
                "location": (match["loc"] or "").strip(),
            }
        )
    return sessions, bad


def parse_exams(group, desc_minutes=120, use_desc=True):
    """Exams of a group: the exam column first, then the description column."""
    exams, notes = [], []
    match = _EXAM_RE.search(group["exam_text"])
    if match:
        exams.append(
            {"type": FINAL, "date": _fix_date(match["d"]),
             "start": _hhmm(match["s"]), "end": _hhmm(match["e"])}
        )
    if use_desc:
        match = _DESC_EXAM_RE.search(group["desc"])
        if match:
            kind = MIDTERM if "میان" in match["kind"] else FINAL
            if not any(item["type"] == kind for item in exams):
                start = _clock(match["s"])
                if match["e"]:
                    end = _clock(match["e"])
                    if _to_min(end) < _to_min(start):   # «12-10» written right-to-left
                        start, end = end, start
                else:
                    end = _from_min(_to_min(start) + desc_minutes)
                exams.append(
                    {"type": kind, "date": _fix_date(match["d"]), "start": start, "end": end}
                )
                notes.append(kind if match["e"] else f"{kind} (پایان {desc_minutes} دقیقه پس از شروع فرض شد)")
    return exams, notes


# --------------------------------------------------------------------------- #
# applying to the database
# --------------------------------------------------------------------------- #
def apply_schedule(groups, chart_ids=None, mode=MODE_REPLACE, dry_run=False,
                   desc_minutes=120, use_desc=True):
    """Apply the groups to the catalog of each chart and return a report.

    ``mode=replace`` rebuilds the timetable of the chart completely: courses that
    are not in the export lose their groups. ``mode=merge`` leaves such courses
    alone and keeps midterms that were entered by hand.
    With ``dry_run`` everything is computed and then rolled back.
    """
    if mode not in (MODE_REPLACE, MODE_MERGE):
        raise ScheduleImportError("حالت به‌روزرسانی نامعتبر است.")
    query = Chart.query.order_by(Chart.id)
    if chart_ids is not None:
        query = query.filter(Chart.id.in_(list(chart_ids) or [-1]))
    charts = query.all()
    if not charts:
        raise ScheduleImportError("هیچ چارتی برای به‌روزرسانی انتخاب نشده است.")

    major_titles = dict(db.session.query(Major.id, Major.title))
    warnings = collections.defaultdict(list)
    reports = []
    used_codes = set()
    try:
        for chart in charts:
            major = major_titles.get(chart.major_id)
            label = f"{major} · {chart.title}" if major else chart.title
            report = _apply_to_chart(
                chart, groups, mode, desc_minutes, use_desc, warnings, used_codes, label
            )
            report["major"] = major
            reports.append(report)
        if dry_run:
            db.session.rollback()
        else:
            now = datetime.utcnow()
            for chart in charts:
                chart.updated_at = now
            db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    all_codes = {item["code"] for item in groups}
    return {
        "dry_run": dry_run,
        "mode": mode,
        "charts": reports,
        "input_groups": len(groups),
        "input_courses": len(all_codes),
        "unused_courses": len(all_codes - used_codes),
        "warnings": {title: items for title, items in warnings.items()},
    }


def _apply_to_chart(chart, groups, mode, desc_minutes, use_desc, warnings, used_codes, label):
    courses = {
        code: name
        for code, name in db.session.query(Course.code, Course.name).filter_by(chart_id=chart.id)
    }
    chart_groups = [item for item in groups if item["code"] in courses]
    found_codes = {item["code"] for item in chart_groups}
    used_codes.update(found_codes)
    offerings = {
        (o.course_code, o.group_number): o
        for o in Offering.query.filter_by(chart_id=chart.id)
    }
    sessions_before = sum(len(o.sessions) for o in offerings.values())
    exams_before = sum(len(o.exams) for o in offerings.values())

    desired = {}
    for item in chart_groups:
        key = (item["code"], item["group"])
        tag = f"{item['code']}_{item['group']}"
        sessions, bad = parse_sessions(item["sessions_text"])
        for part in bad:
            warnings["بخش نامفهوم در زمان ارائه (نادیده گرفته شد)"].append(f"{label} · {tag}: {part}")
        if not sessions:
            warnings["گروه بدون جلسهٔ کلاسی"].append(f"{label} · {tag} ({courses[item['code']]})")
        valid_sessions, seen = [], set()
        for entry in sessions:
            if _to_min(entry["start"]) >= _to_min(entry["end"]):
                warnings["جلسه با ساعت شروع و پایان نامعتبر (نادیده گرفته شد)"].append(
                    f"{label} · {tag}: {entry['day']} {entry['start']}-{entry['end']}"
                )
                continue
            row = (entry["day"], entry["start"], entry["end"], entry["parity"], entry["kind"])
            if row in seen:
                continue
            seen.add(row)
            valid_sessions.append(entry)

        exams, notes = parse_exams(item, desc_minutes, use_desc)
        if not exams and "تاریخ:" not in item["exam_text"]:
            warnings["گروه بدون تاریخ امتحان"].append(f"{label} · {item['code']} {courses[item['code']]}")
        for note in notes:
            warnings["امتحان از ستون توضیحات خوانده شد"].append(f"{label} · {tag}: {note}")
        valid_exams = []
        for exam in exams:
            if _to_min(exam["start"]) >= _to_min(exam["end"]):
                warnings["امتحان با ساعت شروع و پایان نامعتبر (نادیده گرفته شد)"].append(
                    f"{label} · {tag}: {exam['start']}-{exam['end']}"
                )
                continue
            try:
                valid_exams.append({**exam, "gregorian": _to_gregorian(exam["date"])})
            except (ValueError, OverflowError):
                warnings["تاریخ امتحان نامعتبر (نادیده گرفته شد)"].append(
                    f"{label} · {tag}: {exam['date']}"
                )

        instructor = " / ".join(dict.fromkeys(i for i in item["instructors"] if i))
        if not instructor:
            instructor = UNKNOWN_INSTRUCTOR
            warnings["گروه بدون استاد (نامشخص ثبت شد)"].append(f"{label} · {tag}")
        desired[key] = {
            "instructor": instructor[:200],
            "gender": (item["gender"] or None) and item["gender"][:10],
            "sessions": valid_sessions,
            "exams": valid_exams,
        }

    # --- groups that disappear -------------------------------------------------
    removed = []
    for key, offering in list(offerings.items()):
        if key in desired:
            continue
        if mode == MODE_MERGE and key[0] not in found_codes:
            continue                       # course absent from the export: keep as is
        removed.append(f"{key[0]}_{key[1]}")
        db.session.delete(offering)
        del offerings[key]
    db.session.flush()

    # --- create / update the groups ---------------------------------------------
    created = 0
    for key, data in desired.items():
        offering = offerings.get(key)
        old_locations = {}
        kept_exams = []
        if offering is None:
            offering = Offering(chart_id=chart.id, course_code=key[0], group_number=key[1])
            db.session.add(offering)
            created += 1
        else:
            if mode == MODE_MERGE:
                old_locations = {
                    (s.day, s.start_time.strftime("%H:%M")): s.location or ""
                    for s in offering.sessions
                }
                new_types = {e["type"] for e in data["exams"]}
                kept_exams = [
                    e for e in offering.exams
                    if e.exam_type == MIDTERM and MIDTERM not in new_types
                ]
        offering.instructor = data["instructor"]
        offering.gender = data["gender"]

        new_sessions = []
        for entry in data["sessions"]:
            location = entry["location"]
            old = old_locations.get((entry["day"], entry["start"]), "")
            if old and location and norm(old) != location and norm(old).endswith(location):
                location = old             # keep the fuller place name typed earlier
            new_sessions.append(
                Session(
                    day=entry["day"],
                    start_time=_as_time(entry["start"]),
                    end_time=_as_time(entry["end"]),
                    week_parity=entry["parity"],
                    kind=entry["kind"],
                    location=location or None,
                )
            )
        new_exams = [
            Exam(
                date=e["gregorian"],
                start_time=_as_time(e["start"]),
                end_time=_as_time(e["end"]),
                exam_type=e["type"],
            )
            for e in data["exams"]
        ]
        offering.sessions = new_sessions
        offering.exams = [*kept_exams, *new_exams]
    db.session.flush()

    sessions_after = db.session.query(Session).join(Offering).filter(
        Offering.chart_id == chart.id
    ).count()
    exams_after = db.session.query(Exam).join(Offering).filter(
        Offering.chart_id == chart.id
    ).count()

    removed_codes = {key.split("_")[0] for key in removed}
    missing = [
        {"code": code, "name": courses[code], "lost_groups": code in removed_codes}
        for code in sorted(set(courses) - found_codes)
    ]
    return {
        "chart_id": chart.id,
        "chart": chart.title,
        "label": label,
        "courses": len(courses),
        "found_courses": len(found_codes),
        "groups": len(desired),
        "created": created,
        "removed": removed,
        "sessions": (sessions_before, sessions_after),
        "exams": (exams_before, exams_after),
        "missing": missing,
    }
