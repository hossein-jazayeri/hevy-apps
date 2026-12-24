import stat
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from fastapi.testclient import TestClient

from fake_hevy import FakeHevy
from hevy_substitutes.auth import OAuth, TokenStore
from hevy_substitutes.web import create_app

ORIGIN = {"Origin": "http://127.0.0.1:8000"}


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
def token_file(tmp_path: Path) -> Path:
    return tmp_path / "data" / "tokens.json"


@pytest.fixture
def web(fake: FakeHevy, clock: Clock, token_file: Path) -> TestClient:
    transport = httpx2.MockTransport(fake)
    oauth = OAuth(
        "client-id", "client-secret", TokenStore(token_file), transport=transport, clock=clock
    )
    app = create_app(oauth, transport=transport)
    return TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False)


def start(web: TestClient) -> dict[str, str]:
    url = urlsplit(web.get("/oauth/start").headers["location"])
    assert (url.netloc, url.path) == ("hevy.com", "/oauth/authorize")
    return {k: v[0] for k, v in parse_qs(url.query).items()}


def sign_in(web: TestClient) -> None:
    state = start(web)["state"]
    response = web.get("/oauth/callback", params={"code": "good-code", "state": state})
    assert response.headers["location"] == "/"


def test_pages_ask_to_connect_first(web: TestClient, fake: FakeHevy) -> None:
    response = web.get("/")

    assert response.headers["location"] == "/connect"
    assert "Connect to Hevy" in web.get("/connect").text
    assert fake.requests == []


def test_sign_in_stores_tokens_privately_and_uses_them(
    web: TestClient, fake: FakeHevy, token_file: Path
) -> None:
    query = start(web)
    assert query["client_id"] == "client-id"
    assert query["redirect_uri"] == "http://127.0.0.1:8000/oauth/callback"
    assert "client-secret" not in str(query)

    web.get("/oauth/callback", params={"code": "good-code", "state": query["state"]})

    assert fake.token_forms[0]["client_secret"] == "client-secret"
    assert stat.S_IMODE(token_file.stat().st_mode) == 0o600
    assert web.get("/").status_code == 200
    assert fake.requests[-1].headers["authorization"] == "Bearer access-1"


def test_callback_needs_a_state_from_this_app_and_only_once(
    web: TestClient, fake: FakeHevy
) -> None:
    bad = web.get("/oauth/callback", params={"code": "good-code", "state": "forged"})
    assert bad.status_code == 502
    assert fake.token_forms == []

    state = start(web)["state"]
    web.get("/oauth/callback", params={"code": "good-code", "state": state})
    again = web.get("/oauth/callback", params={"code": "good-code", "state": state})
    assert again.status_code == 502
    assert len(fake.token_forms) == 1


def test_expired_state_is_refused(web: TestClient, clock: Clock, fake: FakeHevy) -> None:
    state = start(web)["state"]
    clock.now += 601

    response = web.get("/oauth/callback", params={"code": "good-code", "state": state})

    assert response.status_code == 502
    assert fake.token_forms == []


def test_declined_access(web: TestClient, fake: FakeHevy) -> None:
    state = start(web)["state"]

    response = web.get("/oauth/callback", params={"error": "access_denied", "state": state})

    assert response.status_code == 400
    assert fake.token_forms == []


def test_expired_access_token_is_refreshed_and_rotated(
    web: TestClient, clock: Clock, fake: FakeHevy, token_file: Path
) -> None:
    sign_in(web)
    clock.now += 3600

    assert web.get("/").status_code == 200
    clock.now += 3600
    assert web.get("/").status_code == 200

    assert [f.get("refresh_token") for f in fake.token_forms[1:]] == ["refresh-1", "refresh-2"]
    assert "refresh-3" in token_file.read_text()


def test_rejected_access_token_is_refreshed_once(web: TestClient, fake: FakeHevy) -> None:
    sign_in(web)
    fake.rejected.add("access-1")  # not expired yet, but Hevy says 401

    assert web.get("/").status_code == 200
    assert [f["grant_type"] for f in fake.token_forms] == ["authorization_code", "refresh_token"]


def test_revoked_access_leads_back_to_connect(
    web: TestClient, clock: Clock, fake: FakeHevy
) -> None:
    sign_in(web)
    clock.now += 3600
    fake.token_status = 400

    assert web.get("/").headers["location"] == "/connect"


def test_failed_refresh_keeps_the_tokens(
    web: TestClient, clock: Clock, fake: FakeHevy, token_file: Path
) -> None:
    sign_in(web)
    clock.now += 3600
    fake.token_status = 500
    before = token_file.read_text()

    response = web.get("/")

    assert response.status_code == 502
    assert "refresh-1" not in response.text
    assert token_file.read_text() == before


def test_disconnect_only_from_this_app(web: TestClient, token_file: Path) -> None:
    sign_in(web)

    assert web.post("/disconnect", headers={"Origin": "http://evil.example"}).status_code == 403
    assert token_file.exists()
    assert web.post("/disconnect", headers=ORIGIN).headers["location"] == "/connect"
    assert not token_file.exists()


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
