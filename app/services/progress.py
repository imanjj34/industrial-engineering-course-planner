"""Degree progress: how many required units a student has passed.

All courses of the mandatory types must be passed; of the elective types only
``elective_required`` units are needed. Courses of one substitute group
(e.g. Quran / Nahj al-Balagha interpretation) count as a single requirement.
"""

MANDATORY_TYPES = ("عمومی", "پایه", "اصلی")
ELECTIVE_TYPES = ("اختیاری",)
# Skill electives are not part of the 140 units; they only affect the GPA.
SKILL_TYPES = ("اختیاری-مهارتی",)
# Specialised electives of a track (تخصصی انتخابی): a minimum number of courses and labs;
# what exceeds it counts as ordinary elective units.
SPEC_TYPE = "تخصصی-انتخابی"


def degree_progress(courses, passed, alternatives=(), elective_required=22, spec=None):
    courses = list(courses)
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

    spec_info = _spec_progress(courses, passed, spec) if spec else None
    elective_passed = sum(
        c.total_units
        for c in courses
        if c.course_type in ELECTIVE_TYPES and c.code in passed
    ) + (spec_info["overflow_units"] if spec_info else 0)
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
    if spec_info:
        required_total += spec_info["required_units"]
        passed_total += spec_info["counted_units"]
    return {
        "categories": categories,
        "elective": elective,
        "spec": spec_info,
        "skill_passed_units": skill_passed_units,
        "required_total": required_total,
        "passed_total": passed_total,
        "remaining_total": max(0, required_total - passed_total),
        "percent": round(100 * passed_total / required_total) if required_total else 0,
    }


def _lab(course):
    return course.total_units > 0 and (course.practical_units or 0) >= course.total_units


def _common_units(items, default):
    """The usual unit size of a list of courses (3 for theory, 1 for labs)."""
    sizes = [c.total_units for c in items]
    return max(set(sizes), key=sizes.count) if sizes else default


def _spec_progress(courses, passed, spec):
    """Minimum courses / labs of the track's specialised electives."""
    pool = [c for c in courses if c.course_type == SPEC_TYPE]
    theory = [c for c in pool if not _lab(c)]
    labs = [c for c in pool if _lab(c)]
    course_unit = _common_units(theory, 3)
    lab_unit = _common_units(labs, 1)
    need_courses, need_labs = spec.get("courses", 0), spec.get("labs", 0)
    done_courses = [c for c in theory if c.code in passed]
    done_labs = [c for c in labs if c.code in passed]
    course_units = sum(c.total_units for c in done_courses)
    lab_units = sum(c.total_units for c in done_labs)
    required_course_units = need_courses * course_unit
    required_lab_units = need_labs * lab_unit
    counted = min(course_units, required_course_units) + min(lab_units, required_lab_units)
    required = required_course_units + required_lab_units
    return {
        "required_courses": need_courses,
        "required_labs": need_labs,
        "passed_courses": len(done_courses),
        "passed_labs": len(done_labs),
        "course_units": required_course_units,
        "lab_units": required_lab_units,
        "required_units": required,
        "passed_units": course_units + lab_units,
        "counted_units": counted,
        "remaining_units": max(0, required - counted),
        "overflow_units": course_units + lab_units - counted,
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
