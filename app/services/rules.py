from collections.abc import Mapping
from typing import NamedTuple


class AvailableCourses(NamedTuple):
    courses: list
    reasons: dict[str, str]
    preregistered: set[str]


def max_units(gpa):
    if gpa is None:
        return 20
    if not 0 <= gpa <= 20:
        raise ValueError("GPA must be between 0 and 20")
    if gpa >= 17:
        return 24
    if gpa >= 12:
        return 20
    return 14


def available_courses(courses, deps, passed, prereg):
    courses = list(courses)
    dependencies = list(deps)
    dependency_rows = list(_dependency_rows(dependencies))
    passed_codes = set(passed)
    preregistered = set(prereg)
    course_by_code = {_value(course, "code"): course for course in courses}
    reasons = {}
    candidates = set(course_by_code) - passed_codes

    for code in course_by_code:
        if code in passed_codes:
            reasons[code] = "این درس را قبلاً گذرانده‌اید."
            continue
        missing = [
            related
            for course_code, related, kind in dependency_rows
            if course_code == code and kind == "prereq" and related not in passed_codes
        ]
        if missing:
            candidates.discard(code)
            reasons[code] = "پیش‌نیازهای گذرانده‌نشده: " + "، ".join(missing)

    changed = True
    while changed:
        changed = False
        for code in course_by_code:
            if code not in candidates:
                continue
            missing = [
                related
                for course_code, related, kind in dependency_rows
                if course_code == code
                and kind == "coreq"
                and related != code
                and related not in passed_codes
                and related not in candidates
            ]
            if missing:
                candidates.remove(code)
                reasons[code] = "هم‌نیازهای قابل اخذ یا گذرانده‌شده ندارد: " + "، ".join(
                    missing
                )
                changed = True

    eligible = [course for course in courses if _value(course, "code") in candidates]
    eligible.sort(key=lambda course: _value(course, "code") not in preregistered)
    return AvailableCourses(eligible, reasons, preregistered)


def resolve_selection(selected, deps, passed):
    selected = list(selected)
    dependencies = list(deps)
    dependency_rows = list(_dependency_rows(dependencies))
    passed_codes = set(passed)
    selected_by_code = {_value(course, "code"): course for course in selected}
    remaining = set(selected_by_code)
    selection_order = list(selected_by_code)
    messages = []
    corequisites = {}

    for course_code, related, kind in dependency_rows:
        if kind == "coreq" and related != course_code:
            corequisites.setdefault(course_code, []).append(related)

    changed = True
    while changed:
        changed = False
        for code in selection_order:
            if code not in remaining:
                continue
            missing = [
                related
                for related in corequisites.get(code, ())
                if related not in passed_codes and related not in remaining
            ]
            if missing:
                related = missing[0]
                reason = "حذف کردی" if related in selected_by_code else "انتخاب نکردی"
                messages.append(f"چون {related} را {reason}، {code} هم حذف شد.")
                remaining.remove(code)
                changed = True

    return (
        [selected_by_code[code] for code in selected_by_code if code in remaining],
        messages,
    )


def total_units(selected):
    return sum(_value(course, "total_units") for course in selected)


def _dependency_rows(dependencies):
    for dependency in dependencies:
        yield (
            _value(dependency, "course_code"),
            _value(dependency, "related_code"),
            _value(dependency, "type"),
        )


def _value(item, key):
    if isinstance(item, Mapping):
        return item[key]
    return getattr(item, key)
