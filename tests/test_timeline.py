from datetime import time

from app.services.scheduler import TIMELINE_LANE_HEIGHT, build_timeline, display_parity


def offering(name, day, start, end, parity=None, code="1000001"):
    return {
        "id": hash(name) % 1000,
        "course_code": code,
        "course_name": name,
        "course_type": "اصلی",
        "group_number": "01",
        "instructor": "استاد",
        "sessions": [{"day": day, "start_time": start, "end_time": end, "week_parity": parity}],
        "exams": [],
    }


def row(timeline, label):
    return next(item for item in timeline["rows"] if item["label"] == label)


def test_rows_are_week_days_and_columns_are_hours():
    timeline = build_timeline([offering("الف", "شنبه", time(8), time(10)),
                               offering("ب", "دوشنبه", time(10, 30), time(12))])
    assert [r["label"] for r in timeline["rows"]] == [
        "شنبه", "یکشنبه", "دوشنبه", "سه\u200cشنبه", "چهارشنبه", "پنجشنبه"
    ]
    assert timeline["hours"][0] == "08:00" and timeline["hours"][-1] == "11:00"
    first = row(timeline, "شنبه")["blocks"][0]
    assert first["right"] == 0 and round(first["width"], 1) == round(2 / 4 * 100, 1)


def test_clashing_sessions_are_flagged_and_stacked_in_lanes():
    timeline = build_timeline([offering("الف", "شنبه", time(8), time(10), code="1"),
                               offering("ب", "شنبه", time(9), time(11), code="2")])
    blocks = row(timeline, "شنبه")["blocks"]
    assert all(block["conflict"] for block in blocks)
    lane = TIMELINE_LANE_HEIGHT
    assert {block["top"] for block in blocks} == {2, lane + 2}
    assert row(timeline, "شنبه")["height"] == 2 * lane


def test_row_height_grows_so_a_long_course_name_is_never_cut_off():
    name = "نرم‌افزارهای محاسباتی در مهندسی صنایع و سیستم‌ها"          # long name, 1-hour block
    long_row = row(build_timeline([offering(name, "شنبه", time(8), time(9), "even")]), "شنبه")
    short_row = row(build_timeline([offering("ریاضی", "شنبه", time(8), time(10))]), "شنبه")
    assert long_row["height"] > short_row["height"] >= TIMELINE_LANE_HEIGHT
    assert long_row["blocks"][0]["height"] == long_row["height"] - 4


def test_touching_sessions_and_different_weeks_do_not_clash():
    touching = build_timeline([offering("الف", "شنبه", time(8), time(10)),
                               offering("ب", "شنبه", time(10), time(12))])
    assert not any(b["conflict"] for b in row(touching, "شنبه")["blocks"])
    weeks = build_timeline([offering("الف", "شنبه", time(8), time(10), "even"),
                            offering("ب", "شنبه", time(8), time(10), "odd")])
    assert not any(b["conflict"] for b in row(weeks, "شنبه")["blocks"])
    assert row(weeks, "شنبه")["blocks"][0]["parity"] == "زوج"


def test_empty_selection_and_unknown_days():
    assert build_timeline([])["has_blocks"] is False
    timeline = build_timeline([offering("الف", "جمعه", time(9), time(10))])
    assert timeline["rows"][-1]["label"] == "جمعه"


def test_display_parity():
    assert display_parity("even") == "زوج" and display_parity("odd") == "فرد"
    assert display_parity(None) is None
