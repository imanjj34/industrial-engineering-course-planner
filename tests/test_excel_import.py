from io import BytesIO

import pytest
from openpyxl import Workbook

from app import create_app
from app.extensions import db
from app.models import Chart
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
        db.session.add(Chart(id=1, title="چارت آزمایشی", entry_prefix="123"))
        db.session.commit()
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
        result = {key: result[key] for key in ("courses", "dependencies", "offerings", "sessions")}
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

        result = {key: result[key] for key in ("courses", "dependencies", "offerings", "sessions")}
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


def _workbook_with_extra_sheets(tmp_path):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "دروس"
    ws.append(["کد درس", "نام درس", "واحد کل", "واحد عملی", "نوع", "ترم", "توضیح"])
    ws.append(["1234567", "ریاضی", 3, 0, "پایه", 1, None])
    ws.append(["2345678", "کارورزی", 0, 0, "مازاد کارورزی", None, None])
    ws = wb.create_sheet("وابستگی‌ها")
    ws.append(["کد درس", "کد مرتبط", "نوع وابستگی"])
    ws = wb.create_sheet("ارائه‌ها")
    ws.append(["کد درس", "گروه", "استاد", "روز", "ساعت شروع", "ساعت پایان", "هفته", "نوع جلسه", "مکان", "جنسیت"])
    ws.append(["1234567", "01", "دکتر الف", "شنبه", "08:00", "10:00", None, "نظری", "کلاس 1", "مختلط"])
    ws.append(["1234567", "01", "دکتر الف", "سه\u200cشنبه", "08:00", "10:00", None, "نظری", "کلاس 1", "مختلط"])
    ws = wb.create_sheet("امتحان‌ها")
    ws.append(["کد درس", "گروه", "نوع امتحان", "تاریخ", "ساعت شروع", "ساعت پایان"])
    ws.append(["1234567", "01", "پایان\u200cترم", "1405/10/24", "08:00", "10:00"])
    ws.append(["1234567", "99", "پایان\u200cترم", "1405/10/24", "08:00", "10:00"])
    ws = wb.create_sheet("شرایط‌خاص")
    ws.append(["کد درس", "نوع شرط", "مقدار", "الزام", "توضیح"])
    ws.append(["1234567", "min_units", 60, "الزامی", "گذراندن ۶۰ واحد"])
    ws = wb.create_sheet("معادل‌ها")
    ws.append(["کد درس", "کد درس معادل", "نام درس معادل", "توضیح"])
    ws.append(["1234567", "1111111+2222222", "ترکیبی", None])
    path = tmp_path / "extra.xlsx"
    wb.save(path)
    return path


def test_group_with_several_rows_is_one_offering_with_several_sessions(app, tmp_path):
    from app.models import Exam, Offering, Session

    with app.app_context():
        result = import_courses_workbook(_workbook_with_extra_sheets(tmp_path))
        assert result["offerings"] == 1 and result["sessions"] == 2
        offering = Offering.query.one()
        assert offering.gender == "مختلط"
        assert sorted(item.day for item in offering.sessions) == ["سه\u200cشنبه", "شنبه"]
        assert Session.query.first().location == "کلاس 1"


def test_exams_are_converted_from_jalali_and_orphan_groups_only_warn(app, tmp_path):
    from datetime import date

    from app.models import Exam

    with app.app_context():
        result = import_courses_workbook(_workbook_with_extra_sheets(tmp_path))
        assert Exam.query.one().date == date(2027, 1, 14)  # 1405/10/24
        assert result["exams"] == 1 and len(result["warnings"]) == 1


def test_conditions_equivalents_and_zero_unit_courses_are_imported(app, tmp_path):
    from app.models import CourseCondition, CourseEquivalent

    with app.app_context():
        result = import_courses_workbook(_workbook_with_extra_sheets(tmp_path))
        assert result["courses"] == 2
        condition = CourseCondition.query.one()
        assert (condition.kind, condition.value, condition.mandatory) == ("min_units", 60, True)
        assert CourseEquivalent.query.one().equivalent_codes == "1111111+2222222"


def test_second_upload_replaces_the_previous_catalog(app, tmp_path):
    from app.models import Course

    with app.app_context():
        import_courses_workbook(_workbook_with_extra_sheets(tmp_path))
        import_courses_workbook(_workbook_with_extra_sheets(tmp_path))
        assert Course.query.count() == 2


def test_alternative_groups_are_imported_and_need_two_courses(app, tmp_path):
    import openpyxl

    from app.models import CourseAlternative

    path = _workbook_with_extra_sheets(tmp_path)
    wb = openpyxl.load_workbook(path)
    wb["دروس"].append(["3456789", "درس دوم", 2, 0, "عمومی", 1, None])
    ws = wb.create_sheet("جایگزین‌ها")
    ws.append(["نام گروه جایگزین", "کد درس"])
    ws.append(["گروه الف", "1234567"])
    ws.append(["گروه الف", "3456789"])
    wb.save(path)
    with app.app_context():
        assert import_courses_workbook(path)["alternatives"] == 2
        assert CourseAlternative.query.count() == 2

    ws.append(["گروه تک", "2345678"])
    wb.save(path)
    with app.app_context():
        with pytest.raises(ExcelImportError, match="حداقل دو درس"):
            import_courses_workbook(path)
