import stat
from collections.abc import Callable
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from fastapi.testclient import TestClient

from apps import registry
from fake_hevy import FakeHevy
from hevy_core.auth import OAuth
from hevy_core.config import Config
from hevy_core.store import Store, local_key
from hevy_core.web import create_app

LOCAL = "http://127.0.0.1:8000"
PUBLIC = "https://substitutes.example"
DAY = 24 * 3600


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def fake() -> FakeHevy:
    return FakeHevy()


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def database(tmp_path: Path) -> Path:
    return tmp_path / "data" / "sessions.sqlite3"


@pytest.fixture
def browser(fake: FakeHevy, clock: Clock, database: Path) -> Callable[..., TestClient]:
    """``browser()`` is a new browser with its own cookies, all talking to one app."""
    apps: dict[str, object] = {}

    def make(base_url: str = LOCAL) -> TestClient:
        if base_url not in apps:
            hosted = (
                {}
                if base_url == LOCAL
                else {
                    "encryption_key": local_key(database.parent / "token.key"),
                    "operator_name": "Example Operator",
                    "operator_contact": "privacy@example.com",
                    "hosting_provider": "Example Host",
                }
            )
            config = Config("client-id", "client-secret", base_url=base_url, **hosted)
            store = Store(database, local_key(database.parent / "token.key"))
            transport = httpx2.MockTransport(fake)
            oauth = OAuth(config, store, transport=transport, clock=clock)
            apps[base_url] = create_app(config, oauth, registry.ALL, transport=transport)
        return TestClient(apps[base_url], base_url=base_url, follow_redirects=False)

    return make


@pytest.fixture
def web(browser: Callable[..., TestClient]) -> TestClient:
    return browser()


def start(web: TestClient) -> dict[str, str]:
    url = urlsplit(web.get("/oauth/start").headers["location"])
    assert (url.netloc, url.path) == ("hevy.com", "/oauth/authorize")
    return {k: v[0] for k, v in parse_qs(url.query).items()}


def callback(web: TestClient, state: str, **params: str) -> httpx2.Response:
    return web.get("/oauth/callback", params={"state": state, **(params or {"code": "good-code"})})


def sign_in(web: TestClient) -> None:
    assert callback(web, start(web)["state"]).headers["location"] == "/"


def bearer(fake: FakeHevy) -> str:
    return fake.requests[-1].headers["authorization"]


def test_pages_ask_to_connect_first(web: TestClient, fake: FakeHevy) -> None:
    assert web.get("/substitutes").headers["location"] == "/connect"
    assert "Connect to Hevy" in web.get("/connect").text
    assert fake.requests == []


def test_sign_in_keeps_encrypted_tokens_in_private_files(
    web: TestClient, fake: FakeHevy, database: Path
) -> None:
    query = start(web)
    assert query["redirect_uri"] == f"{LOCAL}/oauth/callback"
    assert "client-secret" not in str(query)

    before = web.cookies["session"]
    callback(web, query["state"])

    assert web.cookies["session"] != before  # a new session id after sign-in
    assert web.get("/substitutes").status_code == 200
    assert bearer(fake) == "Bearer access-1"
    stored = database.read_bytes()
    for secret in (b"access-1", b"refresh-1", web.cookies["session"].encode()):
        assert secret not in stored
    for file in (database, database.parent / "token.key"):
        assert stat.S_IMODE(file.stat().st_mode) == 0o600


def test_each_browser_has_its_own_sign_in(
    browser: Callable[..., TestClient], fake: FakeHevy
) -> None:
    alice, bob, stranger = browser(), browser(), browser()
    sign_in(alice)
    fake.user = "user-b"
    sign_in(bob)

    assert stranger.get("/substitutes").headers["location"] == "/connect"
    alice.get("/substitutes")
    assert bearer(fake) == "Bearer access-1"
    bob.get("/substitutes")
    assert bearer(fake) == "Bearer access-2"

    bob.post("/disconnect", headers={"Origin": LOCAL})
    assert bob.get("/substitutes").headers["location"] == "/connect"
    assert alice.get("/substitutes").status_code == 200


def test_state_works_only_once_and_only_in_the_browser_that_started(
    browser: Callable[..., TestClient], fake: FakeHevy
) -> None:
    attacker, victim = browser(), browser()
    state = start(attacker)["state"]
    start(victim)

    assert callback(victim, state).status_code == 502
    assert callback(browser(), state).status_code == 502
    assert callback(attacker, "forged").status_code == 502
    assert fake.token_forms == []

    state = start(attacker)["state"]
    cookie = attacker.cookies["session"]
    callback(attacker, state)
    attacker.cookies.set("session", cookie)
    assert callback(attacker, state).status_code == 502
    assert len(fake.token_forms) == 1


def test_expired_state_and_declined_access(web: TestClient, clock: Clock, fake: FakeHevy) -> None:
    state = start(web)["state"]
    clock.now += 601
    assert callback(web, state).status_code == 502

    assert callback(web, start(web)["state"], error="access_denied").status_code == 400
    assert fake.token_forms == []


def test_expired_access_token_is_refreshed_and_rotated(
    web: TestClient, clock: Clock, fake: FakeHevy
) -> None:
    sign_in(web)
    clock.now += 3600
    assert web.get("/substitutes").status_code == 200
    clock.now += 3600
    assert web.get("/substitutes").status_code == 200

    assert [f.get("refresh_token") for f in fake.token_forms[1:]] == ["refresh-1", "refresh-2"]


def test_rejected_access_token_is_refreshed_once(web: TestClient, fake: FakeHevy) -> None:
    sign_in(web)
    fake.rejected.add("access-1")

    assert web.get("/substitutes").status_code == 200
    assert [f["grant_type"] for f in fake.token_forms] == ["authorization_code", "refresh_token"]


@pytest.mark.parametrize(("status", "deleted"), [(400, True), (401, False), (500, False)])
def test_refused_refresh_deletes_tokens_only_when_access_ended(
    web: TestClient, clock: Clock, fake: FakeHevy, status: int, deleted: bool
) -> None:
    sign_in(web)
    clock.now += 3600
    fake.token_status = status
    response = web.get("/substitutes")
    assert response.status_code == (502 if status == 500 else 303)
    assert "refresh-1" not in response.text

    fake.token_status = 200
    assert web.get("/substitutes").status_code == (303 if deleted else 200)


def test_sign_in_ends_after_30_days(
    web: TestClient, clock: Clock, fake: FakeHevy, database: Path
) -> None:
    sign_in(web)
    clock.now += 31 * DAY

    assert web.get("/substitutes").headers["location"] == "/connect"
    assert len(fake.token_forms) == 1  # deleted, not refreshed


def test_disconnect_only_from_this_app(web: TestClient) -> None:
    sign_in(web)

    assert web.post("/disconnect", headers={"Origin": "http://evil.example"}).status_code == 403
    assert web.get("/substitutes").status_code == 200
    response = web.post("/disconnect", headers={"Origin": LOCAL})
    assert response.headers["location"] == "/connect"
    assert web.get("/substitutes").headers["location"] == "/connect"


def test_hosted_app(browser: Callable[..., TestClient], fake: FakeHevy) -> None:
    web = browser(PUBLIC)
    first = web.get("/oauth/start")
    cookie = first.headers["set-cookie"]
    for flag in ("__Host-session=", "HttpOnly", "Secure", "SameSite=lax", "Path=/"):
        assert flag in cookie
    query = parse_qs(urlsplit(first.headers["location"]).query)
    assert query["redirect_uri"] == [f"{PUBLIC}/oauth/callback"]
    callback(web, query["state"][0])
    page = web.get("/substitutes")

    assert page.status_code == 200
    assert page.headers["cache-control"] == "no-store"
    assert "max-age" in page.headers["strict-transport-security"]
    privacy = web.get("/privacy").text
    for text in ("Example Operator", "privacy@example.com", "Example Host"):
        assert text in privacy
    assert "your own computer" not in privacy + web.get("/connect").text
    assert web.get("/substitutes", headers={"host": "127.0.0.1"}).status_code == 400
    assert web.post("/disconnect", headers={"Origin": PUBLIC}).status_code == 303


def test_sign_in_started_on_localhost_moves_to_the_redirect_host(
    browser: Callable[..., TestClient],
) -> None:
    web = browser()

    response = web.get("/oauth/start", headers={"host": "localhost:8000"})

    assert response.headers["location"] == f"{LOCAL}/oauth/start"


def test_privacy_notice_and_independence_line_need_no_connection(
    web: TestClient, fake: FakeHevy
) -> None:
    for path in ("/connect", "/privacy"):
        page = web.get(path)
        assert page.status_code == 200
        assert "not affiliated with, sponsored or endorsed by Hevy" in page.text
        assert 'href="/privacy"' in page.text
    assert "Who receives your data" in web.get("/connect").text
    assert 'action="/disconnect"' in web.get("/privacy").text
    assert fake.requests == []
