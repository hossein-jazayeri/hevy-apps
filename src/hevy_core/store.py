"""Sessions and encrypted Hevy tokens in SQLite.

Session ids and OAuth states are kept only as hashes, so a copy of the database cannot be used to
impersonate a browser. Tokens are encrypted with a key that is not in the database.
"""

import hashlib
import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (user_id TEXT PRIMARY KEY, tokens BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (
    id_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS states (
    state_hash TEXT PRIMARY KEY, session_hash TEXT NOT NULL, expires REAL NOT NULL);
"""


@dataclass(frozen=True, slots=True)
class Tokens:
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_at: float


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def local_key(path: Path) -> str:
    """The key for a local run: made on first use, readable only by the current user."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return path.read_text(encoding="ascii").strip()
    key = Fernet.generate_key().decode()
    with os.fdopen(handle, "w", encoding="ascii") as file:
        file.write(key)
    return key


class Store:
    def __init__(self, path: Path, key: str) -> None:
        self._path = path
        # Some hosts generate keys in standard base64; Fernet wants the URL-safe alphabet.
        self._fernet = Fernet(key.translate(str.maketrans("+/", "-_")))
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))
        with self._db() as db:
            db.executescript(_SCHEMA)

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        """One short-lived connection per operation, committed on success."""
        with closing(sqlite3.connect(self._path, timeout=10)) as db, db:
            yield db

    def add_state(self, state: str, session_id: str, expires: float) -> None:
        with self._db() as db:
            db.execute(
                "INSERT INTO states VALUES (?, ?, ?)", (_hash(state), _hash(session_id), expires)
            )

    def take_state(self, state: str, session_id: str, now: float) -> bool:
        """True once, and only for the browser session the state was issued to."""
        with self._db() as db:
            found = db.execute(
                "DELETE FROM states WHERE state_hash = ? AND session_hash = ? AND expires >= ?",
                (_hash(state), _hash(session_id), now),
            )
            return found.rowcount == 1

    def sign_in(self, session_id: str, user_id: str, tokens: Tokens, expires: float) -> None:
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO users VALUES (?, ?)", (user_id, self._seal(tokens)))
            db.execute(
                "INSERT OR REPLACE INTO sessions VALUES (?, ?, ?)",
                (_hash(session_id), user_id, expires),
            )

    def user_of(self, session_id: str, now: float) -> str | None:
        with self._db() as db:
            row = db.execute(
                "SELECT user_id FROM sessions WHERE id_hash = ? AND expires >= ?",
                (_hash(session_id), now),
            ).fetchone()
        return None if row is None else row[0]

    def tokens(self, user_id: str) -> Tokens | None:
        with self._db() as db:
            row = db.execute("SELECT tokens FROM users WHERE user_id = ?", (user_id,)).fetchone()
        if row is None:
            return None
        try:
            return Tokens(**json.loads(self._fernet.decrypt(row[0])))
        except InvalidToken, ValueError, TypeError:
            return None

    def update_tokens(self, user_id: str, tokens: Tokens) -> None:
        with self._db() as db:
            # UPDATE, so a refresh can never bring back a user who has disconnected.
            db.execute(
                "UPDATE users SET tokens = ? WHERE user_id = ?", (self._seal(tokens), user_id)
            )

    def forget(self, user_id: str) -> None:
        """Delete the user's tokens and sign them out everywhere."""
        with self._db() as db:
            db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
            db.execute("DELETE FROM users WHERE user_id = ?", (user_id,))

    def purge(self, now: float) -> None:
        """Delete expired states and sessions, and tokens that no session can reach."""
        with self._db() as db:
            db.execute("DELETE FROM states WHERE expires < ?", (now,))
            db.execute("DELETE FROM sessions WHERE expires < ?", (now,))
            db.execute("DELETE FROM users WHERE user_id NOT IN (SELECT user_id FROM sessions)")

    def _seal(self, tokens: Tokens) -> bytes:
        return self._fernet.encrypt(json.dumps(asdict(tokens)).encode())
