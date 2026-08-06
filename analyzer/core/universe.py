"""Universe construction from NSE index constituent lists.

NSE publishes each index as a CSV containing the symbol, company name and
industry classification. The industry field is what Layer 5B uses for the
sector-concentration cap, so the constituent list doubles as the sector map.

Lists are cached on disk; they change only on index rebalance.
"""

from __future__ import annotations

import csv
import io
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from curl_cffi import requests as curl_requests

log = logging.getLogger(__name__)

NSE_CSV = "https://nsearchives.nseindia.com/content/indices/{fname}.csv"

INDEX_FILES = {
    "NIFTY50": "ind_nifty50list",
    "NIFTY100": "ind_nifty100list",
    "NIFTY200": "ind_nifty200list",
    "NIFTY500": "ind_nifty500list",
    "NIFTYMIDCAP150": "ind_niftymidcap150list",
    "NIFTYSMALLCAP250": "ind_niftysmallcap250list",
    "NIFTYNEXT50": "ind_niftynext50list",
    "NIFTYMIDCAP100": "ind_niftymidcap100list",
    "NIFTYSMALLCAP100": "ind_niftysmallcap100list",
    # 750 names — the widest NSE list, used to resolve sectors for symbols on
    # custom watchlists that sit outside the Nifty 500.
    "NIFTYTOTALMARKET": "ind_niftytotalmarket_list",
    "NIFTYMICROCAP250": "ind_niftymicrocap250_list",
}

# Cap tiers are inferred from index membership when a live market cap is
# unavailable. NSE builds these indices by full market cap rank, so membership
# is a reliable ordering even though it is not an exact rupee figure.
TIER_LARGE, TIER_MID, TIER_SMALL, TIER_MICRO = "large", "mid", "small", "micro"
TIER_UNKNOWN = "unknown"


@dataclass
class Constituent:
    symbol: str
    name: str
    sector: str

    def to_dict(self) -> dict:
        return {"symbol": self.symbol, "name": self.name, "sector": self.sector}


class Universe:
    def __init__(self, cfg: dict):
        root = Path(cfg.get("_project_root", "."))
        self.cache_dir = root / cfg["data"].get("cache_dir", ".cache") / "universe"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.ttl = timedelta(hours=cfg["data"].get("universe_cache_ttl_hours", 24))
        self.timeout = int(cfg["data"].get("request_timeout", 30))
        self._mem: dict[str, list[Constituent]] = {}

    # -- fetching ----------------------------------------------------------

    def _fetch_csv(self, fname: str) -> str | None:
        for attempt in range(3):
            try:
                r = curl_requests.get(NSE_CSV.format(fname=fname),
                                      impersonate="chrome", timeout=self.timeout)
                if r.status_code == 200 and "Symbol" in r.text:
                    return r.text
                log.debug("NSE csv %s -> HTTP %s", fname, r.status_code)
            except Exception as exc:
                log.debug("NSE csv %s failed: %s", fname, exc)
        return None

    def constituents(self, index_key: str) -> list[Constituent]:
        key = index_key.upper().replace(" ", "").replace("-", "")
        if key in self._mem:
            return self._mem[key]
        if key not in INDEX_FILES:
            raise ValueError(
                f"Unknown index '{index_key}'. Known: {', '.join(sorted(INDEX_FILES))}"
            )

        cache_file = self.cache_dir / f"{key}.csv"
        text: str | None = None
        if cache_file.exists():
            age = datetime.now() - datetime.fromtimestamp(cache_file.stat().st_mtime)
            if age < self.ttl:
                text = cache_file.read_text()

        if text is None:
            text = self._fetch_csv(INDEX_FILES[key])
            if text:
                cache_file.write_text(text)
            elif cache_file.exists():
                # Network is down but we have a stale copy — better than nothing.
                log.warning("Using stale cached constituent list for %s", key)
                text = cache_file.read_text()
            else:
                raise RuntimeError(
                    f"Could not fetch the {key} constituent list from NSE and no "
                    f"cached copy exists at {cache_file}."
                )

        out = []
        for row in csv.DictReader(io.StringIO(text)):
            sym = (row.get("Symbol") or "").strip().upper()
            if not sym:
                continue
            out.append(Constituent(
                symbol=sym,
                name=(row.get("Company Name") or "").strip(),
                sector=(row.get("Industry") or "Unclassified").strip(),
            ))
        self._mem[key] = out
        return out

    # -- sector + cap tier lookups ----------------------------------------

    def _widest(self) -> list[Constituent]:
        """Constituents of the widest list that loads, for sector/name lookup.

        Custom watchlists routinely hold names outside the Nifty 500, so the
        750-name total-market list is tried first.
        """
        for key in ("NIFTYTOTALMARKET", "NIFTY500"):
            try:
                rows = self.constituents(key)
                if rows:
                    return rows
            except Exception as exc:
                log.debug("constituent list %s unavailable: %s", key, exc)
        log.warning("No NSE constituent list available — sectors will be unclassified.")
        return []

    def sector_map(self) -> dict[str, str]:
        """Symbol -> industry. Feeds the Layer 5B sector-concentration cap."""
        return {c.symbol: c.sector for c in self._widest()}

    def name_map(self) -> dict[str, str]:
        return {c.symbol: c.name for c in self._widest()}

    def cap_tiers(self) -> dict[str, str]:
        """Symbol -> large/mid/small/micro, inferred from index membership.

        Used only as a fallback when Yahoo's market cap is unavailable, so that
        the Layer 5D small-cap haircut still has something to act on. Listed
        widest-first so narrower (larger-cap) lists overwrite.
        """
        tiers: dict[str, str] = {}
        for key, tier in (("NIFTYMICROCAP250", TIER_MICRO),
                          ("NIFTYSMALLCAP250", TIER_SMALL),
                          ("NIFTYMIDCAP150", TIER_MID),
                          ("NIFTY100", TIER_LARGE)):
            try:
                for c in self.constituents(key):
                    tiers[c.symbol] = tier
            except Exception as exc:
                log.debug("cap tier list %s unavailable: %s", key, exc)
        return tiers


def resolve_symbols(screen, universe: Universe) -> list[str]:
    """Expand a Screen into a de-duplicated symbol list, order preserved."""
    if screen.source == "symbols":
        syms = list(screen.symbols)
    else:
        syms = [c.symbol for c in universe.constituents(screen.index)]
    seen, out = set(), []
    for s in syms:
        s = s.strip().upper()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out
