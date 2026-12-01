from collections import defaultdict
from datetime import datetime, time
from numbers import Integral
from zipfile import BadZipFile

from openpyxl import load_workbook

from ..extensions import db
from ..models import Course, Dependency, Offering, Session


SHEET_COURSES = "دروس"
SHEET_DEPENDENCIES = "وابستگی‌ها"
SHEET_OFFERINGS = "ارائه‌ها"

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
}
_COURSE_TYPES = {
    "عمومی": "عمومی",
    "پایه": "پایه",
    "اصلی": "اصلی",
    "اختیاری": "اختیاری",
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


class ExcelImportError(ValueError):
    def __init__(self, errors):
        self.errors = tuple(errors)
        super().__init__("\n".join(self.errors))


def import_courses_workbook(source):
    """Validate all workbook rows, then persist them together in one transaction."""
    try:
        workbook = load_workbook(source, read_only=True, data_only=True)
    except (BadZipFile, OSError, ValueError) as exc:
        raise ExcelImportError(["خواندن فایل Excel ناموفق بود."]) from exc

    errors = []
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
    workbook.close()

    _validate_references(courses, dependencies, dependency_rows, errors)
    _validate_prerequisite_cycles(dependencies, dependency_rows, errors)
    _validate_offering_references(courses, offerings, offering_rows, errors)

    if errors:
        raise ExcelImportError(errors)

    try:
        db.session.add_all(courses)
        db.session.add_all(dependencies)
        db.session.add_all(offerings)
        db.session.flush()
        for offering, session_data in zip(offerings, sessions):
            if session_data is not None:
                db.session.add(
                    Session(
                        offering=offering,
                        day=session_data["day"],
                        start_time=session_data["start_time"],
                        end_time=session_data["end_time"],
                        week_parity=session_data["week_parity"],
                    )
                )
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    return {
        "courses": len(courses),
        "dependencies": len(dependencies),
        "offerings": len(offerings),
        "sessions": sum(item is not None for item in sessions),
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
        practical = _whole_number(values.get("practical_units", 0))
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
        if units is None or units <= 0:
            _error(errors, SHEET_COURSES, row_number, "واحد کل باید عدد صحیح مثبت باشد.")
            valid = False
        if practical is None or practical < 0:
            _error(errors, SHEET_COURSES, row_number, "واحد عملی باید عدد صحیح نامنفی باشد.")
            valid = False
        elif units is not None and practical > units:
            _error(errors, SHEET_COURSES, row_number, "واحد عملی نمی‌تواند از واحد کل بیشتر باشد.")
            valid = False
        if category is None:
            _error(errors, SHEET_COURSES, row_number, "نوع درس باید عمومی، پایه، اصلی یا اختیاری باشد.")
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
    rows = _read_rows(sheet, ("course_code", "group", "instructor"), errors)
    offerings = []
    sessions = []
    row_by_offering = {}
    seen_offerings = set()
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
        key = (course_code, group_number)
        if valid and key in seen_offerings:
            _error(errors, SHEET_OFFERINGS, row_number, "ارائه تکراری برای کد درس و گروه.")
            valid = False

        schedule_values = (
            values.get("day"),
            values.get("start_time"),
            values.get("end_time"),
            values.get("week_parity"),
        )
        has_schedule = any(value not in (None, "") for value in schedule_values)
        session_data = None
        if has_schedule:
            day = _text(values.get("day"))
            start_time = _parse_time(values.get("start_time"))
            end_time = _parse_time(values.get("end_time"))
            parity_value = _text(values.get("week_parity"))
            parity = _choice(parity_value, _WEEK_PARITIES) if parity_value else None
            if not day or day.casefold() not in _DAYS:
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
                }

        if valid:
            seen_offerings.add(key)
            offering = Offering(
                course_code=course_code,
                group_number=group_number,
                instructor=instructor,
            )
            offerings.append(offering)
            sessions.append(session_data)
            row_by_offering[key] = row_number
    return offerings, sessions, row_by_offering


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
