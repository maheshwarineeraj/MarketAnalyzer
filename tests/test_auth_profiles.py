"""Auth, profile isolation, and settings validation.

The security-relevant behaviour here is worth pinning: a bug that lets one
account read another's journal, or lets a settings override reach a path
outside the allowlist, would not announce itself.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analyzer.auth import AuthError, AuthStore, hash_password, verify_password
from analyzer.core.config import load_config
from analyzer.core.context import (EDITABLE_PATHS, build_context,
                                   editable_schema, prune_overrides)


@pytest.fixture
def store(tmp_path):
    return AuthStore(tmp_path / "data")


@pytest.fixture(scope="module")
def cfg():
    return load_config()


# ---------------------------------------------------------------------------
# Password hashing
# ---------------------------------------------------------------------------

def test_hash_is_salted_and_verifies():
    a, b = hash_password("correct horse battery"), hash_password("correct horse battery")
    assert a != b, "same password must not produce the same hash — salt is missing"
    assert verify_password("correct horse battery", a)
    assert not verify_password("wrong", a)


def test_hash_format_is_self_describing():
    parts = hash_password("goodpassword123").split("$")
    assert parts[0] == "scrypt" and len(parts) == 6
    # Parameters travel with the hash, so they can be raised without breaking
    # existing stored passwords.
    assert int(parts[1]) >= 2 ** 14


def test_short_password_rejected():
    with pytest.raises(AuthError, match="at least 8"):
        hash_password("short")


def test_malformed_stored_hash_fails_closed():
    for bad in ("", "nonsense", "bcrypt$1$2$3$4$5", "scrypt$x$y$z$q$w"):
        assert verify_password("anything", bad) is False


# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------

def test_first_account_is_admin_and_gets_a_profile(store):
    assert not store.has_users
    u = store.create_user("neeraj", "goodpassword123")
    assert u.is_admin
    assert [p.slug for p in store.list_profiles(u.id)] == ["default"]
    assert store.has_users
    assert not store.create_user("second", "goodpassword123").is_admin


def test_username_is_normalised_and_validated(store):
    assert store.create_user("MixedCase", "goodpassword123").username == "mixedcase"
    for bad in ("a", "has space", "-leading", "x" * 40, ""):
        with pytest.raises(AuthError):
            store.create_user(bad, "goodpassword123")


def test_duplicate_username_rejected(store):
    store.create_user("neeraj", "goodpassword123")
    with pytest.raises(AuthError, match="already taken"):
        store.create_user("neeraj", "goodpassword123")


def test_authenticate(store):
    store.create_user("neeraj", "goodpassword123")
    assert store.authenticate("neeraj", "goodpassword123").username == "neeraj"
    with pytest.raises(AuthError, match="Incorrect"):
        store.authenticate("neeraj", "wrong")


def test_unknown_user_and_wrong_password_report_identically(store):
    """The error must not distinguish the two, or it enumerates usernames."""
    store.create_user("neeraj", "goodpassword123")
    errors = []
    for user, pw in (("neeraj", "wrong"), ("ghost", "wrong")):
        with pytest.raises(AuthError) as e:
            store.authenticate(user, pw)
        errors.append(str(e.value))
    assert errors[0] == errors[1]


def test_cannot_delete_the_only_admin(store):
    admin = store.create_user("admin", "goodpassword123")
    with pytest.raises(AuthError, match="only admin"):
        store.delete_user(admin.id)


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------

def test_session_lifecycle(store):
    u = store.create_user("neeraj", "goodpassword123")
    token = store.create_session(u.id)
    assert store.session_user(token).id == u.id
    store.destroy_session(token)
    assert store.session_user(token) is None


def test_unknown_or_empty_token_resolves_to_nobody(store):
    store.create_user("neeraj", "goodpassword123")
    for token in (None, "", "made-up"):
        assert store.session_user(token) is None


def test_expired_session_is_rejected_and_cleaned(store):
    import sqlite3
    u = store.create_user("neeraj", "goodpassword123")
    token = store.create_session(u.id)
    with sqlite3.connect(store.db_path) as c:
        c.execute("UPDATE sessions SET expires_at='2000-01-01T00:00:00+00:00' "
                  "WHERE token=?", (token,))
    assert store.session_user(token) is None
    with sqlite3.connect(store.db_path) as c:
        assert c.execute("SELECT COUNT(*) FROM sessions WHERE token=?",
                         (token,)).fetchone()[0] == 0


def test_deleting_a_user_drops_their_sessions(store):
    store.create_user("admin", "goodpassword123")
    u = store.create_user("neeraj", "goodpassword123")
    token = store.create_session(u.id)
    store.delete_user(u.id)
    assert store.session_user(token) is None


# ---------------------------------------------------------------------------
# Profiles and isolation
# ---------------------------------------------------------------------------

def test_profiles_are_scoped_to_their_owner(store):
    a = store.create_user("alice", "goodpassword123")
    b = store.create_user("bob", "goodpassword123")
    a_profile = store.list_profiles(a.id)[0]
    # Bob asking for Alice's profile id by number must find nothing.
    assert store.get_profile(b.id, a_profile.id) is None
    assert store.get_profile(a.id, a_profile.id) is not None


def test_profile_directories_do_not_collide(store):
    a = store.create_user("alice", "goodpassword123")
    b = store.create_user("bob", "goodpassword123")
    assert store.profile_dir(a.id, "default") != store.profile_dir(b.id, "default")


def test_profile_slug_cannot_escape_the_data_root(store):
    u = store.create_user("neeraj", "goodpassword123")
    for evil in ("../../etc", "..", "a/b", ""):
        with pytest.raises(AuthError):
            store.profile_dir(u.id, evil)


def test_cannot_delete_the_last_profile(store):
    u = store.create_user("neeraj", "goodpassword123")
    only = store.list_profiles(u.id)[0]
    with pytest.raises(AuthError, match="only profile"):
        store.delete_profile(u.id, only.id)


def test_missing_user_is_not_reported_as_a_duplicate_profile(store):
    """Two constraints can fire; blaming the wrong one sends you hunting."""
    with pytest.raises(AuthError, match="No such user"):
        store.create_profile(9999, "valid-slug", "X")


def test_duplicate_profile_slug_rejected(store):
    u = store.create_user("neeraj", "goodpassword123")
    store.create_profile(u.id, "aggressive", "Aggressive")
    with pytest.raises(AuthError, match="already have a profile"):
        store.create_profile(u.id, "aggressive", "Again")


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

def test_overrides_merge_over_the_base(store, cfg, tmp_path):
    ctx = build_context(1, 1, "default", tmp_path / "p",
                        overrides={"account": {"size": 2_500_000}}, base=cfg)
    assert ctx.config["account"]["size"] == 2_500_000
    # Untouched values keep the file's defaults.
    assert ctx.config["structure"]["band_min"] == cfg["structure"]["band_min"]


def test_only_allowlisted_settings_survive():
    """The allowlist is the security boundary, not a UI nicety.

    An override reaching data.cache_dir would let a profile write outside its
    own directory.
    """
    evil = {"data": {"cache_dir": "/etc"}, "_project_root": "/etc",
            "output": {"reports_dir": "/tmp"}, "account": {"size": 999}}
    assert prune_overrides(evil) == {"account": {"size": 999}}


def test_every_allowlisted_path_exists_in_the_base(cfg):
    """A typo in EDITABLE_PATHS would silently make a field uneditable."""
    for path in EDITABLE_PATHS:
        cur = cfg
        for key in path:
            assert isinstance(cur, dict) and key in cur, f"{'.'.join(path)} missing"
            cur = cur[key]


def test_invalid_override_is_rejected_not_merged(cfg, tmp_path):
    with pytest.raises(ValueError, match="adx_trend_exists"):
        build_context(1, 1, "x", tmp_path / "p",
                      overrides={"momentum": {"adx_trend_exists": 99}}, base=cfg)


def test_schema_covers_the_allowlist(cfg):
    schema = editable_schema(cfg)
    keys = {f["key"] for g in schema for f in g["fields"]}
    assert keys == {".".join(p) for p in EDITABLE_PATHS}
    # Enums must carry their options or the form cannot render them.
    for g in schema:
        for f in g["fields"]:
            if f["type"] == "enum":
                assert f["options"] and f["default"] in f["options"]


def test_context_creates_its_directories(tmp_path, cfg):
    ctx = build_context(1, 1, "default", tmp_path / "p", base=cfg)
    assert ctx.directory.is_dir() and ctx.screens_dir.is_dir()
    assert ctx.journal_path.parent == ctx.directory
