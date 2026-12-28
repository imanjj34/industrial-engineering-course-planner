"""Preliminary registration (courses only, no groups) and the one-time welcome window."""

from datetime import datetime

from flask import flash, redirect, render_template, request, session, url_for

from ...extensions import db, limiter
from ...models import Chart, Dependency, DraftPlan, Offering, PreliminaryPlan, Student
from ...services.course_types import TYPE_ORDER
from ...services.majors import needs_setup
from ...services.registration import (
    current_cycle,
    current_phase,
    current_plan,
    main_registration_open,
)
from ...services.rules import MAX_UNITS, available_courses, resolve_selection, total_units
from ...services.tracks import student_courses
from . import student_bp
from .views import (
    _chart_id,
    _redirect_to_choose_chart,
    _redirect_to_choose_major,
    _safe_next,
    _student_rule_context,
    student_required,
)


@student_bp.context_processor
def _phase_and_welcome():
    """Phase for the menu; the welcome window until this student code closes it once."""
    code = session.get("student_code")
    student = db.session.get(Student, code) if code else None
    welcome = None
    if student is not None and student.welcomed_at is None:
        query = db.session.query(db.func.max(Chart.updated_at))
        if student.chart_id is not None:
            query = query.filter(Chart.id == student.chart_id)
        welcome = {"updated_at": query.scalar()}
    return {
        "reg_phase": current_phase(),
        "main_registration_open": main_registration_open(),
        "welcome": welcome,
    }


@student_bp.post("/welcome")
@student_required
def close_welcome():
    student = db.session.get(Student, session["student_code"])
    if student.welcomed_at is None:
        student.welcomed_at = datetime.utcnow()
        db.session.commit()
    return redirect(_safe_next(request.form.get("next")) or url_for("student.home"))


def _by_term(course):
    return (course.term_number is None, course.term_number or 0,
            TYPE_ORDER.index(course.course_type) if course.course_type in TYPE_ORDER else 99,
            course.name)


def _running_courses_from_last_plan(student_code, chart_id):
    """Courses of the last weekly plan: a first guess for what is being taken now."""
    draft = (
        DraftPlan.query.filter_by(student_code=student_code)
        .order_by(DraftPlan.updated_at.desc(), DraftPlan.id.desc())
        .first()
    )
    data = draft.plan_data if draft and isinstance(draft.plan_data, dict) else {}
    ids = [item for item in data.get("offering_ids", []) if isinstance(item, int)]
    if not ids:
        return set()
    query = db.session.query(Offering.course_code).filter(
        Offering.chart_id == chart_id, Offering.id.in_(ids))
    return {code for (code,) in query}


@student_bp.route("/preliminary", methods=("GET", "POST"))
@student_required
@limiter.limit("60 per minute", methods=("POST",))
def preliminary():
    student = db.session.get(Student, session["student_code"])
    # Preliminary registration is always open; only main registration
    # (the planner) can be closed by the admin.
    if needs_setup(student):
        return _redirect_to_choose_major()
    chart_id = _chart_id(student)
    if chart_id is None:
        return _redirect_to_choose_chart()

    courses = student_courses(student, chart_id)
    by_code = {course.code: course for course in courses}
    dependencies = Dependency.query.filter_by(chart_id=chart_id).all()
    context = _student_rule_context(student)
    passed = context["passed"]
    plan = current_plan(student.student_code)

    if request.method == "POST":
        running = set(request.form.getlist("current"))
        chosen = list(dict.fromkeys(request.form.getlist("course")))
    elif plan is not None:
        running, chosen = set(plan.current_codes), list(plan.course_codes)
    else:
        running = _running_courses_from_last_plan(student.student_code, chart_id)
        chosen = []
    running = {code for code in running if code in by_code and code not in passed}

    # courses being taken this term count as passed for next term's prerequisites
    passed_next = passed | running
    units = context["passed_units"]
    if units is not None:
        units += sum(by_code[code].total_units for code in running)
    term = context["current_term"]
    availability = available_courses(
        courses,
        dependencies,
        passed_next,
        conditions=context["conditions"],
        passed_units=units,
        current_term=term + 1 if term else None,
        alternatives=context["alternatives"],
    )
    eligible = sorted(availability.courses, key=_by_term)
    eligible_codes = {course.code for course in eligible}
    unavailable = sorted(
        (
            (course, "این ترم در حال گذراندن آن هستید."
             if course.code in running else availability.reasons[course.code])
            for course in courses
            if course.code not in passed
            and (course.code in running or course.code in availability.reasons)
        ),
        key=lambda item: _by_term(item[0]),
    )
    selected = [code for code in chosen if code in eligible_codes]
    alt_group_of = {code: group for group, code in context["alternatives"]}

    if request.method == "POST":
        dropped = len(chosen) - len(selected)
        used_groups, unique = set(), []
        for code in selected:
            group = alt_group_of.get(code)
            if group and group in used_groups:
                flash(f"«{by_code[code].name}» جایگزین درس دیگری در فهرست است و حذف شد.", "warning")
                continue
            used_groups.add(group)
            unique.append(code)
        names = {code: course.name for code, course in by_code.items()}
        kept, messages = resolve_selection(
            [by_code[code] for code in unique], dependencies, passed_next, names)
        for message in messages:
            flash(message, "warning")
        selected = [course.code for course in kept]
        if total_units(kept) > MAX_UNITS:
            flash(f"جمع واحدها از سقف {MAX_UNITS} بیشتر است؛ چند درس را بردارید. ذخیره نشد.", "danger")
        else:
            row = db.session.get(PreliminaryPlan, student.student_code)
            if row is None:
                row = PreliminaryPlan(student_code=student.student_code)
                db.session.add(row)
            row.cycle = current_cycle()
            row.course_codes = selected
            row.current_codes = sorted(running)
            row.updated_at = datetime.utcnow()
            db.session.commit()
            flash("فهرست ثبت‌نام مقدماتی ذخیره شد. ثبت نهایی را در گلستان انجام دهید.", "success")
            if dropped:
                flash(f"{dropped} درس دیگر قابل اخذ نبود و از فهرست برداشته شد.", "warning")
            return redirect(url_for("student.preliminary"))

    term_groups = {}
    for course in eligible:
        term_groups.setdefault(course.term_number, []).append(course)
    return render_template(
        "student/preliminary.html",
        term_groups=term_groups,
        unavailable=unavailable,
        notes=availability.notes,
        selected=set(selected),
        running=running,
        running_choices=sorted((c for c in courses if c.code not in passed), key=_by_term),
        alt_group_of=alt_group_of,
        unit_limit=MAX_UNITS,
        unit_count=sum(by_code[code].total_units for code in selected),
        saved_at=plan.updated_at if plan else None,
    )
