"""An in-memory Hevy for ``httpx2.MockTransport``."""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs

import httpx2

ROUTINE_ID = "routine-1"
BENCH = "BENCH"


def template(template_id: str, title: str, **extra: Any) -> dict[str, Any]:
    return {
        "id": template_id,
        "title": title,
        "type": "weight_reps",
        "primary_muscle_group": "chest",
        "secondary_muscle_groups": ["triceps"],
        "equipment": "machine",
        **extra,
    }


def logged(weight: float, reps: int, day: str = "2026-12-20") -> dict[str, Any]:
    return {
        "workout_start_time": f"{day}T12:00:00Z",
        "set_type": "normal",
        "weight_kg": weight,
        "reps": reps,
    }


def workout(day: str, *template_ids: str) -> dict[str, Any]:
    return {
        "start_time": f"{day}T12:00:00Z",
        "exercises": [{"exercise_template_id": i} for i in template_ids],
    }


class FakeHevy:
    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []
        self.issued = 0  # token pairs are numbered access-N and refresh-N
        self.user = "user-a"  # who the next authorization code belongs to
        self.access = {"access-0": "user-a"}  # valid token -> user
        self.refresh = {"refresh-0": "user-a"}
        self.token_forms: list[dict[str, str]] = []
        self.token_status = 200
        self.rejected: set[str] = set()  # access tokens the API no longer accepts
        self.templates = [
            template(BENCH, "Bench Press (Barbell)", equipment="barbell"),
            template("FLY", "Chest Fly (Machine)", secondary_muscle_groups=[]),
            template("DB", "Incline Press (Dumbbell)", equipment="dumbbell"),
            template("MACHINE", "Chest Press (Machine)"),
            template("LEGS", "Leg Press", primary_muscle_group="quadriceps"),
            template("STRETCH", "Chest Stretch", type="duration"),
        ]
        self.history = {"MACHINE": [logged(60, 8)]}
        self.workouts: list[dict[str, Any]] = []
        self.routine = {
            "id": ROUTINE_ID,
            "title": "Push <day>",
            "exercises": [
                {
                    "index": 0,
                    "title": "Bench Press (Barbell)",
                    "exercise_template_id": BENCH,
                    "sets": [
                        {"type": "warmup", "reps": 15},
                        {"type": "normal", "rep_range": {"start": 6, "end": 8}},
                    ],
                }
            ],
        }

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        path = request.url.path
        if path == "/api/token":
            return self._token(request)
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        if token not in self.access or token in self.rejected:
            return httpx2.Response(401, json={"error": "unauthorized"})
        lists = {
            "/v1/routines": ("routines", [self.routine]),
            "/v1/exercise_templates": ("exercise_templates", self.templates),
            "/v1/workouts": ("workouts", self.workouts),
        }
        if path in lists:
            key, items = lists[path]
            page = int(request.url.params["page"])
            size = int(request.url.params["pageSize"])
            chunk = items[(page - 1) * size : page * size]
            pages = -(-len(items) // size)
            return httpx2.Response(200, json={"page": page, "page_count": pages, key: chunk})
        if path == f"/v1/routines/{ROUTINE_ID}":
            return httpx2.Response(200, json={"routine": self.routine})
        if path.startswith("/v1/exercise_history/"):
            entries = self.history.get(path.rsplit("/", 1)[1], [])
            return httpx2.Response(200, json={"exercise_history": entries})
        return httpx2.Response(404, json={"error": "not found"})

    def _token(self, request: httpx2.Request) -> httpx2.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        self.token_forms.append(form)
        refreshing = form["grant_type"] == "refresh_token"
        if refreshing:
            user = self.refresh.get(form.get("refresh_token", ""))
        else:
            user = self.user if form.get("code") == "good-code" else None
        if self.token_status != 200 or user is None:
            status = self.token_status if self.token_status != 200 else 400
            return httpx2.Response(status, json={"error": "invalid_grant"})
        if refreshing:
            del self.refresh[form["refresh_token"]]  # a refresh token works once
        self.issued += 1
        self.access[f"access-{self.issued}"] = user
        self.refresh[f"refresh-{self.issued}"] = user
        body = {
            "access_token": f"access-{self.issued}",
            "refresh_token": f"refresh-{self.issued}",
            "token_type": "Bearer",
            "expires_in": 3600,
        }
        if not refreshing:
            body["user_id"] = user
        return httpx2.Response(200, json=body)
