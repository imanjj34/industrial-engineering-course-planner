"""Display information for course types (label, colour class, short guide)."""

COURSE_TYPES = {
    "اصلی": {
        "label": "اجباری (اصلی)",
        "css": "main",
        "hint": "درس اجباری رشته؛ در چارت شما باید گذرانده شود.",
    },
    "تخصصی-انتخابی": {
        "label": "تخصصی انتخابی",
        "css": "spec",
        "hint": "درس تخصصی انتخابی گرایش شما؛ حداقل تعدادی از آن‌ها را باید بگذرانید.",
    },
    "پایه": {
        "label": "پایه",
        "css": "base",
        "hint": "درس پایه مثل ریاضی، فیزیک و مبانی مهندسی.",
    },
    "عمومی": {
        "label": "عمومی",
        "css": "general",
        "hint": "درس عمومی دانشگاه مثل معارف، زبان، فارسی و ورزش.",
    },
    "اختیاری": {
        "label": "اختیاری",
        "css": "elective",
        "hint": "درس اختیاری؛ از بین دروس اختیاری به‌انتخاب خودتان.",
    },
    "اختیاری-مهارتی": {
        "label": "اختیاری مهارتی",
        "css": "skill",
        "hint": "درس اختیاری مهارتی؛ جزو ۱۴۰ واحد نیست و فقط روی معدل اثر دارد.",
    },
    "مازاد کارورزی": {
        "label": "کارورزی",
        "css": "internship",
        "hint": "درس کارورزی؛ بدون واحد.",
    },
}

# Order used when courses are grouped by type.
TYPE_ORDER = tuple(COURSE_TYPES)

_UNKNOWN = {"label": "نامشخص", "css": "unknown", "hint": "نوع درس مشخص نشده است."}


def course_type_info(course_type):
    return COURSE_TYPES.get(course_type, _UNKNOWN)
