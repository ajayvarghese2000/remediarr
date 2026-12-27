"""Administrator credentials and dashboard sessions."""

import hashlib
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

PASSWORD_ROUNDS = 600_000
SESSION_SECONDS = 12 * 60 * 60  # Browser session
REMEMBER_SECONDS = 30 * 24 * 60 * 60  # Remember me
MAX_SESSIONS = 32
MAX_FAILURES = 5
RETRY_SECONDS = 60


@dataclass(frozen=True)
class Account:
    username: str
    complete: bool


class LoginLimited(Exception):
    """Too many failed password checks in the last minute."""


class AccountExists(Exception):
    """Only the first setup request can create an account."""


def check_username(username: str) -> None:
    if not 1 <= len(username) <= 64 or not username.isprintable() or any(c.isspace() for c in username):
        raise ValueError("Enter a username of 1 to 64 characters without spaces.")


def check_password(password: str, confirm: str) -> None:
    if not 12 <= len(password) <= 256 or not password.strip():
        raise ValueError("Enter a password of 12 to 256 characters.")
    if password != confirm:
        raise ValueError("The passwords do not match.")


def _password_hash(password: str, salt: bytes, rounds: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, rounds)


def _session_id(cookie: str) -> bytes:
    # The database only needs the digest to find a session.
    return hashlib.sha256(cookie.encode()).digest()


class AccountStore:
    def __init__(self, directory: Path):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = directory / "web-auth.db"
        descriptor = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(descriptor)

        with self._connection(write=True) as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS admin (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    username TEXT NOT NULL,
                    salt BLOB NOT NULL,
                    password_hash BLOB NOT NULL,
                    rounds INTEGER NOT NULL,
                    complete INTEGER NOT NULL DEFAULT 0,
                    failures INTEGER NOT NULL DEFAULT 0,
                    last_failure INTEGER NOT NULL DEFAULT 0
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS sessions (
                    id BLOB PRIMARY KEY,
                    expires INTEGER NOT NULL
                )
            """)

    @contextmanager
    def _connection(self, write: bool = False):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            with db:
                if write:
                    # Serialise account creation, login attempts and credential changes.
                    db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()

    def account(self) -> Account | None:
        with self._connection() as db:
            row = db.execute("SELECT username, complete FROM admin").fetchone()
            return Account(row["username"], bool(row["complete"])) if row else None

    def session(self, cookie: str) -> Account | None:
        if not cookie or len(cookie) > 128:
            return None

        with self._connection() as db:
            row = db.execute(
                """SELECT username, complete FROM admin
                   WHERE EXISTS (SELECT 1 FROM sessions WHERE id = ? AND expires > ?)""",
                (_session_id(cookie), int(time.time())),
            ).fetchone()
            return Account(row["username"], bool(row["complete"])) if row else None

    @staticmethod
    def _new_session(db: sqlite3.Connection, remember: bool) -> str:
        now = int(time.time())
        expires = now + (REMEMBER_SECONDS if remember else SESSION_SECONDS)
        cookie = secrets.token_urlsafe(32)
        db.execute("DELETE FROM sessions WHERE expires <= ?", (now,))
        db.execute(
            "DELETE FROM sessions WHERE rowid IN (SELECT rowid FROM sessions ORDER BY rowid DESC LIMIT -1 OFFSET ?)",
            (MAX_SESSIONS - 1,),
        )
        db.execute("INSERT INTO sessions (id, expires) VALUES (?, ?)", (_session_id(cookie), expires))
        return cookie

    def create(self, username: str, password: str, remember: bool) -> str:
        with self._connection(write=True) as db:
            if db.execute("SELECT 1 FROM admin").fetchone():
                raise AccountExists

            salt = secrets.token_bytes(16)
            digest = _password_hash(password, salt, PASSWORD_ROUNDS)
            db.execute(
                "INSERT INTO admin (id, username, salt, password_hash, rounds) VALUES (1, ?, ?, ?, ?)",
                (username, salt, digest, PASSWORD_ROUNDS),
            )
            return self._new_session(db, remember)

    @staticmethod
    def _verify(db: sqlite3.Connection, password: str, username: str | None = None) -> bool:
        row = db.execute("SELECT * FROM admin").fetchone()
        if not row:
            return False

        now = int(time.time())
        failures = row["failures"] if now - row["last_failure"] < RETRY_SECONDS else 0
        if failures >= MAX_FAILURES:
            raise LoginLimited

        # Check the password even when the supplied username is incorrect.
        digest = _password_hash(password, row["salt"], row["rounds"])
        valid = secrets.compare_digest(row["password_hash"], digest)
        if not valid or (username is not None and username != row["username"]):
            db.execute("UPDATE admin SET failures = ?, last_failure = ?", (failures + 1, now))
            return False

        db.execute("UPDATE admin SET failures = 0, last_failure = 0")
        return True

    def login(self, username: str, password: str, remember: bool) -> str | None:
        with self._connection(write=True) as db:
            if not self._verify(db, password, username):
                return None
            return self._new_session(db, remember)

    def logout(self, cookie: str) -> None:
        with self._connection(write=True) as db:
            db.execute("DELETE FROM sessions WHERE id = ?", (_session_id(cookie),))

    def finish_setup(self) -> None:
        with self._connection(write=True) as db:
            db.execute("UPDATE admin SET complete = 1")

    @staticmethod
    def _replace_password(db: sqlite3.Connection, password: str) -> None:
        salt = secrets.token_bytes(16)
        digest = _password_hash(password, salt, PASSWORD_ROUNDS)
        db.execute(
            "UPDATE admin SET salt = ?, password_hash = ?, rounds = ?, failures = 0, last_failure = 0",
            (salt, digest, PASSWORD_ROUNDS),
        )
        db.execute("DELETE FROM sessions")

    def change(self, username: str, current: str, password: str) -> bool:
        with self._connection(write=True) as db:
            if not self._verify(db, current):
                return False
            db.execute("UPDATE admin SET username = ?", (username,))
            self._replace_password(db, password or current)
            return True

    def reset(self, password: str) -> None:
        # Called only by the local password reset command.
        with self._connection(write=True) as db:
            self._replace_password(db, password)
