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
