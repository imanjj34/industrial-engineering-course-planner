import os

import pytest

from app.services.golestan_parser import (
    GolestanParseError,
    ParsedGolestanPdf,
    _PdfPage,
    _TextSpan,
    normalize_text,
    parse_preregistration_pages,
    parse_transcript_pdf,
    parse_transcript_term_pages,
    _TermPage,
    _Word,
    _group_rows,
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



# ---- transcript: word-row fixtures that mimic the real pdfplumber output ----

def _row(top, code, passed=True, grade="18/5", practical=0, total=3, name_digit=None):
    """Words of one course row; x grows left→right like the real PDF (RTL)."""
    words = []
    if passed:
        words.append(_Word(155, top, "لوبق"))
    else:
        words.append(_Word(155, top, "مشخص"))
    words += [
        _Word(300, top, grade),
        _Word(346, top, str(practical)),
        _Word(376, top, str(total)),
    ]
    if name_digit:
        words.append(_Word(485, top, str(name_digit)))
    words += [_Word(520, top, "مان"), _Word(566, top, code), _Word(614, top, "01"), _Word(649, top, "1")]
    return words


def _summary(top, label_word, term, cumulative):
    return [
        _Word(250, top, f"{cumulative}:"),
        _Word(350, top, label_word),
        _Word(560, top, f"{term}:"),
        _Word(620, top, label_word),
    ]


def _term_page(rows, term_gpa, cumulative_gpa, term_units, cumulative_units, student="40343363"):
    words = [_Word(200, 10, student)]
    for index, row in enumerate(rows):
        words += [_Word(w.x, 100 + index * 10, w.text) for w in row]
    words += [
        _Word(270, 300, cumulative_gpa), _Word(305, 300, "لدعم"),
        _Word(572, 300, term_gpa), _Word(625, 300, "لدعم"),
    ] if term_gpa else [_Word(270, 300, cumulative_gpa), _Word(305, 300, "لدعم")]
    words += [_Word(w.x, 310, w.text) for w in _summary(0, "هدنارذگ", term_units, cumulative_units)]
    return _TermPage(width=700, rows=_group_rows(words))


def test_transcript_reads_codes_in_correct_digit_order_and_last_completed_gpa():
    pages = [
        _term_page([_row(0, "1414182", total=3), _row(0, "1614280", total=3)], "18/58:", "18/58:", 6, 6),
        _term_page(
            [_row(0, "2214341", total=2, name_digit=1), _row(0, "2228115", practical=1, total=2)],
            "17/09:", "17/79:", 4, 10,
        ),
        _term_page([_row(0, "2214042", passed=False)], None, "17/79:", 0, 10),
    ]
    parsed = parse_transcript_term_pages(pages)
    assert parsed.student_code == "40343363"
    assert parsed.course_codes == ("1414182", "1614280", "2214341", "2228115")
    assert parsed.gpa == 17.09
    assert parsed.units == parsed.reported_units == 10
    assert parsed.completed_terms == 2
    assert parsed.warnings == ()


def test_transcript_current_term_without_results_is_not_passed_or_counted_as_gpa():
    pages = [
        _term_page([_row(0, "1111111")], "15/50:", "15/50:", 3, 3),
        _term_page([_row(0, "2222222", passed=False)], None, "15/50:", 0, 3),
    ]
    parsed = parse_transcript_term_pages(pages)
    assert parsed.course_codes == ("1111111",)
    assert parsed.gpa == 15.5


def test_transcript_warns_when_units_do_not_match_report():
    pages = [_term_page([_row(0, "1111111", total=3)], "15/50:", "15/50:", 3, 5)]
    parsed = parse_transcript_term_pages(pages)
    assert any("نمی‌خواند" in warning for warning in parsed.warnings)


def test_transcript_requires_a_finished_term():
    with pytest.raises(GolestanParseError):
        parse_transcript_term_pages([_term_page([_row(0, "1111111", passed=False)], None, "10/00:", 0, 0)])


def test_transcript_rejects_missing_student_code():
    page = _term_page([_row(0, "1111111")], "15/50:", "15/50:", 3, 3, student="123")
    with pytest.raises(GolestanParseError):
        parse_transcript_term_pages([page])


def test_comprehensive_transcript_is_rejected_by_pdf_entry_point(monkeypatch):
    from app.services import golestan_parser

    page = _page("کارنامه کلی (غیررسمی) کد ملی", [], "")
    monkeypatch.setattr(golestan_parser, "_read_pdf_pages", lambda _bytes: [page])
    with pytest.raises(GolestanParseError, match="کارنامه کلی"):
        parse_transcript_pdf(b"%PDF-1.4")


# ---- optional check against the real, private Golestan files ----
_REAL = os.environ.get("GOLESTAN_SAMPLE_DIR")


@pytest.mark.skipif(not _REAL, reason="set GOLESTAN_SAMPLE_DIR to the folder holding real PDFs")
def test_real_transcript_files_if_available():
    with open(os.path.join(_REAL, "download2.pdf"), "rb") as handle:
        parsed = parse_transcript_pdf(handle.read())
    assert len(parsed.course_codes) >= 1
    assert all(len(code) == 7 for code in parsed.course_codes)
    assert parsed.units == parsed.reported_units
    assert parsed.warnings == ()


def test_transcript_units_survive_long_names_overflowing_into_the_unit_column():
    row = _row(0, "2214353", total=3, practical=1)
    row = [_Word(w.x, w.top, "3س") if w.x == 376 else w for w in row]  # glued "3" + name letter
    pages = [_term_page([row], "15/50:", "15/50:", 3, 3)]
    parsed = parse_transcript_term_pages(pages)
    assert parsed.units == 3 and parsed.warnings == ()
