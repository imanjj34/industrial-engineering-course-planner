import re
from functools import wraps
import hmac
from pathlib import Path

from flask import (
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from sqlalchemy import func
from werkzeug.security import check_password_hash

from ...extensions import db, limiter
from ...models import (
    Chart,
    Course,
    DraftPlan,
    Major,
    Offering,
    PassedCourse,
    PreliminaryPlan,
    Student,
)
from ...services.charts import (
    AUTOSAVE_KEY,
    AUTOSAVE_MAX,
    AUTOSAVE_MIN,
    GUEST_MODE_KEY,
    get_setting,
    autosave_seconds,
    guest_mode_enabled,
    normalize_prefix,
    set_setting,
)
from ...services.excel_import import ExcelImportError, import_courses_workbook
from ...services.majors import DEFAULT_MAJOR_TITLE
from ...services.registration import main_registration_open, set_main_registration_open
from ...services.schedule_import import (
    MODE_MERGE,
    MODE_REPLACE,
    ScheduleImportError,
    apply_schedule,
    read_groups,
)
from . import admin_bp


_ERROR_PATTERN = re.compile(r"^شیت «(.+)»، ردیف (\d+): (.+)$")


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("admin_authenticated"):
            return redirect(url_for("admin.login", next=request.endpoint))
        return view(*args, **kwargs)

    return wrapped


@admin_bp.route("/login", methods=("GET", "POST"))
@limiter.limit("5 per minute", methods=("POST",))
@limiter.limit("30 per hour", methods=("POST",))
def login():
    if request.method == "POST":
        username = request.form.get("username", "")
        password = request.form.get("password", "")
        password_hash = current_app.config.get("ADMIN_PASSWORD_HASH")

        expected = current_app.config.get("ADMIN_USERNAME") or ""
        # both checks always run, in constant time, so neither the user name
        # nor the password can be guessed from response timing
        name_ok = hmac.compare_digest(username.encode("utf-8"), expected.encode("utf-8"))
        password_ok = bool(password_hash) and check_password_hash(password_hash, password)
        if name_ok and password_ok:
            session.clear()
            session["admin_authenticated"] = True
            flash("با موفقیت وارد شدید.", "success")
            return redirect(url_for("admin.upload"))
        flash("نام کاربری یا رمز عبور نادرست است.", "danger")

    return render_template("admin/login.html")


@admin_bp.post("/logout")
@admin_required
def logout():
    session.clear()
    flash("از حساب کاربری خارج شدید.", "success")
    return redirect(url_for("admin.login"))


@admin_bp.route("/", methods=("GET", "POST"))
@admin_required
def upload():
    errors = []
    if request.method == "POST":
        errors = _handle_upload()
        if not errors:
            return redirect(url_for("admin.upload"))
    selected_major = request.args.get("major", type=int)
    return render_template(
        "admin/upload.html",
        errors=errors,
        charts=_chart_rows(),
        majors=Major.query.order_by(Major.title).all(),
        selected_major=selected_major,
    )


def _chart_rows():
    rows = []
    major_titles = dict(db.session.query(Major.id, Major.title))
    for chart in Chart.query.order_by(Chart.major_id, Chart.title).all():
        rows.append(
            {
                "chart": chart,
                "major": major_titles.get(chart.major_id),
                "courses": Course.query.filter_by(chart_id=chart.id).count(),
                "groups": Offering.query.filter_by(chart_id=chart.id).count(),
                "students": Student.query.filter_by(chart_id=chart.id).count(),
            }
        )
    return rows


def _error(message):
    return {"sheet": "—", "row": "—", "message": message}


def _handle_upload():
    workbook = request.files.get("workbook")
    if workbook is None or not workbook.filename:
        return [_error("انتخاب فایل الزامی است.")]
    if Path(workbook.filename).suffix.casefold() != ".xlsx":
        return [_error("فقط فایل با پسوند ‎.xlsx پذیرفته می‌شود.")]

    raw_chart = request.form.get("chart_id", "new")
    title = (request.form.get("title") or "").strip()
    raw_elective = (request.form.get("elective_units") or "").strip()
    elective_units = None
    if raw_elective:
        if not raw_elective.isdecimal() or not 0 <= int(raw_elective) <= 80:
            return [_error("واحد اختیاری لازم باید عددی بین ۰ تا ۸۰ باشد (یا خالی برای مقدار پیش‌فرض).")]
        elective_units = int(raw_elective)
    raw_prefix = (request.form.get("entry_prefix") or "").strip()
    prefix = normalize_prefix(raw_prefix) if raw_prefix else None
    if raw_prefix and prefix is None:
        return [_error("سه رقم اول کد دانشجویی باید دقیقاً سه رقم باشد (مثل 403).")]

    existing = db.session.get(Chart, int(raw_chart)) if raw_chart.isdecimal() else None
    if existing is not None:
        chart = existing
        created = False
        major_id = chart.major_id
    else:
        chart = None
        created = True
        major_id, major_error = _resolve_major()
        if major_error:
            return [_error(major_error)]
        chart = Chart(
            major_id=major_id,
            title=title or (f"ورودی {prefix}" if prefix else "چارت جدید"),
        )
    if title and not created:
        chart.title = title
    if raw_prefix or created:
        clash = Chart.query.filter(
            Chart.entry_prefix == prefix, Chart.major_id == major_id
        ) if prefix else None
        if clash is not None and any(item.id != chart.id for item in clash):
            return [_error(f"برای پیشوند {prefix} در این رشته قبلاً چارت دیگری ثبت شده است.")]
        chart.entry_prefix = prefix
    if raw_elective or created:
        chart.elective_units = elective_units
    if created:
        db.session.add(chart)
    db.session.flush()

    try:
        imported = import_courses_workbook(workbook.stream, chart_id=chart.id)
    except ExcelImportError as exc:
        db.session.rollback()
        return [_format_error(error) for error in exc.errors]
    if not raw_elective and imported.get("elective_units") is not None:
        # the workbook knows how many elective units the chart needs (sheet «تنظیمات چارت»)
        chart.elective_units = imported["elective_units"]
        db.session.commit()
    flash(
        f"چارت «{chart.title}»: {imported['courses']} درس و {imported['offerings']} گروه بارگذاری شد."
        + (f" ({imported['tracks']} گرایش)" if imported.get("tracks") else ""),
        "success",
    )
    for warning in imported.get("warnings", ()):
        flash(warning, "warning")
    return []


def _resolve_major():
    """Major for a new chart: an existing one, a new one, or the default."""
    raw = (request.form.get("major_id") or "").strip()
    if raw.isdecimal():
        major = db.session.get(Major, int(raw))
        if major is None:
            return None, "رشتهٔ انتخاب‌شده وجود ندارد."
        return major.id, None
    new_title = (request.form.get("new_major_title") or "").strip()
    if raw == "new" and not new_title:
        return None, "نام رشتهٔ جدید را بنویسید."
    title = new_title or DEFAULT_MAJOR_TITLE
    major = Major.query.filter_by(title=title).first()
    if major is None:
        major = Major(title=title[:200])
        db.session.add(major)
        db.session.flush()
    return major.id, None


def _delete_chart_data(chart_id):
    from ...models import (
        CourseAlternative,
        CourseCondition,
        CourseEquivalent,
        Dependency,
        Exam,
        Session,
        Track,
        TrackCourse,
    )

    offering_ids = [
        item for (item,) in db.session.query(Offering.id).filter_by(chart_id=chart_id)
    ]
    if offering_ids:
        for model in (Exam, Session):
            db.session.query(model).filter(model.offering_id.in_(offering_ids)).delete(
                synchronize_session=False
            )
    for model in (Offering, Dependency, CourseCondition, CourseEquivalent,
                  CourseAlternative, Course, TrackCourse, Track):
        db.session.query(model).filter_by(chart_id=chart_id).delete(
            synchronize_session=False
        )
    # drafts point at groups of the deleted catalog
    codes = [c for (c,) in db.session.query(Student.student_code).filter_by(chart_id=chart_id)]
    if codes:
        DraftPlan.query.filter(DraftPlan.student_code.in_(codes)).delete(
            synchronize_session=False
        )
    Student.query.filter_by(chart_id=chart_id).update({"chart_id": None, "track_id": None})


@admin_bp.route("/majors", methods=("GET", "POST"))
@admin_required
def majors():
    if request.method == "POST":
        title = (request.form.get("title") or "").strip()
        if not title:
            flash("نام رشته را بنویسید.", "danger")
        elif len(title) > 200:
            flash("نام رشته بیش از ۲۰۰ نویسه است.", "danger")
        elif Major.query.filter_by(title=title).first() is not None:
            flash("رشته‌ای با این نام وجود دارد.", "danger")
        else:
            major = Major(title=title)
            db.session.add(major)
            db.session.commit()
            flash(f"رشتهٔ «{title}» ساخته شد؛ حالا برایش چارت (ورودی) اضافه کنید.", "success")
            return redirect(url_for("admin.upload", major=major.id))
        return redirect(url_for("admin.majors"))
    rows = []
    for major in Major.query.order_by(Major.title).all():
        rows.append(
            {
                "major": major,
                "charts": [
                    row for row in _chart_rows() if row["chart"].major_id == major.id
                ],
                "students": Student.query.filter_by(major_id=major.id).count(),
            }
        )
    return render_template("admin/majors.html", rows=rows)


@admin_bp.post("/majors/<int:major_id>/rename")
@admin_required
def rename_major(major_id):
    major = db.session.get(Major, major_id)
    if major is None:
        abort(404)
    title = (request.form.get("title") or "").strip()
    other = Major.query.filter(Major.title == title, Major.id != major_id).first()
    if not title or len(title) > 200:
        flash("نام رشته معتبر نیست.", "danger")
    elif other is not None:
        flash("رشته‌ای با این نام وجود دارد.", "danger")
    else:
        major.title = title
        db.session.commit()
        flash("نام رشته تغییر کرد.", "success")
    return redirect(url_for("admin.majors"))


@admin_bp.post("/majors/<int:major_id>/delete")
@admin_required
def delete_major(major_id):
    major = db.session.get(Major, major_id)
    if major is None:
        abort(404)
    for chart in Chart.query.filter_by(major_id=major_id).all():
        _delete_chart_data(chart.id)
        db.session.delete(chart)
    # students of this major choose again; their saved data belonged to its catalog
    codes = [c for (c,) in db.session.query(Student.student_code).filter_by(major_id=major_id)]
    if codes:
        for model in (PassedCourse, DraftPlan, PreliminaryPlan):
            model.query.filter(model.student_code.in_(codes)).delete(synchronize_session=False)
    Student.query.filter_by(major_id=major_id).update(
        {"major_id": None, "chart_id": None, "track_id": None, "passed_units": None}
    )
    title = major.title
    db.session.delete(major)
    db.session.commit()
    flash(f"رشتهٔ «{title}» با همهٔ چارت‌هایش حذف شد.", "success")
    return redirect(url_for("admin.majors"))


@admin_bp.route("/schedule", methods=("GET", "POST"))
@admin_required
def schedule():
    """Refresh groups, class times and exams of the whole site from the Golestan export."""
    report = None
    errors = []
    chart_rows = _chart_rows()
    if request.method == "POST":
        report, errors = _handle_schedule(chart_rows)
    return render_template(
        "admin/schedule.html",
        charts=chart_rows,
        report=report,
        errors=errors,
        MODE_REPLACE=MODE_REPLACE,
        MODE_MERGE=MODE_MERGE,
        form=request.form if request.method == "POST" else {},
    )


def _handle_schedule(chart_rows):
    upload = request.files.get("schedule")
    if upload is None or not upload.filename:
        return None, ["انتخاب فایل الزامی است."]
    if Path(upload.filename).suffix.casefold() != ".xlsx":
        return None, ["فقط فایل با پسوند ‎.xlsx پذیرفته می‌شود."]
    valid_ids = {row["chart"].id for row in chart_rows}
    chosen = {int(v) for v in request.form.getlist("chart_ids") if v.isdecimal()} & valid_ids
    if not chosen:
        return None, ["دست‌کم یک چارت را انتخاب کنید."]
    mode = request.form.get("mode", MODE_REPLACE)
    dry_run = request.form.get("action") != "apply"
    raw_minutes = (request.form.get("desc_minutes") or "120").strip()
    if not raw_minutes.isdecimal() or not 30 <= int(raw_minutes) <= 480:
        return None, ["مدت پیش‌فرض امتحان باید عددی بین ۳۰ تا ۴۸۰ دقیقه باشد."]
    try:
        groups = read_groups(upload.stream)
        report = apply_schedule(
            groups,
            chart_ids=chosen,
            mode=mode,
            dry_run=dry_run,
            desc_minutes=int(raw_minutes),
            use_desc=request.form.get("use_desc") == "on",
        )
    except ScheduleImportError as exc:
        return None, [str(exc)]
    if not dry_run:
        flash(
            f"برنامهٔ ارائه برای {len(report['charts'])} چارت به‌روز شد "
            f"({report['input_groups']} گروه در فایل).",
            "success",
        )
    return report, []


@admin_bp.post("/charts/<int:chart_id>/delete")
@admin_required
def delete_chart(chart_id):
    chart = db.session.get(Chart, chart_id)
    if chart is None:
        abort(404)
    _delete_chart_data(chart_id)
    title = chart.title
    db.session.delete(chart)
    db.session.commit()
    flash(f"چارت «{title}» حذف شد.", "success")
    return redirect(url_for("admin.upload"))


@admin_bp.route("/settings", methods=("GET", "POST"))
@admin_required
def settings():
    if request.method == "POST":
        raw = (request.form.get("autosave_seconds") or "").strip()
        if not raw.isdecimal() or not AUTOSAVE_MIN <= int(raw) <= AUTOSAVE_MAX:
            flash(f"فاصلهٔ ذخیره خودکار باید عددی بین {AUTOSAVE_MIN} تا {AUTOSAVE_MAX} ثانیه باشد.", "danger")
            return redirect(url_for("admin.settings"))
        enabled = request.form.get("guest_mode") == "on"
        set_setting(GUEST_MODE_KEY, "1" if enabled else "0")
        set_setting(AUTOSAVE_KEY, raw)
        main_open = request.form.get("main_registration_open") == "on"
        set_main_registration_open(main_open)
        flash(
            "تنظیمات ذخیره شد؛ ورود مهمان " + ("روشن" if enabled else "خاموش")
            + " و ثبت‌نام اصلی " + ("باز" if main_open else "بسته") + " است.",
            "success",
        )
        return redirect(url_for("admin.settings"))
    guests = Student.query.filter_by(is_guest=True).count()
    return render_template(
        "admin/settings.html",
        main_open=main_registration_open(),
        guest_mode=guest_mode_enabled(),
        guest_count=guests,
        autosave_seconds=autosave_seconds(),
        autosave_min=AUTOSAVE_MIN,
        autosave_max=AUTOSAVE_MAX,
    )


@admin_bp.get("/sample.xlsx")
@admin_required
def sample_workbook():
    sample_path = Path(current_app.root_path).parent / "samples" / "sample_courses.xlsx"
    if not sample_path.is_file():
        abort(404)
    return send_file(
        sample_path,
        as_attachment=True,
        download_name="نمونه-دروس.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@admin_bp.get("/stats")
@admin_required
def stats():
    per_page = 50
    student_count = Student.query.filter_by(is_guest=False).count()
    guest_count = Student.query.filter_by(is_guest=True).count()
    page_count = max((student_count + per_page - 1) // per_page, 1)
    page = min(max(request.args.get("page", 1, type=int) or 1, 1), page_count)

    student_records = (
        db.session.query(Student, Chart.title, Major.title)
        .outerjoin(Chart, Chart.id == Student.chart_id)
        .outerjoin(Major, Major.id == Student.major_id)
        .filter(Student.is_guest.is_(False))
        .order_by(Student.created_at.desc(), Student.student_code.asc())
        .offset((page - 1) * per_page)
        .limit(per_page)
        .all()
    )
    student_codes = [record[0].student_code for record in student_records]

    passed_counts = dict(
        db.session.query(PassedCourse.student_code, func.count())
        .filter(PassedCourse.student_code.in_(student_codes))
        .group_by(PassedCourse.student_code)
        .all()
    )

    student_rows = []
    for student, chart_title, major_title in student_records:
        last_data_update = max(
            (
                timestamp
                for timestamp in (student.profile_at,)
                if timestamp is not None
            ),
            default=None,
        )
        student_rows.append(
            {
                "student": student,
                "chart_title": chart_title,
                "major_title": major_title,
                "passed_count": passed_counts.get(student.student_code, 0),
                "last_data_update": last_data_update,
            }
        )

    instructor_count = (
        db.session.query(func.count(func.distinct(Offering.instructor))).scalar() or 0
    )
    return render_template(
        "admin/stats.html",
        course_count=Course.query.count(),
        group_count=Offering.query.count(),
        instructor_count=instructor_count,
        charts=_chart_rows(),
        major_count=Major.query.count(),
        student_count=student_count,
        guest_count=guest_count,
        student_rows=student_rows,
        current_page=page,
        page_count=page_count,
    )


@admin_bp.app_errorhandler(413)
def request_entity_too_large(_error):
    if request.blueprint == "admin":
        return (
            render_template(
                "admin/upload.html",
                errors=[
                    {
                        "sheet": "—",
                        "row": "—",
                        "message": (
                            "حجم فایل از حد مجاز "
                            f"{current_app.config['MAX_CONTENT_LENGTH'] // (1024 * 1024)} "
                            "مگابایت بیشتر است."
                        ),
                    }
                ],
            ),
            413,
        )
    return "حجم درخواست بیش از حد مجاز است.", 413


def _format_error(error):
    match = _ERROR_PATTERN.match(error)
    if match:
        return {"sheet": match.group(1), "row": match.group(2), "message": match.group(3)}
    return {"sheet": "—", "row": "—", "message": error}
