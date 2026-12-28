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
    passed = context["passed"]          # equivalents already expanded into this
    # What may be taken *this* term: not passed, not replaced by a passed
    # equivalent/substitute, prerequisites already passed, and mandatory
    # entry conditions (minimum term / units) met at the student's
    # current term -- not next term's.
    current_availability = available_courses(
        courses,
        dependencies,
        passed,
        conditions=context["conditions"],
        passed_units=context["passed_units"],
        current_term=context["current_term"],
        alternatives=context["alternatives"],
    )
    current_eligible_codes = {course.code for course in current_availability.courses}
    plan = current_plan(student.student_code)
    # A saved plan means the current-courses question is already answered
    # (possibly with "none"); until then only that first step is shown and
    # the eligible list stays hidden.
    current_confirmed = plan is not None
    action = request.form.get("action", "") if request.method == "POST" else ""
    editing_current = current_confirmed and request.args.get("edit_current") == "1"

    guessed = set()
    if request.method == "POST" and action == "save_current":
        running = set(request.form.getlist("current"))
        chosen = list(plan.course_codes) if plan else []
    elif request.method == "POST" and action == "save_list":
        if not current_confirmed:
            flash("اول درس‌هایی را که این ترم می‌گذرانید مشخص و ذخیره کنید.", "warning")
            return redirect(url_for("student.preliminary"))
        running = set(plan.current_codes)
        chosen = list(dict.fromkeys(request.form.getlist("course")))
    elif request.method == "POST":
        # Legacy combined form (current + course in one submit).
        running = set(request.form.getlist("current"))
        chosen = list(dict.fromkeys(request.form.getlist("course")))
    elif plan is not None:
        running, chosen = set(plan.current_codes), list(plan.course_codes)
    else:
        guessed = _running_courses_from_last_plan(student.student_code, chart_id)
        running, chosen = guessed, []
    rejected_current = [
        code for code in dict.fromkeys(running)
        if code in by_code and code not in current_eligible_codes
    ]
    running = {code for code in running if code in current_eligible_codes}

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

    def reason_for(code):
        if code in running:
            return "این ترم در حال گذراندن آن هستید."
        if code in passed:
            return "این درس را قبلاً گذرانده‌اید."
        return availability.reasons.get(code, "دیگر قابل اخذ نیست.")

    # Previously saved picks that are no longer eligible stay in the list,
    # visibly marked, until the student removes them -- never silently dropped.
    previously_saved = list(plan.course_codes) if plan else []
    marked_codes = [
        code for code in dict.fromkeys(chosen)
        if code in by_code and code not in eligible_codes and code in previously_saved
    ]
    selected = [code for code in chosen if code in eligible_codes]
    alt_group_of = {code: group for group, code in context["alternatives"]}

    def save_row(course_codes):
        row = db.session.get(PreliminaryPlan, student.student_code)
        if row is None:
            row = PreliminaryPlan(student_code=student.student_code)
            db.session.add(row)
        row.cycle = current_cycle()
        row.course_codes = course_codes
        row.current_codes = sorted(running)
        row.updated_at = datetime.utcnow()
        db.session.commit()

    if request.method == "POST" and action == "save_current":
        # Keep the saved list as it was (a stale-cycle row starts empty).
        save_row(previously_saved)
        flash("درس‌های در حال گذراندن ذخیره شد.", "success")
        if rejected_current:
            names = "، ".join(by_code[code].name for code in rejected_current)
            flash(
                f"این درس‌ها در فهرست در حال گذراندن ذخیره نشدند، چون گذرانده یا معادلشان "
                f"گذرانده شده، یا پیش‌نیاز و حداقل ترمشان رعایت نشده است: {names}.",
                "warning",
            )
        if marked_codes:
            names = "، ".join(by_code[code].name for code in marked_codes)
            flash(
                f"هشدار: با این تغییر، این درس‌ها دیگر قابل اخذ نیستند و در فهرست "
                f"علامت زده شدند: {names}. برای حذف، تیکشان را بردارید و فهرست را ذخیره کنید.",
                "warning",
            )
        return redirect(url_for("student.preliminary"))

    if request.method == "POST":
        dropped = [code for code in chosen
                   if code not in eligible_codes and code not in marked_codes]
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
            save_row(selected + marked_codes)
            flash("فهرست ثبت‌نام مقدماتی ذخیره شد. ثبت نهایی را در گلستان انجام دهید.", "success")
            if marked_codes:
                marked_names = "، ".join(by_code[code].name for code in marked_codes)
                flash(
                    f"هشدار: این درس‌ها دیگر قابل اخذ نیستند و علامت‌زده در فهرست ماندند: "
                    f"{marked_names}.",
                    "warning",
                )
            if dropped:
                flash(f"{len(dropped)} درس دیگر قابل اخذ نبود و از فهرست برداشته شد.", "warning")
            return redirect(url_for("student.preliminary"))

    term_groups = {}
    for course in eligible:
        term_groups.setdefault(course.term_number, []).append(course)
    running_choices = sorted(current_availability.courses, key=_by_term)
    running_term_groups = {}
    for course in running_choices:
        running_term_groups.setdefault(course.term_number, []).append(course)
    marked = [(by_code[code], reason_for(code)) for code in marked_codes]
    marked_set = set(marked_codes)
    unavailable = sorted(
        (
            (course, reason_for(course.code))
            for course in courses
            if course.code not in passed
            and course.code not in marked_set
            and (course.code in running or course.code in availability.reasons)
        ),
        key=lambda item: _by_term(item[0]),
    )
    running_courses = sorted((by_code[code] for code in running), key=_by_term)
    return render_template(
        "student/preliminary.html",
        current_confirmed=current_confirmed,
        editing_current=editing_current,
        running_guessed=bool(guessed & running),
        term_groups=term_groups,
        unavailable=unavailable,
        marked=marked,
        notes=availability.notes,
        selected=set(selected),
        running=running,
        running_courses=running_courses,
        running_units=sum(course.total_units for course in running_courses),
        running_term_groups=running_term_groups,
        alt_group_of=alt_group_of,
        unit_limit=MAX_UNITS,
        unit_count=sum(by_code[code].total_units for code in selected),
        saved_at=plan.updated_at if plan else None,
    )
