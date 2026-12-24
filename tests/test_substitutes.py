from datetime import UTC, datetime

import pytest

from hevy_substitutes.hevy import LoggedSet
from hevy_substitutes.substitutes import (
    estimate_one_rm,
    family_of,
    is_variation,
    movement_of,
    start_weight,
)

NOW = datetime(2026, 12, 23, tzinfo=UTC)


@pytest.mark.parametrize(
    ("title", "movement"),
    [
        ("Bench Press (Barbell)", "press"),
        ("Leg Press (Machine)", "leg press"),
        ("Bulgarian Split Squat", "lunge"),
        ("Seated Leg Curl (Machine)", "leg curl"),
        ("Seated Cable Row", "row"),
        ("Lat Pulldown (Cable)", "vertical pull"),
        ("Butterfly (Pec Deck)", "fly"),
        ("Narrow Grip Thing", None),
    ],
)
def test_movement_of(title: str, movement: str | None) -> None:
    assert movement_of(title) == movement


@pytest.mark.parametrize(
    ("one_rm", "reps", "weight"),
    [(100, 1, 100), (100, 8, 77.5), (80, 10, 60), (2, 10, None)],
)
def test_start_weight_rounds_down(one_rm: float, reps: int, weight: float | None) -> None:
    assert start_weight(one_rm, reps) == weight


def test_estimate_ignores_old_warmup_and_high_rep_sets() -> None:
    old = datetime(2026, 1, 1, tzinfo=UTC)
    history = [
        LoggedSet(NOW, "normal", 60, 9),
        LoggedSet(old, "normal", 200, 5),
        LoggedSet(NOW, "warmup", 150, 5),
        LoggedSet(NOW, "normal", 100, 20),
    ]

    assert estimate_one_rm(history, NOW) == pytest.approx(78)
    assert estimate_one_rm([], NOW) is None


@pytest.mark.parametrize(
    ("title", "other", "same"),
    [
        ("Hip Thrust (Barbell)", "Hip Thrust (Dumbbell)", True),
        ("Hip Thrust (Barbell)", "Hip Thrust (Machine)", True),
        ("Hip Thrust (Barbell)", "Single Leg Hip Thrust", True),
        ("Single Leg Hip Thrust", "Hip Thrust (Barbell)", True),
        ("Incline Bench Press (Barbell)", "Decline Bench Press (Dumbbell)", True),
        ("Seated Leg Curl (Machine)", "Lying Leg Curl (Machine)", True),
        ("Lat Pulldown (Cable)", "Single Arm Lat Pulldown", True),
        ("Squat (Smith Machine)", "Front Squat", True),
        ("Leg Extension (Machine)", "Single Leg Extensions", True),
        ("Leg Press (Machine)", "Leg Press Horizontal (Machine)", True),
        ("Chest Fly (Machine)", "Chest Flies (Dumbbell)", True),
        ("Crunch", "Cable Crunches", True),
        ("Chest Press (Machine)", "Chest Presses", True),
        ("Hip Thrust (Barbell)", "Glute Bridge", False),
        ("Bench Press (Barbell)", "Chest Press (Machine)", False),
        ("Seated Row (Machine)", "Bent Over Row (Barbell)", False),
        ("Bicep Curl (Dumbbell)", "Hammer Curl (Dumbbell)", False),
    ],
)
def test_is_variation(title: str, other: str, same: bool) -> None:
    assert is_variation(title, other) is same


@pytest.mark.parametrize(
    ("title", "family"),
    [
        ("Romanian Deadlift (Barbell)", "deadlift"),
        ("Bench Press - Close Grip (Barbell)", "press"),
        ("Butterfly (Pec Deck)", "fly"),
        ("Cable Fly Crossovers", "fly"),
        ("Triceps Dips", "dip"),
        ("Leg Press Horizontal (Machine)", "press"),
        ("Frog Pumps (Dumbbell)", "pump"),
        ("Crunches", "crunch"),
        ("Straight Arm Pull Down (Cable)", "pulldown"),
    ],
)
def test_family_of(title: str, family: str) -> None:
    assert family_of(title) == family
