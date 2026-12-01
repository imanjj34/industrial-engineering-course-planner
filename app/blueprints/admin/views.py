import re
from functools import wraps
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
from ...models import Course, Offering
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
def login():
    if request.method == "POST":
        username = request.form.get("username", "")
        password = request.form.get("password", "")
        password_hash = current_app.config.get("ADMIN_PASSWORD_HASH")

        if (
            username == current_app.config.get("ADMIN_USERNAME")
            and password_hash
            and check_password_hash(password_hash, password)
        ):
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
        workbook = request.files.get("workbook")
        if workbook is None or not workbook.filename:
            errors.append({"sheet": "—", "row": "—", "message": "انتخاب فایل الزامی است."})
        elif Path(workbook.filename).suffix.casefold() != ".xlsx":
            errors.append(
                {"sheet": "—", "row": "—", "message": "فقط فایل با پسوند ‎.xlsx پذیرفته می‌شود."}
            )
        else:
            try:
                imported = import_courses_workbook(workbook.stream)
            except ExcelImportError as exc:
                errors = [_format_error(error) for error in exc.errors]
            else:
                flash(
                    "ورود اطلاعات انجام شد: "
                    f"{imported['courses']} درس، {imported['offerings']} گروه.",
                    "success",
                )
                return redirect(url_for("admin.upload"))

    return render_template("admin/upload.html", errors=errors)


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
    instructor_count = (
        db.session.query(func.count(func.distinct(Offering.instructor))).scalar() or 0
    )
    return render_template(
        "admin/stats.html",
        course_count=Course.query.count(),
        group_count=Offering.query.count(),
        instructor_count=instructor_count,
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
