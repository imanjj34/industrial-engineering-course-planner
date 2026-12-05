import math
import re
from functools import wraps
from pathlib import Path

from flask import flash, redirect, render_template, request, session, url_for

from ...extensions import db, limiter
from ...models import (
    Course,
    CourseCondition,
    CourseEquivalent,
    Dependency,
    DraftPlan,
    Offering,
    PassedCourse,
    PreRegistered,
    PreRegisteredCourse,
    Student,
)
from ...services.golestan_parser import (
    GolestanParseError,
    normalize_text,
    parse_preregistration_pdf,
    parse_transcript_pdf,
)
from ...services.rules import (
    available_courses,
    expand_passed,
    max_units,
    resolve_selection,
    total_units,
)
from ...services.scheduler import display_day, find_conflicts
from . import student_bp


_STUDENT_CODE_PATTERN = re.compile(r"^[0-9]{8,12}$")
_WEEK_DAYS = ("شنبه", "یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه")
_DIGIT_TRANSLATION = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"
)


def student_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("student_code"):
            return redirect(url_for("student.login"))
        return view(*args, **kwargs)

    return wrapped


@student_bp.route("/", methods=("GET", "POST"))
@limiter.limit("5 per minute", methods=("POST",))
def login():
    if request.method == "POST":
        student_code = _normalize_student_code(request.form.get("student_code", ""))
        if student_code is None:
            flash("کد دانشجویی باید شامل ۸ تا ۱۲ رقم باشد.", "danger")
        else:
            session.clear()
            session["student_code"] = student_code
            if db.session.get(Student, student_code) is None:
                db.session.add(Student(student_code=student_code))
                db.session.commit()
            return redirect(url_for("student.profile"))

    return render_template("student/login.html")


@student_bp.get("/profile")
@student_required
def profile():
    return _render_profile()


def _render_profile(import_preview=None):
    student = db.session.get(Student, session["student_code"])
    courses = Course.query.order_by(
        Course.term_number.is_(None), Course.term_number, Course.name
    ).all()
    grouped_courses = {}
    for course in courses:
        term_number = course.term_number
        grouped_courses.setdefault(term_number, []).append(course)
    passed_codes = {
        row.course_code
        for row in PassedCourse.query.filter_by(student_code=session["student_code"])
    }
    return render_template(
        "student/profile.html",
        student=student,
        grouped_courses=grouped_courses,
        passed_codes=passed_codes,
        import_preview=import_preview,
    )


@student_bp.post("/profile/import")
@student_required
def preview_profile_import():
    source = request.form.get("source")
    uploaded_pdf = request.files.get("pdf")
    if source not in {"transcript", "preregistration"}:
        flash("نوع فایل مشخص نشده است.", "danger")
        return redirect(url_for("student.profile"))
    if (
        uploaded_pdf is None
        or not uploaded_pdf.filename
        or Path(uploaded_pdf.filename).suffix.casefold() != ".pdf"
    ):
        flash("یک فایل PDF انتخاب کنید.", "danger")
        return redirect(url_for("student.profile"))

    try:
        parsed = (
            parse_transcript_pdf(uploaded_pdf.stream.read())
            if source == "transcript"
            else parse_preregistration_pdf(uploaded_pdf.stream.read())
        )
    except GolestanParseError as error:
        flash(str(error), "danger")
        return redirect(url_for("student.profile"))

    if source == "transcript" and parsed.student_code != session["student_code"]:
        flash("کد دانشجویی کارنامه با حساب واردشده مطابقت ندارد.", "danger")
        return redirect(url_for("student.profile"))

    import_preview = {
        "source": parsed.source,
        "course_codes": parsed.course_codes,
        "gpa": parsed.gpa,
        "units": parsed.units,
        "reported_units": parsed.reported_units,
        "warnings": parsed.warnings,
        "completed_terms": parsed.completed_terms,
        "unknown_codes": _unknown_codes(parsed.course_codes),
        "course_names": dict(
            db.session.query(Course.code, Course.name).filter(
                Course.code.in_(parsed.course_codes)
            )
        ),
    }
    return _render_profile(import_preview)


@student_bp.post("/profile/import/confirm")
@student_required
def confirm_profile_import():
    source = request.form.get("source")
    if source not in {"transcript", "preregistration"}:
        flash("نوع فایل برای ذخیره معتبر نیست.", "danger")
        return redirect(url_for("student.profile"))

    course_codes = {
        normalize_text(value).strip()
        for value in request.form.getlist("course_codes")
        if normalize_text(value).strip()
    }
    if not course_codes or any(
        re.fullmatch(r"[0-9]{7}", code) is None for code in course_codes
    ):
        flash("کدهای درس باید هفت‌رقمی باشند.", "danger")
        return redirect(url_for("student.profile"))
    if source != "transcript":
        known_codes = {
            code
            for (code,) in db.session.query(Course.code).filter(
                Course.code.in_(course_codes)
            )
        }
        if known_codes != course_codes:
            flash("یک یا چند کد درس در فهرست دروس پیدا نشد.", "danger")
            return redirect(url_for("student.profile"))
    # Transcript codes may be old codes of renamed courses; they are kept and
    # counted through the equivalents sheet, so unknown codes are not an error.

    student_code = session["student_code"]
    if source == "transcript":
        gpa = _parse_gpa(request.form.get("previous_gpa", ""))
        if gpa is None or not 0 <= gpa <= 20:
            flash("معدل ترم قبل باید عددی بین ۰ تا ۲۰ باشد.", "danger")
            return redirect(url_for("student.profile"))
        student = db.session.get(Student, student_code)
        student.previous_gpa = gpa
        completed_terms = _parse_small_int(request.form.get("completed_terms"))
        student.current_term = completed_terms + 1 if completed_terms else None
        student.passed_units = _parse_small_int(request.form.get("passed_units"))
        PassedCourse.query.filter_by(student_code=student_code).delete(
            synchronize_session=False
        )
        db.session.add_all(
            PassedCourse(student_code=student_code, course_code=code)
            for code in sorted(course_codes)
        )
        flash("کد درس‌های گذرانده و معدل ذخیره شد.", "success")
    else:
        PreRegisteredCourse.query.filter_by(student_code=student_code).delete(
            synchronize_session=False
        )
        db.session.add_all(
            PreRegisteredCourse(student_code=student_code, course_code=code)
            for code in sorted(course_codes)
        )
        flash("کد درس‌های پیش‌ثبت‌نامی ذخیره شد.", "success")

    db.session.commit()
    return redirect(url_for("student.profile"))


@student_bp.route("/courses", methods=("GET", "POST"))
@student_required
def courses():
    student_code = session["student_code"]
    student = db.session.get(Student, student_code)
    all_courses = Course.query.order_by(
        Course.term_number.is_(None), Course.term_number, Course.name
    ).all()
    dependencies = Dependency.query.all()
    context = _student_rule_context(student)
    passed_codes = context["passed"]
    preregistered_codes = {
        course_code
        for (course_code,) in db.session.query(Offering.course_code)
        .join(PreRegistered, PreRegistered.offering_id == Offering.id)
        .filter(PreRegistered.student_code == student_code)
    }
    preregistered_codes.update(
        row.course_code
        for row in PreRegisteredCourse.query.filter_by(student_code=student_code)
    )
    availability = available_courses(
        all_courses,
        dependencies,
        passed_codes,
        preregistered_codes,
        conditions=context["conditions"],
        passed_units=context["passed_units"],
        current_term=context["current_term"],
    )
    unit_limit = max_units(student.previous_gpa)
    selected_courses = []
    selection_messages = []
    invalid_selection = False

    if request.method == "POST":
        selected_codes = request.form.getlist("course_codes")
        eligible_codes = {course.code for course in availability.courses}
        if not set(selected_codes) <= eligible_codes:
            invalid_selection = True
        else:
            courses_by_code = {course.code: course for course in all_courses}
            selected = [courses_by_code[code] for code in selected_codes]
            selected_courses, selection_messages = resolve_selection(
                selected, dependencies, passed_codes
            )

    selected_units = total_units(selected_courses)
    return render_template(
        "student/courses.html",
        availability=availability,
        selected_courses=selected_courses,
        selection_messages=selection_messages,
        selected_units=selected_units,
        unit_limit=unit_limit,
        over_unit_limit=selected_units > unit_limit,
        invalid_selection=invalid_selection,
    )


@student_bp.route("/planner", methods=("GET", "POST"))
@student_required
def planner():
    student_code = session["student_code"]
    student = db.session.get(Student, student_code)
    all_courses = Course.query.order_by(Course.name).all()
    dependencies = Dependency.query.all()
    context = _student_rule_context(student)
    passed_codes = context["passed"]
    availability = available_courses(
        all_courses,
        dependencies,
        passed_codes,
        set(),
        conditions=context["conditions"],
        passed_units=context["passed_units"],
        current_term=context["current_term"],
    )
    eligible_by_code = {course.code: course for course in availability.courses}
    offerings = Offering.query.filter(
        Offering.course_code.in_(eligible_by_code or {"__none__"})
    ).order_by(Offering.course_code, Offering.group_number).all()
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

    draft = (
        DraftPlan.query.filter_by(student_code=student_code)
        .order_by(DraftPlan.updated_at.desc(), DraftPlan.id.desc())
        .first()
    )
    saved_data = draft.plan_data if draft and isinstance(draft.plan_data, dict) else {}
    selected_ids = _valid_saved_offering_ids(
        saved_data.get("offering_ids", []), offering_data
    )
    preferred_instructors = _valid_saved_preferences(
        saved_data.get("preferred_instructors", {}),
        instructors_by_course,
    )

    if request.method == "POST":
        selection, preferences = _read_planner_submission(
            request.form,
            offerings_by_course,
            instructors_by_course,
        )
        if selection is None:
            flash("انتخاب گروه یا استاد ترجیحی معتبر نیست؛ پیش‌نویس ذخیره نشد.", "danger")
            return _render_planner(
                offerings_by_course,
                offering_data,
                selected_ids,
                preferred_instructors,
                student,
                "student/planner.html",
                status=400,
            )

        selected_courses = [
            courses_by_code[offering_data[offering_id]["course_code"]]
            for offering_id in selection
        ]
        resolved_courses, selection_messages = resolve_selection(
            selected_courses, dependencies, passed_codes
        )
        resolved_codes = {course.code for course in resolved_courses}
        selection = [
            offering_id
            for offering_id in selection
            if offering_data[offering_id]["course_code"] in resolved_codes
        ]
        if selection_messages:
            for message in selection_messages:
                flash(message, "warning")

        if draft is None:
            draft = DraftPlan(student_code=student_code, name="پیش‌نویس")
            db.session.add(draft)
        draft.plan_data = {
            "offering_ids": selection,
            "preferred_instructors": preferences,
        }
        db.session.commit()
        selected_ids = selection
        preferred_instructors = preferences
        flash("پیش‌نویس برنامه ذخیره شد.", "success")

    return _render_planner(
        offerings_by_course,
        offering_data,
        selected_ids,
        preferred_instructors,
        student,
        "student/planner.html",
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
    offering_data = _load_student_offerings(saved_data.get("offering_ids", []))
    selected_ids = _valid_saved_offering_ids(
        saved_data.get("offering_ids", []), offering_data
    )
    selected = [offering_data[offering_id] for offering_id in selected_ids]
    schedule, other_days = _weekly_schedule(selected)
    return render_template(
        "student/planner_print.html",
        schedule=schedule,
        other_days=other_days,
        selected_offerings=selected,
        conflicts=find_conflicts(selected),
        unit_count=sum(item["total_units"] for item in selected),
        student_code=student_code,
    )


@student_bp.post("/profile")
@student_required
def save_profile():
    student = db.session.get(Student, session["student_code"])
    completed_previous_term = request.form.get("completed_previous_term")
    if completed_previous_term not in {"yes", "no"}:
        flash("مشخص کنید آیا ترمی را به پایان رسانده‌اید.", "danger")
        return redirect(url_for("student.profile"))

    if completed_previous_term == "yes":
        gpa = _parse_gpa(request.form.get("previous_gpa", ""))
        if gpa is None or not 0 <= gpa <= 20:
            flash("معدل ترم قبل باید عددی بین ۰ تا ۲۰ باشد.", "danger")
            return redirect(url_for("student.profile"))
        course_codes = set(request.form.getlist("passed_course_codes"))
        known_codes = {
            code for (code,) in db.session.query(Course.code).filter(Course.code.in_(course_codes))
        }
        if len(known_codes) != len(course_codes):
            flash("یک یا چند کد درس انتخاب‌شده معتبر نیست.", "danger")
            return redirect(url_for("student.profile"))
    else:
        gpa = None
        course_codes = set()

    student.previous_gpa = gpa
    PassedCourse.query.filter_by(student_code=student.student_code).delete(
        synchronize_session=False
    )
    db.session.add_all(
        PassedCourse(student_code=student.student_code, course_code=code)
        for code in sorted(course_codes)
    )
    db.session.commit()

    if completed_previous_term == "no":
        flash("انتخاب واحد از ترم دوم شروع می‌شود", "info")
    else:
        flash("اطلاعات دروس گذرانده و معدل ذخیره شد.", "success")
    return redirect(url_for("student.profile"))


@student_bp.post("/logout")
@student_required
def logout():
    session.clear()
    flash("از حساب دانشجویی خارج شدید.", "success")
    return redirect(url_for("student.login"))


def _student_rule_context(student):
    """Passed codes (with equivalents applied) and data for entry conditions."""
    raw_passed = {
        row.course_code
        for row in PassedCourse.query.filter_by(student_code=student.student_code)
    }
    equivalents = [
        (item.course_code, item.equivalent_codes)
        for item in CourseEquivalent.query.all()
    ]
    passed = expand_passed(raw_passed, equivalents)
    passed_units = student.passed_units
    if passed_units is None and raw_passed:
        units_by_code = {
            code: units
            for code, units in db.session.query(Course.code, Course.total_units)
        }
        passed_units = sum(units_by_code.get(code, 0) for code in passed)
    return {
        "passed": passed,
        "conditions": CourseCondition.query.all(),
        "passed_units": passed_units,
        "current_term": student.current_term,
    }


def _normalize_student_code(value):
    normalized = (value or "").strip().translate(_DIGIT_TRANSLATION)
    return normalized if _STUDENT_CODE_PATTERN.fullmatch(normalized) else None


def _parse_small_int(value):
    try:
        number = int(normalize_text(value or "").strip())
    except ValueError:
        return None
    return number if 0 < number <= 400 else None


def _unknown_codes(course_codes):
    known = {
        code
        for (code,) in db.session.query(Course.code).filter(Course.code.in_(course_codes))
    }
    equivalent_parts = {
        part
        for (codes,) in db.session.query(CourseEquivalent.equivalent_codes)
        for part in codes.split("+")
    }
    # codes neither in the catalog nor mentioned as an equivalent are ignored
    return tuple(
        code for code in course_codes if code not in known and code not in equivalent_parts
    )


def _parse_gpa(value):
    try:
        gpa = float((value or "").strip().translate(_DIGIT_TRANSLATION))
    except ValueError:
        return None
    return gpa if math.isfinite(gpa) else None


def _planner_offering_data(offering, course):
    return {
        "id": offering.id,
        "course_code": course.code,
        "course_name": course.name,
        "total_units": course.total_units,
        "group_number": offering.group_number,
        "instructor": offering.instructor,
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


def _load_student_offerings(raw_ids):
    all_courses = {course.code: course for course in Course.query.all()}
    if not isinstance(raw_ids, list):
        return {}
    ids = [value for value in raw_ids if isinstance(value, int) and not isinstance(value, bool)]
    offerings = Offering.query.filter(Offering.id.in_(ids or [-1])).all()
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
    status=200,
):
    selected = [offering_data[item] for item in selected_ids if item in offering_data]
    schedule, other_days = _weekly_schedule(selected)
    conflicts = find_conflicts(selected)
    unit_count = total_units(selected)
    unit_limit = max_units(student.previous_gpa)
    return (
        render_template(
            template,
            offerings_by_course=offerings_by_course,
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
