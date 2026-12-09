from types import SimpleNamespace

from app.services.progress import degree_progress


def course(code, name, units, kind, term=None):
    return SimpleNamespace(
        code=code, name=name, total_units=units, course_type=kind, term_number=term
    )


COURSES = [
    course("1", "ریاضی", 3, "پایه", 1),
    course("2", "فیزیک", 3, "پایه", 1),
    course("3", "کنترل کیفیت", 3, "اصلی", 5),
    course("4", "تفسیر قرآن", 2, "عمومی", 8),
    course("5", "تفسیر نهج", 2, "عمومی", 8),
    course("6", "زبان", 3, "عمومی", 1),
    course("7", "اختیاری الف", 3, "اختیاری"),
    course("8", "مهارتی ب", 2, "اختیاری-مهارتی"),
    course("9", "کارورزی", 0, "مازاد کارورزی"),
]
ALTERNATIVES = [("تفسیر", "4"), ("تفسیر", "5")]


def by_type(result, name):
    return next(item for item in result["categories"] if item["type"] == name)


def test_mandatory_units_count_a_substitute_group_once():
    result = degree_progress(COURSES, set(), ALTERNATIVES, elective_required=22)
    assert by_type(result, "عمومی")["required_units"] == 5   # زبان 3 + یکی از تفسیرها 2
    assert by_type(result, "پایه")["required_units"] == 6
    assert result["required_total"] == 5 + 6 + 3 + 22


def test_passing_one_course_of_a_group_completes_the_requirement():
    result = degree_progress(COURSES, {"5", "1"}, ALTERNATIVES, 22)
    general = by_type(result, "عمومی")
    assert general["passed_units"] == 2
    assert [item["name"] for item in general["remaining"]] == ["زبان"]
    assert by_type(result, "پایه")["passed_units"] == 3


def test_elective_units_are_capped_at_the_required_amount():
    result = degree_progress(COURSES, {"7"}, ALTERNATIVES, elective_required=2)
    elective = result["elective"]
    assert elective["passed_units"] == 3 and elective["counted_units"] == 2
    assert elective["extra_units"] == 1 and elective["remaining_units"] == 0


def test_skill_electives_are_outside_the_140_units():
    without = degree_progress(COURSES, set(), ALTERNATIVES, 22)
    result = degree_progress(COURSES, {"8"}, ALTERNATIVES, 22)   # 8 = اختیاری-مهارتی, 2 units
    assert result["elective"]["passed_units"] == 0
    assert result["passed_total"] == 0 and result["required_total"] == without["required_total"]
    assert result["skill_passed_units"] == 2


def test_zero_unit_internship_course_is_not_required():
    result = degree_progress(COURSES, set(), ALTERNATIVES, 22)
    all_remaining = [item["name"] for c in result["categories"] for item in c["remaining"]]
    assert "کارورزی" not in all_remaining


def test_percent_and_remaining_total():
    done = {c.code for c in COURSES}
    result = degree_progress(COURSES, done, ALTERNATIVES, elective_required=3)
    assert result["remaining_total"] == 0 and result["percent"] == 100


def test_elective_requirement_defaults_to_sum_of_elective_courses_in_chart():
    result = degree_progress(COURSES, set(), ALTERNATIVES)
    assert result["elective"]["required_units"] == 3
    assert result["required_total"] == 5 + 6 + 3 + 3
