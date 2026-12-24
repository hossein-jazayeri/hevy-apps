"""Which exercises can stand in for another, and what weight to start with."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from hevy_substitutes.hevy import Exercise, Hevy, LoggedSet, Routine, Template

MAX_SHOWN = 5  # each one costs a history request
WEIGHT_STEP_KG = 2.5
HISTORY_WINDOW = timedelta(days=90)
MAX_ESTIMATE_REPS = 10

# First match wins, so specific names come before general ones.
_MOVEMENTS = tuple(
    (name, re.compile(rf"\b(?:{words})(?:s|es)?\b", re.IGNORECASE))
    for name, words in (
        ("leg press", "leg press"),
        ("lunge", "lunge|split squat|step[ -]?up"),
        ("squat", "squat"),
        ("hip thrust", "hip thrust|glute bridge"),
        ("hinge", "deadlift|good morning|back extension"),
        ("leg curl", "leg curl"),
        ("leg extension", "leg extension"),
        ("calf", "calf raise|calf press"),
        ("vertical pull", "pull[ -]?down|pull[ -]?up|chin[ -]?up"),
        ("triceps extension", "push[ -]?down|skull ?crusher|triceps? extension"),
        ("row", "row"),
        ("fly", "fly|flye|flies|pec deck|butterfly|crossover"),
        ("press", "press|push[ -]?up|dip"),
        ("curl", "curl"),
        ("raise", "raise"),
    )
)

# Words that change the tool or the set-up of an exercise, not which exercise it is.
_TOOLS = re.compile(r"\b(?:smith machine|barbell|dumbbell|kettlebell|cable|machine|band|plate)\b")
_VARIANTS = re.compile(
    r"\b(?:(?:single|one) (?:arm|leg)|(?:close|wide|narrow|neutral|reverse) grip"
    r"|incline|decline|flat|horizontal|vertical|seated|standing|lying|paused|weighted|assisted)\b"
)

# The live API returns "bodyweight_weighted" and "bodyweight_assisted", which differ from
# the names in Hevy's API spec.
_REP_TYPES = frozenset(
    {
        "weight_reps",
        "reps_only",
        "bodyweight_reps",
        "bodyweight_weighted",
        "bodyweight_assisted",
        "bodyweight_assisted_reps",
    }
)


@dataclass(frozen=True, slots=True)
class Substitute:
    title: str
    equipment: str | None
    same_movement: bool
    last_done: date | None
    last_weight_kg: float | None
    last_reps: float | None
    start_weight_kg: float | None


def movement_of(title: str) -> str | None:
    return next((name for name, pattern in _MOVEMENTS if pattern.search(title)), None)


def _singular(word: str) -> str:
    """ "extensions" -> "extension", "crunches" -> "crunch", "flies" -> "fly"; "press" stays."""
    if word.endswith("ies"):
        return f"{word[:-3]}y"
    if word.endswith(("ches", "shes", "sses", "xes")):
        return word[:-2]
    return re.sub(r"(?<!s)s$", "", word)


def _base_name(title: str) -> str:
    """The exercise's name without its tool and set-up: "Single Leg Hip Thrust" -> "hip thrust"."""
    name = re.sub(r"\([^)]*\)", " ", title.casefold()).replace("-", " ")
    name = " ".join(_singular(word) for word in name.split())
    name = " ".join(_TOOLS.sub(" ", name).split())
    stripped = " ".join(_VARIANTS.sub(" ", name).split())
    # One word ("row" from "Seated Row") would match far too much, so keep the longer name.
    return stripped if " " in stripped else name


def is_variation(title: str, other: str) -> bool:
    """True when one name contains the other, ignoring tool and set-up."""
    first, second = _base_name(title), _base_name(other)
    if not first or not second:
        return False
    return f" {first} " in f" {second} " or f" {second} " in f" {first} "


_SAME_WORD = {"butterfly": "fly", "crossover": "fly", "flye": "fly"}


def family_of(title: str) -> str:
    """What kind of lift a name is: its last word, so every "... Deadlift" is one family."""
    name = re.sub(r"\b(pull|push) down\b", r"\1down", _base_name(title))
    last = (name or title.casefold()).split()[-1]
    return _SAME_WORD.get(last, last)


def one_per_family(
    current: Template, found: Iterable[Template], recent: dict[str, datetime]
) -> list[Template]:
    """The closest variation of each family.

    Closest means: the plainest name ("Deadlift" before "Romanian Deadlift"), then the same
    equipment as the current exercise, then the nearest muscles, then the most recently done.
    """

    def closeness(t: Template) -> tuple[int, bool, int, int, float, str]:
        done = recent.get(t.id)
        return (
            len(re.sub(r"\([^)]*\)", " ", t.title).split()),
            t.equipment != current.equipment,
            -_shared(current, t),
            len(t.secondary_muscles - current.secondary_muscles),
            float("inf") if done is None else -done.timestamp(),
            t.title.casefold(),
        )

    closest: dict[str, Template] = {}
    for template in sorted(found, key=closeness):
        closest.setdefault(family_of(template.title), template)
    return list(closest.values())


def _same_movement(current: Template, other: Template) -> bool:
    movement = movement_of(current.title)
    return movement is not None and movement_of(other.title) == movement


def _shared(current: Template, other: Template) -> int:
    return len(current.secondary_muscles & other.secondary_muscles)


def _order(
    current: Template, other: Template, last_done: datetime | None
) -> tuple[int, bool, float, str]:
    """Most shared secondary muscles, then most recently done (never done last), then name.

    Every candidate already has the same primary muscle.
    """
    return (
        -_shared(current, other),
        last_done is None,
        0.0 if last_done is None else -last_done.timestamp(),
        other.title.casefold(),
    )


def candidates(
    current: Template, templates: Iterable[Template], exclude_ids: set[str]
) -> list[Template]:
    """Same primary muscle and a compatible type: no excluded exercises or variations."""
    if current.muscle is None:
        return []
    return [
        t
        for t in templates
        if t.id != current.id
        and t.id not in exclude_ids
        and t.muscle == current.muscle
        and not is_variation(current.title, t.title)
        and (t.type == current.type or {t.type, current.type} <= _REP_TYPES)
    ]


def estimate_one_rm(history: Iterable[LoggedSet], now: datetime) -> float | None:
    """Best Epley estimate from recent normal sets of 1 to 10 reps."""
    estimates = [
        s.weight_kg if s.reps == 1 else s.weight_kg * (1 + s.reps / 30)
        for s in history
        if s.type == "normal"
        and s.weight_kg
        and s.reps
        and 1 <= s.reps <= MAX_ESTIMATE_REPS
        and s.started >= now - HISTORY_WINDOW
    ]
    return max(estimates, default=None)


def start_weight(one_rm_kg: float, reps: int) -> float | None:
    """Inverse Epley, rounded down to the weight step so a new exercise starts light."""
    raw = one_rm_kg if reps <= 1 else one_rm_kg / (1 + reps / 30)
    weight = math.floor(raw / WEIGHT_STEP_KG + 1e-6) * WEIGHT_STEP_KG
    return weight if weight > 0 else None


def _describe(
    current: Template, template: Template, history: list[LoggedSet], reps: int | None, now: datetime
) -> Substitute:
    last_time = max((s.started for s in history), default=None)
    heaviest = max(
        (s for s in history if s.started == last_time),
        key=lambda s: (s.weight_kg or 0, s.reps or 0),
        default=None,
    )
    weight = None
    if template.type == "weight_reps" and reps is not None:
        one_rm = estimate_one_rm(history, now)
        weight = None if one_rm is None else start_weight(one_rm, reps)
    return Substitute(
        title=template.title,
        equipment=template.equipment,
        same_movement=_same_movement(current, template),
        last_done=None if last_time is None else last_time.date(),
        last_weight_kg=None if heaviest is None else heaviest.weight_kg,
        last_reps=None if heaviest is None else heaviest.reps,
        start_weight_kg=weight,
    )


def suggest(hevy: Hevy, routine: Routine, exercise: Exercise, now: datetime) -> list[Substitute]:
    """The substitutes to show for one exercise of a routine."""
    templates = hevy.templates()
    current = templates.get(exercise.template_id)
    if current is None:
        return []
    found = candidates(current, templates.values(), {e.template_id for e in routine.exercises})
    if not found:
        return []

    # Ordered before the cut too, so that the best matches are the ones kept.
    recent = hevy.recent_exercises()
    found = one_per_family(current, found, recent)
    found.sort(key=lambda t: _order(current, t, recent.get(t.id)))
    histories = [(t, hevy.history(t.id)) for t in found[:MAX_SHOWN]]
    histories.sort(
        key=lambda pair: _order(current, pair[0], max((s.started for s in pair[1]), default=None))
    )
    return [_describe(current, t, h, exercise.target_reps, now) for t, h in histories]
