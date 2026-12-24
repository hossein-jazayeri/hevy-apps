from datetime import UTC, datetime
from pathlib import Path

import httpx2
import pytest
from fastapi.testclient import TestClient

from apps import registry
from fake_hevy import ROUTINE_ID, FakeHevy, logged, template, workout
from hevy_core.auth import OAuth
from hevy_core.config import Config
from hevy_core.store import Store, Tokens, local_key
from hevy_core.web import create_app

ROUTINE = f"/substitutes/routines/{ROUTINE_ID}"
URL = f"{ROUTINE}/exercises/0"


@pytest.fixture
def fake() -> FakeHevy:
    return FakeHevy()


@pytest.fixture
def web(fake: FakeHevy, tmp_path: Path) -> TestClient:
    config = Config("client", "secret", data_dir=tmp_path)
    store = Store(tmp_path / "sessions.sqlite3", local_key(tmp_path / "token.key"))
    tokens = Tokens("access-0", "refresh-0", expires_at=float("inf"))
    store.sign_in("session-id", "user-a", tokens, expires=float("inf"))
    transport = httpx2.MockTransport(fake)
    app = create_app(
        config,
        OAuth(config, store, transport=transport),
        registry.ALL,
        transport=transport,
        now=lambda: datetime(2026, 12, 23, tzinfo=UTC),
    )
    client = TestClient(app, base_url="http://127.0.0.1:8000")
    client.cookies.set("session", "session-id")
    return client


def test_pages_link_from_routines_to_the_tab(web: TestClient) -> None:
    home = web.get("/").text
    assert 'href="/substitutes"' in home
    assert "next to Summary, History and How to" in home
    assert f'href="{ROUTINE}"' in web.get("/substitutes").text
    page = web.get(ROUTINE).text
    assert f'href="{URL}"' in page
    assert 'href="/substitutes">Routines</a>' in page
    assert "Push &lt;day&gt;" in page


def test_tab_lists_substitutes_with_weights(web: TestClient, fake: FakeHevy) -> None:
    text = web.get(URL).text

    assert 'aria-current="page">Substitutes</a>' in text
    assert "exercises to do instead of this one." in text
    order = [
        text.index(f'data-substitute="{title}"')
        for title in ("Chest Press (Machine)", "Chest Fly (Machine)")
    ]
    assert order == sorted(order)
    assert "Start at about 60 kg for 8 reps." in text
    assert "Last done 2026-12-20: 60 kg &times; 8" in text
    assert "Leg Press" not in text
    assert "Chest Stretch" not in text
    assert {r.method for r in fake.requests} == {"GET"}


def test_order_is_shared_muscles_then_most_recently_done(web: TestClient, fake: FakeHevy) -> None:
    fake.templates[0]["secondary_muscle_groups"] = ["triceps", "shoulders"]
    two = ["triceps", "shoulders"]
    fake.templates += [
        template("BOTH", "Zzz Fly", secondary_muscle_groups=two),
        template("OLD", "Aaa Dip"),
        template("NEVER", "Aaa Pullover"),
    ]
    fake.history = {"OLD": [logged(20, 8, "2026-11-01")], "MACHINE": [logged(60, 8)]}

    text = web.get(URL).text

    titles = ["Zzz Fly", "Chest Press (Machine)", "Aaa Dip", "Aaa Pullover"]
    order = [text.index(f'data-substitute="{title}"') for title in titles]
    assert order == sorted(order)


def test_only_the_closest_version_of_each_exercise_is_suggested(
    web: TestClient, fake: FakeHevy
) -> None:
    fake.templates += [
        template("D1", "Romanian Deadlift (Barbell)", secondary_muscle_groups=[]),
        template("D2", "Sumo Deadlift"),
        template("D3", "Deadlift (Dumbbell)", equipment="dumbbell"),
        template("D4", "Deadlift (Barbell)", equipment="barbell", secondary_muscle_groups=[]),
    ]

    text = web.get(URL).text

    assert text.count("Deadlift") == 2  # the one item: its attribute and its name
    assert 'data-substitute="Deadlift (Barbell)"' in text


def test_no_equipment_selection_and_plain_labels(web: TestClient, fake: FakeHevy) -> None:
    fake.templates.append(template("PUSHUP", "Push Up", type="reps_only", equipment="none"))
    fake.templates = [t for t in fake.templates if t["id"] not in ("MACHINE", "DB")]

    text = web.get(URL).text

    assert "Equipment:" not in text
    assert "?equipment=" not in text
    assert '<span class="muted">no equipment' in text


@pytest.mark.parametrize("kind", ["bodyweight_weighted", "bodyweight_assisted"])
def test_bodyweight_exercise_can_be_replaced_by_a_rep_exercise(
    web: TestClient, fake: FakeHevy, kind: str
) -> None:
    fake.templates[0]["type"] = kind

    assert 'data-substitute="Chest Press (Machine)"' in web.get(URL).text


def test_exercise_list_is_fetched_once_and_dropped_on_disconnect(
    web: TestClient, fake: FakeHevy
) -> None:
    def fetches() -> int:
        return sum(r.url.path == "/v1/exercise_templates" for r in fake.requests)

    web.get(URL)
    web.get(URL)
    assert fetches() == 1

    web.post("/disconnect", headers={"Origin": "http://127.0.0.1:8000"})
    assert web.get(URL, follow_redirects=False).headers["location"] == "/connect"


def test_recently_done_exercise_is_not_cut_from_a_long_list(
    web: TestClient, fake: FakeHevy
) -> None:
    fake.templates += [template(f"A{n}", f"Aaa Move{n:02d}") for n in range(12)]
    fake.templates.append(template("Z", "Zzz Carry"))
    fake.workouts = [workout("2026-12-20", "Z")]

    text = web.get(URL).text

    assert 'data-substitute="Zzz Carry"' in text
    assert text.count("data-substitute=") == 5


def test_errors(web: TestClient) -> None:
    assert web.get(f"{ROUTINE}/exercises/9").status_code == 404
    assert web.get("/substitutes/routines/unknown").status_code == 404
    assert web.get("/", headers={"host": "evil.example"}).status_code == 400
