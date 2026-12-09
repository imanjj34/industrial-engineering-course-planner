"""Degree progress: how many required units a student has passed.

All courses of the mandatory types must be passed; of the elective types only
``elective_required`` units are needed. Courses of one substitute group
(e.g. Quran / Nahj al-Balagha interpretation) count as a single requirement.
"""

MANDATORY_TYPES = ("عمومی", "پایه", "اصلی")
ELECTIVE_TYPES = ("اختیاری",)
# Skill electives are not part of the 140 units; they only affect the GPA.
SKILL_TYPES = ("اختیاری-مهارتی",)


def degree_progress(courses, passed, alternatives=(), elective_required=None):
    courses = list(courses)
    if elective_required is None:
        elective_required = sum(
            course.total_units for course in courses
            if course.course_type in ELECTIVE_TYPES
        )
    passed = set(passed)
    group_of = {}
    for group_name, code in alternatives:
        group_of[code] = group_name

    categories = []
    for type_name in MANDATORY_TYPES:
        requirements = _requirements(
            [c for c in courses if c.course_type == type_name], group_of, passed
        )
        required_units = sum(item["units"] for item in requirements)
        passed_units = sum(item["units"] for item in requirements if item["passed"])
        categories.append(
            {
                "type": type_name,
                "required_units": required_units,
                "passed_units": passed_units,
                "remaining": [item for item in requirements if not item["passed"]],
                "total_courses": len(requirements),
                "passed_courses": sum(1 for item in requirements if item["passed"]),
            }
        )

    elective_passed = sum(
        c.total_units
        for c in courses
        if c.course_type in ELECTIVE_TYPES and c.code in passed
    )
    elective = {
        "required_units": elective_required,
        "passed_units": elective_passed,
        "counted_units": min(elective_passed, elective_required),
        "remaining_units": max(0, elective_required - elective_passed),
        "extra_units": max(0, elective_passed - elective_required),
    }

    skill_passed_units = sum(
        c.total_units for c in courses if c.course_type in SKILL_TYPES and c.code in passed
    )

    required_total = sum(c["required_units"] for c in categories) + elective_required
    passed_total = (
        sum(c["passed_units"] for c in categories) + elective["counted_units"]
    )
    return {
        "categories": categories,
        "elective": elective,
        "skill_passed_units": skill_passed_units,
        "required_total": required_total,
        "passed_total": passed_total,
        "remaining_total": max(0, required_total - passed_total),
        "percent": round(100 * passed_total / required_total) if required_total else 0,
    }


def _requirements(courses, group_of, passed):
    """One requirement per course; a substitute group is a single requirement."""
    ordered = sorted(
        courses,
        key=lambda c: (c.term_number is None, c.term_number or 0, c.name),
    )
    requirements = []
    seen_groups = {}
    for course in ordered:
        group = group_of.get(course.code)
        if group is None:
            requirements.append(
                {
                    "name": course.name,
                    "codes": (course.code,),
                    "units": course.total_units,
                    "term": course.term_number,
                    "passed": course.code in passed,
                }
            )
        elif group in seen_groups:
            item = seen_groups[group]
            item["name"] += " / " + course.name
            item["codes"] += (course.code,)
            item["units"] = max(item["units"], course.total_units)
            item["passed"] = item["passed"] or course.code in passed
        else:
            item = {
                "name": course.name,
                "codes": (course.code,),
                "units": course.total_units,
                "term": course.term_number,
                "passed": course.code in passed,
            }
            seen_groups[group] = item
            requirements.append(item)
    return requirements
