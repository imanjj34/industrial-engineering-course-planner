from types import SimpleNamespace

import pytest

from app.services.rules import (
    available_courses,
    max_units,
    resolve_selection,
    total_units,
)


@pytest.mark.parametrize(
    ("gpa", "expected"),
    [(11.99, 14), (12.00, 20), (16.99, 20), (17.00, 24)],
)
def test_max_units_thresholds(gpa, expected):
    assert max_units(gpa) == expected


def test_max_units_rejects_gpa_outside_valid_range():
    with pytest.raises(ValueError):
        max_units(20.01)


def test_available_courses_rejects_unpassed_prerequisite_and_marks_preregistration():
    courses = [
        {"code": "A", "name": "پایه", "total_units": 3},
        {"code": "B", "name": "پیشرفته", "total_units": 3},
        {"code": "C", "name": "ثبت‌نامی", "total_units": 2},
    ]
    deps = [{"course_code": "B", "related_code": "A", "type": "prereq"}]

    result = available_courses(courses, deps, passed=set(), prereg={"C"})

    assert [course["code"] for course in result.courses] == ["C", "A"]
    assert "A" in result.reasons["B"]
    assert result.preregistered == {"C"}


def test_resolve_selection_removes_corequisite_chain_and_explains_each_removal():
    selected = [
        SimpleNamespace(code="A", total_units=3),
        SimpleNamespace(code="B", total_units=3),
    ]
    deps = [
        {"course_code": "A", "related_code": "B", "type": "coreq"},
        {"course_code": "B", "related_code": "C", "type": "coreq"},
    ]

    remaining, messages = resolve_selection(selected, deps, passed=set())

    assert remaining == []
    assert messages == [
        "چون C را انتخاب نکردی، B هم حذف شد.",
        "چون B را حذف کردی، A هم حذف شد.",
    ]


def test_resolve_selection_keeps_selected_two_way_corequisites_without_looping():
    selected = [
        SimpleNamespace(code="A", total_units=3),
        SimpleNamespace(code="B", total_units=2),
    ]
    deps = [
        {"course_code": "A", "related_code": "B", "type": "coreq"},
        {"course_code": "B", "related_code": "A", "type": "coreq"},
    ]

    remaining, messages = resolve_selection(selected, deps, passed=set())

    assert [course.code for course in remaining] == ["A", "B"]
    assert messages == []
    assert total_units(remaining) == 5


def test_resolve_selection_accepts_already_passed_corequisite():
    selected = [SimpleNamespace(code="A", total_units=3)]
    deps = [{"course_code": "A", "related_code": "B", "type": "coreq"}]

    remaining, messages = resolve_selection(selected, deps, passed={"B"})

    assert [course.code for course in remaining] == ["A"]
    assert messages == []


def test_available_courses_marks_every_unavailable_course_with_a_reason():
    courses = [
        {"code": "A", "name": "پیش‌نیاز", "total_units": 3},
        {"code": "B", "name": "پیشرفته", "total_units": 3},
        {"code": "C", "name": "گذرانده", "total_units": 2},
    ]
    deps = [{"course_code": "B", "related_code": "A", "type": "prereq"}]

    result = available_courses(courses, deps, passed={"C"}, prereg=set())

    assert {course["code"] for course in result.courses} == {"A"}
    assert set(result.reasons) == {"B", "C"}


# ---- equivalents and entry conditions ----

from app.services.rules import expand_passed  # noqa: E402


def test_expand_passed_counts_single_and_combined_equivalents():
    equivalents = [("2000001", "1111111"), ("3000001", "4444441+4444442")]
    assert expand_passed({"1111111"}, equivalents) == {"1111111", "2000001"}
    assert "3000001" not in expand_passed({"4444441"}, equivalents)
    assert "3000001" in expand_passed({"4444441", "4444442"}, equivalents)


def _course(code, units=3):
    return {"code": code, "name": f"درس {code}", "total_units": units}


def test_mandatory_min_units_blocks_and_preferred_only_warns():
    courses = [_course("1000001"), _course("1000002")]
    conditions = [
        {"course_code": "1000001", "kind": "min_units", "value": 60, "mandatory": True},
        {"course_code": "1000002", "kind": "min_units", "value": 50, "mandatory": False},
    ]
    result = available_courses(courses, [], set(), set(), conditions, passed_units=40)
    assert [c["code"] for c in result.courses] == ["1000002"]
    assert "1000001" in result.reasons
    assert "1000002" in result.notes


def test_min_term_condition_and_unknown_values_do_not_block():
    courses = [_course("1000001")]
    conditions = [{"course_code": "1000001", "kind": "min_term", "value": 6, "mandatory": True}]
    blocked = available_courses(courses, [], set(), set(), conditions, current_term=5)
    allowed = available_courses(courses, [], set(), set(), conditions, current_term=6)
    unknown = available_courses(courses, [], set(), set(), conditions, current_term=None)
    assert not blocked.courses and allowed.courses and unknown.courses


# ---- substitute (یکی از چند) course groups ----

from app.services.rules import alternative_satisfied, alternative_warnings  # noqa: E402

GROUP = [("تفسیر", "1238015"), ("تفسیر", "1238016")]


def test_passing_one_course_of_a_group_satisfies_the_other():
    assert alternative_satisfied({"1238016"}, GROUP) == {"1238015": "1238016"}
    assert alternative_satisfied(set(), GROUP) == {}
    assert alternative_satisfied({"1238015", "1238016"}, GROUP) == {}


def test_available_courses_hides_the_substitute_with_a_clear_reason():
    courses = [_course("1238015", 2), _course("1238016", 2), _course("3000001")]
    result = available_courses(courses, [], {"1238016"}, set(), alternatives=GROUP)
    assert [c["code"] for c in result.courses] == ["3000001"]
    assert "جایگزین" in result.reasons["1238015"]


def test_substitute_course_counts_as_a_prerequisite():
    courses = [_course("1238015", 2), _course("3000001")]
    deps = [{"course_code": "3000001", "related_code": "1238015", "type": "prereq"}]
    blocked = available_courses(courses, deps, set(), set(), alternatives=GROUP)
    allowed = available_courses(courses, deps, {"1238016"}, set(), alternatives=GROUP)
    assert "3000001" not in [c["code"] for c in blocked.courses]
    assert "3000001" in [c["code"] for c in allowed.courses]


def test_selecting_both_courses_of_a_group_warns():
    messages = alternative_warnings({"1238015", "1238016", "3000001"}, GROUP, {"1238015": "قرآن", "1238016": "نهج"})
    assert len(messages) == 1 and "قرآن" in messages[0]
    assert alternative_warnings({"1238015"}, GROUP) == []
