"""Hevy OAuth (authorization code grant), as in https://developers.hevy.com/authentication.

Each browser has its own session. Tokens belong to the Hevy user the session signed in as.
"""

import logging
import secrets
import threading
import time
from collections.abc import Callable
from urllib.parse import urlencode

import httpx2

from hevy_core.config import Config
from hevy_core.store import Store, Tokens

log = logging.getLogger(__name__)

AUTHORIZE_URL = "https://hevy.com/oauth/authorize"
TOKEN_URL = "https://hevy.com/api/token"  # noqa: S105 (an address, not a secret)
# Chosen on the Hevy OAuth app, not sent in the authorization request.
SCOPES = ("read-routine", "read-exercise", "read-workout")

STATE_LIFETIME_S = 600
SESSION_LIFETIME_S = 30 * 24 * 3600
EXPIRY_MARGIN_S = 60


class NotConnected(Exception):
    """There is no usable token: the user has to connect (again)."""


class AuthError(Exception):
    """The OAuth exchange failed. Messages never contain codes, tokens or the secret."""


class _Refused(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


class OAuth:
    def __init__(
        self,
        config: Config,
        store: Store,
        *,
        transport: httpx2.BaseTransport | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._config = config
        self._store = store
        self._transport = transport
        self._clock = clock
        self._forgetters: list[Callable[[str], None]] = []
        # A refresh token works once: one refresh at a time per user (in this one process).
        self._locks = tuple(threading.Lock() for _ in range(64))

    def _lock(self, user_id: str) -> threading.Lock:
        return self._locks[hash(user_id) % len(self._locks)]

    def on_forget(self, callback: Callable[[str], None]) -> None:
        """``callback(user_id)`` runs when a user's data must go."""
        self._forgetters.append(callback)

    def start(self, session_id: str | None) -> tuple[str, str]:
        """The session to remember and the Hevy address to send the browser to."""
        session_id = session_id or secrets.token_urlsafe(32)
        state = secrets.token_urlsafe(32)
        now = self._clock()
        self._store.purge(now)
        self._store.add_state(state, session_id, now + STATE_LIFETIME_S)
        query = {
            "client_id": self._config.client_id,
            "redirect_uri": self._config.redirect_uri,
            "state": state,
        }
        return session_id, f"{AUTHORIZE_URL}?{urlencode(query)}"

    def check_state(self, session_id: str | None, state: str | None) -> None:
        if not (session_id and state) or not self._store.take_state(
            state, session_id, self._clock()
        ):
            log.warning("sign-in rejected: unknown or expired state")
            raise AuthError("This sign-in link is unknown or expired. Start again.")

    def connect(self, code: str) -> str:
        """Exchange the code; returns a new session id (never the pre-sign-in one)."""
        try:
            body = self._request({"grant_type": "authorization_code", "code": code})
        except _Refused as refused:
            raise self._failed(refused.status) from None
        user_id = body.get("user_id")
        if not isinstance(user_id, str) or not user_id:
            raise AuthError("Hevy sent an unexpected sign-in response.")
        session_id = secrets.token_urlsafe(32)
        now = self._clock()
        self._store.sign_in(session_id, user_id, self._tokens(body), now + SESSION_LIFETIME_S)
        log.info("sign-in succeeded")
        return session_id

    def access_token(self, session_id: str | None, *, rejected: str | None = None) -> str:
        """A valid access token; refreshes when expired or when Hevy ``rejected`` it."""
        user_id = self._user(session_id)
        with self._lock(user_id):
            tokens = self._store.tokens(user_id)
            if tokens is None:
                raise NotConnected
            fresh = tokens.expires_at - EXPIRY_MARGIN_S > self._clock()
            if fresh and tokens.access_token != rejected:
                return tokens.access_token
            try:
                body = self._request(
                    {"grant_type": "refresh_token", "refresh_token": tokens.refresh_token}
                )
            except _Refused as refused:
                if refused.status == 400:  # the grant is gone, for example revoked in Hevy
                    log.info("access ended: deleting the user's tokens")
                    self._forget(user_id)
                    raise NotConnected from None
                if refused.status == 401:
                    log.error("token refresh unauthorized: check the client secret")
                    raise NotConnected from None
                raise self._failed(refused.status) from None
            tokens = self._tokens(body)
            # Saved before use: the old refresh token no longer works.
            self._store.update_tokens(user_id, tokens)
            return tokens.access_token

    def user_id(self, session_id: str | None) -> str:
        return self._user(session_id)

    def _forget(self, user_id: str) -> None:
        self._store.forget(user_id)
        for forget in self._forgetters:
            forget(user_id)

    def disconnect(self, session_id: str | None) -> None:
        try:
            user_id = self._user(session_id)
        except NotConnected:
            return
        with self._lock(user_id):
            self._forget(user_id)
        log.info("disconnected: tokens deleted")

    def _user(self, session_id: str | None) -> str:
        now = self._clock()
        self._store.purge(now)
        user_id = self._store.user_of(session_id, now) if session_id else None
        if user_id is None:
            raise NotConnected
        return user_id

    def _failed(self, status: int) -> AuthError:
        log.error("token request refused with status %s", status)
        return AuthError(f"Hevy refused the sign-in ({status}).")

    def _tokens(self, body: dict) -> Tokens:
        try:
            return Tokens(
                access_token=body["access_token"],
                refresh_token=body["refresh_token"],
                expires_at=self._clock() + float(body["expires_in"]),
            )
        except ValueError, KeyError, TypeError:
            raise AuthError("Hevy sent an unexpected sign-in response.") from None

    def _request(self, grant: dict[str, str]) -> dict:
        form = {
            **grant,
            "client_id": self._config.client_id,
            "client_secret": self._config.client_secret,
        }
        try:
            with httpx2.Client(transport=self._transport, timeout=10.0) as http:
                response = http.post(TOKEN_URL, data=form)
        except httpx2.TransportError:
            log.error("token request failed: Hevy unreachable")
            raise AuthError("Could not reach Hevy to sign in. Try again.") from None
        if response.status_code != 200:
            raise _Refused(response.status_code)
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise AuthError("Hevy sent an unexpected sign-in response.")
        return body
