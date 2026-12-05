from collections.abc import Mapping
from typing import NamedTuple


class AvailableCourses(NamedTuple):
    courses: list
    reasons: dict[str, str]
    preregistered: set[str]
    notes: dict[str, list[str]] = {}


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


def expand_passed(passed, equivalents):
    """Add current courses whose old/alternative codes were passed.

    ``equivalents`` holds (course_code, "codeA+codeB") pairs; a ``+`` joined
    value means all parts must be passed.
    """
    passed_codes = set(passed)
    for course_code, equivalent_codes in equivalents:
        parts = [part for part in str(equivalent_codes).split("+") if part]
        if parts and all(part in passed_codes for part in parts):
            passed_codes.add(course_code)
    return passed_codes


def available_courses(
    courses,
    deps,
    passed,
    prereg,
    conditions=(),
    passed_units=None,
    current_term=None,
):
    courses = list(courses)
    dependencies = list(deps)
    dependency_rows = list(_dependency_rows(dependencies))
    passed_codes = set(passed)
    preregistered = set(prereg)
    course_by_code = {_value(course, "code"): course for course in courses}
    reasons = {}
    notes = {}
    candidates = set(course_by_code) - passed_codes

    def label(code):
        course = course_by_code.get(code)
        return f"{_value(course, 'name')} ({code})" if course else code

    for condition in conditions:
        code = _value(condition, "course_code")
        if code not in candidates:
            continue
        kind = _value(condition, "kind")
        needed = _value(condition, "value")
        have = passed_units if kind == "min_units" else current_term
        if have is None or have >= needed:
            continue  # unknown or satisfied: do not block the student
        text = (
            f"گذراندن حداقل {needed} واحد لازم است (شما {have} واحد دارید)."
            if kind == "min_units"
            else f"از نیمسال {needed} به بعد قابل اخذ است (شما در نیمسال {have} هستید)."
        )
        if _value(condition, "mandatory"):
            candidates.discard(code)
            reasons[code] = text
        else:
            notes.setdefault(code, []).append("توصیه می‌شود: " + text)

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
            reasons[code] = "پیش‌نیازهای گذرانده‌نشده: " + "، ".join(
                label(item) for item in missing
            )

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
    return AvailableCourses(
        eligible,
        reasons,
        preregistered,
        {code: items for code, items in notes.items() if code in candidates},
    )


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
