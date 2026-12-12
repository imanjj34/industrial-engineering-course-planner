import math
import secrets
from datetime import datetime, timedelta, timezone
import re
from urllib.parse import urlparse
from functools import wraps
from pathlib import Path

import jdatetime
from flask import (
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
    CourseAlternative,
    CourseCondition,
    CourseEquivalent,
    Dependency,
    DraftPlan,
    Offering,
    PassedCourse,
    PreRegistered,
    PreRegisteredCourse,
    SelectedCourse,
    Student,
)
from ...services.golestan_parser import (
    GolestanParseError,
    normalize_text,
    parse_preregistration_pdf,
    parse_transcript_pdf,
)
from ...services.charts import (
    autosave_seconds,
    detect_chart,
    elective_required,
    guest_mode_enabled,
    student_chart,
)
from ...services.help import current_help_markdown, render_markdown
from ...services.course_types import TYPE_ORDER, course_type_info
from ...services.progress import degree_progress
from ...services.rules import (
    alternative_satisfied,
    alternative_warnings,
    available_courses,
    expand_passed,
    max_units,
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
_GUEST_MAX_AGE = timedelta(hours=24)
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
            session["student_code"] = student_code
            student = db.session.get(Student, student_code)
            if student is None:
                student = Student(student_code=student_code)
                db.session.add(student)
            student.last_seen_at = datetime.now(timezone.utc).replace(tzinfo=None)
            if student.chart_id is None:
                # the first three digits name the entry year, e.g. 403......
                chart = detect_chart(student_code)
                if chart is not None:
                    student.chart_id = chart.id
            db.session.commit()
            return redirect(_safe_next(request.args.get("next")) or url_for("student.home"))

    return render_template("student/login.html", guest_mode=guest_mode_enabled())


@student_bp.post("/guest")
@limiter.limit("10 per minute")
def guest_login():
    """Temporary account without a student code (admin can switch it off)."""
    if not guest_mode_enabled():
        flash("ورود مهمان فعال نیست.", "danger")
        return redirect(url_for("student.login"))
    _purge_old_guests()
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
    session["student_code"] = code
    session["guest"] = True
    flash("به‌عنوان مهمان وارد شدید؛ اطلاعات شما موقت است و با خروج پاک می‌شود.", "info")
    return redirect(url_for("student.profile"))


@student_bp.get("/help")
def help_page():
    return render_template(
        "student/help.html", content=render_markdown(current_help_markdown())
    )


@student_bp.get("/home")
@student_required
def home():
    student = db.session.get(Student, session["student_code"])
    student_code = student.student_code
    passed_count = PassedCourse.query.filter_by(student_code=student_code).count()
    prereg_count = (
        PreRegistered.query.filter_by(student_code=student_code).count()
        + PreRegisteredCourse.query.filter_by(student_code=student_code).count()
    )
    context = _student_rule_context(student)
    chart_id = context["chart_id"]
    chart = student_chart(student)
    all_courses = Course.query.filter_by(chart_id=chart_id).all()
    progress = degree_progress(
        all_courses,
        context["passed"],
        context["alternatives"],
        _elective_units(chart),
    )
    matched_units = sum(
        course.total_units for course in all_courses if course.code in context["passed"]
    )
    outside_catalog = (
        max(0, student.passed_units - matched_units)
        if student.passed_units is not None
        else 0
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
        prereg_count=prereg_count,
        passed_units=context["passed_units"],
        unit_limit=max_units(student.previous_gpa),
        has_catalog=bool(all_courses),
        chart=student_chart(student),
        progress=progress,
        outside_catalog_units=outside_catalog,
        skill_units=progress["skill_passed_units"],
    )


@student_bp.get("/data")
@student_required
def data_entry():
    return render_template(
        "student/data_entry.html",
        import_previews={},
        import_errors=[],
        **_entered_data_summary(),
    )


@student_bp.post("/data/transcript/delete")
@student_required
def delete_transcript_data():
    student_code = session["student_code"]
    student = db.session.get(Student, student_code)
    PassedCourse.query.filter_by(student_code=student_code).delete(
        synchronize_session=False
    )
    student.previous_gpa = None
    student.current_term = None
    student.passed_units = None
    student.transcript_at = None
    student.profile_at = None
    db.session.commit()
    flash("اطلاعات کارنامه و ورود دستی حذف شد.", "success")
    return redirect(url_for("student.data_entry"))


@student_bp.post("/data/preregistration/delete")
@student_required
def delete_preregistration_data():
    student_code = session["student_code"]
    for model in (PreRegistered, PreRegisteredCourse):
        model.query.filter_by(student_code=student_code).delete(
            synchronize_session=False
        )
    student = db.session.get(Student, student_code)
    student.prereg_at = None
    db.session.commit()
    flash("اطلاعات ثبت‌نام مقدماتی حذف شد.", "success")
    return redirect(url_for("student.data_entry"))


def _entered_data_summary():
    """What the student has already entered, shown to avoid entering it twice."""
    student = db.session.get(Student, session["student_code"])
    code = student.student_code
    chart = student_chart(student)
    context = _student_rule_context(student)
    courses = Course.query.filter_by(chart_id=context["chart_id"]).all()
    progress = degree_progress(
        courses, context["passed"], context["alternatives"], _elective_units(chart)
    )
    return {
        "progress": progress,
        "passed_units": context["passed_units"],
        "student": student,
        "passed_count": PassedCourse.query.filter_by(student_code=code).count(),
        "prereg_count": (
            PreRegistered.query.filter_by(student_code=code).count()
            + PreRegisteredCourse.query.filter_by(student_code=code).count()
        ),
        "last_finished_term": (student.current_term - 1) if student.current_term else None,
    }


@student_bp.get("/profile")
@student_required
def profile():
    return _render_profile()


def _render_profile():
    student = db.session.get(Student, session["student_code"])
    chart = student_chart(student)
    courses = Course.query.filter_by(chart_id=chart.id if chart else None).order_by(
        Course.term_number.is_(None), Course.term_number, Course.name
    ).all()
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
    )
    side_totals = {item["type"]: item["required_units"] for item in required["categories"]}
    side_totals["اختیاری"] = required["elective"]["required_units"]
    side_totals["total"] = required["required_total"]
    return render_template(
        "student/profile.html",
        side_totals=side_totals,
        alt_group_of={code: group for group, code in context["alternatives"]},
        student=student,
        chart=chart,
        charts=Chart.query.order_by(Chart.title).all(),
        auto_chart=detect_chart(student.student_code),
        grouped_courses=grouped_courses,
        type_groups=type_groups,
        passed_codes=passed_codes,
    )


@student_bp.post("/profile/import")
@student_required
def preview_profile_import():
    student = db.session.get(Student, session["student_code"])
    uploads = [
        ("transcript", request.files.get("transcript_pdf")),
        ("preregistration", request.files.get("preregistration_pdf")),
    ]
    legacy_source = request.form.get("source")
    legacy_pdf = request.files.get("pdf")
    if not any(upload and upload.filename for _, upload in uploads):
        if (
            legacy_source in {"transcript", "preregistration"}
            and legacy_pdf
            and legacy_pdf.filename
        ):
            uploads = [(legacy_source, legacy_pdf)]
        else:
            flash("حداقل یکی از فایل‌های PDF را انتخاب کنید.", "danger")
            return redirect(url_for("student.data_entry"))

    previews = {}
    errors = []
    for source, uploaded_pdf in uploads:
        if uploaded_pdf is None or not uploaded_pdf.filename:
            continue
        label = "کارنامه دانشجو" if source == "transcript" else "نتیجه ثبت‌نام مقدماتی"
        if Path(uploaded_pdf.filename).suffix.casefold() != ".pdf":
            errors.append(
                {"source": source, "label": label, "message": "فقط فایل PDF پذیرفته می‌شود."}
            )
            continue

        try:
            parsed = (
                parse_transcript_pdf(uploaded_pdf.stream.read())
                if source == "transcript"
                else parse_preregistration_pdf(uploaded_pdf.stream.read())
            )
        except GolestanParseError as error:
            errors.append({"source": source, "label": label, "message": str(error)})
            continue

        if source == "transcript" and parsed.student_code != session["student_code"]:
            errors.append(
                {
                    "source": source,
                    "label": label,
                    "message": "کد دانشجویی کارنامه با حساب واردشده مطابقت ندارد.",
                }
            )
            continue

        previews[source] = {
            "source": source,
            "course_codes": parsed.course_codes,
            "gpa": parsed.gpa,
            "units": parsed.units,
            "reported_units": parsed.reported_units,
            "warnings": parsed.warnings,
            "completed_terms": parsed.completed_terms,
            "current_term": parsed.completed_terms + 1 if parsed.completed_terms else None,
            "unknown_codes": _unknown_codes(parsed.course_codes, _chart_id(student)),
            "course_names": _preview_course_names(parsed.course_codes, _chart_id(student)),
        }

    return render_template(
        "student/data_entry.html",
        import_previews=previews,
        import_errors=errors,
        **_entered_data_summary(),
    )


@student_bp.post("/profile/import/confirm")
@student_required
def confirm_profile_import():
    sources = request.form.getlist("source")
    if not sources:
        legacy_source = request.form.get("source")
        sources = [legacy_source] if legacy_source else []
    if (
        not sources
        or len(set(sources)) != len(sources)
        or any(source not in {"transcript", "preregistration"} for source in sources)
    ):
        flash("نوع فایل برای ذخیره معتبر نیست.", "danger")
        return redirect(url_for("student.data_entry"))

    student_code = session["student_code"]
    student = db.session.get(Student, student_code)
    chart_id = _chart_id(student)
    validated = {}
    for source in sources:
        submitted_codes = request.form.getlist(f"{source}_course_codes")
        if not submitted_codes:
            submitted_codes = request.form.getlist("course_codes")
        course_codes = {
            normalize_text(value).strip()
            for value in submitted_codes
            if normalize_text(value).strip()
        }
        if not course_codes or any(
            re.fullmatch(r"[0-9]{7}", code) is None for code in course_codes
        ):
            flash("کدهای درس باید هفت‌رقمی باشند.", "danger")
            return redirect(url_for("student.data_entry"))

        if source == "transcript":
            gpa = _parse_gpa(request.form.get("previous_gpa", ""))
            if gpa is None or not 0 <= gpa <= 20:
                flash("معدل ترم قبل باید عددی بین ۰ تا ۲۰ باشد.", "danger")
                return redirect(url_for("student.data_entry"))
            raw_current_term = normalize_text(request.form.get("current_term", "")).strip()
            if "current_term" in request.form:
                current_term = _parse_small_int(raw_current_term) if raw_current_term else None
                if raw_current_term and (
                    current_term is None or not 2 <= current_term <= 8
                ):
                    flash("ترم کنونی باید عدد صحیحی بین ۲ تا ۸ باشد.", "danger")
                    return redirect(url_for("student.data_entry"))
            else:
                completed_terms = _parse_small_int(request.form.get("completed_terms"))
                current_term = completed_terms + 1 if completed_terms else None
            validated[source] = {
                "course_codes": course_codes,
                "gpa": gpa,
                "current_term": current_term,
                "passed_units": _parse_small_int(request.form.get("passed_units")),
            }
        else:
            known_codes = {
                code
                for (code,) in db.session.query(Course.code).filter(
                    Course.chart_id == chart_id,
                    Course.code.in_(course_codes),
                )
            }
            if known_codes != course_codes:
                flash("یک یا چند کد درس در فهرست دروس پیدا نشد.", "danger")
                return redirect(url_for("student.data_entry"))
            validated[source] = {"course_codes": course_codes}

    for source, data in validated.items():
        course_codes = data["course_codes"]
        if source == "transcript":
            student.previous_gpa = data["gpa"]
            student.transcript_at = datetime.utcnow()
            student.current_term = data["current_term"]
            student.passed_units = data["passed_units"]
            PassedCourse.query.filter_by(student_code=student_code).delete(
                synchronize_session=False
            )
            db.session.add_all(
                PassedCourse(student_code=student_code, course_code=code)
                for code in sorted(course_codes)
            )
            flash("کد درس‌های گذرانده و معدل ذخیره شد.", "success")
        else:
            student.prereg_at = datetime.utcnow()
            PreRegisteredCourse.query.filter_by(student_code=student_code).delete(
                synchronize_session=False
            )
            db.session.add_all(
                PreRegisteredCourse(student_code=student_code, course_code=code)
                for code in sorted(course_codes)
            )
            flash("کد درس‌های پیش‌ثبت‌نامی ذخیره شد.", "success")

    db.session.commit()
    if "transcript" in validated:
        _flash_next("مرحلهٔ بعد: بررسی اطلاعات تحصیلی", "student.profile")
    else:
        _flash_next("مرحلهٔ بعد: دروس قابل اخذ", "student.courses")
    return redirect(url_for("student.data_entry"))


@student_bp.route("/courses", methods=("GET", "POST"))
@student_required
def courses():
    student_code = session["student_code"]
    student = db.session.get(Student, student_code)
    if _chart_id(student) is None:
        return _redirect_to_choose_chart()
    chart = student_chart(student)
    all_courses = Course.query.filter_by(chart_id=_chart_id(student)).order_by(
        Course.term_number.is_(None), Course.term_number, Course.name
    ).all()
    dependencies = Dependency.query.filter_by(chart_id=_chart_id(student)).all()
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
        alternatives=context["alternatives"],
    )
    unit_limit = max_units(student.previous_gpa)
    selected_courses = []
    selection_messages = []
    invalid_selection = False
    eligible_codes = {course.code for course in availability.courses}
    courses_by_code = {course.code: course for course in all_courses}
    names = {course.code: course.name for course in all_courses}

    if request.method == "POST":
        selected_codes = request.form.getlist("course_codes")
        if not set(selected_codes) <= eligible_codes:
            invalid_selection = True
        else:
            selected = [courses_by_code[code] for code in selected_codes]
            selected_courses, selection_messages = resolve_selection(
                selected, dependencies, context["satisfied"], names
            )
            SelectedCourse.query.filter_by(student_code=student_code).delete(
                synchronize_session=False
            )
            db.session.add_all(
                SelectedCourse(student_code=student_code, course_code=course.code)
                for course in selected_courses
            )
            db.session.commit()
            for message in selection_messages:
                flash(message, "warning")
            flash("انتخاب شما ذخیره شد و در برنامه‌ریز در اولویت نمایش است.", "success")
            _flash_next("مرحلهٔ بعد: برنامه‌ریز", "student.planner")
    else:
        saved_codes = {
            row.course_code
            for row in SelectedCourse.query.filter_by(student_code=student_code)
        }
        selected_courses, _messages = resolve_selection(
            [c for c in availability.courses if c.code in saved_codes],
            dependencies,
            context["satisfied"],
        )

    selected_units = total_units(selected_courses)
    prereg_courses = [
        course for course in availability.courses if course.code in availability.preregistered
    ]
    term_groups = {}
    for course in availability.courses:
        if course.code not in availability.preregistered:
            term_groups.setdefault(course.term_number, []).append(course)
    coreq_map = {}
    for dependency in dependencies:
        if (
            dependency.type == "coreq"
            and dependency.course_code in eligible_codes
            and dependency.related_code in eligible_codes
        ):
            coreq_map.setdefault(dependency.course_code, []).append(
                dependency.related_code
            )
    degree = degree_progress(
        all_courses,
        context["passed"],
        context["alternatives"],
        _elective_units(chart),
    )
    return render_template(
        "student/courses.html",
        availability=availability,
        selected_courses=selected_courses,
        selected_codes={course.code for course in selected_courses},
        selection_messages=[] if request.method == "POST" else selection_messages,
        selected_units=selected_units,
        unit_limit=unit_limit,
        over_unit_limit=selected_units > unit_limit,
        invalid_selection=invalid_selection,
        prereg_courses=prereg_courses,
        term_groups=term_groups,
        coreq_map=coreq_map,
        elective_remaining=degree["elective"]["remaining_units"],
        elective_required=degree["elective"]["required_units"],
        unavailable={
            code: reason
            for code, reason in availability.reasons.items()
            if code not in context["passed"]
        },
        course_lookup={course.code: course for course in all_courses},
    )


@student_bp.route("/planner", methods=("GET", "POST"))
@student_required
def planner():
    student_code = session["student_code"]
    student = db.session.get(Student, student_code)
    chart_id = _chart_id(student)
    if chart_id is None:
        return _redirect_to_choose_chart()
    all_courses = Course.query.filter_by(chart_id=chart_id).order_by(Course.name).all()
    dependencies = Dependency.query.filter_by(chart_id=chart_id).all()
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
        alternatives=context["alternatives"],
    )
    eligible_by_code = {course.code: course for course in availability.courses}
    offerings = Offering.query.filter(
        Offering.chart_id == chart_id,
        Offering.course_code.in_(eligible_by_code or {"__none__"}),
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
                status=400,
            )

        selected_courses = [
            courses_by_code[offering_data[offering_id]["course_code"]]
            for offering_id in selection
        ]
        resolved_courses, selection_messages = resolve_selection(
            selected_courses,
            dependencies,
            context["satisfied"],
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
            draft = DraftPlan(student_code=student_code, name="پیش‌نویس")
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
    offering_data = _load_student_offerings(
        saved_data.get("offering_ids", []), _chart_id(student)
    )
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
        unit_limit=max_units(student.previous_gpa),
        student_code=student_code,
    )


@student_bp.post("/profile/chart")
@student_required
def choose_chart():
    student = db.session.get(Student, session["student_code"])
    raw = request.form.get("chart_id", "")
    if request.form.get("action") == "auto":
        # undo a manual choice: use the chart named by the first digits of the code
        chart = detect_chart(student.student_code)
        if chart is None:
            flash("برای سه رقم اول کد دانشجویی شما چارتی ثبت نشده است.", "danger")
            return redirect(url_for("student.profile"))
    else:
        chart = db.session.get(Chart, int(raw)) if raw.isdecimal() else None
    if chart is None:
        flash("چارت انتخاب‌شده معتبر نیست.", "danger")
        return redirect(url_for("student.profile"))
    if student.chart_id != chart.id:
        student.chart_id = chart.id
        # selections and drafts belong to the previous chart's catalog
        for model in (PreRegistered, PreRegisteredCourse, SelectedCourse, DraftPlan):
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
    gpa = _parse_gpa(request.form.get("previous_gpa", ""))
    if gpa is None or not 0 <= gpa <= 20:
        flash("معدل ترم قبل باید عددی بین ۰ تا ۲۰ باشد.", "danger")
        return redirect(url_for("student.profile"))
    raw_current_term = normalize_text(request.form.get("current_term", "")).strip()
    current_term = _parse_small_int(raw_current_term) if raw_current_term else None
    if raw_current_term and (current_term is None or not 2 <= current_term <= 8):
        flash("ترم کنونی باید عدد صحیحی بین ۲ تا ۸ باشد.", "danger")
        return redirect(url_for("student.profile"))

    course_codes = set(request.form.getlist("passed_course_codes"))
    chart_id = _chart_id(student)
    catalog_courses = Course.query.filter_by(chart_id=chart_id).all()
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
    # Keep transcript credits that do not map to courses in the current catalog.
    student.passed_units = unmatched_units + total_units(
        course
        for course in catalog_courses
        if course.code in updated_passed
    )
    student.current_term = current_term
    student.previous_gpa = gpa
    student.profile_at = datetime.utcnow()
    PassedCourse.query.filter_by(student_code=student.student_code).delete(
        synchronize_session=False
    )
    db.session.add_all(
        PassedCourse(student_code=student.student_code, course_code=code)
        for code in sorted(course_codes)
    )
    db.session.commit()
    flash("اطلاعات دروس گذرانده و معدل ذخیره شد.", "success")
    _flash_next("مرحلهٔ بعد: دروس قابل اخذ", "student.courses")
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


def _redirect_to_choose_chart():
    flash("ابتدا چارت درسی (ورودی) خود را در صفحهٔ اطلاعات تحصیلی انتخاب کنید.", "warning")
    return redirect(url_for("student.profile"))


def _delete_student_data(student_code):
    """Remove a student and everything saved for them (used for guests)."""
    for model in (PassedCourse, PreRegistered, PreRegisteredCourse, SelectedCourse, DraftPlan):
        model.query.filter_by(student_code=student_code).delete(synchronize_session=False)
    Student.query.filter_by(student_code=student_code).delete(synchronize_session=False)
    db.session.commit()


def _purge_old_guests():
    cutoff = datetime.utcnow() - _GUEST_MAX_AGE
    for (code,) in db.session.query(Student.student_code).filter(
        Student.is_guest.is_(True), Student.created_at < cutoff
    ).all():
        _delete_student_data(code)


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
    passed_units = student.passed_units
    if passed_units is None and raw_passed:
        units_by_code = {
            code: units
            for code, units in db.session.query(Course.code, Course.total_units).filter_by(
                chart_id=chart_id
            )
        }
        passed_units = sum(units_by_code.get(code, 0) for code in passed)
    alternatives = [
        (item.group_name, item.course_code)
        for item in CourseAlternative.query.filter_by(chart_id=chart_id)
    ]
    return {
        "passed": passed,
        "alternatives": alternatives,
        # passed courses plus the ones replaced by a passed substitute
        "satisfied": passed | set(alternative_satisfied(passed, alternatives)),
        "conditions": CourseCondition.query.filter_by(chart_id=chart_id).all(),
        "chart_id": chart_id,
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


def _preview_course_names(course_codes, chart_id):
    """Names for the preview; old codes borrow the name of the course they
    count as through the equivalents sheet."""
    names = dict(
        db.session.query(Course.code, Course.name).filter(
            Course.chart_id == chart_id, Course.code.in_(course_codes)
        )
    )
    for equivalent, course_name in db.session.query(
        CourseEquivalent, Course.name
    ).join(
        Course,
        (Course.code == CourseEquivalent.course_code)
        & (Course.chart_id == CourseEquivalent.chart_id),
    ).filter(CourseEquivalent.chart_id == chart_id):
        parts = equivalent.equivalent_codes.split("+")
        for part in parts:
            if part in course_codes and part not in names:
                label = "معادل «" + course_name + "»"
                names[part] = label if len(parts) == 1 else label + " (همراه با درس دیگر)"
    return names


def _unknown_codes(course_codes, chart_id):
    known = {
        code
        for (code,) in db.session.query(Course.code).filter(
            Course.chart_id == chart_id, Course.code.in_(course_codes)
        )
    }
    equivalent_parts = {
        part
        for (codes,) in db.session.query(CourseEquivalent.equivalent_codes).filter_by(
            chart_id=chart_id
        )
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


def _load_student_offerings(raw_ids, chart_id):
    all_courses = {
        course.code: course for course in Course.query.filter_by(chart_id=chart_id)
    }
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
    status=200,
):
    selected = [offering_data[item] for item in selected_ids if item in offering_data]
    schedule, other_days = _weekly_schedule(selected)
    conflicts = find_conflicts(selected)
    unit_count = total_units(selected)
    unit_limit = max_units(student.previous_gpa)
    saved_codes = {
        row.course_code
        for row in SelectedCourse.query.filter_by(student_code=student.student_code)
    }
    priority_codes = saved_codes | {
        offering_data[item]["course_code"] for item in selected_ids if item in offering_data
    }
    priority_codes &= set(offerings_by_course)

    def _order(entry):
        course_code, course_offerings = entry
        term = course_offerings[0]["term_number"]
        return (
            course_code not in priority_codes,      # saved courses first
            term is None,                           # then by suggested term
            term or 0,
            course_offerings[0]["course_name"],
        )

    offerings_by_course = dict(sorted(offerings_by_course.items(), key=_order))
    priority_items = [
        (code, items) for code, items in offerings_by_course.items() if code in priority_codes
    ]
    other_groups = {}
    for code, items in offerings_by_course.items():
        if code not in priority_codes:
            other_groups.setdefault(items[0]["term_number"], []).append((code, items))
    context = _student_rule_context(student)
    unoffered = (
        Course.query.filter(
            Course.chart_id == _chart_id(student),
            Course.code.in_(saved_codes - set(offerings_by_course) - context["satisfied"]),
        )
        .order_by(Course.term_number.is_(None), Course.term_number, Course.name)
        .all()
        if saved_codes
        else []
    )
    planner_data = _planner_json(offerings_by_course, selected_ids, unit_limit)
    planner_data["autosave_ms"] = autosave_seconds() * 1000
    return (
        render_template(
            template,
            offerings_by_course=offerings_by_course,
            priority_codes=priority_codes,
            priority_items=priority_items,
            unoffered=unoffered,
            other_groups=other_groups,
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
