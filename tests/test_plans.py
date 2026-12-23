from datetime import date, time

from app.extensions import db
from app.models import Chart, Course, DraftPlan, Exam, Offering, Session
from app.services.generator import blocking_courses, generate
from tests.test_tracks import admin, app, student_session, token  # noqa: F401


def group(number, code, day, hour, instructor="x", exam=None):
    return {"id": number, "course_code": code, "instructor": instructor,
            "sessions": [{"day": day, "start_time": time(hour), "end_time": time(hour + 2),
                          "week_parity": None}],
            "exams": [] if exam is None else [{"date": date(2027, 1, exam), "start_time": time(8),
                                               "end_time": time(10), "exam_type": "پایان‌ترم"}]}


def test_generator_skips_clashes_and_ranks_by_preference():
    groups = {"a": [group(1, "a", "شنبه", 8)],
              "b": [group(2, "b", "شنبه", 8), group(3, "b", "شنبه", 10, "الف"),
                    group(4, "b", "دوشنبه", 8, "ب")]}
    plans, complete = generate(groups)
    assert complete and [[o["id"] for o in p] for _i, p in plans] == [[1, 3], [1, 4]]
    plans, _ = generate(groups, preferred={"b": "ب"})
    assert [o["id"] for o in plans[0][1]] == [1, 4]


def test_generator_reports_what_blocks_a_plan():
    groups = {"a": [group(1, "a", "شنبه", 8)], "b": [group(2, "b", "شنبه", 8)],
              "c": [group(3, "c", "شنبه", 14)]}
    assert generate(groups)[0] == []
    assert sorted(blocking_courses(groups)) == ["a", "b"]


def site(app):
    with app.app_context():
        db.session.add(Chart(id=1, title="چارت", entry_prefix="403"))
        for code, name in (("1000001", "ریاضی"), ("1000002", "فیزیک")):
            db.session.add(Course(chart_id=1, code=code, name=name, total_units=3,
                                  course_type="پایه", term_number=1))
        for code, number, day, hour in (("1000001", "01", "شنبه", 8), ("1000002", "01", "شنبه", 8),
                                        ("1000002", "02", "یکشنبه", 10)):
            offering = Offering(chart_id=1, course_code=code, group_number=number, instructor="استاد")
            offering.sessions.append(Session(day=day, start_time=time(hour), end_time=time(hour + 2),
                                             kind="نظری"))
            db.session.add(offering)
        db.session.commit()


def post(client, url, data, page="/planner"):
    return client.post(url, data={"csrf_token": token(client, page), **data}, follow_redirects=True)


def test_generate_save_and_manage_several_plans(app):
    site(app)
    student = student_session(app)
    page = post(student, "/planner/generate", {"course": ["1000001", "1000002"]}).get_data(as_text=True)
    assert "پیشنهاد 1" in page and "پیشنهاد 2" not in page and page.count('class="tl-wrap"') == 1
    with app.app_context():
        ids = [str(o.id) for o in Offering.query.filter(
            ((Offering.course_code == "1000001") | (Offering.group_number == "02")))]
    post(student, "/planner/generate/save", {"offering": ids})
    for _ in range(6):                                    # capped at five
        post(student, "/plans", {"action": "new"})
    with app.app_context():
        plans = DraftPlan.query.order_by(DraftPlan.id).all()
        assert len(plans) == 5 and len(plans[0].plan_data["offering_ids"]) == 2
        first = plans[0].id
    post(student, "/plans", {"action": "open", "plan_id": str(first)})
    printed = student.get("/planner/print").get_data(as_text=True)
    assert "ریاضی" in printed and "فیزیک" in printed
    post(student, "/plans", {"action": "rename", "plan_id": str(first), "name": "بدون صبح"})
    assert "بدون صبح" in student.get("/planner").get_data(as_text=True)
    post(student, "/plans", {"action": "delete", "plan_id": str(first)})
    with app.app_context():
        assert db.session.get(DraftPlan, first) is None


def test_time_limits_and_someone_elses_plan(app):
    site(app)
    student = student_session(app)
    page = post(student, "/planner/generate",
                {"course": ["1000001"], "earliest": "600"}).get_data(as_text=True)
    assert "هیچ گروهی نمی‌ماند" in page
    post(student, "/plans", {"action": "new"})
    other = student_session(app, "40399999")
    with app.app_context():
        foreign = DraftPlan.query.filter_by(student_code="40312345").first().id
    post(other, "/plans", {"action": "delete", "plan_id": str(foreign)})
    with app.app_context():
        assert db.session.get(DraftPlan, foreign) is not None
    response = other.post("/planner", data={"csrf_token": token(other, "/planner"),
                                            "plan_id": str(foreign)})
    assert response.status_code == 409


def test_thursday_classes_are_not_lost_whatever_the_spelling():
    from app.services.generator import fits_time
    from app.services.scheduler import build_timeline

    offering = group(1, "a", "پنج\u200cشنبه", 8)
    offering["course_name"] = "x"
    assert not fits_time(offering, free_days=["پنجشنبه"])
    rows = build_timeline([offering])["rows"]
    assert [row["label"] for row in rows if row["blocks"]] == ["پنجشنبه"]
