"""Per-profile execution context.

Everything that used to be global — the config, the journal, the open book,
the screens — is now resolved per (user, profile). A ProfileContext is the
single object that answers "where does this user's data live and what settings
apply", so no other module needs to know that users exist.

Config resolution is layered:

    config.yaml            defaults, version controlled, never written by the app
    profile.overrides      what the user changed in Settings, stored as JSON
    screen.overrides       per-screen tweaks, applied last

Only the middle layer is editable from the UI, and it is validated against the
same rules the file is.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import PROJECT_ROOT, Screen, deep_merge, load_config

# Settings the UI is allowed to change. Anything outside this list is ignored
# rather than trusted — an override that reached, say, data.cache_dir would let
# a profile write outside its own directory.
EDITABLE_PATHS: tuple[tuple[str, ...], ...] = (
    ("account", "size"),
    ("account", "risk_per_trade_pct", "A"),
    ("account", "risk_per_trade_pct", "B"),
    ("account", "smallcap_mcap_cr"),
    ("account", "smallcap_haircut_pct"),
    ("regime", "nifty_slope_lookback"),
    ("regime", "vix_direction_lookback"),
    ("regime", "vix_full_risk_below"),
    ("regime", "vix_half_risk_below"),
    ("regime", "half_risk_rejects_a_setups"),
    ("relative_strength", "lookback_sessions"),
    ("relative_strength", "min_rs_pct"),
    ("relative_strength", "spike_filter", "action"),
    ("structure", "band_ideal_max"),
    ("structure", "band_acceptable_max"),
    ("structure", "band_borderline_max"),
    ("structure", "band_min"),
    ("momentum", "rsi_weak_below"),
    ("momentum", "rsi_recovering_below"),
    ("momentum", "rsi_healthy_max"),
    ("momentum", "rsi_borderline_max"),
    ("momentum", "adx_trend_exists"),
    ("momentum", "adx_strong"),
    ("classification", "max_soft_conditions_for_B"),
    ("portfolio", "max_per_sector"),
    ("portfolio", "atr_stop_multiple"),
    ("portfolio", "earnings_blackout_sessions"),
    ("exits", "breakeven_at_atr"),
    ("exits", "trail_after_atr"),
    ("exits", "trail_below_swing_low_atr"),
    ("exits", "swing_pivot_bars"),
    ("exits", "target_atr"),
    ("exits", "rsi_exit_above"),
    ("exits", "results_exit_sessions"),
    ("exits", "milestone_basis"),
    ("exits", "atr_basis"),
    ("exits", "stop_never_loosens"),
    ("liquidity", "min_mcap_cr"),
    ("liquidity", "min_turnover_cr"),
    ("ranking", "mode"),
    ("ranking", "a_setups_outrank_b"),
    ("patterns", "enabled"),
)


def _get(d: dict, path: tuple[str, ...]) -> Any:
    cur: Any = d
    for k in path:
        if not isinstance(cur, dict) or k not in cur:
            return None
        cur = cur[k]
    return cur


def _set(d: dict, path: tuple[str, ...], value: Any) -> None:
    cur = d
    for k in path[:-1]:
        cur = cur.setdefault(k, {})
    cur[path[-1]] = value


def prune_overrides(overrides: dict) -> dict:
    """Keep only the settings the UI is permitted to change.

    Anything else is dropped silently rather than merged — the editable list is
    the security boundary for settings, not a UI convenience.
    """
    out: dict = {}
    for path in EDITABLE_PATHS:
        v = _get(overrides, path)
        if v is not None:
            _set(out, path, v)
    return out


@dataclass
class ProfileContext:
    """Resolved settings and data locations for one user's profile."""

    user_id: int
    profile_id: int
    profile_slug: str
    directory: Path
    config: dict[str, Any]

    @property
    def journal_path(self) -> Path:
        return self.directory / "journal.db"

    @property
    def positions_path(self) -> Path:
        return self.directory / "positions.json"

    @property
    def alerts_path(self) -> Path:
        return self.directory / "alerts.json"

    @property
    def history_path(self) -> Path:
        return self.directory / (self.config.get("history", {}).get("path")
                                 or "scans.db")

    @property
    def ipo_facts_path(self) -> Path:
        """IPO facts a user supplied or a scraper fetched — their own research."""
        return self.directory / "ipo_facts.db"

    @property
    def ipo_trades_path(self) -> Path:
        return self.directory / "ipo_trades.db"

    @property
    def screens_dir(self) -> Path:
        return self.directory / "screens"

    @property
    def reports_dir(self) -> Path:
        return self.directory / "reports"

    def ensure(self) -> "ProfileContext":
        self.directory.mkdir(parents=True, exist_ok=True)
        self.screens_dir.mkdir(parents=True, exist_ok=True)
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        return self


def build_context(user_id: int, profile_id: int, profile_slug: str,
                  directory: Path, overrides: dict | None = None,
                  base: dict | None = None) -> ProfileContext:
    """Merge profile overrides over the base config and validate the result."""
    cfg = deep_merge(base if base is not None else load_config(),
                     prune_overrides(overrides or {}))
    # The merged config must satisfy the same invariants as the file. A bad
    # override should fail here, loudly, rather than skew every later scan.
    from .config import _validate
    _validate(cfg)
    cfg["_project_root"] = str(PROJECT_ROOT)
    cfg["_profile_dir"] = str(directory)
    return ProfileContext(user_id=user_id, profile_id=profile_id,
                          profile_slug=profile_slug, directory=Path(directory),
                          config=cfg).ensure()


def editable_schema(base: dict) -> list[dict[str, Any]]:
    """Describe the editable settings so the UI can render a form.

    Types and bounds come from the base config's own values, so the form stays
    in step with config.yaml without a second source of truth.
    """
    groups: dict[str, list[dict]] = {}
    for path in EDITABLE_PATHS:
        current = _get(base, path)
        if current is None:
            continue
        kind = ("boolean" if isinstance(current, bool)
                else "integer" if isinstance(current, int)
                else "number" if isinstance(current, float) else "string")
        field = {
            "path": list(path),
            "key": ".".join(path),
            "label": path[-1].replace("_", " "),
            "type": kind,
            "default": current,
        }
        if path == ("ranking", "mode"):
            field.update(type="enum", options=["points", "composite", "quality", "rs"])
        if path == ("relative_strength", "spike_filter", "action"):
            field.update(type="enum", options=["off", "flag", "eliminate"])
        if path == ("exits", "milestone_basis"):
            field.update(type="enum", options=["high", "close"])
        if path == ("exits", "atr_basis"):
            field.update(type="enum", options=["entry", "current"])
        groups.setdefault(path[0], []).append(field)
    return [{"group": g, "fields": f} for g, f in groups.items()]


def load_profile_screens(ctx: ProfileContext) -> list[Screen]:
    """Built-in screens plus any this profile has defined.

    Profile screens shadow built-ins of the same name, so a user can retune
    `nifty500` without editing the shared file.
    """
    from .config import SCREENS_DIR, list_screens
    seen: dict[str, Screen] = {s.name: s for s in list_screens(SCREENS_DIR)}
    if ctx.screens_dir.exists():
        for s in list_screens(ctx.screens_dir):
            seen[s.name] = s
    return list(seen.values())


def resolve_screen(ctx: ProfileContext, name: str) -> Screen:
    from .config import SCREENS_DIR, load_screen
    if (ctx.screens_dir / f"{name}.yaml").exists():
        return load_screen(name, ctx.screens_dir)
    return load_screen(name, SCREENS_DIR)


def read_overrides_file(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
