"""Several weekly plans per student, and the automatic plan generator.

The *active* plan is the most recently updated one; the planner, the print page and
autosave work on it.
"""

from datetime import datetime

from flask import flash, redirect, render_template, request, session, url_for

from ...extensions import db, limiter
from ...models import Dependency, DraftPlan, Offering, Student
from ...services.generator import PRIORITIES, blocking_courses, fits_time, generate
from ...services.majors import gender_allows, needs_setup
from ...services.registration import current_plan, main_registration_open
from ...services.rules import (
    MAX_UNITS, alternative_warnings, available_courses, resolve_selection, total_units,
)
from ...services.scheduler import TIMELINE_DAYS, build_timeline
from ...services.tracks import student_courses
from . import student_bp
from .views import (
    _chart_id,
    _planner_offering_data,
    _redirect_to_choose_chart,
    _redirect_to_choose_major,
    _student_rule_context,
    student_required,
)

MAX_PLANS = 5
TIME_LIMITS = {"earliest": (("", "فرقی ندارد"), ("600", "از ۱۰ به بعد"), ("720", "از ۱۲ به بعد")),
               "latest": (("", "فرقی ندارد"), ("840", "تا ۱۴"), ("960", "تا ۱۶"), ("1080", "تا ۱۸"))}


def _plans(student_code):
    return DraftPlan.query.filter_by(student_code=student_code).order_by(DraftPlan.id).all()


def _active(plans):
    return max(plans, key=lambda p: (p.updated_at, p.id)) if plans else None


def _new_name(plans):
    used = {plan.name for plan in plans}
    return next(f"برنامه {n}" for n in range(1, MAX_PLANS + 3) if f"برنامه {n}" not in used)


@student_bp.context_processor
def _plan_tabs():
    if request.endpoint != "student.planner" or not session.get("student_code"):
        return {}
    plans = _plans(session["student_code"])
    active = _active(plans)
    return {"plan_tabs": plans, "active_plan_id": active.id if active else None,
            "max_plans": MAX_PLANS}


@student_bp.post("/plans")
@student_required
@limiter.limit("30 per minute")
def manage_plans():
    code = session["student_code"]
    plans = _plans(code)
    by_id = {str(plan.id): plan for plan in plans}
    action = request.form.get("action", "")
    target = by_id.get(request.form.get("plan_id", "")) or _active(plans)
    if action in ("new", "copy"):
        # a student without any saved plan is looking at an empty first one
        if not plans:
            db.session.add(DraftPlan(student_code=code, name="برنامه 1", plan_data={},
                                     updated_at=datetime(2000, 1, 1)))
            db.session.flush()
            plans = _plans(code)
        if len(plans) >= MAX_PLANS:
            flash(f"حداکثر {MAX_PLANS} برنامه می‌توان داشت؛ یکی را حذف کنید.", "warning")
        else:
            data = dict(target.plan_data) if action == "copy" and target else {}
            db.session.add(DraftPlan(student_code=code, name=_new_name(plans), plan_data=data,
                                     updated_at=datetime.utcnow()))
    elif action == "open" and target:
        target.updated_at = datetime.utcnow()
    elif action == "rename" and target:
        name = " ".join((request.form.get("name") or "").split())[:60]
        if name:
            target.name = name
            target.updated_at = datetime.utcnow()
    elif action == "delete" and target:
        db.session.delete(target)
    db.session.commit()
    return redirect(url_for("student.planner"))


def _groups_for(student, chart_id):
    """Eligible courses that have a group for this student: code → offering dicts."""
    courses = {course.code: course for course in student_courses(student, chart_id)}
    dependencies = Dependency.query.filter_by(chart_id=chart_id).all()
    context = _student_rule_context(student)
    # next-term rules, as in the planner: current courses count as passed
    available = available_courses(
        courses.values(), dependencies, context["passed_next"],
        conditions=context["conditions"], passed_units=context["passed_units_next"],
        current_term=context["next_term"], alternatives=context["alternatives"])
    eligible = {course.code for course in available.courses}
    groups = {}
    query = Offering.query.filter(
        Offering.chart_id == chart_id, Offering.course_code.in_(eligible or {"__none__"})
    ).order_by(Offering.course_code, Offering.group_number)
    for offering in query:
        if gender_allows(offering.gender, student.gender):
            groups.setdefault(offering.course_code, []).append(
                _planner_offering_data(offering, courses[offering.course_code]))
    return courses, groups, dependencies, context


def _check_courses(codes, courses, dependencies, context):
    """Same rules as the planner: co-requisites, substitutes, unit ceiling."""
    names = {code: course.name for code, course in courses.items()}
    kept, errors = resolve_selection(
        [courses[code] for code in codes], dependencies, context["satisfied_next"], names)
    errors = list(errors) + alternative_warnings(codes, context["alternatives"], names)
    if total_units(kept) > MAX_UNITS:
        errors.append(f"جمع واحدها از سقف {MAX_UNITS} بیشتر است.")
    return errors


def _default_courses(student_code, groups):
    active = _active(_plans(student_code))
    ids = set(active.plan_data.get("offering_ids", [])) if active and isinstance(active.plan_data, dict) else set()
    codes = [code for code, items in groups.items() if any(o["id"] in ids for o in items)]
    if not codes:
        preliminary = current_plan(student_code)
        codes = [code for code in (preliminary.course_codes if preliminary else []) if code in groups]
    return codes


def _gate(student):
    if needs_setup(student):
        return _redirect_to_choose_major()
    if not main_registration_open():
        flash("ثبت‌نام اصلی الان باز نیست.", "warning")
        return redirect(url_for("student.preliminary"))
    if _chart_id(student) is None:
        return _redirect_to_choose_chart()
    return None


@student_bp.route("/planner/generate", methods=("GET", "POST"))
@student_required
@limiter.limit("20 per minute", methods=("POST",))
def generate_plans():
    student = db.session.get(Student, session["student_code"])
    blocked = _gate(student)
    if blocked:
        return blocked
    courses, groups, dependencies, context = _groups_for(student, _chart_id(student))
    form = request.form
    errors, results, blockers, complete = [], None, [], True
    preferred = {code: form.get(f"preferred_{code}") for code in groups if form.get(f"preferred_{code}")}
    free_days = [day for day in form.getlist("free_days") if day in TIMELINE_DAYS]
    priority = form.get("priority") if form.get("priority") in PRIORITIES else "days"
    limits = {key: int(form[key]) if form.get(key) in dict(options) and form.get(key) else None
              for key, options in TIME_LIMITS.items()}

    if request.method == "POST":
        chosen = [code for code in dict.fromkeys(form.getlist("course")) if code in groups]
        if not chosen:
            errors.append("دست‌کم یک درس را انتخاب کنید.")
        else:
            errors = _check_courses(chosen, courses, dependencies, context)
        if not errors:
            filtered = {
                code: [o for o in groups[code]
                       if fits_time(o, free_days, limits["earliest"], limits["latest"])]
                for code in chosen}
            empty = [courses[code].name for code, items in filtered.items() if not items]
            if empty:
                errors.append("با محدودیت روز و ساعت، هیچ گروهی نمی‌ماند برای: " + "، ".join(empty))
            else:
                results, complete = generate(filtered, preferred, priority)
                results = [(info, plan, build_timeline(plan)) for info, plan in results]
                if not results and complete:
                    blockers = [courses[code].name for code in blocking_courses(filtered)]
    else:
        chosen = _default_courses(student.student_code, groups)

    return render_template(
        "student/generate.html",
        courses=courses,
        groups=dict(sorted(groups.items(), key=lambda kv: (
            courses[kv[0]].term_number or 99, courses[kv[0]].name))),
        chosen=set(chosen), preferred=preferred, free_days=free_days, priority=priority,
        time_limits=TIME_LIMITS, form=form, days=TIMELINE_DAYS,
        errors=errors, results=results, blockers=blockers, complete=complete,
        unit_limit=MAX_UNITS,
    )


@student_bp.post("/planner/generate/save")
@student_required
@limiter.limit("30 per minute")
def save_generated():
    student = db.session.get(Student, session["student_code"])
    blocked = _gate(student)
    if blocked:
        return blocked
    courses, groups, dependencies, context = _groups_for(student, _chart_id(student))
    offerings = {o["id"]: o for items in groups.values() for o in items}
    ids = [int(v) for v in request.form.getlist("offering") if v.isdecimal() and int(v) in offerings]
    codes = [offerings[i]["course_code"] for i in ids]
    plans = _plans(student.student_code)
    if not ids or len(set(codes)) != len(codes) or _check_courses(codes, courses, dependencies, context):
        flash("این پیشنهاد دیگر معتبر نیست؛ دوباره تولید کنید.", "warning")
        return redirect(url_for("student.generate_plans"))
    if len(plans) >= MAX_PLANS:
        flash(f"حداکثر {MAX_PLANS} برنامه می‌توان داشت؛ اول یکی را حذف کنید.", "warning")
        return redirect(url_for("student.planner"))
    name = _new_name(plans)
    db.session.add(DraftPlan(student_code=student.student_code, name=name,
                             plan_data={"offering_ids": ids, "preferred_instructors": {}},
                             updated_at=datetime.utcnow()))
    db.session.commit()
    flash(f"پیشنهاد با نام «{name}» ذخیره شد؛ می‌توانید آن را دستی تغییر دهید.", "success")
    return redirect(url_for("student.planner"))
