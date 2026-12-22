"""Registration phases: preliminary (ثبت‌نام مقدماتی) or main (ثبت‌نام اصلی).

Only one phase is open at a time; the admin switches it in the settings. Each new
preliminary round gets a new cycle number, so last term's lists are not reused.
"""

from ..extensions import db
from ..models import PreliminaryPlan
from .charts import get_setting, set_setting

PRELIMINARY, MAIN = "preliminary", "main"
PHASES = (PRELIMINARY, MAIN)
_PHASE_KEY, _CYCLE_KEY = "registration_phase", "registration_cycle"


def current_phase():
    value = get_setting(_PHASE_KEY, MAIN)
    return value if value in PHASES else MAIN


def current_cycle():
    return int(get_setting(_CYCLE_KEY, "1"))


def set_phase(phase):
    if phase == PRELIMINARY and current_phase() == MAIN:
        set_setting(_CYCLE_KEY, str(current_cycle() + 1))
    set_setting(_PHASE_KEY, phase)


def current_plan(student_code):
    """The student's preliminary list of this round, or ``None``."""
    plan = db.session.get(PreliminaryPlan, student_code)
    return plan if plan is not None and plan.cycle == current_cycle() else None
