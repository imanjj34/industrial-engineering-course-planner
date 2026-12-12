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
    Offering,
    PassedCourse,
    PreRegistered,
    PreRegisteredCourse,
    Student,
)
from ...services.charts import (
    AUTOSAVE_KEY,
    AUTOSAVE_MAX,
    AUTOSAVE_MIN,
    GUEST_MODE_KEY,
    HELP_KEY,
    get_setting,
    autosave_seconds,
    guest_mode_enabled,
    normalize_prefix,
    set_setting,
)
from ...services.help import (
    MAX_HELP_BYTES,
    current_help_markdown,
    default_help_markdown,
    render_markdown,
)
from ...services.excel_import import ExcelImportError, import_courses_workbook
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
    return render_template("admin/upload.html", errors=errors, charts=_chart_rows())


def _chart_rows():
    rows = []
    for chart in Chart.query.order_by(Chart.title).all():
        rows.append(
            {
                "chart": chart,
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

    if raw_chart.isdecimal() and db.session.get(Chart, int(raw_chart)) is not None:
        chart = db.session.get(Chart, int(raw_chart))
        created = False
    else:
        chart = Chart(title=title or (f"ورودی {prefix}" if prefix else "چارت جدید"))
        created = True
    if title and not created:
        chart.title = title
    if raw_prefix or created:
        clash = Chart.query.filter(Chart.entry_prefix == prefix) if prefix else None
        if clash is not None and any(item.id != chart.id for item in clash):
            return [_error(f"برای پیشوند {prefix} قبلاً چارت دیگری ثبت شده است.")]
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
    flash(
        f"چارت «{chart.title}»: {imported['courses']} درس و {imported['offerings']} گروه بارگذاری شد.",
        "success",
    )
    for warning in imported.get("warnings", ()):
        flash(warning, "warning")
    return []


@admin_bp.post("/charts/<int:chart_id>/delete")
@admin_required
def delete_chart(chart_id):
    chart = db.session.get(Chart, chart_id)
    if chart is None:
        abort(404)
    from ...models import (
        CourseAlternative,
        CourseCondition,
        CourseEquivalent,
        Dependency,
        Exam,
        Session,
    )

    offering_ids = [
        item for (item,) in db.session.query(Offering.id).filter_by(chart_id=chart_id)
    ]
    if offering_ids:
        for model in (Exam, Session):
            db.session.query(model).filter(model.offering_id.in_(offering_ids)).delete(
                synchronize_session=False
            )
        db.session.query(PreRegistered).filter(
            PreRegistered.offering_id.in_(offering_ids)
        ).delete(synchronize_session=False)
    for model in (Offering, Dependency, CourseCondition, CourseEquivalent,
                  CourseAlternative, Course):
        db.session.query(model).filter_by(chart_id=chart_id).delete(
            synchronize_session=False
        )
    Student.query.filter_by(chart_id=chart_id).update({"chart_id": None})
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
        flash("تنظیمات ذخیره شد؛ ورود مهمان " + ("روشن است." if enabled else "خاموش است."), "success")
        return redirect(url_for("admin.settings"))
    guests = Student.query.filter_by(is_guest=True).count()
    return render_template(
        "admin/settings.html",
        guest_mode=guest_mode_enabled(),
        guest_count=guests,
        autosave_seconds=autosave_seconds(),
        autosave_min=AUTOSAVE_MIN,
        autosave_max=AUTOSAVE_MAX,
    )


@admin_bp.route("/help", methods=("GET", "POST"))
@admin_required
def help_editor():
    text = current_help_markdown()
    if request.method == "POST":
        action = request.form.get("action", "save")
        if action == "reset":
            set_setting(HELP_KEY, "")
            flash("متن راهنما به نسخهٔ پیش‌فرض برگشت.", "success")
            return redirect(url_for("admin.help_editor"))
        upload_file = request.files.get("markdown_file")
        if upload_file is not None and upload_file.filename:
            if Path(upload_file.filename).suffix.casefold() not in {".md", ".markdown", ".txt"}:
                flash("فقط فایل ‎.md پذیرفته می‌شود.", "danger")
                return render_template("admin/help.html", text=text, preview=render_markdown(text))
            raw = upload_file.stream.read(MAX_HELP_BYTES + 1)
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                flash("فایل باید با رمزگذاری UTF-8 ذخیره شده باشد.", "danger")
                return render_template("admin/help.html", text=current_help_markdown(),
                                       preview=render_markdown(current_help_markdown()))
            if len(raw) > MAX_HELP_BYTES:
                flash("حجم فایل راهنما نباید از ۲۰۰ کیلوبایت بیشتر باشد.", "danger")
                return render_template("admin/help.html", text=current_help_markdown(),
                                       preview=render_markdown(current_help_markdown()))
        else:
            text = request.form.get("markdown", "")
            if len(text.encode("utf-8")) > MAX_HELP_BYTES:
                flash("حجم متن راهنما نباید از ۲۰۰ کیلوبایت بیشتر باشد.", "danger")
                return render_template("admin/help.html", text=text, preview=render_markdown(text))
        if action == "preview":
            return render_template("admin/help.html", text=text, preview=render_markdown(text))
        set_setting(HELP_KEY, text)
        flash("متن راهنما ذخیره شد.", "success")
        return redirect(url_for("admin.help_editor"))
    return render_template("admin/help.html", text=text, preview=render_markdown(text))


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
        db.session.query(Student, Chart.title)
        .outerjoin(Chart, Chart.id == Student.chart_id)
        .filter(Student.is_guest.is_(False))
        .order_by(Student.created_at.desc(), Student.student_code.asc())
        .offset((page - 1) * per_page)
        .limit(per_page)
        .all()
    )
    student_codes = [student.student_code for student, _ in student_records]

    passed_counts = dict(
        db.session.query(PassedCourse.student_code, func.count())
        .filter(PassedCourse.student_code.in_(student_codes))
        .group_by(PassedCourse.student_code)
        .all()
    )
    prereg_counts = dict(
        db.session.query(PreRegistered.student_code, func.count())
        .filter(PreRegistered.student_code.in_(student_codes))
        .group_by(PreRegistered.student_code)
        .all()
    )
    prereg_course_counts = dict(
        db.session.query(PreRegisteredCourse.student_code, func.count())
        .filter(PreRegisteredCourse.student_code.in_(student_codes))
        .group_by(PreRegisteredCourse.student_code)
        .all()
    )

    student_rows = []
    for student, chart_title in student_records:
        last_data_update = max(
            (
                timestamp
                for timestamp in (
                    student.transcript_at,
                    student.prereg_at,
                    student.profile_at,
                )
                if timestamp is not None
            ),
            default=None,
        )
        student_rows.append(
            {
                "student": student,
                "chart_title": chart_title,
                "passed_count": passed_counts.get(student.student_code, 0),
                "prereg_count": (
                    prereg_counts.get(student.student_code, 0)
                    + prereg_course_counts.get(student.student_code, 0)
                ),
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
