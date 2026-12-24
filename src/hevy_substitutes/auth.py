"""Hevy OAuth (authorization code grant), as in https://developers.hevy.com/authentication."""

import json
import os
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import urlencode

import httpx2

AUTHORIZE_URL = "https://hevy.com/oauth/authorize"
TOKEN_URL = "https://hevy.com/api/token"  # noqa: S105 (an address, not a secret)
# Must be registered, character for character, on the Hevy OAuth app.
REDIRECT_URI = "http://127.0.0.1:8000/oauth/callback"
# Chosen on the Hevy OAuth app, not sent in the authorization request.
SCOPES = ("read-routine", "read-exercise", "read-workout")

STATE_LIFETIME_S = 600
EXPIRY_MARGIN_S = 60


class NotConnected(Exception):
    """There is no usable token: the user has to connect (again)."""


class AuthError(Exception):
    """The OAuth exchange failed. Messages never contain codes, tokens or the secret."""


@dataclass(frozen=True, slots=True)
class Tokens:
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_at: float


class TokenStore:
    """The tokens in a file only the current user can read."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def load(self) -> Tokens | None:
        try:
            return Tokens(**json.loads(self._path.read_text(encoding="utf-8")))
        except FileNotFoundError, ValueError, TypeError:
            return None

    def save(self, tokens: Tokens) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._path.with_suffix(".tmp")
        temporary.unlink(missing_ok=True)
        handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            json.dump(asdict(tokens), file)
            file.flush()
            os.fsync(file.fileno())
        # Atomic: a crash leaves the old file or the new one, never half of either.
        os.replace(temporary, self._path)

    def clear(self) -> None:
        self._path.unlink(missing_ok=True)


class OAuth:
    def __init__(
        self,
        client_id: str,
        client_secret: str,
        store: TokenStore,
        *,
        transport: httpx2.BaseTransport | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._store = store
        self._transport = transport
        self._clock = clock
        # A refresh token works once, so only one thread may refresh at a time.
        self._lock = threading.Lock()
        self._states: dict[str, float] = {}

    def authorize_url(self) -> str:
        state = secrets.token_urlsafe(32)
        self._states[state] = self._clock() + STATE_LIFETIME_S
        query = {"client_id": self._client_id, "redirect_uri": REDIRECT_URI, "state": state}
        return f"{AUTHORIZE_URL}?{urlencode(query)}"

    def check_state(self, state: str | None) -> None:
        """Accept only a state this process issued, and only once."""
        expires = self._states.pop(state or "", None)
        if expires is None or expires < self._clock():
            raise AuthError("This sign-in link is unknown or expired. Start again.")

    def connect(self, code: str) -> None:
        with self._lock:
            self._store.save(self._request({"grant_type": "authorization_code", "code": code}))

    def access_token(self, *, rejected: str | None = None) -> str:
        """A valid access token; refreshes when expired or when Hevy ``rejected`` it."""
        with self._lock:
            tokens = self._store.load()
            if tokens is None:
                raise NotConnected
            fresh = tokens.expires_at - EXPIRY_MARGIN_S > self._clock()
            if fresh and tokens.access_token != rejected:
                return tokens.access_token
            tokens = self._request(
                {"grant_type": "refresh_token", "refresh_token": tokens.refresh_token}
            )
            # Saved before use: the old refresh token no longer works.
            self._store.save(tokens)
            return tokens.access_token

    def is_connected(self) -> bool:
        return self._store.load() is not None

    def disconnect(self) -> None:
        with self._lock:
            self._store.clear()

    def _request(self, grant: dict[str, str]) -> Tokens:
        form = {**grant, "client_id": self._client_id, "client_secret": self._client_secret}
        try:
            with httpx2.Client(transport=self._transport, timeout=10.0) as http:
                response = http.post(TOKEN_URL, data=form)
        except httpx2.TransportError:
            raise AuthError("Could not reach Hevy to sign in. Try again.") from None
        if response.status_code in (400, 401) and grant["grant_type"] == "refresh_token":
            raise NotConnected
        if response.status_code != 200:
            raise AuthError(
                f"Hevy refused the sign-in ({response.status_code})."
                " Check EXERCISE_SUBSTITUTION_CLIENT_ID and EXERCISE_SUBSTITUTION_CLIENT_SECRET."
            )
        try:
            body = response.json()
            return Tokens(
                access_token=body["access_token"],
                refresh_token=body["refresh_token"],
                expires_at=self._clock() + float(body["expires_in"]),
            )
        except ValueError, KeyError, TypeError:
            raise AuthError("Hevy sent an unexpected sign-in response.") from None
