"""Resolving a user and profile for command-line runs.

The dashboard authenticates with a password; the CLI does not. That is a
deliberate difference, not an oversight: anyone who can run this command
already has read access to `data/`, so a password prompt would add friction to
scheduled scans without adding a boundary. Filesystem permissions are the
control here.

Resolution order:

    --user given            use it
    exactly one account     use it
    several accounts        stop and ask which
    no accounts at all      run against the project root, as before auth existed
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..auth import AuthError, AuthStore
from .config import PROJECT_ROOT, load_config
from .context import ProfileContext, build_context

DATA_ROOT = PROJECT_ROOT / "data"


class CliContextError(Exception):
    """Something the user must resolve — printed without a traceback."""


@dataclass
class Resolved:
    context: ProfileContext
    who: str          # "neeraj / aggressive", or "project root"
    anonymous: bool   # True when running without any account


def resolve(config_path: str | None = None, user: str | None = None,
            profile: str | None = None) -> Resolved:
    store = AuthStore(DATA_ROOT)
    base = load_config(config_path)

    if not store.has_users:
        if user or profile:
            raise CliContextError(
                "No accounts exist yet. Create one with:  analyzer users add "
                f"{user or '<name>'}")
        # Pre-auth behaviour: journal and positions beside config.yaml.
        ctx = build_context(user_id=0, profile_id=0, profile_slug="default",
                            directory=PROJECT_ROOT, base=base)
        return Resolved(ctx, "project root", True)

    accounts = store.list_users()
    if user:
        u = store.get_user_by_name(user)
        if u is None:
            raise CliContextError(
                f"No account called '{user}'. Known: "
                f"{', '.join(a.username for a in accounts)}")
    elif len(accounts) == 1:
        u = accounts[0]
    else:
        raise CliContextError(
            "Several accounts exist, so --user is required. Known: "
            f"{', '.join(a.username for a in accounts)}")

    profiles = store.list_profiles(u.id)
    if profile:
        p = store.get_profile_by_slug(u.id, profile)
        if p is None:
            raise CliContextError(
                f"'{u.username}' has no profile '{profile}'. Known: "
                f"{', '.join(x.slug for x in profiles)}")
    else:
        p = profiles[0]

    try:
        ctx = build_context(user_id=u.id, profile_id=p.id, profile_slug=p.slug,
                            directory=store.profile_dir(u.id, p.slug),
                            overrides=p.overrides, base=base)
    except (AuthError, ValueError) as exc:
        raise CliContextError(str(exc))
    return Resolved(ctx, f"{u.username} / {p.slug}", False)


def add_identity_args(parser) -> None:
    parser.add_argument("--user", help="account to run as (default: the only one)")
    parser.add_argument("--profile", help="profile to use (default: the first)")


def data_root() -> Path:
    return DATA_ROOT
