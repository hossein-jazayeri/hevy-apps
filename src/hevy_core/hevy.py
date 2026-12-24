"""Read-only Hevy API client: it has no method that writes."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import islice
from typing import Any

import httpx2

BASE_URL = "https://api.hevyapp.com"


class HevyError(Exception):
    """A request to Hevy failed; ``status`` is 0 when there was no response."""

    def __init__(self, status: int, path: str) -> None:
        super().__init__(f"GET {path} failed ({status or 'no response'})")
        self.status = status


@dataclass(frozen=True, slots=True)
class Template:
    id: str
    title: str
    type: str | None
    muscle: str | None
    secondary_muscles: frozenset[str]
    equipment: str | None


@dataclass(frozen=True, slots=True)
class Exercise:
    index: int
    title: str
    template_id: str
    target_reps: int | None  # the most reps any normal set asks for


@dataclass(frozen=True, slots=True)
class Routine:
    id: str
    title: str
    exercises: tuple[Exercise, ...]


@dataclass(frozen=True, slots=True)
class LoggedSet:
    started: datetime
    type: str | None
    weight_kg: float | None
    reps: float | None


def _time(value: str | None) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value or "")
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _template(raw: dict[str, Any]) -> Template:
    return Template(
        id=raw["id"],
        title=raw.get("title") or "",
        type=raw.get("type"),
        muscle=raw.get("primary_muscle_group"),
        secondary_muscles=frozenset(raw.get("secondary_muscle_groups") or ()),
        equipment=raw.get("equipment"),
    )


def _target_reps(sets: list[dict[str, Any]]) -> int | None:
    reps = [
        (s.get("rep_range") or {}).get("end") or s.get("reps")
        for s in sets
        if s.get("type") == "normal"
    ]
    return max((int(r) for r in reps if r), default=None)


def _routine(raw: dict[str, Any]) -> Routine:
    return Routine(
        id=raw["id"],
        title=raw.get("title") or "",
        exercises=tuple(
            Exercise(
                index=e.get("index", position),
                title=e.get("title") or "",
                template_id=e["exercise_template_id"],
                target_reps=_target_reps(e.get("sets") or []),
            )
            for position, e in enumerate(raw.get("exercises") or [])
        ),
    )


class Hevy:
    def __init__(
        self,
        token: Callable[..., str],
        transport: httpx2.BaseTransport | None = None,
        cache_templates: Callable[[Callable], dict[str, Template]] | None = None,
    ) -> None:
        """``token(rejected=None)`` returns the access token of the user being served."""
        self._token = token
        self._cache_templates = cache_templates
        self._http = httpx2.Client(base_url=BASE_URL, transport=transport, timeout=10.0)

    def close(self) -> None:
        self._http.close()

    def _send(self, path: str, params: dict[str, Any], token: str) -> httpx2.Response:
        try:
            return self._http.get(path, params=params, headers={"Authorization": f"Bearer {token}"})
        except httpx2.TransportError:
            raise HevyError(0, path) from None

    def _get(self, path: str, **params: Any) -> Any:
        token = self._token()
        response = self._send(path, params, token)
        if response.status_code == 401:
            response = self._send(path, params, self._token(rejected=token))
        if response.status_code != 200:
            raise HevyError(response.status_code, path)
        try:
            return response.json()
        except ValueError:
            raise HevyError(response.status_code, path) from None

    def _pages(self, path: str, key: str, size: int) -> Iterator[dict[str, Any]]:
        page = 1
        while True:
            try:
                body = self._get(path, page=page, pageSize=size)
            except HevyError as error:
                if error.status == 404 and page > 1:
                    return
                raise
            items = body.get(key) or []
            yield from items
            if not items or page >= (body.get("page_count") or 0):
                return
            page += 1

    def routines(self) -> list[Routine]:
        return [_routine(r) for r in self._pages("/v1/routines", "routines", 10)]

    def routine(self, routine_id: str) -> Routine:
        raw = self._get(f"/v1/routines/{routine_id}")["routine"]
        # The spec says object; the live API has been seen to return a one-element list.
        return _routine(raw[0] if isinstance(raw, list) else raw)

    def templates(self) -> dict[str, Template]:
        if self._cache_templates:
            return self._cache_templates(self._load_templates)
        return self._load_templates()

    def _load_templates(self) -> dict[str, Template]:
        pages = self._pages("/v1/exercise_templates", "exercise_templates", 100)
        return {t.id: t for t in map(_template, pages)}

    def recent_exercises(self, workouts: int = 50) -> dict[str, datetime]:
        """When each exercise was last done, going by the latest ``workouts`` sessions."""
        done: dict[str, datetime] = {}
        for workout in islice(self._pages("/v1/workouts", "workouts", 10), workouts):
            started = _time(workout.get("start_time")) or datetime.fromtimestamp(0, UTC)
            for exercise in workout.get("exercises") or []:
                template_id = exercise["exercise_template_id"]
                done[template_id] = max(started, done.get(template_id, started))
        return done

    def history(self, template_id: str) -> list[LoggedSet]:
        entries = self._get(f"/v1/exercise_history/{template_id}").get("exercise_history") or []
        sets = []
        for entry in entries:
            started = _time(entry.get("workout_start_time"))
            if started is None:
                continue
            sets.append(
                LoggedSet(
                    started=started,
                    type=entry.get("set_type"),
                    weight_kg=entry.get("weight_kg"),
                    reps=entry.get("reps"),
                )
            )
        return sets
