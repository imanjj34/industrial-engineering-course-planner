from io import BytesIO

import pytest
from openpyxl import Workbook

from app import create_app
from app.extensions import db
from app.models import Course, Dependency, Offering, Session
from app.services.excel_import import ExcelImportError, import_courses_workbook
from scripts.generate_sample_excel import generate_sample_excel


@pytest.fixture
def app():
    application = create_app(
        {
            "TESTING": True,
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "SQLALCHEMY_TRACK_MODIFICATIONS": False,
        }
    )
    with application.app_context():
        assert application.config["SQLALCHEMY_DATABASE_URI"] == "sqlite://"
        db.create_all()
        yield application
        db.session.remove()
        db.drop_all()


def make_workbook(courses=None, dependencies=None, offerings=None, include_term=False):
    workbook = Workbook()
    course_sheet = workbook.active
    course_sheet.title = "دروس"
    headers = ["کد درس", "نام درس", "واحد کل", "واحد عملی", "نوع"]
    if include_term:
        headers.append("ترم")
    course_sheet.append(headers)
    for row in courses or [("1234567", "ریاضی", 3, 0, "پایه")]:
        course_sheet.append(row)

    dependency_sheet = workbook.create_sheet("وابستگی‌ها")
    dependency_sheet.append(["کد درس", "کد مرتبط", "نوع وابستگی"])
    for row in dependencies or []:
        dependency_sheet.append(row)

    offering_sheet = workbook.create_sheet("ارائه‌ها")
    offering_sheet.append(
        ["کد درس", "گروه", "استاد", "روز", "ساعت شروع", "ساعت پایان", "هفته"]
    )
    for row in offerings or [("1234567", "01", "دکتر الف", "شنبه", "08:00", "09:30", None)]:
        offering_sheet.append(row)

    output = BytesIO()
    workbook.save(output)
    output.seek(0)
    return output


def test_import_persists_all_rows_and_optional_sessions_in_one_call(app):
    source = make_workbook(
        courses=[
            ("1234567", "ریاضی", 3, 0, "پایه"),
            ("2345678", "آمار", 3, 0, "اصلی"),
        ],
        dependencies=[("2345678", "1234567", "prereq")],
        offerings=[
            ("2345678", "01", "دکتر الف", "شنبه", "08:00", "09:30", "زوج"),
            ("2345678", "02", "دکتر ب", None, None, None, None),
        ],
    )

    with app.app_context():
        result = import_courses_workbook(source)
        assert result == {
            "courses": 2,
            "dependencies": 1,
            "offerings": 2,
            "sessions": 1,
        }
        assert Course.query.count() == 2
        assert Dependency.query.count() == 1
        assert Offering.query.count() == 2
        assert Session.query.one().week_parity == "even"


def test_generated_sample_workbook_can_be_imported(app, tmp_path):
    source = generate_sample_excel(tmp_path / "sample.xlsx")
    with app.app_context():
        result = import_courses_workbook(source)

        assert result == {
            "courses": 15,
            "dependencies": 10,
            "offerings": 8,
            "sessions": 8,
        }
        assert Course.query.filter_by(term_number=1).count() == 3


def test_optional_course_term_is_imported_and_validated(app):
    source = make_workbook(
        courses=[("1234567", "ریاضی", 3, 0, "پایه", 2)],
        include_term=True,
    )
    with app.app_context():
        import_courses_workbook(source)
        assert Course.query.one().term_number == 2

    invalid_source = make_workbook(
        courses=[("1234567", "ریاضی", 3, 0, "پایه", 0)],
        include_term=True,
    )
    with app.app_context(), pytest.raises(ExcelImportError) as caught:
        import_courses_workbook(invalid_source)
    assert "شماره ترم باید عدد صحیح مثبت باشد" in str(caught.value)


@pytest.mark.parametrize(
    ("courses", "dependencies", "offerings", "expected"),
    [
        (
            [("1234567", "ریاضی", 3, 0, "پایه"), ("2345678", "آمار", 3, 0, "اصلی")],
            [("1234567", "2345678", "prereq"), ("2345678", "1234567", "prereq")],
            [],
            "چرخه در پیش‌نیازها",
        ),
        (
            [("1234567", "ریاضی", 3, 0, "پایه")],
            [("1234567", "7654321", "coreq")],
            [],
            "در شیت دروس وجود ندارد",
        ),
        (
            [("1234567", "ریاضی", 3, 0, "پایه")],
            [],
            [("1234567", "01", "دکتر الف", "شنبه", "25:90", "09:30", None)],
            "ساعت شروع یا پایان نامعتبر",
        ),
        (
            [("1234567", "ریاضی", 3, 0, "پایه"), ("1234567", "ریاضی", 3, 0, "پایه")],
            [],
            [],
            "ردیف تکراری برای کد درس",
        ),
        (
            [("1234567", "ریاضی", 3, 0, "پایه")],
            [],
            [
                ("1234567", "01", "دکتر الف", None, None, None, None),
                ("1234567", "01", "دکتر الف", None, None, None, None),
            ],
            "ارائه تکراری",
        ),
    ],
)
def test_invalid_workbook_reports_persian_sheet_and_row_without_writing(
    app, courses, dependencies, offerings, expected
):
    source = make_workbook(courses, dependencies, offerings)
    with app.app_context():
        with pytest.raises(ExcelImportError) as caught:
            import_courses_workbook(source)
        message = str(caught.value)
        assert expected in message
        assert "شیت «" in message
        assert "ردیف " in message
        assert Course.query.count() == 0
        assert Dependency.query.count() == 0
        assert Offering.query.count() == 0
        assert Session.query.count() == 0


def test_invalid_dependency_code_is_reported_with_its_source_row(app):
    source = make_workbook(
        courses=[("1234567", "ریاضی", 3, 0, "پایه")],
        dependencies=[("1234567", "7654321", "prereq")],
    )
    with app.app_context(), pytest.raises(ExcelImportError) as caught:
        import_courses_workbook(source)

    assert "شیت «وابستگی‌ها»، ردیف 2" in str(caught.value)
