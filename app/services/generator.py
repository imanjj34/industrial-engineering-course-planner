"""Automatic weekly plans: every clash-free choice of one group per course, ranked.

Pure functions over the planner's offering dictionaries. The search is a
backtracking with a node limit, so a huge selection cannot stall the server.
"""

import heapq
import random
from itertools import count

from .scheduler import TIMELINE_DAYS, find_conflicts

WEEK_DAYS = (*TIMELINE_DAYS, "جمعه")


def day_key(value):
    """Day names compare without spaces / ZWNJ («پنج‌شنبه» == «پنجشنبه»)."""
    return str(value).replace("\u200c", "").replace(" ", "")


def week_rows(plan):
    """``[(day, [(start, end, course name, parity), …])]`` for the days with classes."""
    rows = []
    for day in WEEK_DAYS:
        items = sorted(
            (s["start_time"].strftime("%H:%M"), s["end_time"].strftime("%H:%M"),
             o["course_name"], s["week_parity"] or "")
            for o in plan for s in o["sessions"] if day_key(s["day"]) == day_key(day))
        if items:
            rows.append((day, items))
    return rows

NODE_LIMIT = 150_000
PRIORITIES = ("days", "gaps", "exams")
RESTARTS = 12       # the node budget is split so different parts of a big search get seen
POOL_SIZE = 120     # good plans kept to choose varied suggestions from


def fits_time(offering, free_days=(), earliest=None, latest=None):
    free = {day_key(day) for day in free_days}
    for item in offering["sessions"]:
        if day_key(item["day"]) in free:
            return False
        if earliest is not None and item["start_time"].hour * 60 + item["start_time"].minute < earliest:
            return False
        if latest is not None and item["end_time"].hour * 60 + item["end_time"].minute > latest:
            return False
    return True


def _minutes(value):
    return value.hour * 60 + value.minute


def describe(plan, preferred):
    """Numbers shown on a suggestion and used to rank it."""
    by_day = {}
    for offering in plan:
        for item in offering["sessions"]:
            by_day.setdefault(day_key(item["day"]), []).append(
                (_minutes(item["start_time"]), _minutes(item["end_time"])))
    gaps = 0
    for slots in by_day.values():
        slots.sort()
        end = slots[0][1]
        for start, stop in slots[1:]:
            gaps += max(0, start - end)
            end = max(end, stop)
    dates = sorted(exam["date"] for offering in plan for exam in offering["exams"])
    same_day = len(dates) - len(set(dates))
    close = sum(1 for a, b in zip(dates, dates[1:]) if (b - a).days == 1)
    missed = sum(
        1 for offering in plan
        if preferred.get(offering["course_code"])
        and offering["instructor"] != preferred[offering["course_code"]])
    return {"days": len(by_day), "gap_minutes": gaps, "same_day_exams": same_day,
            "close_exams": close, "missed_instructors": missed}


def score(info, priority="days"):
    """Lower is better; a preferred instructor matters most, then the chosen priority."""
    weight = {name: (4 if name == priority else 1) for name in PRIORITIES}
    return (
        info["missed_instructors"] * 1000
        + info["days"] * 30 * weight["days"]
        + info["gap_minutes"] / 60 * 10 * weight["gaps"]
        + (info["same_day_exams"] * 40 + info["close_exams"] * 8) * weight["exams"]
    )


def _signature(plan):
    """Plans with identical class times count as one suggestion."""
    return tuple(sorted(
        (o["course_code"], tuple(sorted(
            (s["day"], _minutes(s["start_time"]), s["week_parity"] or "") for s in o["sessions"])))
        for o in plan))


def generate(groups_by_course, preferred=None, priority="days", limit=6):
    """``(plans, complete)``: best plans as ``(info, offerings)``; ``complete`` is False
    when the node limit stopped the search early."""
    preferred = preferred or {}
    order = sorted(groups_by_course, key=lambda code: len(groups_by_course[code]))
    if not order or any(not groups_by_course[code] for code in order):
        return [], True
    clash_cache = {}

    def clashes(a, b):
        key = (a["id"], b["id"]) if a["id"] < b["id"] else (b["id"], a["id"])
        if key not in clash_cache:
            clash_cache[key] = bool(find_conflicts([a, b]))
        return clash_cache[key]

    best, seen, chosen = [], set(), []
    serial, nodes, budget = count(), 0, 0
    pool = max(limit, POOL_SIZE)
    candidates = {}
    days_of = {o["id"]: frozenset(day_key(s["day"]) for s in o["sessions"])
               for items in groups_by_course.values() for o in items}
    day_weight = 30 * (4 if priority == "days" else 1)

    def hopeless():
        """Days and missed instructors only grow, so they bound the final score."""
        if len(best) < pool:
            return False
        used = set().union(*(days_of[o["id"]] for o in chosen))
        missed = sum(1 for o in chosen
                     if preferred.get(o["course_code"]) not in (None, "", o["instructor"]))
        return missed * 1000 + len(used) * day_weight > -best[0][0]

    def search(index):
        """Depth first; returns False when this pass ran out of its node budget."""
        nonlocal nodes
        if index == len(order):
            signature = _signature(chosen)
            info = describe(chosen, preferred)
            key = (signature, info["missed_instructors"])
            if key in seen:
                return True
            seen.add(key)
            entry = (-score(info, priority), -next(serial), info, list(chosen))
            if len(best) < pool:
                heapq.heappush(best, entry)
            elif entry > best[0]:
                heapq.heapreplace(best, entry)
            return True
        code = order[index]
        used = set().union(*(days_of[o["id"]] for o in chosen)) if chosen else set()
        wanted = preferred.get(code)
        for offering in sorted(candidates[code], key=lambda o: (
                o["instructor"] != (wanted or o["instructor"]), len(days_of[o["id"]] - used))):
            nodes += 1
            if nodes > budget:
                return False
            if any(clashes(offering, other) for other in chosen):
                continue
            chosen.append(offering)
            finished = True if hopeless() else search(index + 1)
            chosen.pop()
            if not finished:
                return False
        return True

    complete = False
    shuffler = random.Random(1405)          # same input → same suggestions
    for attempt in range(RESTARTS):
        for code in order:
            items = list(groups_by_course[code])
            if attempt:
                shuffler.shuffle(items)
            candidates[code] = items
        # the first, ordered pass gets half of the budget; shuffled passes add variety
        budget = nodes + (NODE_LIMIT // 2 if attempt == 0 else NODE_LIMIT // (2 * (RESTARTS - 1)))
        chosen.clear()
        if search(0):
            complete = True
            break

    ranked = [(info, plan) for _s, _n, info, plan in sorted(best, reverse=True)]
    return _varied(ranked, limit), complete


def _varied(ranked, limit):
    """Best plans first, preferring ones whose times differ in at least two courses."""
    needed = 2 if ranked and len(ranked[0][1]) > 2 else 1
    picked, times = [], []
    for info, plan in ranked:
        current = set(_signature(plan))
        if all(len(current - other) >= needed for other in times):
            picked.append((info, plan))
            times.append(current)
        if len(picked) == limit:
            return picked
    for item in ranked:                     # not enough variety: fill with the next best
        if len(picked) == limit:
            break
        if item not in picked:
            picked.append(item)
    order = {id(item[1]): n for n, item in enumerate(ranked)}
    return sorted(picked, key=lambda item: order[id(item[1])])


def blocking_courses(groups_by_course):
    """Courses whose removal alone makes a clash-free plan possible."""
    return [
        code for code in groups_by_course
        if len(groups_by_course) > 1
        and generate({k: v for k, v in groups_by_course.items() if k != code}, limit=1)[0]
    ]
