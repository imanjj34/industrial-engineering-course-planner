import math
import re
from functools import wraps

from flask import flash, redirect, render_template, request, session, url_for

from ...extensions import db, limiter
from ...models import (
    Course,
    Dependency,
    Offering,
    PassedCourse,
    PreRegistered,
    Student,
)
from ...services.rules import available_courses, max_units, resolve_selection, total_units
from . import student_bp


_STUDENT_CODE_PATTERN = re.compile(r"^[0-9]{8,12}$")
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
    )


@student_bp.route("/courses", methods=("GET", "POST"))
@student_required
def courses():
    student_code = session["student_code"]
    student = db.session.get(Student, student_code)
    all_courses = Course.query.order_by(
        Course.term_number.is_(None), Course.term_number, Course.name
    ).all()
    dependencies = Dependency.query.all()
    passed_codes = {
        row.course_code
        for row in PassedCourse.query.filter_by(student_code=student_code)
    }
    preregistered_codes = {
        course_code
        for (course_code,) in db.session.query(Offering.course_code)
        .join(PreRegistered, PreRegistered.offering_id == Offering.id)
        .filter(PreRegistered.student_code == student_code)
    }
    availability = available_courses(
        all_courses, dependencies, passed_codes, preregistered_codes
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


def _normalize_student_code(value):
    normalized = (value or "").strip().translate(_DIGIT_TRANSLATION)
    return normalized if _STUDENT_CODE_PATTERN.fullmatch(normalized) else None


def _parse_gpa(value):
    try:
        gpa = float((value or "").strip().translate(_DIGIT_TRANSLATION))
    except ValueError:
        return None
    return gpa if math.isfinite(gpa) else None
