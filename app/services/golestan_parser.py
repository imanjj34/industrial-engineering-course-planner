import re
import unicodedata
from dataclasses import dataclass
from io import BytesIO
from itertools import combinations
from math import isfinite

import pdfplumber
from pypdf import PdfReader
from pypdf.errors import PdfReadError


_COURSE_CODE = re.compile(r"(?<!\d)(\d{7})(?!\d)")
_RESULT = re.compile(
    r"(نامشخص|مردود|رد\s*شده|حذف\s*شده|غایب|ناتمام|قبول)"
    r"(?![\u0600-\u06ff])"
)
_DIGIT_TRANSLATION = {
    ord(character): str(index)
    for digits in ("۰۱۲۳۴۵۶۷۸۹", "٠١٢٣٤٥٦٧٨٩")
    for index, character in enumerate(digits)
}
_DIGIT_TRANSLATION.update(
    {
        ord("ي"): "ی",
        ord("ى"): "ی",
        ord("ك"): "ک",
        ord("ھ"): "ه",
        ord("\u200c"): " ",
        ord("\u200e"): None,
        ord("\u200f"): None,
        ord("\u202a"): None,
        ord("\u202b"): None,
        ord("\u202c"): None,
        ord("\u202d"): None,
        ord("\u202e"): None,
    }
)


class GolestanParseError(ValueError):
    pass


@dataclass(frozen=True)
class ParsedGolestanPdf:
    source: str
    student_code: str | None
    course_codes: tuple[str, ...]
    gpa: float | None
    units: int
    reported_units: int
    warnings: tuple[str, ...]
    completed_terms: int | None = None


@dataclass(frozen=True)
class _TextSpan:
    x: float
    y: float
    text: str


@dataclass(frozen=True)
class _PdfPage:
    text: str
    layout: str
    spans: tuple[_TextSpan, ...]
    has_image: bool


@dataclass(frozen=True)
class _CourseRow:
    code: str
    status: str | None
    unit_columns: dict[float, int]


def normalize_text(value):
    return unicodedata.normalize("NFKC", value or "").translate(
        _DIGIT_TRANSLATION
    )


def parse_preregistration_pdf(pdf_bytes):
    pages = _read_pdf_pages(pdf_bytes)
    return parse_preregistration_pages(pages)


def parse_preregistration_pages(pages):
    text = "\n".join(page.text for page in pages)
    if "کارنامه دانشجو" in text or "کارنامه کلی" in text:
        raise GolestanParseError("فایل انتخاب‌شده نتیجه ثبت‌نام مقدماتی نیست.")
    rows = []
    for page in pages:
        rows.extend(
            _CourseRow(code, None, units)
            for code, _x, _y, units in _course_rows(page)
        )
    reported_candidates = _summary_unit_candidates(
        text, "تعداد واحد اخذ شده"
    )
    if not rows or not reported_candidates:
        raise GolestanParseError("اطلاعات نتیجه ثبت‌نام مقدماتی خوانده نشد.")
    course_codes = list(dict.fromkeys(row.code for row in rows))
    units, reported_units = _select_unit_total(
        rows, course_codes, reported_candidates
    )
    return ParsedGolestanPdf(
        source="preregistration",
        student_code=None,
        course_codes=tuple(course_codes),
        gpa=None,
        units=units,
        reported_units=reported_units,
        warnings=_unit_warnings(units, reported_units),
    )


def _read_pdf_pages(pdf_bytes):
    if not pdf_bytes or b"%PDF-" not in pdf_bytes[:1024]:
        raise GolestanParseError("فایل انتخاب‌شده PDF معتبر نیست.")
    try:
        reader = PdfReader(BytesIO(pdf_bytes), strict=False)
        if reader.is_encrypted:
            raise GolestanParseError("فایل PDF رمزگذاری‌شده پشتیبانی نمی‌شود.")
        pages = []
        for page in reader.pages:
            plain_text = normalize_text(page.extract_text() or "")
            layout_text = normalize_text(
                page.extract_text(extraction_mode="layout") or ""
            )
            spans = []

            def collect_span(text, _cm, tm, _font, _font_size):
                if text and text.strip():
                    spans.append(
                        _TextSpan(
                            x=round(float(tm[4]), 1),
                            y=round(float(tm[5]), 1),
                            text=normalize_text(text),
                        )
                    )

            page.extract_text(visitor_text=collect_span)
            pages.append(
                _PdfPage(
                    text=plain_text,
                    layout=layout_text,
                    spans=tuple(spans),
                    has_image=False,
                )
            )
        if any("کد ملی" in page.text for page in pages):
            pages = [
                _PdfPage(
                    text=page.text,
                    layout=page.layout,
                    spans=page.spans,
                    has_image=bool(pdf_page.images),
                )
                for pdf_page, page in zip(reader.pages, pages)
            ]
    except GolestanParseError:
        raise
    except (PdfReadError, ValueError, UnicodeError) as error:
        raise GolestanParseError("خواندن فایل PDF ممکن نشد.") from error
    if not pages:
        raise GolestanParseError("فایل PDF صفحه‌ای برای خواندن ندارد.")
    return pages


def _page_has_image(page):
    return page.has_image


def _student_code(pages):
    labeled = re.compile(
        r"(?:کد|شماره)\s*دانشجویی\s*[:：]?\s*(\d{8,12})"
    )
    labeled_codes = {
        match.group(1)
        for page in pages
        for match in labeled.finditer(page.text)
    }
    if len(labeled_codes) == 1:
        return labeled_codes.pop()

    per_page = []
    for page in pages:
        first_result = _RESULT.search(page.text)
        header = page.text[: first_result.start()] if first_result else page.text[:1200]
        per_page.append(set(re.findall(r"(?<!\d)\d{8,12}(?!\d)", header)))
    common_codes = set.intersection(*per_page) if per_page else set()
    if len(common_codes) == 1:
        return common_codes.pop()
    raise GolestanParseError("کد دانشجویی از کارنامه خوانده نشد.")


def _course_rows(page):
    code_positions = []
    for span in page.spans:
        for match in _COURSE_CODE.finditer(span.text):
            code_positions.append((match.group(1), span.x, span.y))
    code_positions.sort(key=lambda item: (item[2], item[1]))
    if len(code_positions) != len(_COURSE_CODE.findall(page.layout)):
        raise GolestanParseError("شماره درس‌های PDF خوانده نشد.")

    if not code_positions:
        return []

    first_code_y = min(y for _code, _x, y in code_positions)
    unit_headers = [
        span
        for span in page.spans
        if span.y < first_code_y and "واحد" in span.text
    ]
    if not unit_headers:
        raise GolestanParseError("ستون واحد در PDF پیدا نشد.")
    unit_header = max(unit_headers, key=lambda span: span.y)

    rows = []
    for code, _code_x, code_y in code_positions:
        cells = {}
        for span in page.spans:
            if abs(span.y - code_y) > 1.5:
                continue
            if not unit_header.x - 10 <= span.x <= unit_header.x + 100:
                continue
            values = re.findall(r"(?<!\d)\d{1,2}(?!\d)", span.text)
            if len(values) == 1:
                cells[span.x] = int(values[0])
        rows.append((code, _code_x, code_y, cells))
    return rows


def _row_statuses(page, y):
    return [
        match.group(1).replace(" ", "")
        for span in page.spans
        if abs(span.y - y) <= 1.5
        for match in _RESULT.finditer(span.text)
    ]


def _summary_unit_candidates(text, label):
    label_pattern = r"\s+".join(re.escape(part) for part in label.split())
    number_pattern = r"(?<!\d)(\d{1,3})(?!\d)"
    values = []
    for match in re.finditer(label_pattern, text):
        before = text[max(0, match.start() - 12) : match.start()]
        after = text[match.end() : match.end() + 12]
        before_match = re.search(number_pattern + r"\s*$", before)
        after_match = re.match(r"\s*[:：]?\s*" + number_pattern, after)
        if before_match:
            values.append(int(before_match.group(1)))
        if after_match:
            values.append(int(after_match.group(1)))
    return values


def _term_gpa(text):
    term_matches = list(
        re.finditer(r"معدل\s*ترم\s*[:：]?\s*([0-9]{1,2}(?:[.,][0-9]+)?)", text)
    )
    if term_matches:
        return float(term_matches[-1].group(1).replace(",", "."))
    return None


def _select_unit_total(rows, selected_codes, reported_candidates):
    first_rows = {}
    for row in rows:
        if row.code in selected_codes:
            first_rows.setdefault(row.code, row)
    if not first_rows:
        return 0

    columns = sorted(
        {
            column
            for row in first_rows.values()
            for column in row.unit_columns
        }
    )
    columns = [
        column
        for column in columns
        if sum(column in row.unit_columns for row in first_rows.values())
        >= len(first_rows)
    ]
    candidates = []
    for count in (1, 2):
        for selected_columns in combinations(columns, count):
            total = sum(
                sum(row.unit_columns[column] for column in selected_columns)
                for row in first_rows.values()
            )
            candidates.append((total, selected_columns))
    if not candidates:
        raise GolestanParseError("واحد دروس PDF خوانده نشد.")

    comparable_reports = {
        candidate
        for value in reported_candidates
        for candidate in (value, int(str(value)[::-1]))
    }
    exact = [
        candidate for candidate in candidates if candidate[0] in comparable_reports
    ]
    if exact:
        units, _columns = min(exact, key=lambda candidate: len(candidate[1]))
        return units, units
    units, _columns = min(
        candidates,
        key=lambda candidate: (
            min(abs(candidate[0] - report) for report in comparable_reports),
            len(candidate[1]),
        ),
    )
    reported_units = min(comparable_reports, key=lambda report: abs(units - report))
    return units, reported_units


def _unit_warnings(units, reported_units):
    if units == reported_units:
        return ()
    return ("جمع واحدهای استخراج‌شده با جمع اعلام‌شده در فایل مطابقت ندارد.",)


# --------------------------------------------------------------------------
# Student transcript ("کارنامه دانشجو") — read word by word with pdfplumber.
#
# Golestan transcripts store Persian text in visual (reversed) order and
# pypdf even reverses digit runs, so codes and GPAs come out backwards.
# pdfplumber keeps every number as a separate, correctly ordered word, and
# word coordinates let us rebuild rows and RTL columns reliably.
# --------------------------------------------------------------------------

_PASSED_WORDS = {"قبول", "لوبق"}  # logical and visual order
_GPA_WORD = re.compile(r"^(\d{1,2}(?:/\d{1,2})?):?$")
_INT_WORD = re.compile(r"^(\d{1,3}):?$")
_ROW_TOLERANCE = 3.0


@dataclass(frozen=True)
class _Word:
    x: float
    top: float
    text: str


@dataclass(frozen=True)
class _TermPage:
    width: float
    rows: tuple  # tuple[tuple[_Word, ...], ...] top-to-bottom


def parse_transcript_pdf(pdf_bytes):
    pages = _read_pdf_pages(pdf_bytes)
    text = "\n".join(page.text for page in pages)
    if "کارنامه کلی" in text or (
        "کد ملی" in text and any(_page_has_image(page) for page in pages)
    ):
        raise GolestanParseError(
            "این فایل کارنامه کلی است؛ لطفاً فایل «کارنامه دانشجو» را بارگذاری کنید."
        )
    if "کارنامه دانشجو" not in text:
        raise GolestanParseError("فایل انتخاب‌شده کارنامه دانشجو نیست.")
    return parse_transcript_term_pages(_read_term_pages(pdf_bytes))


def _read_term_pages(pdf_bytes):
    try:
        with pdfplumber.open(BytesIO(pdf_bytes)) as pdf:
            pages = []
            for page in pdf.pages:
                words = [
                    _Word(float(w["x0"]), float(w["top"]), normalize_text(w["text"]))
                    for w in page.extract_words()
                    if w["text"].strip()
                ]
                pages.append(_TermPage(float(page.width), _group_rows(words)))
    except Exception as error:  # pdfplumber/pdfminer raise many error types
        raise GolestanParseError("خواندن فایل PDF ممکن نشد.") from error
    return pages


def _group_rows(words):
    rows = []
    for word in sorted(words, key=lambda item: item.top):
        if rows and abs(rows[-1][0].top - word.top) <= _ROW_TOLERANCE:
            rows[-1].append(word)
        else:
            rows.append([word])
    return tuple(tuple(sorted(row, key=lambda item: item.x)) for row in rows)


def parse_transcript_term_pages(term_pages):
    """Build the result from word rows of every page (one page per term)."""
    student_codes = {
        word.text
        for page in term_pages
        for row in page.rows
        for word in row
        if re.fullmatch(r"\d{8}", word.text)
    }
    if len(student_codes) != 1:
        raise GolestanParseError("کد دانشجویی از کارنامه خوانده نشد.")

    passed_codes = []
    warnings = []
    completed_pages = []
    last_cumulative_units = None
    summed_units = 0
    units_known = True

    for page_number, page in enumerate(term_pages, start=1):
        term_passed_units = 0
        page_has_pass = False
        for row in page.rows:
            code = next(
                (w.text for w in row if re.fullmatch(r"\d{7}", w.text)), None
            )
            if code is None:
                continue
            if not any(w.text in _PASSED_WORDS for w in row):
                continue  # failed, dropped, or result not announced yet
            page_has_pass = True
            if code not in passed_codes:
                passed_codes.append(code)
            units = _row_units(row)
            if units is None:
                units_known = False
            else:
                term_passed_units += units
        if page_has_pass:
            completed_pages.append(page)
            summed_units += term_passed_units
            term_units, cumulative_units = _summary_ints(page, "هدنارذگ")
            if term_units is not None and term_units != term_passed_units:
                warnings.append(
                    f"جمع واحد ترم {len(completed_pages)} با عدد گزارش‌شده ({term_units}) نمی‌خواند."
                )
            if cumulative_units is not None:
                last_cumulative_units = cumulative_units

    if not completed_pages:
        raise GolestanParseError("در کارنامه ترم پایان‌یافته‌ای پیدا نشد.")

    gpa = _term_gpa_from_rows(completed_pages[-1])
    if gpa is None or not isfinite(gpa) or not 0 <= gpa <= 20:
        raise GolestanParseError("معدل آخرین ترم پایان‌یافته خوانده نشد.")
    if last_cumulative_units is None:
        raise GolestanParseError("جمع واحدهای گذرانده در کارنامه پیدا نشد.")
    if units_known and summed_units != last_cumulative_units:
        warnings.append(
            f"جمع واحد دروس خوانده‌شده ({summed_units}) با واحد گذرانده کل ({last_cumulative_units}) نمی‌خواند؛ پیش‌نمایش را با دقت بررسی کنید."
        )
    elif not units_known:
        warnings.append("واحد برخی دروس خوانده نشد؛ جمع واحدها بررسی نشد.")

    return ParsedGolestanPdf(
        source="transcript",
        student_code=student_codes.pop(),
        course_codes=tuple(passed_codes),
        gpa=gpa,
        units=summed_units,
        reported_units=last_cumulative_units,
        warnings=tuple(warnings),
        completed_terms=len(completed_pages),
    )


def _row_units(row):
    """Total units of a course row.

    Columns run right-to-left: ... name, total units, practical units, grade.
    So the two left-most single digits are practical then total (digits that
    belong to the course name or the row index lie further right).
    """
    # A long course name can overflow into the unit column and glue a letter
    # to the digit (e.g. "3س"), so accept a single leading digit, not only a
    # whole-word digit. Grades such as "5/5" contain "/" and are skipped.
    digits = [
        w for w in row if re.match(r"\d(?!\d)", w.text) and "/" not in w.text
    ]
    if len(digits) < 2:
        return None
    return int(digits[1].text[0])


def _summary_ints(page, label):
    """(term value, cumulative value) of a summary row containing ``label``."""
    for row in page.rows:
        if not any(w.text == label for w in row):
            continue
        values = [
            (w.x, int(match.group(1)))
            for w in row
            if (match := _INT_WORD.match(w.text))
        ]
        if len(values) == 2:  # cumulative sits left of the term value
            return values[1][1], values[0][1]
        if len(values) == 1:
            x, value = values[0]
            return (value, None) if x > page.width / 2 else (None, value)
    return None, None


def _term_gpa_from_rows(page):
    for row in page.rows:
        if not any(w.text == "لدعم" for w in row):
            continue
        values = [
            (w.x, match.group(1))
            for w in row
            if "/" in w.text and (match := _GPA_WORD.match(w.text))
        ]
        values += [
            (w.x, match.group(1))
            for w in row
            if "/" not in w.text and (match := re.fullmatch(r"(\d{1,2}):", w.text))
        ]
        if not values:
            continue
        values.sort()
        x, raw = values[-1]  # right-most = this term's GPA (RTL layout)
        if x > page.width / 2:
            return float(raw.replace("/", "."))
    return None
