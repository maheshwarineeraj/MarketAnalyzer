"""NSE archive files — the listing register and the daily delivery report.

Yahoo answers "what did the price do"; it cannot answer "when did this list",
"is it in the trade-to-trade segment" or "how much of the volume was actually
delivered". Those come from two NSE archive files, both plain CSV over HTTPS
with no authentication:

  * EQUITY_L.csv        the capital-market register — every mainboard symbol
                        with its listing date, series and ISIN. SME (Emerge)
                        listings live in a separate file and are therefore
                        out of scope automatically, which is what the spec's
                        mainboard-only rule needs.
  * sec_bhavdata_full   one file per session, carrying DELIV_PER and
                        TURNOVER_LACS per symbol.

The bhavcopy files are immutable once published, so they are cached forever
rather than on a TTL. A base window needs ~60 of them; after the first run the
daily cost is one file.

Weekends and NSE holidays have no file at all. A 404 is therefore an ordinary
outcome, not an error, and is cached as a tombstone so a closed date is not
re-requested on every scan.
"""

from __future__ import annotations

import csv
import io

import logging
import threading
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
from curl_cffi import requests as curl_requests

log = logging.getLogger(__name__)

EQUITY_LIST_URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
BHAVDATA_URL = ("https://nsearchives.nseindia.com/products/content/"
                "sec_bhavdata_full_{ddmmyyyy}.csv")

#: Series that are not ordinary rolling-settlement equity. BE and BZ are the
#: trade-to-trade segment the spec's R101 excludes; the rest are debt, ETFs and
#: government securities that share the bhavcopy but are not equities at all.
TRADE_TO_TRADE_SERIES = frozenset({"BE", "BZ"})
EQUITY_SERIES = frozenset({"EQ"})


@dataclass(frozen=True)
class Listing:
    """One row of the NSE capital-market register."""

    symbol: str
    name: str
    series: str
    listing_date: date
    isin: str
    face_value: float | None = None

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "name": self.name,
            "series": self.series,
            "listing_date": self.listing_date.isoformat(),
            "isin": self.isin,
            "face_value": self.face_value,
        }


def _parse_listing_date(raw: str) -> date | None:
    for fmt in ("%d-%b-%Y", "%d-%B-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw.strip(), fmt).date()
        except ValueError:
            continue
    return None


class NSEArchive:
    """Fetches and caches the NSE archive files.

    One instance per scan. The listing register is refreshed on a TTL because
    it grows; the daily files never change once published and are kept
    permanently.
    """

    def __init__(self, cfg: dict):
        root = Path(cfg.get("_project_root", "."))
        data = cfg.get("data", {}) or {}
        cache_root = root / data.get("cache_dir", ".cache") / "nse"
        self.listings_dir = cache_root / "listings"
        self.bhav_dir = cache_root / "bhavdata"
        self.listings_dir.mkdir(parents=True, exist_ok=True)
        self.bhav_dir.mkdir(parents=True, exist_ok=True)

        ipo = cfg.get("ipo", {}) or {}
        src = ipo.get("sources", {}) or {}
        self.timeout = int(data.get("request_timeout", 30))
        self.retries = int(data.get("max_retries", 3))
        self.listing_ttl = timedelta(
            hours=float(src.get("listing_register_ttl_hours", 12)))
        self.max_bhav_lookback = int(src.get("max_bhavcopy_lookback_sessions", 90))
        self._lock = threading.Lock()
        self._listings: list[Listing] | None = None
        self._bhav_mem: dict[str, pd.DataFrame | None] = {}

    # -- transport ---------------------------------------------------------

    def _get(self, url: str) -> str | None:
        """Fetch a CSV. None means "not published", which callers expect."""
        last: str | Exception = "no attempt"
        for attempt in range(self.retries):
            try:
                r = curl_requests.get(url, impersonate="chrome", timeout=self.timeout)
                if r.status_code == 200 and r.text.strip():
                    return r.text
                # The archive answers a date it has no file for with 404, and
                # occasionally 403 behind its edge cache. Neither is retryable.
                if r.status_code in (403, 404):
                    return None
                last = f"HTTP {r.status_code}"
            except Exception as exc:
                last = exc
        log.debug("NSE fetch failed for %s: %s", url, last)
        return None

    # -- the listing register ---------------------------------------------

    def listings(self, refresh: bool = False) -> list[Listing]:
        """Every mainboard equity with its listing date and series."""
        with self._lock:
            if self._listings is not None and not refresh:
                return self._listings

            cache = self.listings_dir / "EQUITY_L.csv"
            text: str | None = None
            if cache.exists() and not refresh:
                age = datetime.now() - datetime.fromtimestamp(cache.stat().st_mtime)
                if age < self.listing_ttl:
                    text = cache.read_text()
            if text is None:
                text = self._get(EQUITY_LIST_URL)
                if text:
                    cache.write_text(text)
                elif cache.exists():
                    log.warning("NSE listing register unavailable — using the "
                                "cached copy from %s",
                                datetime.fromtimestamp(cache.stat().st_mtime).date())
                    text = cache.read_text()
                else:
                    raise RuntimeError(
                        "Could not fetch the NSE equity register "
                        f"({EQUITY_LIST_URL}) and no cached copy exists at "
                        f"{cache}. Listing dates are the anchor for every "
                        "lifecycle rule, so no IPO scan can run without it.")

            out: list[Listing] = []
            for row in csv.DictReader(io.StringIO(text)):
                # The header has leading spaces on every column but the first.
                row = {(k or "").strip(): (v or "").strip() for k, v in row.items()}
                sym = row.get("SYMBOL", "").upper()
                listed = _parse_listing_date(row.get("DATE OF LISTING", ""))
                if not sym or listed is None:
                    continue
                try:
                    face = float(row.get("FACE VALUE") or "")
                except ValueError:
                    face = None
                out.append(Listing(
                    symbol=sym,
                    name=row.get("NAME OF COMPANY", sym),
                    series=row.get("SERIES", "").upper(),
                    listing_date=listed,
                    isin=row.get("ISIN NUMBER", ""),
                    face_value=face,
                ))
            self._listings = out
            return out

    def recent_listings(self, within_days: int, today: date | None = None
                        ) -> list[Listing]:
        """Listings young enough to still be inside the module's window.

        Callers pass calendar days because `session_age` cannot be known until
        the price history is fetched; this is the cheap pre-filter that keeps
        the register's 2,400 names down to a couple of hundred.
        """
        today = today or date.today()
        return sorted(
            (l for l in self.listings()
             if 0 <= (today - l.listing_date).days <= within_days),
            key=lambda l: l.listing_date, reverse=True)

    # -- the daily delivery file ------------------------------------------

    def _bhav_path(self, day: date) -> Path:
        return self.bhav_dir / f"{day:%Y-%m-%d}.csv"

    def _tombstone(self, day: date) -> Path:
        return self.bhav_dir / f"{day:%Y-%m-%d}.absent"

    def bhavcopy(self, day: date) -> pd.DataFrame | None:
        """Delivery and turnover for one session, indexed by symbol.

        None means NSE published no file for that date — a weekend, a holiday,
        or a session that has not settled yet. Cached as a tombstone so the
        same closed date is not re-requested on every scan.
        """
        key = day.isoformat()
        if key in self._bhav_mem:
            return self._bhav_mem[key]

        path, absent = self._bhav_path(day), self._tombstone(day)
        text: str | None = None
        if path.exists():
            text = path.read_text()
        elif absent.exists():
            self._bhav_mem[key] = None
            return None
        else:
            text = self._get(BHAVDATA_URL.format(ddmmyyyy=f"{day:%d%m%Y}"))
            if text:
                path.write_text(text)
            else:
                # Today's file appears a few hours after the close; only
                # tombstone dates old enough that absence is settled.
                if (date.today() - day).days >= 2:
                    absent.touch()
                self._bhav_mem[key] = None
                return None

        df = self._parse_bhav(text)
        self._bhav_mem[key] = df
        return df

    @staticmethod
    def _parse_bhav(text: str) -> pd.DataFrame | None:
        # DELIV_PER is a literal '-' on days a symbol did not trade, and on
        # every non-equity series. Missing must stay missing: the delivery
        # rules treat NaN as "no data", never as zero.
        def num(row: dict, field: str) -> float | None:
            try:
                return float(row.get(field, ""))
            except ValueError:
                return None

        rows: dict[str, dict] = {}
        for raw in csv.DictReader(io.StringIO(text)):
            row = {(k or "").strip(): (v or "").strip() for k, v in raw.items()}
            sym, series = row.get("SYMBOL", "").upper(), row.get("SERIES", "").upper()
            if not sym or series not in (EQUITY_SERIES | TRADE_TO_TRADE_SERIES):
                continue
            turnover_lacs = num(row, "TURNOVER_LACS")
            rows[sym] = {
                "series": series,
                "close": num(row, "CLOSE_PRICE"),
                "volume": num(row, "TTL_TRD_QNTY"),
                # TURNOVER_LACS is in lakhs; ₹ crore is what every threshold
                # in this project is expressed in.
                "turnover_cr": (None if turnover_lacs is None
                                else turnover_lacs / 100.0),
                "trades": num(row, "NO_OF_TRADES"),
                "delivery_qty": num(row, "DELIV_QTY"),
                "delivery_pct": num(row, "DELIV_PER"),
            }
        if not rows:
            return None
        df = pd.DataFrame.from_dict(rows, orient="index")
        df.index.name = "symbol"
        return df

    def sessions_back(self, count: int, end: date | None = None) -> list[date]:
        """The last `count` dates NSE actually published a file for.

        Walks backwards from `end`, skipping weekends cheaply and letting the
        tombstone cache absorb holidays. Bounded by `max_bhavcopy_lookback` so
        a long outage cannot turn into an unbounded crawl.
        """
        end = end or date.today()
        found: list[date] = []
        cur, walked = end, 0
        limit = max(count * 2, self.max_bhav_lookback)
        while len(found) < count and walked < limit:
            if cur.weekday() < 5 and self.bhavcopy(cur) is not None:
                found.append(cur)
            cur -= timedelta(days=1)
            walked += 1
        return list(reversed(found))

    def delivery_series(self, symbols: set[str], sessions: int,
                        end: date | None = None) -> dict[str, pd.Series]:
        """Per-symbol delivery-% history over the last `sessions` sessions.

        One pass over the daily files builds every symbol's series at once —
        the files are per-date, not per-symbol, so fetching them once per
        symbol would multiply the cost by the size of the cohort.
        """
        days = self.sessions_back(sessions, end)
        collected: dict[str, dict[date, float]] = {s: {} for s in symbols}
        for day in days:
            df = self.bhavcopy(day)
            if df is None:
                continue
            hit = df.index.intersection(list(symbols))
            for sym in hit:
                val = df.at[sym, "delivery_pct"]
                if val is not None and not pd.isna(val):
                    collected[sym][day] = float(val)
        return {
            sym: pd.Series(vals, dtype="float64").sort_index()
            for sym, vals in collected.items() if vals
        }

    def latest_session(self, end: date | None = None) -> tuple[date, pd.DataFrame] | None:
        """The most recent published bhavcopy, with its date."""
        days = self.sessions_back(1, end)
        if not days:
            return None
        df = self.bhavcopy(days[-1])
        return None if df is None else (days[-1], df)

    def cache_stats(self) -> dict:
        """What the archive cache holds — surfaced in the data-integrity panel."""
        files = list(self.bhav_dir.glob("*.csv"))
        register = self.listings_dir / "EQUITY_L.csv"
        return {
            "bhavcopy_sessions": len(files),
            "bhavcopy_absent": len(list(self.bhav_dir.glob("*.absent"))),
            "oldest": min((f.stem for f in files), default=None),
            "newest": max((f.stem for f in files), default=None),
            "listing_register": (
                datetime.fromtimestamp(register.stat().st_mtime)
                .isoformat(timespec="seconds") if register.exists() else None),
        }
