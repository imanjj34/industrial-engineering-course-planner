import re
import unicodedata
from dataclasses import dataclass
from io import BytesIO
from itertools import combinations
from math import isfinite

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


def parse_transcript_pdf(pdf_bytes):
    pages = _read_pdf_pages(pdf_bytes)
    return parse_transcript_pages(pages)


def parse_preregistration_pdf(pdf_bytes):
    pages = _read_pdf_pages(pdf_bytes)
    return parse_preregistration_pages(pages)


def parse_transcript_pages(pages):
    text = "\n".join(page.text for page in pages)
    if "کارنامه کلی" in text or (
        "کد ملی" in text and any(_page_has_image(page) for page in pages)
    ):
        raise GolestanParseError(
            "این فایل کارنامه کلی است؛ لطفاً فایل «کارنامه دانشجو» را بارگذاری کنید."
        )
    if "کارنامه دانشجو" not in text:
        raise GolestanParseError("فایل انتخاب‌شده کارنامه دانشجو نیست.")

    student_code = _student_code(pages)
    rows = []
    completed_pages = []
    for page in pages:
        codes = _course_rows(page)
        page_rows = []
        for code, _x, y, units in codes:
            statuses = _row_statuses(page, y)
            if len(statuses) != 1:
                raise GolestanParseError("خواندن ردیف‌های کارنامه ممکن نشد.")
            page_rows.append(_CourseRow(code, statuses[0], units))
        rows.extend(page_rows)
        if any(row.status == "قبول" for row in page_rows):
            completed_pages.append(page)

    if not completed_pages:
        raise GolestanParseError("در کارنامه ترم پایان‌یافته‌ای پیدا نشد.")

    gpa = _term_gpa(completed_pages[-1].text)
    if gpa is None or not isfinite(gpa) or not 0 <= gpa <= 20:
        raise GolestanParseError("معدل آخرین ترم پایان‌یافته خوانده نشد.")

    reported_candidates = _summary_unit_candidates(
        pages[-1].text, "واحد گذرانده کل تا این ترم"
    )
    if not reported_candidates:
        raise GolestanParseError("جمع واحدهای گذرانده در کارنامه پیدا نشد.")

    passed_codes = []
    for row in rows:
        if row.status == "قبول" and row.code not in passed_codes:
            passed_codes.append(row.code)
    units, reported_units = _select_unit_total(
        rows, passed_codes, reported_candidates
    )
    warnings = _unit_warnings(units, reported_units)
    return ParsedGolestanPdf(
        source="transcript",
        student_code=student_code,
        course_codes=tuple(passed_codes),
        gpa=gpa,
        units=units,
        reported_units=reported_units,
        warnings=warnings,
    )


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
