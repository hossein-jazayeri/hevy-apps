import base64
from pathlib import Path

import pytest

from hevy_core.config import ConfigError, load_config
from hevy_core.store import Store

CLIENT = {
    "EXERCISE_SUBSTITUTION_CLIENT_ID": "id",
    "EXERCISE_SUBSTITUTION_CLIENT_SECRET": "very-secret",
}
HOSTED = {
    **CLIENT,
    "APP_BASE_URL": "https://substitutes.example/",
    "HOST": "0.0.0.0",
    "TOKEN_ENCRYPTION_KEY": "key",
    "OPERATOR_NAME": "Operator",
    "OPERATOR_CONTACT": "privacy@example.com",
    "HOSTING_PROVIDER": "Host",
}


def test_local_by_default() -> None:
    config = load_config(CLIENT, Path("data"))

    assert not config.hosted
    assert config.redirect_uri == "http://127.0.0.1:8000/oauth/callback"
    assert "very-secret" not in repr(config)


@pytest.mark.parametrize(
    ("value", "enabled"),
    [(None, None), ("", None), ("substitutes", {"substitutes"}), (" a, b ,", {"a", "b"})],
)
def test_enabled_apps(value: str | None, enabled: set[str] | None) -> None:
    env = CLIENT if value is None else {**CLIENT, "ENABLED_APPS": value}

    assert load_config(env, Path("data")).enabled_apps == enabled


def test_hosted() -> None:
    config = load_config(HOSTED, Path("data"))

    assert config.hosted
    assert config.allowed_hosts == ["substitutes.example"]
    assert config.redirect_uri == "https://substitutes.example/oauth/callback"


@pytest.mark.parametrize(
    "env",
    [
        {},
        {**CLIENT, "HOST": "0.0.0.0"},
        {**CLIENT, "PORT": "abc"},
        {**HOSTED, "APP_BASE_URL": "http://substitutes.example"},
        {**HOSTED, "APP_BASE_URL": "https://substitutes.example/app"},
        {**HOSTED, "TOKEN_ENCRYPTION_KEY": ""},
        {**HOSTED, "OPERATOR_CONTACT": ""},
    ],
)
def test_refused(env: dict[str, str]) -> None:
    with pytest.raises(ConfigError):
        load_config(env, Path("data"))


def test_render_address_is_used_when_none_is_set() -> None:
    env = {k: v for k, v in HOSTED.items() if k != "APP_BASE_URL"}
    env["RENDER_EXTERNAL_URL"] = "https://app.onrender.com"

    assert load_config(env, Path("data")).redirect_uri == "https://app.onrender.com/oauth/callback"


def test_store_accepts_a_key_in_standard_base64(tmp_path: Path) -> None:
    key = base64.b64encode(bytes([251, 255]) * 16).decode()
    assert "+" in key or "/" in key

    Store(tmp_path / "sessions.sqlite3", key)
