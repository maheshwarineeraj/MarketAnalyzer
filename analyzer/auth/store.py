"""Users, profiles and sessions.

A local tool that holds trading history is still worth protecting properly:
one SQLite file, scrypt-hashed passwords, server-side sessions that can be
revoked. Everything here uses the standard library — no new dependencies for
something as easy to get subtly wrong as password storage.

Data layout on disk:

    data/
      analyzer.db                       users, profiles, sessions
      users/<user_id>/<profile_id>/     that profile's journal, positions,
                                        screens and config overrides

Profiles belong to a user and never leak across users: every path is derived
from the authenticated user's id, never from anything the client sends.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

# scrypt parameters. n=2**15 keeps a single hash around 100ms on a laptop,
# which is slow enough to matter for guessing and fast enough for login.
SCRYPT_N = 2 ** 15
SCRYPT_R = 8
SCRYPT_P = 1
SALT_BYTES = 16

# scrypt needs 128 * n * r bytes = exactly 32 MiB at these parameters, which is
# also OpenSSL's default ceiling — it refuses at the boundary. Ask for headroom
# explicitly rather than weakening the parameters.
SCRYPT_MAXMEM = 128 * SCRYPT_N * SCRYPT_R * 2

SESSION_DAYS = 30
SESSION_BYTES = 32

MIN_PASSWORD = 8
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,30}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT    NOT NULL UNIQUE,
    display_name  TEXT,
    password_hash TEXT    NOT NULL,
    is_admin      INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT    NOT NULL,
    last_login_at TEXT
);

CREATE TABLE IF NOT EXISTS profiles (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    slug       TEXT    NOT NULL,
    label      TEXT    NOT NULL,
    -- Config overrides for this profile, as JSON, merged over config.yaml.
    overrides  TEXT    NOT NULL DEFAULT '{}',
    created_at TEXT    NOT NULL,
    UNIQUE(user_id, slug)
);

CREATE TABLE IF NOT EXISTS sessions (
    token      TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    user_agent TEXT
);

CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


class AuthError(Exception):
    """Anything the caller should surface to the user as a 4xx."""


@dataclass
class User:
    id: int
    username: str
    display_name: str | None
    is_admin: bool
    created_at: str
    last_login_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "username": self.username,
            "display_name": self.display_name or self.username,
            "is_admin": bool(self.is_admin),
            "created_at": self.created_at, "last_login_at": self.last_login_at,
        }


@dataclass
class Profile:
    id: int
    user_id: int
    slug: str
    label: str
    overrides: dict[str, Any]
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "slug": self.slug, "label": self.label,
            "overrides": self.overrides, "created_at": self.created_at,
        }


# ---------------------------------------------------------------------------
# Password hashing
# ---------------------------------------------------------------------------

def hash_password(password: str) -> str:
    """scrypt with a random salt. Stored as scrypt$n$r$p$salt$hash."""
    if len(password) < MIN_PASSWORD:
        raise AuthError(f"Password must be at least {MIN_PASSWORD} characters")
    salt = secrets.token_bytes(SALT_BYTES)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R,
                        p=SCRYPT_P, dklen=32, maxmem=SCRYPT_MAXMEM)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """Constant-time check. Returns False on any malformed record."""
    try:
        scheme, n, r, p, salt_hex, hash_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        n, r, p = int(n), int(r), int(p)
        dk = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex),
                            n=n, r=r, p=p, dklen=len(hash_hex) // 2,
                            maxmem=128 * n * r * 2)
    except (ValueError, TypeError):
        return False
    return secrets.compare_digest(dk.hex(), hash_hex)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------

class AuthStore:
    def __init__(self, data_root: Path | str):
        self.root = Path(data_root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.db_path = self.root / "analyzer.db"
        with self._conn() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # -- users ------------------------------------------------------------

    @property
    def has_users(self) -> bool:
        with self._conn() as c:
            return c.execute("SELECT COUNT(*) n FROM users").fetchone()["n"] > 0

    def create_user(self, username: str, password: str,
                    display_name: str | None = None,
                    is_admin: bool | None = None) -> User:
        username = (username or "").strip().lower()
        if not NAME_RE.match(username):
            raise AuthError(
                "Username must be 2-31 characters: lowercase letters, digits, "
                "dot, dash or underscore, starting with a letter or digit")
        pw_hash = hash_password(password)

        # The very first account is the admin — someone has to be able to
        # manage the others.
        if is_admin is None:
            is_admin = not self.has_users

        with self._conn() as c:
            try:
                cur = c.execute(
                    "INSERT INTO users (username, display_name, password_hash, "
                    "is_admin, created_at) VALUES (?,?,?,?,?)",
                    (username, display_name or username, pw_hash,
                     int(bool(is_admin)), _now()))
            except sqlite3.IntegrityError:
                raise AuthError(f"Username '{username}' is already taken")
            user_id = int(cur.lastrowid)

        self.create_profile(user_id, "default", "Default")
        return self.get_user(user_id)

    def get_user(self, user_id: int) -> User | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        return _to_user(row) if row else None

    def get_user_by_name(self, username: str) -> User | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM users WHERE username=?",
                            ((username or "").strip().lower(),)).fetchone()
        return _to_user(row) if row else None

    def list_users(self) -> list[User]:
        with self._conn() as c:
            return [_to_user(r) for r in
                    c.execute("SELECT * FROM users ORDER BY id").fetchall()]

    def set_password(self, user_id: int, password: str) -> None:
        with self._conn() as c:
            c.execute("UPDATE users SET password_hash=? WHERE id=?",
                      (hash_password(password), user_id))

    def delete_user(self, user_id: int) -> None:
        u = self.get_user(user_id)
        if not u:
            raise AuthError("No such user")
        if u.is_admin and sum(1 for x in self.list_users() if x.is_admin) == 1:
            raise AuthError("Cannot delete the only admin account")
        with self._conn() as c:
            c.execute("DELETE FROM users WHERE id=?", (user_id,))

    # -- authentication ---------------------------------------------------

    def authenticate(self, username: str, password: str) -> User:
        user = self.get_user_by_name(username)
        if user is None:
            # Hash anyway so a missing user and a wrong password take the same
            # time — otherwise response timing enumerates valid usernames.
            hash_password("x" * MIN_PASSWORD)
            raise AuthError("Incorrect username or password")

        with self._conn() as c:
            stored = c.execute("SELECT password_hash FROM users WHERE id=?",
                               (user.id,)).fetchone()["password_hash"]
        if not verify_password(password, stored):
            raise AuthError("Incorrect username or password")

        with self._conn() as c:
            c.execute("UPDATE users SET last_login_at=? WHERE id=?", (_now(), user.id))
        return user

    # -- sessions ---------------------------------------------------------

    def create_session(self, user_id: int, user_agent: str | None = None) -> str:
        token = secrets.token_urlsafe(SESSION_BYTES)
        expires = datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)
        with self._conn() as c:
            c.execute("INSERT INTO sessions (token, user_id, created_at, "
                      "expires_at, user_agent) VALUES (?,?,?,?,?)",
                      (token, user_id, _now(),
                       expires.isoformat(timespec="seconds"), (user_agent or "")[:200]))
        return token

    def session_user(self, token: str | None) -> User | None:
        if not token:
            return None
        with self._conn() as c:
            row = c.execute("SELECT user_id, expires_at FROM sessions WHERE token=?",
                            (token,)).fetchone()
            if row is None:
                return None
            if datetime.fromisoformat(row["expires_at"]) < datetime.now(timezone.utc):
                c.execute("DELETE FROM sessions WHERE token=?", (token,))
                return None
        return self.get_user(int(row["user_id"]))

    def destroy_session(self, token: str | None) -> None:
        if not token:
            return
        with self._conn() as c:
            c.execute("DELETE FROM sessions WHERE token=?", (token,))

    def purge_expired_sessions(self) -> int:
        with self._conn() as c:
            return c.execute("DELETE FROM sessions WHERE expires_at < ?",
                             (_now(),)).rowcount

    # -- profiles ---------------------------------------------------------

    def create_profile(self, user_id: int, slug: str, label: str,
                       overrides: dict | None = None) -> Profile:
        slug = (slug or "").strip().lower()
        if not NAME_RE.match(slug):
            raise AuthError(
                "Profile id must be 2-31 characters: lowercase letters, digits, "
                "dot, dash or underscore")
        with self._conn() as c:
            try:
                cur = c.execute(
                    "INSERT INTO profiles (user_id, slug, label, overrides, "
                    "created_at) VALUES (?,?,?,?,?)",
                    (user_id, slug, label or slug,
                     json.dumps(overrides or {}), _now()))
            except sqlite3.IntegrityError as exc:
                # Two different constraints can fire here. Reporting a missing
                # user as "duplicate profile" sends the caller hunting for the
                # wrong problem.
                if "FOREIGN KEY" in str(exc).upper():
                    raise AuthError(f"No such user (id {user_id})") from exc
                raise AuthError(
                    f"You already have a profile called '{slug}'") from exc
            pid = int(cur.lastrowid)
        self.profile_dir(user_id, slug).mkdir(parents=True, exist_ok=True)
        return self.get_profile(user_id, pid)

    def get_profile(self, user_id: int, profile_id: int) -> Profile | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM profiles WHERE id=? AND user_id=?",
                            (profile_id, user_id)).fetchone()
        return _to_profile(row) if row else None

    def get_profile_by_slug(self, user_id: int, slug: str) -> Profile | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM profiles WHERE user_id=? AND slug=?",
                            (user_id, (slug or "").strip().lower())).fetchone()
        return _to_profile(row) if row else None

    def list_profiles(self, user_id: int) -> list[Profile]:
        with self._conn() as c:
            return [_to_profile(r) for r in c.execute(
                "SELECT * FROM profiles WHERE user_id=? ORDER BY id",
                (user_id,)).fetchall()]

    def set_overrides(self, user_id: int, profile_id: int,
                      overrides: dict) -> Profile:
        with self._conn() as c:
            n = c.execute("UPDATE profiles SET overrides=? WHERE id=? AND user_id=?",
                          (json.dumps(overrides), profile_id, user_id)).rowcount
        if not n:
            raise AuthError("No such profile")
        return self.get_profile(user_id, profile_id)

    def rename_profile(self, user_id: int, profile_id: int, label: str) -> Profile:
        with self._conn() as c:
            n = c.execute("UPDATE profiles SET label=? WHERE id=? AND user_id=?",
                          (label, profile_id, user_id)).rowcount
        if not n:
            raise AuthError("No such profile")
        return self.get_profile(user_id, profile_id)

    def delete_profile(self, user_id: int, profile_id: int) -> None:
        profiles = self.list_profiles(user_id)
        if len(profiles) <= 1:
            raise AuthError("Cannot delete your only profile")
        target = self.get_profile(user_id, profile_id)
        if target is None:
            raise AuthError("No such profile")
        with self._conn() as c:
            c.execute("DELETE FROM profiles WHERE id=? AND user_id=?",
                      (profile_id, user_id))
        # The directory is left in place on purpose: deleting a profile should
        # not silently destroy its trade history.

    # -- paths ------------------------------------------------------------

    def profile_dir(self, user_id: int, slug: str) -> Path:
        """Where a profile's journal, positions and screens live.

        Both components are derived from validated values, never from raw
        client input, so this cannot be walked outside the data root.
        """
        if not NAME_RE.match(slug or ""):
            raise AuthError("Invalid profile id")
        return self.root / "users" / str(int(user_id)) / (slug or "default")


def _to_user(row: sqlite3.Row) -> User:
    return User(id=row["id"], username=row["username"],
                display_name=row["display_name"], is_admin=bool(row["is_admin"]),
                created_at=row["created_at"], last_login_at=row["last_login_at"])


def _to_profile(row: sqlite3.Row) -> Profile:
    try:
        ov = json.loads(row["overrides"] or "{}")
    except (TypeError, ValueError):
        ov = {}
    return Profile(id=row["id"], user_id=row["user_id"], slug=row["slug"],
                   label=row["label"], overrides=ov, created_at=row["created_at"])
