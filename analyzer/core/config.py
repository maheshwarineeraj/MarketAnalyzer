"""Configuration and screen loading.

Config is a plain nested dict loaded from config.yaml. Screens live in
screens/*.yaml and may override any config subtree via their `overrides` key,
which lets one screen run tighter or looser filters than another without
touching the global settings.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

# analyzer/core/config.py -> analyzer/core -> analyzer -> project root
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.yaml"
SCREENS_DIR = PROJECT_ROOT / "screens"
POSITIONS_PATH = PROJECT_ROOT / "positions.json"


def deep_merge(base: dict, override: dict) -> dict:
    """Recursively merge `override` into a copy of `base`."""
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def load_config(path: Path | str | None = None) -> dict[str, Any]:
    path = Path(path) if path else DEFAULT_CONFIG_PATH
    if not path.exists():
        raise FileNotFoundError(f"Config not found: {path}")
    with open(path) as fh:
        cfg = yaml.safe_load(fh) or {}
    _validate(cfg)
    cfg["_project_root"] = str(PROJECT_ROOT)
    return cfg


def _validate(cfg: dict) -> None:
    """Fail loudly on config mistakes that would silently skew every scan."""
    required = ["account", "regime", "relative_strength", "structure",
                "momentum", "volume", "portfolio", "exits", "liquidity",
                "scoring", "data"]
    missing = [k for k in required if k not in cfg]
    if missing:
        raise ValueError(f"config.yaml is missing required sections: {missing}")

    weights = cfg["scoring"]["weights"]
    total = sum(weights.values())
    if abs(total - 100) > 1e-6:
        raise ValueError(
            f"scoring.weights must sum to 100, got {total}. "
            f"Weights: {weights}"
        )

    s = cfg["structure"]
    if not (s["band_ideal_max"] <= s["band_acceptable_max"] <= s["band_borderline_max"]):
        raise ValueError(
            "structure band thresholds must be non-decreasing: "
            "band_ideal_max <= band_acceptable_max <= band_borderline_max"
        )
    if s["band_min"] > 0:
        raise ValueError("structure.band_min must be <= 0 (it is a floor below the 20 EMA)")

    m = cfg["momentum"]
    if not (m["rsi_weak_below"] <= m["rsi_recovering_below"]
            <= m["rsi_healthy_max"] <= m["rsi_borderline_max"]):
        raise ValueError("momentum RSI thresholds must be non-decreasing")
    if m["adx_trend_exists"] > m["adx_strong"]:
        raise ValueError("momentum.adx_trend_exists must be <= adx_strong")

    x = cfg["exits"]
    if x["breakeven_at_atr"] > x["trail_after_atr"]:
        raise ValueError(
            "exits.breakeven_at_atr must be <= exits.trail_after_atr — the stop "
            "reaches breakeven before it starts trailing"
        )
    if int(x["swing_pivot_bars"]) < 1:
        raise ValueError("exits.swing_pivot_bars must be at least 1")
    if x.get("atr_basis") not in ("entry", "current"):
        raise ValueError("exits.atr_basis must be 'entry' or 'current'")
    if x.get("milestone_basis") not in ("high", "close"):
        raise ValueError("exits.milestone_basis must be 'high' or 'close'")

    if cfg["liquidity"].get("on_unknown_mcap") not in ("pass", "fail", "flag"):
        raise ValueError("liquidity.on_unknown_mcap must be one of: pass, fail, flag")

    soft = cfg.get("classification", {}).get("max_soft_conditions_for_B", 0)
    if not isinstance(soft, int) or soft < 0:
        raise ValueError(
            "classification.max_soft_conditions_for_B must be a non-negative "
            "integer (0 = no limit)"
        )


@dataclass
class Screen:
    """A named, user-defined scan universe."""

    name: str
    label: str
    description: str = ""
    source: str = "index"          # "index" | "symbols"
    index: str | None = None
    symbols: list[str] = field(default_factory=list)
    overrides: dict[str, Any] = field(default_factory=dict)
    path: Path | None = None

    def config(self, base_cfg: dict) -> dict:
        """Return the effective config for this screen."""
        return deep_merge(base_cfg, self.overrides) if self.overrides else base_cfg

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "label": self.label,
            "description": self.description.strip(),
            "source": self.source,
            "index": self.index,
            "symbols": self.symbols,
            "overrides": self.overrides,
        }


def load_screen(name: str, screens_dir: Path | None = None) -> Screen:
    d = Path(screens_dir) if screens_dir else SCREENS_DIR
    path = d / f"{name}.yaml"
    if not path.exists():
        available = [p.stem for p in sorted(d.glob("*.yaml"))]
        raise FileNotFoundError(
            f"Screen '{name}' not found in {d}. Available: {', '.join(available) or 'none'}"
        )
    with open(path) as fh:
        raw = yaml.safe_load(fh) or {}

    source = raw.get("source", "index")
    if source not in ("index", "symbols"):
        raise ValueError(f"Screen '{name}': source must be 'index' or 'symbols', got '{source}'")
    if source == "index" and not raw.get("index"):
        raise ValueError(f"Screen '{name}': source is 'index' but no index key given")
    if source == "symbols" and not raw.get("symbols"):
        raise ValueError(f"Screen '{name}': source is 'symbols' but the symbols list is empty")

    return Screen(
        name=raw.get("name", name),
        label=raw.get("label", name),
        description=raw.get("description", ""),
        source=source,
        index=raw.get("index"),
        symbols=[s.strip().upper() for s in raw.get("symbols", [])],
        overrides=raw.get("overrides", {}) or {},
        path=path,
    )


def list_screens(screens_dir: Path | None = None) -> list[Screen]:
    d = Path(screens_dir) if screens_dir else SCREENS_DIR
    out = []
    for p in sorted(d.glob("*.yaml")):
        try:
            out.append(load_screen(p.stem, d))
        except Exception:
            continue
    return out


def save_screen(screen: Screen, screens_dir: Path | None = None) -> Path:
    """Write a screen to disk. Used by the dashboard's screen editor."""
    d = Path(screens_dir) if screens_dir else SCREENS_DIR
    d.mkdir(parents=True, exist_ok=True)
    safe = "".join(c for c in screen.name if c.isalnum() or c in "-_").strip("-_")
    if not safe:
        raise ValueError("Screen name must contain at least one alphanumeric character")
    path = d / f"{safe}.yaml"
    payload = {
        "name": safe,
        "label": screen.label or safe,
        "description": screen.description or "",
        "source": screen.source,
    }
    if screen.source == "index":
        payload["index"] = screen.index
    else:
        payload["symbols"] = screen.symbols
    if screen.overrides:
        payload["overrides"] = screen.overrides
    with open(path, "w") as fh:
        yaml.safe_dump(payload, fh, sort_keys=False, allow_unicode=True)
    return path
