"""Several apps in one service: each under its own prefix, sharing only the sign-in."""

import ast
from pathlib import Path
from typing import Annotated

import httpx2
import pytest
from fastapi import APIRouter, Depends, Request
from fastapi.testclient import TestClient

from apps import registry
from fake_hevy import FakeHevy
from hevy_core.auth import OAuth
from hevy_core.config import Config, ConfigError
from hevy_core.hevy import Hevy
from hevy_core.store import Store, Tokens, local_key
from hevy_core.web import HevyApp, Platform, create_app

SOURCE = Path(__file__).parents[2] / "src"


def second_app(folder: Path) -> HevyApp:
    """A made-up app with the same template file names as the real one."""
    folder.mkdir()
    (folder / "routines.html").write_text('{% extends "base.html" %}', encoding="utf-8")
    (folder / "privacy.html").write_text("<p>Second app reads routines.</p>", encoding="utf-8")

    def routes(platform: Platform) -> APIRouter:
        router = APIRouter()
        Client = Annotated[Hevy, Depends(platform.hevy(None))]

        @router.get("")
        def page(request: Request, hevy: Client):
            hevy.routines()
            return platform.render(request, "second/routines.html", {})

        return router

    return HevyApp("second", "Second App", "Does something else.", folder, routes)


@pytest.fixture
def service(tmp_path: Path):
    def make(**settings: object) -> TestClient:
        config = Config("client", "secret", data_dir=tmp_path, **settings)
        store = Store(tmp_path / "sessions.sqlite3", local_key(tmp_path / "token.key"))
        tokens = Tokens("access-0", "refresh-0", expires_at=float("inf"))
        store.sign_in("session-id", "user-a", tokens, expires=float("inf"))
        transport = httpx2.MockTransport(FakeHevy())
        apps = (*registry.ALL, second_app(tmp_path / f"second-{len(list(tmp_path.iterdir()))}"))
        app = create_app(
            config, OAuth(config, store, transport=transport), apps, transport=transport
        )
        web = TestClient(app, base_url="http://127.0.0.1:8000")
        web.cookies.set("session", "session-id")
        return web

    return make


def test_apps_sit_side_by_side_with_one_sign_in(service) -> None:
    web = service()

    home = web.get("/").text
    assert 'href="/substitutes"' in home
    assert 'href="/second"' in home
    assert "<h1>Routines</h1>" in web.get("/substitutes").text
    second = web.get("/second")
    assert second.status_code == 200
    assert "<h1>Routines</h1>" not in second.text
    privacy = web.get("/privacy").text
    assert "Second app reads routines." in privacy
    assert "in memory for about 5 minutes" in privacy


def test_a_switched_off_app_is_gone(service) -> None:
    web = service(enabled_apps=frozenset({"second"}))

    assert web.get("/substitutes").status_code == 404
    assert web.get("/second").status_code == 200
    assert "Substitutes" not in web.get("/").text + web.get("/privacy").text


def test_an_unknown_app_name_is_refused(service) -> None:
    with pytest.raises(ConfigError, match="nope"):
        service(enabled_apps=frozenset({"nope"}))


def _imports(file: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return names


def test_apps_import_only_the_core_and_themselves() -> None:
    for file in SOURCE.rglob("*.py"):
        parts = file.relative_to(SOURCE).parts
        used = {n for n in _imports(file) if n == "apps" or n.startswith("apps.")}
        if parts[0] == "hevy_core":
            assert not used, f"{file} imports an app"
        elif len(parts) > 2:  # inside one app's package
            own = f"apps.{parts[1]}"
            assert all(n == own or n.startswith(f"{own}.") for n in used), file
