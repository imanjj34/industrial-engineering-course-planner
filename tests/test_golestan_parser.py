import pytest

from app.services.golestan_parser import (
    GolestanParseError,
    ParsedGolestanPdf,
    _PdfPage,
    _TextSpan,
    normalize_text,
    parse_preregistration_pages,
    parse_transcript_pages,
)


def _page(text, rows, summary, image=False):
    normalized_text = normalize_text(text + "\n" + summary)
    spans = [_TextSpan(100, 5, "تعداد واحد")]
    layout_codes = []
    for index, (code, status, units) in enumerate(rows):
        y = 20 + index * 10
        layout_codes.append(code)
        spans.extend(
            [
                _TextSpan(200, y, code),
                _TextSpan(120, y, str(units)),
            ]
        )
        if status:
            spans.append(_TextSpan(300, y, status))
    return _PdfPage(
        text=normalized_text,
        layout="\n".join(layout_codes),
        spans=tuple(spans),
        has_image=image,
    )


def test_normalize_text_handles_arabic_letters_persian_digits_and_rtl_compatibility():
    assert normalize_text("ي ك ۱۲۳٤٥") == "ی ک 12345"


def test_transcript_uses_only_passed_courses_and_last_completed_term_gpa():
    pages = [
        _page(
            "کارنامه دانشجو کد دانشجویی ۱۲۳۴۵۶۷۸\nمعدل ترم 14.5",
            [("1111111", "عادی اعلام شده قبول", 3)],
            "7 واحد گذرانده کل تا این ترم",
        ),
        _page(
            "کارنامه دانشجو کد دانشجویی ۱۲۳۴۵۶۷۸\nمعدل ترم 16.25",
            [
                ("1111111", "عادی اعلام شده قبول", 3),
                ("2222222", "عادی اعلام شده قبول", 4),
            ],
            "7 واحد گذرانده کل تا این ترم",
        ),
        _page(
            "کارنامه دانشجو کد دانشجویی ۱۲۳۴۵۶۷۸\nمعدل ترم 19",
            [
                ("3333333", "نامشخص اع نش", 2),
                ("4444444", "مردود", 1),
            ],
            "7 واحد گذرانده کل تا این ترم",
        ),
    ]

    parsed = parse_transcript_pages(pages)

    assert parsed.source == "transcript"
    assert parsed.student_code == "12345678"
    assert parsed.course_codes == ("1111111", "2222222")
    assert parsed.gpa == 16.25
    assert parsed.units == parsed.reported_units == 7
    assert parsed.warnings == ()


def test_preregistration_sums_practical_and_regular_units_and_normalizes_reversed_total():
    page = _page(
        "نتیجه ثبت‌نام مقدماتی",
        [
            ("1234567", None, 1),
            ("2345678", None, 0),
        ],
        "۱۲ تعداد واحد اخذ شده",
    )
    page = _PdfPage(
        text=page.text,
        layout=page.layout,
        spans=(
            _TextSpan(100, 5, "تعداد واحد"),
            _TextSpan(120, 20, "1"),
            _TextSpan(140, 20, "2"),
            _TextSpan(200, 20, "1234567"),
            _TextSpan(120, 30, "0"),
            _TextSpan(140, 30, "18"),
            _TextSpan(200, 30, "2345678"),
        ),
        has_image=False,
    )

    parsed = parse_preregistration_pages([page])

    assert parsed.source == "preregistration"
    assert parsed.student_code is None
    assert parsed.course_codes == ("1234567", "2345678")
    assert parsed.gpa is None
    assert parsed.units == parsed.reported_units == 21
    assert parsed.warnings == ()


def test_preregistration_warns_when_reported_units_do_not_match():
    page = _page(
        "نتیجه ثبت‌نام مقدماتی",
        [("1234567", None, 3), ("2345678", None, 4)],
        "11 تعداد واحد اخذ شده",
    )

    parsed = parse_preregistration_pages([page])

    assert parsed.units == 7
    assert parsed.reported_units == 11
    assert parsed.warnings


def test_comprehensive_transcript_is_rejected():
    page = _page(
        "کارنامه کلی کد ملی ۱۲۳۴۵۶۷۸۹۰",
        [],
        "",
        image=True,
    )

    with pytest.raises(GolestanParseError, match="کارنامه کلی"):
        parse_transcript_pages([page])
