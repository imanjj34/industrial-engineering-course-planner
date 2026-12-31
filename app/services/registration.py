"""Registration availability.

Preliminary registration (ثبت‌نام مقدماتی) is always open. Main registration
(ثبت‌نام اصلی, the weekly planner) is switched on and off by the admin.

The old ``registration_phase`` setting is still read as a fallback so an
existing database keeps its state after upgrading: ``main`` meant the planner
was open and ``preliminary`` meant it was closed. Saving the new admin switch
writes ``main_registration_open`` and keeps the legacy key in sync, so older
code (and a rollback) sees the same state.

Preliminary lists are no longer cleared automatically: with preliminary
always open there is no "reopening" moment to start a new round from, so a
student's list stays until they edit it. ``current_cycle`` is kept so lists
saved by earlier versions remain the current ones.
"""

from ..extensions import db
from ..models import PreliminaryPlan
from .charts import get_setting, set_setting

PRELIMINARY, MAIN = "preliminary", "main"
PHASES = (PRELIMINARY, MAIN)
_PHASE_KEY, _CYCLE_KEY = "registration_phase", "registration_cycle"
_MAIN_OPEN_KEY = "main_registration_open"


def main_registration_open():
    """Whether main registration (the planner) is open; preliminary always is."""
    raw = get_setting(_MAIN_OPEN_KEY, "")
    if raw:
        return raw == "1"
    # No new-style setting yet: fall back to the old phase (default was main).
    return get_setting(_PHASE_KEY, MAIN) != PRELIMINARY


def set_main_registration_open(is_open):
    set_setting(_MAIN_OPEN_KEY, "1" if is_open else "0")
    set_setting(_PHASE_KEY, MAIN if is_open else PRELIMINARY)


def current_phase():
    """Legacy derived phase: MAIN while main registration is open.

    Kept for the planner gate and menu labels that still ask for a phase.
    The preliminary page itself no longer checks this: it is always open.
    """
    return MAIN if main_registration_open() else PRELIMINARY


def set_phase(phase):
    """Legacy entry point, now just the main-registration switch."""
    if phase in PHASES:
        set_main_registration_open(phase == MAIN)


def current_cycle():
    return int(get_setting(_CYCLE_KEY, "1"))


def current_plan(student_code):
    """The student's preliminary list, or ``None``."""
    plan = db.session.get(PreliminaryPlan, student_code)
    return plan if plan is not None and plan.cycle == current_cycle() else None
