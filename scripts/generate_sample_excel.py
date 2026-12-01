from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill


COURSES = [
    ("1400001", "ریاضی عمومی ۱", 3, 0, "پایه", 1),
    ("1400002", "ریاضی عمومی ۲", 3, 0, "پایه", 2),
    ("1400003", "فیزیک عمومی ۱", 3, 1, "پایه", 1),
    ("1400004", "مبانی کامپیوتر و برنامه‌سازی", 3, 1, "پایه", 1),
    ("1400005", "معادلات دیفرانسیل", 3, 0, "پایه", 3),
    ("1400006", "آمار و احتمال مهندسی", 3, 0, "اصلی", 3),
    ("1400007", "اقتصاد مهندسی", 3, 0, "اصلی", 4),
    ("1400008", "تحقیق در عملیات ۱", 3, 0, "اصلی", 4),
    ("1400009", "کنترل پروژه", 3, 0, "اصلی", 5),
    ("1400010", "برنامه‌ریزی تولید", 3, 0, "اصلی", 5),
    ("1400011", "کنترل کیفیت آماری", 3, 0, "اصلی", 5),
    ("1400012", "شبیه‌سازی سیستم‌ها", 3, 1, "اصلی", 5),
    ("1400013", "طرح‌ریزی واحدهای صنعتی", 3, 0, "اصلی", 6),
    ("1400014", "ارزیابی کار و زمان", 3, 0, "اصلی", 6),
    ("1400015", "مدیریت تولید", 3, 0, "اختیاری", 7),
]
SHEET_COURSES = "دروس"
SHEET_DEPENDENCIES = "وابستگی‌ها"
SHEET_OFFERINGS = "ارائه‌ها"

DEPENDENCIES = [
    ("1400002", "1400001", "prereq"),
    ("1400005", "1400001", "prereq"),
    ("1400006", "1400002", "prereq"),
    ("1400008", "1400006", "prereq"),
    ("1400010", "1400008", "prereq"),
    ("1400011", "1400006", "prereq"),
    ("1400012", "1400004", "prereq"),
    ("1400013", "1400008", "coreq"),
    ("1400014", "1400006", "prereq"),
    ("1400015", "1400010", "prereq"),
]

OFFERINGS = [
    ("1400001", "01", "دکتر رضایی", "شنبه", "08:00", "09:30", ""),
    ("1400001", "02", "دکتر احمدی", "دوشنبه", "10:00", "11:30", ""),
    ("1400006", "01", "دکتر کریمی", "یکشنبه", "08:00", "09:30", ""),
    ("1400008", "01", "دکتر محمدی", "سه‌شنبه", "10:00", "11:30", ""),
    ("1400008", "02", "دکتر نادری", "چهارشنبه", "13:00", "14:30", "زوج"),
    ("1400010", "01", "دکتر حسینی", "شنبه", "13:00", "14:30", ""),
    ("1400012", "01", "دکتر موسوی", "دوشنبه", "08:00", "09:30", ""),
    ("1400015", "01", "دکتر عباسی", "چهارشنبه", "10:00", "11:30", "فرد"),
]


def generate_sample_excel(output_path):
    workbook = Workbook()
    courses_sheet = workbook.active
    courses_sheet.title = SHEET_COURSES
    courses_sheet.append(["کد درس", "نام درس", "واحد کل", "واحد عملی", "نوع", "ترم"])
    for row in COURSES:
        courses_sheet.append(row)

    dependencies_sheet = workbook.create_sheet(SHEET_DEPENDENCIES)
    dependencies_sheet.append(["کد درس", "کد مرتبط", "نوع وابستگی"])
    for row in DEPENDENCIES:
        dependencies_sheet.append(row)

    offerings_sheet = workbook.create_sheet(SHEET_OFFERINGS)
    offerings_sheet.append(
        ["کد درس", "گروه", "استاد", "روز", "ساعت شروع", "ساعت پایان", "هفته"]
    )
    for row in OFFERINGS:
        offerings_sheet.append(row)

    for sheet in workbook.worksheets:
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="355C7D")
        for column in sheet.columns:
            width = max(len(str(cell.value or "")) for cell in column) + 2
            sheet.column_dimensions[column[0].column_letter].width = min(width, 32)

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(output_path)
    return output_path


if __name__ == "__main__":
    destination = generate_sample_excel("samples/sample_courses.xlsx")
    print(f"فایل نمونه ساخته شد: {destination.resolve()}")
