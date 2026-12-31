from collections import defaultdict
from datetime import date, datetime, time
from numbers import Integral
from zipfile import BadZipFile

from openpyxl import load_workbook

from ..extensions import db
import jdatetime

from .charts import get_or_create_default_chart
from ..models import (
    Course,
    CourseAlternative,
    CourseCondition,
    CourseEquivalent,
    Dependency,
    Exam,
    Offering,
    Session,
    Student,
    Track,
    TrackCourse,
)
from .tracks import ROLE_REQUIRED, ROLE_SPECIAL


SHEET_COURSES = "دروس"
SHEET_DEPENDENCIES = "وابستگی‌ها"
SHEET_OFFERINGS = "ارائه‌ها"
SHEET_EXAMS = "امتحان‌ها"
SHEET_CONDITIONS = "شرایط‌خاص"
SHEET_EQUIVALENTS = "معادل‌ها"
SHEET_ALTERNATIVES = "جایگزین‌ها"
SHEET_TRACKS = "گرایش‌ها"
SHEET_TRACK_COURSES = "دروس گرایش‌ها"
SHEET_SETTINGS = "تنظیمات چارت"
_ZWNJ = "\u200c"

_COLUMN_ALIASES = {
    "course_code": ("کد درس", "کد", "course_code", "code"),
    "course_name": ("نام درس", "نام", "course_name", "name"),
    "total_units": ("واحد کل", "واحد", "total_units", "units"),
    "practical_units": ("واحد عملی", "practical_units", "lab_units"),
    "course_type": ("نوع", "نوع درس", "course_type", "type"),
    "term_number": ("ترم", "شماره ترم", "term", "term_number", "semester"),
    "related_code": ("کد مرتبط", "کد وابسته", "related_code", "related"),
    "dependency_type": ("نوع وابستگی", "dependency_type", "dependency"),
    "group": ("گروه", "شماره گروه", "group", "group_number"),
    "instructor": ("استاد", "مدرس", "instructor"),
    "day": ("روز", "day"),
    "start_time": ("ساعت شروع", "شروع", "start_time"),
    "end_time": ("ساعت پایان", "پایان", "end_time"),
    "week_parity": ("هفته", "زوج/فرد", "week_parity"),
    "note": ("توضیح", "توضیحات", "note"),
    "session_kind": ("نوع جلسه", "session_kind"),
    "location": ("مکان", "location"),
    "gender": ("جنسیت", "gender"),
    "exam_type": ("نوع امتحان", "exam_type"),
    "exam_date": ("تاریخ", "exam_date", "date"),
    "condition_kind": ("نوع شرط", "condition_kind"),
    "condition_value": ("مقدار", "value"),
    "condition_mandatory": ("الزام", "mandatory"),
    "equivalent_codes": ("کد درس معادل", "equivalent_codes", "equivalent"),
    "equivalent_name": ("نام درس معادل", "equivalent_name"),
    "alternative_group": ("نام گروه جایگزین", "alternative_group"),
    "track_name": ("گرایش", "نام گرایش", "track", "track_name"),
    "min_courses": ("حداقل درس تخصصی انتخابی", "درس تخصصی انتخابی", "min_courses"),
    "min_labs": ("حداقل آزمایشگاه تخصصی انتخابی", "آزمایشگاه تخصصی انتخابی", "min_labs"),
    "track_role": ("نقش", "نقش درس", "role"),
}
_TRACK_ROLES = {
    "اصلی": ROLE_REQUIRED,
    "اجباری": ROLE_REQUIRED,
    "الزامی": ROLE_REQUIRED,
    "تخصصی-انتخابی": ROLE_SPECIAL,
    "تخصصی انتخابی": ROLE_SPECIAL,
    "تخصصی": ROLE_SPECIAL,
}
_COURSE_TYPES = {
    "عمومی": "عمومی",
    "پایه": "پایه",
    "اصلی": "اصلی",
    "اختیاری": "اختیاری",
    "اختیاری-مهارتی": "اختیاری-مهارتی",
    "مازاد کارورزی": "مازاد کارورزی",
    "general": "عمومی",
    "basic": "پایه",
    "core": "اصلی",
    "elective": "اختیاری",
}
_DEPENDENCY_TYPES = {
    "prereq": "prereq",
    "prerequisite": "prereq",
    "پیش‌نیاز": "prereq",
    "پیش نیاز": "prereq",
    "coreq": "coreq",
    "corequisite": "coreq",
    "هم‌نیاز": "coreq",
    "هم نیاز": "coreq",
}
_WEEK_PARITIES = {
    "even": "even",
    "زوج": "even",
    "odd": "odd",
    "فرد": "odd",
}
_DAYS = {
    "شنبه", "یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه",
    "saturday", "sunday", "monday", "tuesday", "wednesday", "thursday", "friday",
}


_PERSIAN_DAYS = (
    "شنبه", "یکشنبه", "دوشنبه", "سه\u200cشنبه", "چهارشنبه", "پنج\u200cشنبه", "جمعه",
)
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


class ExcelImportError(ValueError):
    def __init__(self, errors):
        self.errors = tuple(errors)
        super().__init__("\n".join(self.errors))


def import_courses_workbook(source, chart_id=None):
    """Validate all workbook rows, then replace one chart's catalog atomically.

    Every chart (entry year) has its own catalog, so uploading a workbook only
    replaces the rows of ``chart_id``. Without an id the default chart is used.
    """
    if chart_id is None:
        chart_id = get_or_create_default_chart().id
    try:
        workbook = load_workbook(source, read_only=True, data_only=True)
    except (BadZipFile, OSError, ValueError) as exc:
        raise ExcelImportError(["خواندن فایل Excel ناموفق بود."]) from exc

    errors = []
    warnings = []
    for sheet_name in (SHEET_COURSES, SHEET_DEPENDENCIES, SHEET_OFFERINGS):
        if sheet_name not in workbook.sheetnames:
            errors.append(f"شیت «{sheet_name}»، ردیف 1: شیت الزامی وجود ندارد.")
    if errors:
        workbook.close()
        raise ExcelImportError(errors)

    courses, course_rows = _read_courses(workbook[SHEET_COURSES], errors)
    dependencies, dependency_rows = _read_dependencies(
        workbook[SHEET_DEPENDENCIES], errors
    )
    offerings, sessions, offering_rows = _read_offerings(
        workbook[SHEET_OFFERINGS], errors
    )
    exams = _read_exams(workbook, offerings, errors, warnings)
    conditions = _read_conditions(workbook, errors)
    equivalents = _read_equivalents(workbook, errors)
    alternatives = _read_alternatives(workbook, errors)
    tracks, track_courses = _read_tracks(workbook, errors)
    elective_units = _read_elective_units(workbook, errors)
    workbook.close()

    _validate_references(courses, dependencies, dependency_rows, errors)
    _validate_prerequisite_cycles(dependencies, dependency_rows, errors)
    _validate_offering_references(courses, offerings, offering_rows, errors)
    course_codes = {course.code for course in courses}
    for condition, row_number in conditions:
        if condition.course_code not in course_codes:
            _error(errors, SHEET_CONDITIONS, row_number,
                   f"کد درس {condition.course_code} در شیت دروس وجود ندارد.")
    for equivalent, row_number in equivalents:
        if equivalent.course_code not in course_codes:
            _error(errors, SHEET_EQUIVALENTS, row_number,
                   f"کد درس {equivalent.course_code} در شیت دروس وجود ندارد.")

    for alternative, row_number in alternatives:
        if alternative.course_code not in course_codes:
            _error(errors, SHEET_ALTERNATIVES, row_number,
                   f"کد درس {alternative.course_code} در شیت دروس وجود ندارد.")

    for item, row_number in track_courses:
        if item["course_code"] not in course_codes:
            _error(errors, SHEET_TRACK_COURSES, row_number,
                   f"کد درس {item['course_code']} در شیت دروس وجود ندارد.")
        if item["track"] not in {track["name"] for track in tracks}:
            _error(errors, SHEET_TRACK_COURSES, row_number,
                   f"گرایش «{item['track']}» در شیت {SHEET_TRACKS} تعریف نشده است.")

    if errors:
        raise ExcelImportError(errors)

    try:
        # The workbook is the full catalog of this chart: replace the old one.
        old_offering_ids = [
            offering_id
            for (offering_id,) in db.session.query(Offering.id).filter_by(chart_id=chart_id)
        ]
        if old_offering_ids:
            for model in (Exam, Session):
                db.session.query(model).filter(
                    model.offering_id.in_(old_offering_ids)
                ).delete(synchronize_session=False)
        for model in (Offering, Dependency, CourseCondition, CourseEquivalent,
                      CourseAlternative, Course):
            db.session.query(model).filter_by(chart_id=chart_id).delete(
                synchronize_session=False
            )
        rows = [*courses, *dependencies, *offerings]
        rows += [item for item, _row in (*conditions, *equivalents, *alternatives)]
        for item in rows:
            item.chart_id = chart_id
        db.session.add_all(courses)
        db.session.add_all(dependencies)
        db.session.add_all(offerings)
        db.session.flush()
        for offering, session_list, exam_list in zip(
            offerings, sessions, exams
        ):
            for item in session_list:
                db.session.add(Session(offering=offering, **item))
            for item in exam_list:
                db.session.add(Exam(offering=offering, **item))
        db.session.add_all(condition for condition, _row in conditions)
        db.session.add_all(equivalent for equivalent, _row in equivalents)
        db.session.add_all(alternative for alternative, _row in alternatives)
        _replace_tracks(chart_id, tracks, track_courses)
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    return {
        "courses": len(courses),
        "dependencies": len(dependencies),
        "offerings": len(offerings),
        "sessions": sum(len(item) for item in sessions),
        "exams": sum(len(item) for item in exams),
        "conditions": len(conditions),
        "equivalents": len(equivalents),
        "alternatives": len(alternatives),
        "tracks": len(tracks),
        "track_courses": len(track_courses),
        "elective_units": elective_units,
        "warnings": tuple(warnings),
    }


def _read_courses(sheet, errors):
    rows = _read_rows(sheet, ("course_code", "course_name", "total_units", "course_type"), errors)
    courses = []
    row_by_code = {}
    seen_codes = {}
    for row_number, values in rows:
        code = _normalize_code(values.get("course_code"))
        name = _text(values.get("course_name"))
        units = _whole_number(values.get("total_units"))
        practical = _whole_number(values.get("practical_units") or 0)
        category = _choice(values.get("course_type"), _COURSE_TYPES)
        term_number = _whole_number(values.get("term_number")) if values.get("term_number") not in (None, "") else None
        valid = True
        if code is None:
            _error(errors, SHEET_COURSES, row_number, "کد درس باید دقیقاً ۷ رقم باشد.")
            valid = False
        elif code in seen_codes:
            _error(errors, SHEET_COURSES, row_number, "ردیف تکراری برای کد درس.")
            valid = False
        else:
            seen_codes[code] = row_number
        if not name:
            _error(errors, SHEET_COURSES, row_number, "نام درس الزامی است.")
            valid = False
        if units is None or units < 0 or (units == 0 and category != "مازاد کارورزی"):
            _error(errors, SHEET_COURSES, row_number, "واحد کل باید عدد صحیح مثبت باشد.")
            valid = False
        if practical is None or practical < 0:
            _error(errors, SHEET_COURSES, row_number, "واحد عملی باید عدد صحیح نامنفی باشد.")
            valid = False
        elif units is not None and practical > units:
            _error(errors, SHEET_COURSES, row_number, "واحد عملی نمی‌تواند از واحد کل بیشتر باشد.")
            valid = False
        if category is None:
            _error(errors, SHEET_COURSES, row_number, "نوع درس نامعتبر است (عمومی، پایه، اصلی، اختیاری، اختیاری-مهارتی، مازاد کارورزی).")
            valid = False
        if values.get("term_number") not in (None, "") and (
            term_number is None or term_number < 1
        ):
            _error(errors, SHEET_COURSES, row_number, "شماره ترم باید عدد صحیح مثبت باشد.")
            valid = False
        if valid:
            course = Course(
                code=code,
                name=name,
                total_units=units,
                practical_units=practical,
                course_type=category,
                term_number=term_number,
                note=_text(values.get("note")) or None,
            )
            courses.append(course)
            row_by_code[code] = row_number
    return courses, row_by_code


def _read_dependencies(sheet, errors):
    rows = _read_rows(
        sheet, ("course_code", "related_code", "dependency_type"), errors
    )
    dependencies = []
    row_by_edge = {}
    seen_edges = set()
    for row_number, values in rows:
        course_code = _normalize_code(values.get("course_code"))
        related_code = _normalize_code(values.get("related_code"))
        dependency_type = _choice(values.get("dependency_type"), _DEPENDENCY_TYPES)
        valid = True
        if course_code is None:
            _error(errors, SHEET_DEPENDENCIES, row_number, "کد درس باید دقیقاً ۷ رقم باشد.")
            valid = False
        if related_code is None:
            _error(errors, SHEET_DEPENDENCIES, row_number, "کد مرتبط باید دقیقاً ۷ رقم باشد.")
            valid = False
        if dependency_type is None:
            _error(errors, SHEET_DEPENDENCIES, row_number, "نوع وابستگی باید پیش‌نیاز یا هم‌نیاز باشد.")
            valid = False
        if valid:
            edge = (course_code, related_code, dependency_type)
            if edge in seen_edges:
                _error(errors, SHEET_DEPENDENCIES, row_number, "ردیف وابستگی تکراری است.")
                continue
            seen_edges.add(edge)
            dependencies.append(
                Dependency(
                    course_code=course_code,
                    related_code=related_code,
                    type=dependency_type,
                )
            )
            row_by_edge[edge] = row_number
    return dependencies, row_by_edge


def _read_offerings(sheet, errors):
    """One offering per (course, group); every row adds one class session."""
    rows = _read_rows(sheet, ("course_code", "group", "instructor"), errors)
    offerings = {}
    sessions = {}
    row_by_offering = {}
    for row_number, values in rows:
        course_code = _normalize_code(values.get("course_code"))
        group_number = _text(values.get("group"))
        instructor = _text(values.get("instructor"))
        valid = True
        if course_code is None:
            _error(errors, SHEET_OFFERINGS, row_number, "کد درس باید دقیقاً ۷ رقم باشد.")
            valid = False
        if not group_number:
            _error(errors, SHEET_OFFERINGS, row_number, "شماره گروه الزامی است.")
            valid = False
        if not instructor:
            _error(errors, SHEET_OFFERINGS, row_number, "نام استاد الزامی است.")
            valid = False

        session_data = None
        schedule_values = (
            values.get("day"), values.get("start_time"),
            values.get("end_time"), values.get("week_parity"),
        )
        if any(value not in (None, "") for value in schedule_values):
            day = _canonical_day(values.get("day"))
            start_time = _parse_time(values.get("start_time"))
            end_time = _parse_time(values.get("end_time"))
            parity_value = _text(values.get("week_parity"))
            parity = _choice(parity_value, _WEEK_PARITIES) if parity_value else None
            if day is None:
                _error(errors, SHEET_OFFERINGS, row_number, "روز جلسه نامعتبر است.")
                valid = False
            if start_time is None or end_time is None or start_time >= end_time:
                _error(errors, SHEET_OFFERINGS, row_number, "ساعت شروع یا پایان نامعتبر است.")
                valid = False
            if parity_value and parity is None:
                _error(errors, SHEET_OFFERINGS, row_number, "هفته باید زوج یا فرد باشد.")
                valid = False
            if valid:
                session_data = {
                    "day": day,
                    "start_time": start_time,
                    "end_time": end_time,
                    "week_parity": parity,
                    "kind": _text(values.get("session_kind")) or None,
                    "location": _text(values.get("location")) or None,
                }
        if not valid:
            continue

        key = (course_code, group_number)
        if key not in offerings:
            gender = _text(values.get("gender")) or None
            offerings[key] = Offering(
                course_code=course_code,
                group_number=group_number,
                instructor=instructor,
                gender=gender,
            )
            sessions[key] = []
            row_by_offering[key] = row_number
        if session_data is not None and session_data not in sessions[key]:
            sessions[key].append(session_data)
    keys = list(offerings)
    return [offerings[k] for k in keys], [sessions[k] for k in keys], row_by_offering


def _read_exams(workbook, offerings, errors, warnings):
    """Return, aligned with ``offerings``, the exam rows of each offering."""
    by_key = {(o.course_code, o.group_number): index for index, o in enumerate(offerings)}
    result = [[] for _ in offerings]
    if SHEET_EXAMS not in workbook.sheetnames:
        return result
    rows = _read_rows(
        workbook[SHEET_EXAMS],
        ("course_code", "group", "exam_date", "start_time", "end_time"),
        errors,
    )
    orphans = 0
    for row_number, values in rows:
        code = _normalize_code(values.get("course_code"))
        group_number = _text(values.get("group"))
        exam_date = _parse_exam_date(values.get("exam_date"))
        start_time = _parse_time(values.get("start_time"))
        end_time = _parse_time(values.get("end_time"))
        if code is None or not group_number:
            _error(errors, SHEET_EXAMS, row_number, "کد درس یا گروه نامعتبر است.")
            continue
        if exam_date is None:
            _error(errors, SHEET_EXAMS, row_number, "تاریخ امتحان نامعتبر است (مثل 1405/10/24).")
            continue
        if start_time is None or end_time is None or start_time >= end_time:
            _error(errors, SHEET_EXAMS, row_number, "ساعت شروع یا پایان امتحان نامعتبر است.")
            continue
        index = by_key.get((code, group_number))
        if index is None:
            orphans += 1
            continue
        item = {
            "date": exam_date,
            "start_time": start_time,
            "end_time": end_time,
            "exam_type": _text(values.get("exam_type")) or "پایان‌ترم",
        }
        if item not in result[index]:
            result[index].append(item)
    if orphans:
        warnings.append(
            f"{orphans} ردیف در شیت «{SHEET_EXAMS}» گروهی در شیت «{SHEET_OFFERINGS}» نداشت و نادیده گرفته شد."
        )
    return result


def _read_conditions(workbook, errors):
    if SHEET_CONDITIONS not in workbook.sheetnames:
        return []
    rows = _read_rows(
        workbook[SHEET_CONDITIONS],
        ("course_code", "condition_kind", "condition_value"),
        errors,
    )
    result = []
    for row_number, values in rows:
        code = _normalize_code(values.get("course_code"))
        kind = _text(values.get("condition_kind"))
        value = _whole_number(values.get("condition_value"))
        mandatory_text = _text(values.get("condition_mandatory"))
        if code is None:
            _error(errors, SHEET_CONDITIONS, row_number, "کد درس باید دقیقاً ۷ رقم باشد.")
        elif kind not in {"min_units", "min_term"}:
            _error(errors, SHEET_CONDITIONS, row_number, "نوع شرط باید min_units یا min_term باشد.")
        elif value is None or value < 1:
            _error(errors, SHEET_CONDITIONS, row_number, "مقدار شرط باید عدد صحیح مثبت باشد.")
        elif mandatory_text and mandatory_text not in {"الزامی", "ترجیحی"}:
            _error(errors, SHEET_CONDITIONS, row_number, "الزام باید «الزامی» یا «ترجیحی» باشد.")
        else:
            result.append((
                CourseCondition(
                    course_code=code, kind=kind, value=value,
                    mandatory=mandatory_text != "ترجیحی",
                    note=_text(values.get("note")) or None,
                ),
                row_number,
            ))
    return result


def _read_equivalents(workbook, errors):
    if SHEET_EQUIVALENTS not in workbook.sheetnames:
        return []
    rows = _read_rows(
        workbook[SHEET_EQUIVALENTS], ("course_code", "equivalent_codes"), errors
    )
    result = []
    for row_number, values in rows:
        code = _normalize_code(values.get("course_code"))
        parts = [p.strip() for p in _text(values.get("equivalent_codes")).split("+")]
        if code is None:
            _error(errors, SHEET_EQUIVALENTS, row_number, "کد درس باید دقیقاً ۷ رقم باشد.")
        elif not parts or any(len(p) != 7 or not p.isdigit() for p in parts):
            _error(errors, SHEET_EQUIVALENTS, row_number, "کد درس معادل باید یک یا چند کد ۷ رقمی (با +) باشد.")
        else:
            result.append((
                CourseEquivalent(
                    course_code=code,
                    equivalent_codes="+".join(parts),
                    name=_text(values.get("equivalent_name")) or None,
                    note=_text(values.get("note")) or None,
                ),
                row_number,
            ))
    return result


def _read_alternatives(workbook, errors):
    """Groups of substitute courses: passing any one satisfies the whole group."""
    if SHEET_ALTERNATIVES not in workbook.sheetnames:
        return []
    rows = _read_rows(
        workbook[SHEET_ALTERNATIVES], ("alternative_group", "course_code"), errors
    )
    members = {}
    for row_number, values in rows:
        group_name = _text(values.get("alternative_group"))
        code = _normalize_code(values.get("course_code"))
        if not group_name:
            _error(errors, SHEET_ALTERNATIVES, row_number, "نام گروه جایگزین الزامی است.")
        elif code is None:
            _error(errors, SHEET_ALTERNATIVES, row_number, "کد درس باید دقیقاً ۷ رقم باشد.")
        else:
            members.setdefault(group_name, []).append((code, row_number))
    result = []
    for group_name, items in members.items():
        if len({code for code, _row in items}) < 2:
            _error(errors, SHEET_ALTERNATIVES, items[0][1],
                   f"گروه «{group_name}» باید حداقل دو درس متفاوت داشته باشد.")
            continue
        for code, row_number in items:
            result.append(
                (CourseAlternative(group_name=group_name, course_code=code), row_number)
            )
    return result


def _read_elective_units(workbook, errors):
    """Optional «تنظیمات چارت» sheet: row «واحد اختیاری لازم» | number."""
    if SHEET_SETTINGS not in workbook.sheetnames:
        return None
    for row in list(workbook[SHEET_SETTINGS].iter_rows(values_only=True))[1:]:
        if row and _text(row[0]) == "واحد اختیاری لازم":
            number = _whole_number(row[1] if len(row) > 1 else None)
            if number is None or number < 0:
                _error(errors, SHEET_SETTINGS, 2, "«واحد اختیاری لازم» باید عدد صحیح ۰ یا بیشتر باشد.")
                return None
            return number
    return None


def _read_tracks(workbook, errors):
    """Optional sheets: the tracks of the chart and what each course is in each track."""
    if SHEET_TRACKS not in workbook.sheetnames:
        return [], []
    tracks, seen = [], set()
    for row_number, values in _read_rows(workbook[SHEET_TRACKS], ("track_name",), errors):
        name = _text(values.get("track_name"))
        if not name:
            _error(errors, SHEET_TRACKS, row_number, "نام گرایش الزامی است.")
        elif name in seen:
            _error(errors, SHEET_TRACKS, row_number, f"گرایش «{name}» تکراری است.")
        else:
            seen.add(name)
            counts = []
            for field in ("min_courses", "min_labs"):
                raw = values.get(field)
                number = 0 if raw in (None, "") else _whole_number(raw)
                if number is None or number < 0:
                    _error(errors, SHEET_TRACKS, row_number, "تعداد حداقل باید عدد صحیح ۰ یا بیشتر باشد.")
                    number = 0
                counts.append(number)
            tracks.append(
                {"name": name[:100], "min_courses": counts[0], "min_labs": counts[1],
                 "note": _text(values.get("note")) or None}
            )
    items = []
    if SHEET_TRACK_COURSES in workbook.sheetnames:
        rows = _read_rows(
            workbook[SHEET_TRACK_COURSES], ("course_code", "track_name", "track_role"), errors
        )
        used = set()
        for row_number, values in rows:
            code = _normalize_code(values.get("course_code"))
            name = _text(values.get("track_name"))
            role = _TRACK_ROLES.get(_text(values.get("track_role")).replace(_ZWNJ, "-").replace(" ", "-")) \
                or _TRACK_ROLES.get(_text(values.get("track_role")))
            raw_term = values.get("term_number")
            term = None if raw_term in (None, "") else _whole_number(raw_term)
            if code is None:
                _error(errors, SHEET_TRACK_COURSES, row_number, "کد درس باید دقیقاً ۷ رقم باشد.")
            elif role is None:
                _error(errors, SHEET_TRACK_COURSES, row_number,
                       "نقش باید «اصلی» یا «تخصصی انتخابی» باشد.")
            elif raw_term not in (None, "") and (term is None or term < 1):
                _error(errors, SHEET_TRACK_COURSES, row_number, "ترم باید عدد صحیح بزرگ‌تر از صفر باشد.")
            elif (name, code) in used:
                _error(errors, SHEET_TRACK_COURSES, row_number,
                       f"درس {code} برای گرایش «{name}» تکراری است.")
            else:
                used.add((name, code))
                items.append(
                    ({"track": name, "course_code": code, "role": role, "term_number": term}, row_number)
                )
    return tracks, items


def _replace_tracks(chart_id, tracks, track_courses):
    """Tracks are matched by name so students keep their track after a new upload."""
    TrackCourse.query.filter_by(chart_id=chart_id).delete(synchronize_session=False)
    existing = {item.name: item for item in Track.query.filter_by(chart_id=chart_id)}
    wanted = {track["name"] for track in tracks}
    for name, track in existing.items():
        if name not in wanted:
            Student.query.filter_by(track_id=track.id).update({"track_id": None})
            db.session.delete(track)
    by_name = {}
    for data in tracks:
        track = existing.get(data["name"])
        if track is None:
            track = Track(chart_id=chart_id, name=data["name"])
            db.session.add(track)
        track.min_courses = data["min_courses"]
        track.min_labs = data["min_labs"]
        track.note = data["note"]
        by_name[data["name"]] = track
    db.session.flush()
    for item, _row in track_courses:
        db.session.add(
            TrackCourse(
                chart_id=chart_id,
                track_id=by_name[item["track"]].id,
                course_code=item["course_code"],
                role=item["role"],
                term_number=item["term_number"],
            )
        )


def _canonical_day(value):
    key = _text(value).replace(_ZWNJ, "").replace(" ", "").casefold()
    for day in _PERSIAN_DAYS:
        if day.replace(_ZWNJ, "") == key:
            return day
    english = {"saturday": 0, "sunday": 1, "monday": 2, "tuesday": 3,
               "wednesday": 4, "thursday": 5, "friday": 6}
    return _PERSIAN_DAYS[english[key]] if key in english else None


def _parse_exam_date(value):
    """Accept Jalali text (1405/10/24), ISO text, or a date/datetime cell."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = _text(value).translate(_DIGITS).replace("-", "/")
    parts = text.split("/")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        return None
    year, month, day = (int(p) for p in parts)
    try:
        if year < 1700:
            return jdatetime.date(year, month, day).togregorian()
        return date(year, month, day)
    except ValueError:
        return None


def _read_rows(sheet, required_columns, errors):
    iterator = sheet.iter_rows(values_only=True)
    header = next(iterator, None)
    if not header:
        _error(errors, sheet.title, 1, "ردیف عنوان ستون‌ها خالی است.")
        return []

    column_indexes = {}
    aliases = {
        alias.casefold(): field
        for field, names in _COLUMN_ALIASES.items()
        for alias in names
    }
    for index, value in enumerate(header):
        normalized = _text(value)
        if normalized:
            field = aliases.get(normalized.casefold())
            if field:
                column_indexes[field] = index
    for field in required_columns:
        if field not in column_indexes:
            _error(errors, sheet.title, 1, f"ستون «{_COLUMN_ALIASES[field][0]}» وجود ندارد.")
    if any(field not in column_indexes for field in required_columns):
        return []

    rows = []
    for row_number, raw_values in enumerate(iterator, start=2):
        if not any(value not in (None, "") for value in raw_values):
            continue
        values = {
            field: raw_values[index] if index < len(raw_values) else None
            for field, index in column_indexes.items()
        }
        rows.append((row_number, values))
    return rows


def _validate_references(courses, dependencies, dependency_rows, errors):
    course_codes = {course.code for course in courses}
    for dependency in dependencies:
        edge = (dependency.course_code, dependency.related_code, dependency.type)
        row_number = dependency_rows[edge]
        for code, label in (
            (dependency.course_code, "کد درس"),
            (dependency.related_code, "کد مرتبط"),
        ):
            if code not in course_codes:
                _error(errors, SHEET_DEPENDENCIES, row_number, f"{label} {code} در شیت دروس وجود ندارد.")


def _validate_prerequisite_cycles(dependencies, dependency_rows, errors):
    graph = defaultdict(list)
    for dependency in dependencies:
        if dependency.type == "prereq":
            edge = (dependency.course_code, dependency.related_code, dependency.type)
            graph[dependency.course_code].append(
                (dependency.related_code, dependency_rows[edge])
            )

    state = {}
    reported = set()

    def visit(course_code):
        state[course_code] = 1
        for related_code, row_number in graph.get(course_code, ()):
            if state.get(related_code) == 1 and row_number not in reported:
                _error(errors, SHEET_DEPENDENCIES, row_number, "چرخه در پیش‌نیازها شناسایی شد.")
                reported.add(row_number)
            elif state.get(related_code, 0) == 0:
                visit(related_code)
        state[course_code] = 2

    for course_code in list(graph):
        if state.get(course_code, 0) == 0:
            visit(course_code)


def _validate_offering_references(courses, offerings, offering_rows, errors):
    course_codes = {course.code for course in courses}
    for offering in offerings:
        if offering.course_code not in course_codes:
            row_number = offering_rows[(offering.course_code, offering.group_number)]
            _error(
                errors,
                SHEET_OFFERINGS,
                row_number,
                f"کد درس {offering.course_code} در شیت دروس وجود ندارد.",
            )


def _error(errors, sheet_name, row_number, message):
    errors.append(f"شیت «{sheet_name}»، ردیف {row_number}: {message}")


def _text(value):
    return str(value).strip() if value is not None else ""


def _normalize_code(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, Integral):
        value = str(value)
    else:
        value = _text(value)
    return value if len(value) == 7 and value.isdigit() else None


def _whole_number(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return int(number) if number.is_integer() else None


def _choice(value, choices):
    normalized = _text(value).casefold()
    return choices.get(normalized)


def _parse_time(value):
    if isinstance(value, datetime):
        return value.time().replace(second=0, microsecond=0)
    if isinstance(value, time):
        return value.replace(second=0, microsecond=0)
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value.strip(), "%H:%M").time()
    except ValueError:
        return None
