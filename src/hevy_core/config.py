"""Settings from the environment. Anything but localhost counts as hosted and is stricter."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

LOCAL_HOSTS = ("127.0.0.1", "localhost")


class ConfigError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Config:
    client_id: str
    client_secret: str = field(repr=False)
    base_url: str = "http://127.0.0.1:8000"
    bind_host: str = "127.0.0.1"
    port: int = 8000
    data_dir: Path = Path("data")
    encryption_key: str | None = field(default=None, repr=False)
    operator_name: str | None = None
    operator_contact: str | None = None
    hosting_provider: str | None = None
    enabled_apps: frozenset[str] | None = None  # None means every app

    def __post_init__(self) -> None:
        url = urlsplit(self.base_url)
        if url.scheme not in ("http", "https") or not url.hostname or url.path or url.query:
            raise ConfigError("APP_BASE_URL must look like https://example.com (no path)")
        if not self.hosted:
            if self.bind_host != "127.0.0.1":
                raise ConfigError("A local APP_BASE_URL must bind to 127.0.0.1 only")
            return
        if url.scheme != "https":
            raise ConfigError("A hosted APP_BASE_URL must use https")
        required = {
            "TOKEN_ENCRYPTION_KEY": self.encryption_key,
            "OPERATOR_NAME": self.operator_name,
            "OPERATOR_CONTACT": self.operator_contact,
            "HOSTING_PROVIDER": self.hosting_provider,
        }
        if missing := [name for name, value in required.items() if not value]:
            raise ConfigError(f"A hosted app also needs: {', '.join(missing)}")

    @property
    def hosted(self) -> bool:
        return urlsplit(self.base_url).hostname not in LOCAL_HOSTS

    @property
    def redirect_uri(self) -> str:
        return f"{self.base_url}/oauth/callback"

    @property
    def allowed_hosts(self) -> list[str]:
        return [urlsplit(self.base_url).hostname] if self.hosted else list(LOCAL_HOSTS)

    @property
    def allowed_origins(self) -> frozenset[str]:
        if self.hosted:
            return frozenset({self.base_url})
        port = urlsplit(self.base_url).port
        return frozenset(f"http://{host}:{port}" for host in LOCAL_HOSTS)


def load_config(env: Mapping[str, str], data_dir: Path) -> Config:
    client_id = env.get("EXERCISE_SUBSTITUTION_CLIENT_ID")
    client_secret = env.get("EXERCISE_SUBSTITUTION_CLIENT_SECRET")
    if not client_id or not client_secret:
        raise ConfigError(
            "EXERCISE_SUBSTITUTION_CLIENT_ID and EXERCISE_SUBSTITUTION_CLIENT_SECRET must be set"
        )
    try:
        port = int(env.get("PORT") or 8000)
    except ValueError:
        raise ConfigError("PORT must be a number") from None
    return Config(
        client_id=client_id,
        client_secret=client_secret,
        # Render sets RENDER_EXTERNAL_URL to the service's public address.
        base_url=(
            env.get("APP_BASE_URL") or env.get("RENDER_EXTERNAL_URL") or f"http://127.0.0.1:{port}"
        ).rstrip("/"),
        bind_host=env.get("HOST") or "127.0.0.1",
        port=port,
        data_dir=Path(env.get("DATA_DIR") or data_dir),
        encryption_key=env.get("TOKEN_ENCRYPTION_KEY"),
        operator_name=env.get("OPERATOR_NAME"),
        operator_contact=env.get("OPERATOR_CONTACT"),
        hosting_provider=env.get("HOSTING_PROVIDER"),
        enabled_apps=frozenset(n.strip() for n in names.split(",") if n.strip())
        if (names := env.get("ENABLED_APPS"))
        else None,
    )
