import secrets
import unicodedata
from datetime import datetime, timedelta, timezone
import re
from urllib.parse import urlparse
from functools import wraps

import jdatetime
from flask import (
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from ...extensions import db, limiter
from ...models import (
    Course,
    Chart,
    Major,
    CourseAlternative,
    CourseCondition,
    CourseEquivalent,
    Dependency,
    DraftPlan,
    Offering,
    PassedCourse,
    PreliminaryPlan,
    Student,
)
from ...services.charts import (
    autosave_seconds,
    detect_chart,
    elective_required,
    guest_mode_enabled,
    student_chart,
)
from ...services.course_types import TYPE_ORDER, course_type_info
from ...services.guest_cleanup import purge_stale_guests
from ...services.registration import current_plan, main_registration_open
from ...services.tracks import chart_tracks, spec_requirement, student_courses, student_track
from ...services.majors import (
    GENDERS,
    all_majors,
    apply_major,
    gender_allows,
    needs_major_choice,
    needs_setup,
    offering_gender,
    student_major,
)
from ...services.progress import degree_progress
from ...services.rules import (
    alternative_satisfied,
    alternative_warnings,
    available_courses,
    expand_passed,
    MAX_UNITS,
    resolve_selection,
    total_units,
)
from ...services.scheduler import (
    build_timeline,
    display_day,
    display_parity,
    find_conflicts,
)
from . import student_bp


_STUDENT_CODE_PATTERN = re.compile(r"^[0-9]{8}$")
_WEEK_DAYS = ("شنبه", "یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه")
_DIGIT_TRANSLATION = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"
)


def student_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("student_code"):
            # remember where they wanted to go (only for plain page views)
            target = request.full_path.rstrip("?") if request.method == "GET" else None
            return redirect(url_for("student.login", next=target) if target else url_for("student.login"))
        # Keep the login across browser restarts (students and guests
        # alike); this also upgrades sessions created before permanent
        # cookies existed.
        session.permanent = True
        if session.get("guest"):
            # Mark the guest as active (at most once a day) so the stale
            # guest cleanup only removes accounts nobody uses any more.
            guest = db.session.get(Student, session["student_code"])
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            if guest is not None and guest.is_guest and (
                guest.last_seen_at is None
                or guest.last_seen_at < now - timedelta(days=1)
            ):
                guest.last_seen_at = now
                db.session.commit()
        return view(*args, **kwargs)

    return wrapped


def _safe_next(value):
    """A same-site path from ``?next=``; anything else is ignored (open-redirect guard)."""
    if not value or not value.startswith("/") or value.startswith("//") or "\\" in value:
        return None
    parsed = urlparse(value)
    if parsed.scheme or parsed.netloc or parsed.path.startswith(("/login", "/logout", "/guest")):
        return None
    return value


@student_bp.get("/")
def index():
    """The address people type: logged-in visitors go home, everyone else to the login."""
    if session.get("student_code"):
        return redirect(url_for("student.home"))
    return redirect(url_for("student.login"))


@student_bp.route("/login", methods=("GET", "POST"))
@limiter.limit("5 per minute", methods=("POST",))
@limiter.limit("100 per day", methods=("POST",))
def login():
    if request.method == "GET" and session.get("student_code"):
        return redirect(url_for("student.home"))
    if request.method == "POST":
        student_code = _normalize_student_code(request.form.get("student_code", ""))
        if student_code is None:
            flash("کد دانشجویی باید دقیقاً ۸ رقم باشد.", "danger")
        else:
            session.clear()
            session.permanent = True     # survive closing the browser (30 days)
            session["student_code"] = student_code
            student = db.session.get(Student, student_code)
            if student is None:
                student = Student(student_code=student_code)
                db.session.add(student)
            student.last_seen_at = datetime.now(timezone.utc).replace(tzinfo=None)
            if student.major_id is None and Major.query.count() == 1:
                apply_major(student, Major.query.first(), reset=False)
            elif student.chart_id is None:
                # the first three digits name the entry year, e.g. 403......;
                # with several majors this waits until the major is chosen
                chart = detect_chart(student_code, student.major_id)
                if chart is not None and (student.major_id is not None or Major.query.count() == 0):
                    student.chart_id = chart.id
            db.session.commit()
            return redirect(_safe_next(request.args.get("next")) or url_for("student.home"))

    return render_template("student/login.html", guest_mode=guest_mode_enabled())


@student_bp.post("/guest")
@limiter.limit("10 per minute")
def guest_login():
    """Anonymous account without a student code (admin can switch it off).

    The data stays until the guest logs out (which deletes it), the
    browser cookie is lost, or the account is inactive past the
    GUEST_INACTIVE_DAYS threshold (90 days by default).
    """
    if not guest_mode_enabled():
        flash("ورود مهمان فعال نیست.", "danger")
        return redirect(url_for("student.login"))
    # A new guest arriving is a cheap moment to drop long-inactive ones,
    # so the cleanup also happens on a server that rarely restarts.
    try:
        purge_stale_guests()
    except Exception:
        db.session.rollback()
        current_app.logger.warning("Stale guest cleanup failed.", exc_info=True)
    code = "guest-" + secrets.token_hex(8)
    db.session.add(
        Student(
            student_code=code,
            is_guest=True,
            last_seen_at=datetime.now(timezone.utc).replace(tzinfo=None),
        )
    )
    db.session.commit()
    session.clear()
    session.permanent = True     # same 30-day cookie as a student login
    session["student_code"] = code
    session["guest"] = True
    flash("به‌عنوان مهمان وارد شدید.", "info")
    guest = db.session.get(Student, code)
    if needs_setup(guest):
        return redirect(url_for("student.home"))
    return redirect(url_for("student.profile"))


@student_bp.get("/home")
@student_required
def home():
    student = db.session.get(Student, session["student_code"])
    if needs_setup(student):
        # first visit: the whole page is the question "major and gender?"
        return render_template(
            "student/choose_major.html",
            majors=all_majors(),
            need_major=needs_major_choice(student),
            student=student,
        )
    student_code = student.student_code
    passed_count = PassedCourse.query.filter_by(student_code=student_code).count()
    context = _student_rule_context(student)
    chart_id = context["chart_id"]
    chart = student_chart(student)
    all_courses = student_courses(student, chart_id)
    tracks = chart_tracks(chart_id)
    track = student_track(student, chart_id)
    progress = degree_progress(
        all_courses,
        context["passed"],
        context["alternatives"],
        _elective_units(chart),
        spec_requirement(track),
    )
    remaining_rows = [
        {
            "name": item["name"],
            "type": category["type"],
            "units": item["units"],
            "term": item["term"],
        }
        for category in progress["categories"]
        for item in category["remaining"]
    ]
    remaining_rows.sort(
        key=lambda row: (
            row["term"] is None,
            row["term"] or 0,
            TYPE_ORDER.index(row["type"]) if row["type"] in TYPE_ORDER else 99,
            row["name"],
        )
    )
    return render_template(
        "student/home.html",
        remaining_rows=remaining_rows,
        remaining_units=sum(row["units"] for row in remaining_rows),
        student=student,
        passed_count=passed_count,
        passed_units=context["passed_units"],
        has_catalog=bool(all_courses),
        chart=student_chart(student),
        major=student_major(student),
        majors=all_majors(),
        genders=GENDERS,
        tracks=tracks,
        track=track,
        progress=progress,
        skill_units=progress["skill_passed_units"],
    )


@student_bp.get("/profile")
@student_required
def profile():
    student = db.session.get(Student, session["student_code"])
    if needs_setup(student):
        return _redirect_to_choose_major()
    return _render_profile()


def _render_profile():
    student = db.session.get(Student, session["student_code"])
    chart = student_chart(student)
    courses = sorted(
        student_courses(student, chart.id if chart else None),
        key=lambda item: (item.term_number is None, item.term_number or 0, item.name),
    )
    track = student_track(student, chart.id if chart else None)
    grouped_courses = {}
    for course in courses:
        grouped_courses.setdefault(course.term_number, []).append(course)
    type_groups = {}
    for type_name in TYPE_ORDER:
        members = [course for course in courses if course.course_type == type_name]
        if members:
            type_groups[type_name] = sorted(
                members, key=lambda item: (item.term_number is None, item.term_number, item.name)
            )
    others = [course for course in courses if course.course_type not in TYPE_ORDER]
    if others:
        type_groups["نامشخص"] = others
    passed_codes = {
        row.course_code
        for row in PassedCourse.query.filter_by(student_code=session["student_code"])
    }
    context = _student_rule_context(student)
    required = degree_progress(
        courses,
        set(),
        context["alternatives"],
        _elective_units(chart),
        spec_requirement(track),
    )
    side_totals = {item["type"]: item["required_units"] for item in required["categories"]}
    side_totals["اختیاری"] = required["elective"]["required_units"]
    if required["spec"]:
        side_totals["تخصصی-انتخابی"] = required["spec"]["required_units"]
        side_totals["spec_course_units"] = required["spec"]["course_units"]
        side_totals["spec_lab_units"] = required["spec"]["lab_units"]
    side_totals["total"] = required["required_total"]
    return render_template(
        "student/profile.html",
        side_totals=side_totals,
        alt_group_of={code: group for group, code in context["alternatives"]},
        student=student,
        chart=chart,
        charts=_charts_of_student_major(student),
        major=student_major(student),
        tracks=chart_tracks(chart.id if chart else None),
        track=track,
        auto_chart=detect_chart(student.student_code, student.major_id),
        grouped_courses=grouped_courses,
        type_groups=type_groups,
        passed_codes=passed_codes,
    )


@student_bp.route("/planner", methods=("GET", "POST"))
@student_required
def planner():
    student_code = session["student_code"]
    student = db.session.get(Student, student_code)
    if needs_setup(student):
        return _redirect_to_choose_major()
    if not main_registration_open():
        flash("ثبت‌نام اصلی الان باز نیست؛ ثبت‌نام مقدماتی همیشه باز است.", "warning")
        return redirect(url_for("student.preliminary"))
    chart_id = _chart_id(student)
    if chart_id is None:
        return _redirect_to_choose_chart()
    all_courses = sorted(student_courses(student, chart_id), key=lambda item: item.name)
    dependencies = Dependency.query.filter_by(chart_id=chart_id).all()
    context = _student_rule_context(student)
    # The planner plans next term: courses being taken this term (saved in
    # preliminary registration) count as passed, exactly as there.
    passed_codes = context["passed"]
    availability = available_courses(
        all_courses,
        dependencies,
        context["passed_next"],
        conditions=context["conditions"],
        passed_units=context["passed_units_next"],
        current_term=context["next_term"],
        alternatives=context["alternatives"],
    )
    eligible_by_code = {course.code: course for course in availability.courses}
    unavailable = sorted(
        (
            (course, "این ترم در حال گذراندن آن هستید."
             if course.code in context["current_codes"]
             else availability.reasons[course.code])
            for course in all_courses
            if course.code in availability.reasons and course.code not in passed_codes
        ),
        key=lambda item: (
            item[0].term_number is None,
            item[0].term_number or 0,
            item[0].name,
        ),
    )
    draft = (
        DraftPlan.query.filter_by(student_code=student_code)
        .order_by(DraftPlan.updated_at.desc(), DraftPlan.id.desc())
        .first()
    )
    plan_id = (request.form.get("plan_id") or "") if request.method == "POST" else ""
    if plan_id:
        # save into the plan this page was showing, even if another tab switched plans
        draft = DraftPlan.query.filter_by(
            id=int(plan_id) if plan_id.isdecimal() else 0, student_code=student_code).first()
        if draft is None:
            abort(409)
    saved_data = draft.plan_data if draft and isinstance(draft.plan_data, dict) else {}
    saved_ids = {
        item
        for item in saved_data.get("offering_ids", [])
        if isinstance(item, int) and not isinstance(item, bool)
    }
    offerings = Offering.query.filter(
        Offering.chart_id == chart_id,
        Offering.course_code.in_(eligible_by_code or {"__none__"}),
    ).order_by(Offering.course_code, Offering.group_number).all()
    # groups meant for the other gender are hidden; one the student already chose stays
    # visible (with a warning) so nothing is dropped behind their back
    offerings = [
        offering
        for offering in offerings
        if gender_allows(offering.gender, student.gender) or offering.id in saved_ids
    ]
    courses_by_code = {course.code: course for course in all_courses}
    offering_data = {
        offering.id: _planner_offering_data(
            offering, courses_by_code[offering.course_code]
        )
        for offering in offerings
    }
    offerings_by_course = {}
    instructors_by_course = {}
    for item in offering_data.values():
        offerings_by_course.setdefault(item["course_code"], []).append(item)
        instructors_by_course.setdefault(item["course_code"], set()).add(
            item["instructor"]
        )
    # eligible courses with no group this term are listed at the end
    unoffered = sorted(
        (
            course
            for course in availability.courses
            if course.code not in offerings_by_course
        ),
        key=lambda course: (
            course.term_number is None,
            course.term_number or 0,
            course.name,
        ),
    )

    selected_ids = _valid_saved_offering_ids(
        saved_data.get("offering_ids", []), offering_data
    )
    preferred_instructors = _valid_saved_preferences(
        saved_data.get("preferred_instructors", {}),
        instructors_by_course,
    )
    if request.method == "GET":
        for offering_id in selected_ids:
            item = offering_data[offering_id]
            if not gender_allows(item["gender"], student.gender):
                flash(
                    f"گروه {item['group_number']} درس «{item['course_name']}» مخصوص "
                    f"{'آقایان' if item['gender'] == 'مرد' else 'بانوان'} است و با جنسیت ثبت‌شدهٔ شما "
                    "نمی‌خواند؛ گروه دیگری انتخاب کنید یا آن را حذف کنید.",
                    "warning",
                )

    if request.method == "POST":
        selection, preferences = _read_planner_submission(
            request.form,
            offerings_by_course,
            instructors_by_course,
        )
        wants_json = request.headers.get("X-Requested-With") == "fetch"
        if selection is None and wants_json:
            return jsonify(ok=False, error="انتخاب گروه یا استاد ترجیحی معتبر نیست."), 400
        if selection is None:
            flash("انتخاب گروه یا استاد ترجیحی معتبر نیست؛ برنامه ذخیره نشد.", "danger")
            return _render_planner(
                offerings_by_course,
                offering_data,
                selected_ids,
                preferred_instructors,
                student,
                "student/planner.html",
                unavailable,
                unoffered,
                status=400,
            )

        selected_courses = [
            courses_by_code[offering_data[offering_id]["course_code"]]
            for offering_id in selection
        ]
        resolved_courses, selection_messages = resolve_selection(
            selected_courses,
            dependencies,
            context["satisfied_next"],
            {course.code: course.name for course in all_courses},
        )
        resolved_codes = {course.code for course in resolved_courses}
        selection_messages = list(selection_messages) + alternative_warnings(
            resolved_codes,
            context["alternatives"],
            {course.code: course.name for course in all_courses},
        )
        selection = [
            offering_id
            for offering_id in selection
            if offering_data[offering_id]["course_code"] in resolved_codes
        ]
        if draft is None:
            draft = DraftPlan(student_code=student_code, name="برنامه 1")
            db.session.add(draft)
        draft.plan_data = {
            "offering_ids": selection,
            "preferred_instructors": preferences,
        }
        db.session.commit()
        selected_ids = selection
        preferred_instructors = preferences
        if wants_json:                       # silent autosave from planner.js
            return jsonify(ok=True, saved=len(selection), messages=list(selection_messages))
        for message in selection_messages:
            flash(message, "warning")
        if request.form.get("after") == "print":
            return redirect(url_for("student.planner_print"))
        flash("برنامه ذخیره شد.", "success")

    return _render_planner(
        offerings_by_course,
        offering_data,
        selected_ids,
        preferred_instructors,
        student,
        "student/planner.html",
        unavailable,
        unoffered,
    )


@student_bp.get("/planner/print")
@student_required
def planner_print():
    student_code = session["student_code"]
    draft = (
        DraftPlan.query.filter_by(student_code=student_code)
        .order_by(DraftPlan.updated_at.desc(), DraftPlan.id.desc())
        .first()
    )
    saved_data = draft.plan_data if draft and isinstance(draft.plan_data, dict) else {}
    student = db.session.get(Student, student_code)
    offering_data = _load_student_offerings(saved_data.get("offering_ids", []), student)
    selected_ids = _valid_saved_offering_ids(
        saved_data.get("offering_ids", []), offering_data
    )
    selected = [offering_data[offering_id] for offering_id in selected_ids]
    exams = []
    for item in selected:
        for exam in item["exams"]:
            exams.append(
                {
                    "course_name": item["course_name"],
                    "group_number": item["group_number"],
                    "date": exam["date"],
                    "date_fa": exam["date_fa"],
                    "weekday_fa": exam["weekday_fa"],
                    "start_time": exam["start_time"],
                    "end_time": exam["end_time"],
                    "exam_type": exam.get("exam_type"),
                }
            )
    exams.sort(key=lambda exam: (exam["date"], exam["start_time"]))
    conflicts = find_conflicts(selected)
    clashing_exams = {
        (name, group, conflict["date"])
        for conflict in conflicts
        if conflict["kind"] == "exam"
        for name, group in (
            (conflict["course_a"], conflict["group_a"]),
            (conflict["course_b"], conflict["group_b"]),
        )
    }
    for exam in exams:
        exam["conflict"] = (
            exam["course_name"], exam["group_number"], exam["date"]
        ) in clashing_exams
    unit_count = sum(item["total_units"] for item in selected)
    return render_template(
        "student/planner_print.html",
        timeline=build_timeline(selected),
        selected_offerings=sorted(
            selected,
            key=lambda item: (item["term_number"] is None, item["term_number"] or 0, item["course_name"]),
        ),
        exams=exams,
        conflicts=conflicts,
        unit_count=unit_count,
        unit_limit=MAX_UNITS,
        student_code=student_code,
    )


@student_bp.post("/major")
@student_required
@limiter.limit("30 per minute")
def choose_major():
    """Major and gender: asked together on the first visit, editable later from the home page."""
    student = db.session.get(Student, session["student_code"])
    raw_major = (request.form.get("major_id") or "").strip()
    raw_gender = (request.form.get("gender") or "").strip()

    major = db.session.get(Major, int(raw_major)) if raw_major.isdecimal() else None
    if raw_major and major is None:
        flash("رشتهٔ انتخاب‌شده معتبر نیست.", "danger")
        return redirect(url_for("student.home"))
    if major is None and needs_major_choice(student):
        flash("رشتهٔ خود را انتخاب کنید.", "danger")
        return redirect(url_for("student.home"))
    if raw_gender and raw_gender not in GENDERS:
        flash("جنسیت انتخاب‌شده معتبر نیست.", "danger")
        return redirect(url_for("student.home"))
    if not raw_gender and student.gender is None:
        flash("جنسیت خود را انتخاب کنید.", "danger")
        return redirect(url_for("student.home"))

    first_time = student.major_id is None or student.gender is None
    previous_major = student.major_id
    changed = False
    if major is not None:
        changed = apply_major(student, major)
    if raw_gender:
        student.gender = raw_gender
    db.session.commit()

    if changed:
        flash(
            f"رشته به «{major.title}» تغییر کرد؛ دروس گذرانده و پیش‌نویس رشتهٔ قبلی پاک شد.",
            "success",
        )
    elif first_time:
        flash("اطلاعات شما ثبت شد.", "success")
    else:
        flash("تغییرات ذخیره شد.", "success")
    if (
        previous_major != student.major_id
        and student.chart_id is None
        and Chart.query.filter_by(major_id=student.major_id).count()
    ):
        flash("چارت (ورودی) خود را در صفحهٔ اطلاعات تحصیلی انتخاب کنید.", "warning")
    return redirect(url_for("student.home"))


@student_bp.post("/track")
@student_required
@limiter.limit("30 per minute")
def choose_track():
    """Pick (or clear) the track; it decides which courses are required in the last terms."""
    student = db.session.get(Student, session["student_code"])
    chart = student_chart(student)
    back = "student.profile" if request.form.get("back") == "profile" else "student.home"
    tracks = {str(item.id): item for item in chart_tracks(chart.id if chart else None)}
    raw = (request.form.get("track_id") or "").strip()
    if raw and raw not in tracks:
        flash("گرایش انتخاب‌شده برای چارت شما معتبر نیست.", "danger")
        return redirect(url_for(back))
    student.track_id = tracks[raw].id if raw else None
    db.session.commit()
    flash(
        f"گرایش «{tracks[raw].name}» انتخاب شد؛ دروس و واحدهای باقی‌مانده بر همین اساس حساب می‌شود."
        if raw else "انتخاب گرایش برداشته شد.",
        "success",
    )
    return redirect(url_for(back))


@student_bp.post("/profile/chart")
@student_required
def choose_chart():
    student = db.session.get(Student, session["student_code"])
    raw = request.form.get("chart_id", "")
    if request.form.get("action") == "auto":
        # undo a manual choice: use the chart named by the first digits of the code
        chart = detect_chart(student.student_code, student.major_id)
        if chart is None:
            flash("برای سه رقم اول کد دانشجویی شما چارتی ثبت نشده است.", "danger")
            return redirect(url_for("student.profile"))
    else:
        chart = db.session.get(Chart, int(raw)) if raw.isdecimal() else None
    if chart is None or (
        student.major_id is not None and chart.major_id != student.major_id
    ):
        flash("چارت انتخاب‌شده معتبر نیست.", "danger")
        return redirect(url_for("student.profile"))
    if student.chart_id != chart.id:
        student.chart_id = chart.id
        student.track_id = None            # tracks belong to one chart
        # drafts belong to the previous chart's catalog
        for model in (DraftPlan, PreliminaryPlan):
            model.query.filter_by(student_code=student.student_code).delete(
                synchronize_session=False
            )
    db.session.commit()
    flash(f"چارت «{chart.title}» انتخاب شد.", "success")
    return redirect(url_for("student.profile"))


@student_bp.post("/profile")
@student_required
def save_profile():
    student = db.session.get(Student, session["student_code"])
    raw_current_term = _normalize_text(request.form.get("current_term", "")).strip()
    current_term = _parse_small_int(raw_current_term) if raw_current_term else None
    if raw_current_term and (current_term is None or not 2 <= current_term <= 8):
        flash("ترم کنونی باید عدد صحیحی بین ۲ تا ۸ باشد.", "danger")
        return redirect(url_for("student.profile"))

    course_codes = set(request.form.getlist("passed_course_codes"))
    chart_id = _chart_id(student)
    catalog_courses = student_courses(student, chart_id)
    known_codes = {
        code
        for (code,) in db.session.query(Course.code).filter(
            Course.chart_id == chart_id, Course.code.in_(course_codes)
        )
    }
    if len(known_codes) != len(course_codes):
        flash("یک یا چند کد درس انتخاب‌شده معتبر نیست.", "danger")
        return redirect(url_for("student.profile"))

    previous_context = _student_rule_context(student)
    old_catalog_units = total_units(
        course
        for course in catalog_courses
        if course.code in previous_context["passed"]
    )
    unmatched_units = max(
        0, (previous_context["passed_units"] or 0) - old_catalog_units
    )
    equivalents = [
        (item.course_code, item.equivalent_codes)
        for item in CourseEquivalent.query.filter_by(chart_id=chart_id)
    ]
    updated_passed = expand_passed(course_codes, equivalents)
    # Keep credits saved earlier that do not map to courses in the current catalog.
    student.passed_units = unmatched_units + total_units(
        course
        for course in catalog_courses
        if course.code in updated_passed
    )
    student.current_term = current_term
    student.profile_at = datetime.utcnow()
    PassedCourse.query.filter_by(student_code=student.student_code).delete(
        synchronize_session=False
    )
    db.session.add_all(
        PassedCourse(student_code=student.student_code, course_code=code)
        for code in sorted(course_codes)
    )
    db.session.commit()
    flash("اطلاعات دروس گذرانده و ترم ذخیره شد.", "success")
    _flash_next("مرحلهٔ بعد: برنامه‌ریز", "student.planner")
    return redirect(url_for("student.profile"))


@student_bp.post("/logout")
@student_required
def logout():
    if session.get("guest"):
        _delete_student_data(session["student_code"])
    session.clear()
    flash("از حساب دانشجویی خارج شدید.", "success")
    return redirect(url_for("student.login"))


def _flash_next(label, endpoint):
    """Success bar with a button to the next step (rendered by base.html)."""
    flash(f"{label}||{url_for(endpoint)}", "next")


def _elective_units(chart):
    return elective_required(chart, current_app.config["ELECTIVE_UNITS_REQUIRED"])


def _chart_id(student):
    chart = student_chart(student)
    return chart.id if chart is not None else None


def _charts_of_student_major(student):
    query = Chart.query.order_by(Chart.title)
    if student.major_id is not None:
        query = query.filter_by(major_id=student.major_id)
    return query.all()


def _redirect_to_choose_major():
    flash("ابتدا رشته و جنسیت خود را در صفحهٔ اصلی ثبت کنید.", "warning")
    return redirect(url_for("student.home"))


def _redirect_to_choose_chart():
    flash("ابتدا چارت درسی (ورودی) خود را در صفحهٔ اطلاعات تحصیلی انتخاب کنید.", "warning")
    return redirect(url_for("student.profile"))


def _delete_student_data(student_code):
    """Remove a student and everything saved for them (used for guests)."""
    for model in (PassedCourse, DraftPlan, PreliminaryPlan):
        model.query.filter_by(student_code=student_code).delete(synchronize_session=False)
    Student.query.filter_by(student_code=student_code).delete(synchronize_session=False)
    db.session.commit()



def _student_rule_context(student):
    """Passed codes (with equivalents applied) and data for entry conditions."""
    chart_id = _chart_id(student)
    raw_passed = {
        row.course_code
        for row in PassedCourse.query.filter_by(student_code=student.student_code)
    }
    equivalents = [
        (item.course_code, item.equivalent_codes)
        for item in CourseEquivalent.query.filter_by(chart_id=chart_id)
    ]
    passed = expand_passed(raw_passed, equivalents)
    units_by_code = {
        code: units
        for code, units in db.session.query(Course.code, Course.total_units).filter_by(
            chart_id=chart_id
        )
    }
    passed_units = student.passed_units
    if passed_units is None and raw_passed:
        passed_units = sum(units_by_code.get(code, 0) for code in passed)
    alternatives = [
        (item.group_name, item.course_code)
        for item in CourseAlternative.query.filter_by(chart_id=chart_id)
    ]
    # Courses being taken this term, as saved in preliminary registration.
    # For planning next term they count as passed (passed_next); progress
    # and profile pages keep using the real passed set.
    plan = current_plan(student.student_code)
    current_codes = {
        code for code in (plan.current_codes if plan else [])
        if code in units_by_code and code not in passed
    }
    passed_next = expand_passed(passed | current_codes, equivalents)
    passed_units_next = passed_units
    if passed_units_next is not None:
        passed_units_next += sum(units_by_code[code] for code in current_codes)
    return {
        "passed": passed,
        "alternatives": alternatives,
        # passed courses plus the ones replaced by a passed substitute
        "satisfied": passed | set(alternative_satisfied(passed, alternatives)),
        "current_codes": current_codes,
        "passed_next": passed_next,
        "satisfied_next": passed_next | set(alternative_satisfied(passed_next, alternatives)),
        "conditions": CourseCondition.query.filter_by(chart_id=chart_id).all(),
        "chart_id": chart_id,
        "passed_units": passed_units,
        "passed_units_next": passed_units_next,
        "current_term": student.current_term,
        "next_term": student.current_term + 1 if student.current_term else None,
    }


def _normalize_student_code(value):
    normalized = (value or "").strip().translate(_DIGIT_TRANSLATION)
    return normalized if _STUDENT_CODE_PATTERN.fullmatch(normalized) else None


def _normalize_text(value):
    return unicodedata.normalize("NFKC", value or "").translate(_DIGIT_TRANSLATION)


def _parse_small_int(value):
    try:
        number = int(_normalize_text(value or "").strip())
    except ValueError:
        return None
    return number if 0 < number <= 400 else None





_JALALI_WEEKDAYS = ("شنبه", "یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه")


def _jalali(value):
    return jdatetime.date.fromgregorian(date=value).strftime("%Y/%m/%d")


def _weekday_fa(value):
    return _JALALI_WEEKDAYS[jdatetime.date.fromgregorian(date=value).weekday()]


def _planner_offering_data(offering, course):
    return {
        "id": offering.id,
        "course_code": course.code,
        "course_name": course.name,
        "course_type": course.course_type,
        "term_number": course.term_number,
        "total_units": course.total_units,
        "group_number": offering.group_number,
        "instructor": offering.instructor,
        "gender": offering_gender(offering.gender),
        "sessions": [
            {
                "day": item.day,
                "start_time": item.start_time,
                "end_time": item.end_time,
                "week_parity": item.week_parity,
            }
            for item in offering.sessions
        ],
        "exams": [
            {
                "date": item.date,
                "start_time": item.start_time,
                "end_time": item.end_time,
                "exam_type": item.exam_type,
                "date_fa": _jalali(item.date),
                "weekday_fa": _weekday_fa(item.date),
            }
            for item in offering.exams
        ],
    }


def _read_planner_submission(form, offerings_by_course, instructors_by_course):
    selected_ids = []
    preferences = {}
    for course_code, course_offerings in offerings_by_course.items():
        raw_id = (form.get(f"offering_{course_code}") or "").strip()
        if raw_id:
            if not raw_id.isdecimal():
                return None, None
            offering_id = int(raw_id)
            if not any(item["id"] == offering_id for item in course_offerings):
                return None, None
            selected_ids.append(offering_id)

        preferred = (form.get(f"preferred_{course_code}") or "").strip()
        if preferred:
            if preferred not in instructors_by_course[course_code]:
                return None, None
            preferences[course_code] = preferred
    return selected_ids, preferences


def _valid_saved_offering_ids(raw_ids, offering_data):
    if not isinstance(raw_ids, list):
        return []
    selected = []
    selected_courses = set()
    for offering_id in raw_ids:
        if isinstance(offering_id, bool) or not isinstance(offering_id, int):
            continue
        item = offering_data.get(offering_id)
        if item and item["course_code"] not in selected_courses:
            selected.append(offering_id)
            selected_courses.add(item["course_code"])
    return selected


def _valid_saved_preferences(raw_preferences, instructors_by_course):
    if not isinstance(raw_preferences, dict):
        return {}
    return {
        code: instructor
        for code, instructor in raw_preferences.items()
        if isinstance(instructor, str)
        if code in instructors_by_course
        and instructor in instructors_by_course[code]
    }


def _load_student_offerings(raw_ids, student):
    chart_id = _chart_id(student)
    all_courses = {course.code: course for course in student_courses(student, chart_id)}
    if not isinstance(raw_ids, list):
        return {}
    ids = [value for value in raw_ids if isinstance(value, int) and not isinstance(value, bool)]
    offerings = Offering.query.filter(
        Offering.chart_id == chart_id, Offering.id.in_(ids or [-1])
    ).all()
    return {
        offering.id: _planner_offering_data(
            offering, all_courses[offering.course_code]
        )
        for offering in offerings
        if offering.course_code in all_courses
    }


def _render_planner(
    offerings_by_course,
    offering_data,
    selected_ids,
    preferred_instructors,
    student,
    template,
    unavailable=(),
    unoffered=(),
    status=200,
):
    selected = [offering_data[item] for item in selected_ids if item in offering_data]
    schedule, other_days = _weekly_schedule(selected)
    conflicts = find_conflicts(selected)
    unit_count = total_units(selected)
    unit_limit = MAX_UNITS

    # courses are ordered by the chart's suggested term only
    def _order(entry):
        _course_code, course_offerings = entry
        term = course_offerings[0]["term_number"]
        return (term is None, term or 0, course_offerings[0]["course_name"])

    offerings_by_course = dict(sorted(offerings_by_course.items(), key=_order))
    plan = current_plan(student.student_code)
    wanted = list(plan.course_codes) if plan else []
    term_groups = {}
    for code, items in offerings_by_course.items():
        if code in wanted:
            term_groups.setdefault("prelim", []).append((code, items))
    for code, items in offerings_by_course.items():
        if code not in wanted:
            term_groups.setdefault(items[0]["term_number"], []).append((code, items))
    reasons = {course.code: (course.name, reason) for course, reason in unavailable}
    reasons.update(
        (course.code, (course.name, "این ترم گروهی برای آن ارائه نشده است."))
        for course in unoffered
    )
    prelim_missing = [reasons[code] for code in wanted
                      if code not in offerings_by_course and code in reasons]
    planner_data = _planner_json(offerings_by_course, selected_ids, unit_limit)
    planner_data["autosave_ms"] = autosave_seconds() * 1000
    alt_group_of = {
        code: group for group, code in _student_rule_context(student)["alternatives"]
    }
    return (
        render_template(
            template,
            offerings_by_course=offerings_by_course,
            alt_group_of=alt_group_of,
            student_gender=student.gender,
            term_groups=term_groups,
            prelim_missing=prelim_missing,
            unavailable=unavailable,
            unoffered=unoffered,
            planner_data=planner_data,
            selected_ids=set(selected_ids),
            preferred_instructors=preferred_instructors,
            schedule=schedule,
            other_days=other_days,
            selected_offerings=selected,
            conflicts=conflicts,
            unit_count=unit_count,
            unit_limit=unit_limit,
            over_unit_limit=unit_count > unit_limit,
            instructor_filter=request.values.get("instructor_filter", ""),
        ),
        status,
    )


def _planner_json(offerings_by_course, selected_ids, unit_limit):
    """Plain data for the browser: the live timeline mirrors the server rules."""
    offerings = {}
    for course_offerings in offerings_by_course.values():
        for item in course_offerings:
            offerings[str(item["id"])] = {
                "id": item["id"],
                "course_code": item["course_code"],
                "course_name": item["course_name"],
                "css": course_type_info(item["course_type"])["css"],
                "units": item["total_units"],
                "group": item["group_number"],
                "instructor": item["instructor"],
                "sessions": [
                    {
                        "day": display_day(session_item["day"]),
                        "start": session_item["start_time"].strftime("%H:%M"),
                        "end": session_item["end_time"].strftime("%H:%M"),
                        "parity": display_parity(session_item["week_parity"]),
                    }
                    for session_item in item["sessions"]
                ],
                "exams": [
                    {
                        "date": exam["date"].isoformat(),
                        "date_fa": exam["date_fa"],
                        "weekday": exam["weekday_fa"],
                        "start": exam["start_time"].strftime("%H:%M"),
                        "end": exam["end_time"].strftime("%H:%M"),
                        "type": exam.get("exam_type"),
                    }
                    for exam in item["exams"]
                ],
            }
    return {
        "days": list(_WEEK_DAYS),
        "offerings": offerings,
        "selected": [int(item) for item in selected_ids],
        "unit_limit": unit_limit,
    }


def _weekly_schedule(selected):
    schedule = {day: [] for day in _WEEK_DAYS}
    other_days = {}
    for offering in selected:
        for class_session in offering["sessions"]:
            day = display_day(class_session["day"])
            entry = dict(offering)
            entry["start_time"] = class_session["start_time"]
            entry["end_time"] = class_session["end_time"]
            entry["week_parity"] = class_session["week_parity"]
            target = schedule if day in schedule else other_days
            target.setdefault(day, []).append(entry)
    for entries in list(schedule.values()) + list(other_days.values()):
        entries.sort(key=lambda item: item["start_time"])
    return schedule, other_days


from . import plans, preliminary  # noqa: E402,F401  (register their routes)
