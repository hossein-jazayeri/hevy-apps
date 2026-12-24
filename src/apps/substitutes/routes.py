"""Routines, one routine, and an exercise's Substitutes tab, all under /substitutes."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi import Path as PathParam
from fastapi.responses import Response

from apps.substitutes.rules import suggest
from hevy_core.cache import TEMPLATE_LIFETIME_S, ExpiringCache
from hevy_core.hevy import Hevy
from hevy_core.web import Platform

RoutineId = Annotated[str, PathParam(pattern=r"^[A-Za-z0-9-]{1,64}$")]


def routes(platform: Platform) -> APIRouter:
    router = APIRouter()
    templates = ExpiringCache(TEMPLATE_LIFETIME_S)
    platform.on_forget(templates.drop)
    Client = Annotated[Hevy, Depends(platform.hevy(templates))]

    @router.get("")
    def routines(request: Request, hevy: Client) -> Response:
        context = {"routines": hevy.routines()}
        return platform.render(request, "substitutes/routines.html", context)

    @router.get("/routines/{routine_id}")
    def routine(request: Request, routine_id: RoutineId, hevy: Client) -> Response:
        context = {"routine": hevy.routine(routine_id)}
        return platform.render(request, "substitutes/routine.html", context)

    @router.get("/routines/{routine_id}/exercises/{index}")
    def substitutes(request: Request, routine_id: RoutineId, index: int, hevy: Client) -> Response:
        found = hevy.routine(routine_id)
        exercise = next((e for e in found.exercises if e.index == index), None)
        if exercise is None:
            raise HTTPException(404, "No such exercise in this routine")
        context = {
            "routine": found,
            "exercise": exercise,
            "substitutes": suggest(hevy, found, exercise, platform.now()),
        }
        return platform.render(request, "substitutes/substitutes.html", context)

    return router
