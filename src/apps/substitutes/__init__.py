"""Substitute exercises for Hevy routines."""

from pathlib import Path

from apps.substitutes.routes import routes
from hevy_core.web import HevyApp

APP = HevyApp(
    slug="substitutes",
    name="Hevy Substitutes",
    summary="Suggests substitute exercises for the exercises in your routines.",
    templates=Path(__file__).parent / "templates",
    routes=routes,
    detail=(
        "The intention is for substitutes to be a new tab on Hevy's exercise page, next to "
        "Summary, History and How to. This add-on is a working prototype of that tab."
    ),
)
