"""Request-scoped auth and profile resolution.

Every data-touching endpoint depends on `current_context`, which resolves the
session cookie to a user, then the profile cookie to one of *that user's*
profiles. A profile id from the client is never trusted: it is looked up scoped
to the authenticated user, so a valid id belonging to someone else resolves to
nothing rather than to their data.
"""

from __future__ import annotations

import threading
from pathlib import Path

from fastapi import Cookie, Depends, HTTPException, Request, Response

from ..auth import AuthStore, Profile, User
from ..core.config import PROJECT_ROOT, load_config
from ..core.context import ProfileContext, build_context

SESSION_COOKIE = "analyzer_session"
PROFILE_COOKIE = "analyzer_profile"
DATA_ROOT = PROJECT_ROOT / "data"

_store: AuthStore | None = None
_store_lock = threading.Lock()


def store() -> AuthStore:
    global _store
    if _store is None:
        with _store_lock:
            if _store is None:
                _store = AuthStore(DATA_ROOT)
    return _store


def base_config() -> dict:
    """The on-disk defaults. Reloaded per request so edits to config.yaml
    are picked up without a restart."""
    return load_config()


def set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        SESSION_COOKIE, token,
        httponly=True,        # not reachable from JavaScript
        samesite="lax",       # blocks cross-site form posts
        max_age=60 * 60 * 24 * 30,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")


def set_profile_cookie(response: Response, profile_id: int) -> None:
    response.set_cookie(PROFILE_COOKIE, str(profile_id), samesite="lax",
                        max_age=60 * 60 * 24 * 365, path="/")


def current_user(
    analyzer_session: str | None = Cookie(default=None),
) -> User:
    user = store().session_user(analyzer_session)
    if user is None:
        raise HTTPException(401, "Not signed in")
    return user


def current_admin(user: User = Depends(current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(403, "Administrator access required")
    return user


def current_profile(
    user: User = Depends(current_user),
    analyzer_profile: str | None = Cookie(default=None),
) -> Profile:
    s = store()
    profiles = s.list_profiles(user.id)
    if not profiles:
        # Every user gets one at creation; repair rather than fail.
        return s.create_profile(user.id, "default", "Default")

    if analyzer_profile:
        try:
            wanted = int(analyzer_profile)
        except (TypeError, ValueError):
            wanted = None
        if wanted is not None:
            # Scoped to this user — an id belonging to someone else finds nothing.
            match = next((p for p in profiles if p.id == wanted), None)
            if match:
                return match
    return profiles[0]


def current_context(
    user: User = Depends(current_user),
    profile: Profile = Depends(current_profile),
) -> ProfileContext:
    directory: Path = store().profile_dir(user.id, profile.slug)
    return build_context(
        user_id=user.id, profile_id=profile.id, profile_slug=profile.slug,
        directory=directory, overrides=profile.overrides, base=base_config(),
    )


def client_agent(request: Request) -> str:
    return request.headers.get("user-agent", "")[:200]
