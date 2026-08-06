"""Market data access.

Yahoo Finance blocks Python's default TLS fingerprint, so every request goes
through curl_cffi with a browser impersonation profile. Two endpoints are used:

  * /v8/finance/chart   — daily OHLCV history (no auth)
  * /v7/finance/quote   — market cap and next earnings date (needs a crumb)

The quote endpoint is best-effort: if the crumb handshake fails, scans still
run and market cap is reported as unknown rather than silently treated as zero.
"""

from __future__ import annotations

import logging
import pickle
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

import pandas as pd
from curl_cffi import requests as curl_requests

log = logging.getLogger(__name__)

CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
QUOTE_URL = "https://query1.finance.yahoo.com/v7/finance/quote"
CRUMB_URL = "https://query1.finance.yahoo.com/v1/test/getcrumb"
COOKIE_URL = "https://fc.yahoo.com"
IMPERSONATE = "chrome"

_thread_local = threading.local()


def _session() -> curl_requests.Session:
    """One curl_cffi session per thread — sessions are not thread-safe."""
    s = getattr(_thread_local, "session", None)
    if s is None:
        s = curl_requests.Session(impersonate=IMPERSONATE)
        _thread_local.session = s
    return s


def to_yahoo(symbol: str) -> str:
    """NSE ticker -> Yahoo symbol. Indices already carry their '^' prefix."""
    symbol = symbol.strip().upper()
    if symbol.startswith("^") or "." in symbol:
        return symbol
    return f"{symbol}.NS"


def from_yahoo(symbol: str) -> str:
    return symbol[:-3] if symbol.endswith(".NS") else symbol


# ---------------------------------------------------------------------------
# Disk cache
# ---------------------------------------------------------------------------

class Cache:
    def __init__(self, root: Path | str, ttl_minutes: float):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.ttl = timedelta(minutes=ttl_minutes)

    def _path(self, key: str) -> Path:
        safe = key.replace("/", "_").replace("^", "IDX_")
        return self.root / f"{safe}.pkl"

    def get(self, key: str) -> Any | None:
        p = self._path(key)
        if not p.exists():
            return None
        age = datetime.now() - datetime.fromtimestamp(p.stat().st_mtime)
        if age > self.ttl:
            return None
        try:
            with open(p, "rb") as fh:
                return pickle.load(fh)
        except Exception:
            return None

    def set(self, key: str, value: Any) -> None:
        try:
            tmp = self._path(key).with_suffix(".tmp")
            with open(tmp, "wb") as fh:
                pickle.dump(value, fh)
            tmp.replace(self._path(key))
        except Exception as exc:
            log.debug("cache write failed for %s: %s", key, exc)

    def clear(self) -> int:
        n = 0
        for p in self.root.glob("*.pkl"):
            p.unlink(missing_ok=True)
            n += 1
        return n


# ---------------------------------------------------------------------------
# Feed
# ---------------------------------------------------------------------------

@dataclass
class Quote:
    symbol: str
    market_cap: float | None = None          # in rupees
    earnings_timestamp: int | None = None    # epoch seconds
    price: float | None = None
    name: str | None = None

    @property
    def market_cap_cr(self) -> float | None:
        """Market cap in ₹ crore (1 crore = 10 million)."""
        return None if self.market_cap is None else self.market_cap / 1e7


class DataFeed:
    def __init__(self, cfg: dict):
        d = cfg["data"]
        root = Path(cfg.get("_project_root", "."))
        self.range = d.get("history_range", "2y")
        self.max_workers = int(d.get("max_concurrency", 8))
        self.timeout = int(d.get("request_timeout", 30))
        self.max_retries = int(d.get("max_retries", 3))
        self.cache = Cache(root / d.get("cache_dir", ".cache") / "prices",
                           d.get("cache_ttl_minutes", 15))
        self.quote_cache = Cache(root / d.get("cache_dir", ".cache") / "quotes",
                                 d.get("cache_ttl_minutes", 15))
        self._crumb: str | None = None
        self._crumb_lock = threading.Lock()
        self._quote_disabled = False

    # -- history -----------------------------------------------------------

    def _fetch_chart(self, yahoo_symbol: str) -> pd.DataFrame | None:
        params = {
            "range": self.range,
            "interval": "1d",
            "includeAdjustedClose": "true",
            "events": "div,split",
        }
        last_err: Exception | str | None = None
        for attempt in range(self.max_retries):
            try:
                r = _session().get(CHART_URL.format(symbol=yahoo_symbol),
                                   params=params, timeout=self.timeout)
                if r.status_code == 200:
                    return self._parse_chart(r.json())
                last_err = f"HTTP {r.status_code}"
                # 404 means the ticker does not exist — no point retrying.
                if r.status_code == 404:
                    break
            except Exception as exc:
                last_err = exc
            time.sleep(1.2 * (attempt + 1))
        log.debug("chart fetch failed for %s: %s", yahoo_symbol, last_err)
        return None

    @staticmethod
    def _parse_chart(payload: dict) -> pd.DataFrame | None:
        chart = payload.get("chart") or {}
        results = chart.get("result")
        if not results:
            return None
        res = results[0]
        ts = res.get("timestamp")
        if not ts:
            return None
        quote = (res.get("indicators", {}).get("quote") or [{}])[0]

        df = pd.DataFrame({
            "open": quote.get("open"),
            "high": quote.get("high"),
            "low": quote.get("low"),
            "close": quote.get("close"),
            "volume": quote.get("volume"),
        }, index=pd.to_datetime(ts, unit="s", utc=True).tz_convert("Asia/Kolkata").normalize())
        df.index.name = "date"

        # Back-adjust OHLC for splits and dividends so moving averages and
        # ATR are not corrupted by a split gap. Matches yfinance auto_adjust.
        adj = (res.get("indicators", {}).get("adjclose") or [{}])[0].get("adjclose")
        if adj is not None:
            adj_s = pd.Series(adj, index=df.index, dtype="float64")
            ratio = (adj_s / df["close"]).replace([float("inf"), -float("inf")], pd.NA)
            ratio = ratio.astype("float64").ffill().fillna(1.0)
            for col in ("open", "high", "low", "close"):
                df[col] = df[col] * ratio
            # Volume scales inversely so turnover (price x volume) is preserved.
            df["volume"] = df["volume"] / ratio.replace(0, pd.NA)

        df = df.dropna(subset=["close"])
        # A symbol with a duplicated final bar (Yahoo occasionally emits the
        # live bar twice) would double-count today's volume.
        df = df[~df.index.duplicated(keep="last")]
        return df if not df.empty else None

    def history(self, symbol: str, use_cache: bool = True) -> pd.DataFrame | None:
        ysym = to_yahoo(symbol)
        key = f"{ysym}_{self.range}"
        if use_cache:
            cached = self.cache.get(key)
            if cached is not None:
                return cached
        df = self._fetch_chart(ysym)
        if df is not None:
            self.cache.set(key, df)
        return df

    def history_many(
        self,
        symbols: Iterable[str],
        use_cache: bool = True,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, pd.DataFrame]:
        symbols = list(symbols)
        out: dict[str, pd.DataFrame] = {}
        done = 0
        with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            futures = {pool.submit(self.history, s, use_cache): s for s in symbols}
            for fut in as_completed(futures):
                sym = futures[fut]
                try:
                    df = fut.result()
                    if df is not None:
                        out[sym] = df
                except Exception as exc:
                    log.debug("history failed for %s: %s", sym, exc)
                done += 1
                if progress:
                    progress(done, len(symbols), sym)
        return out

    # -- quotes (market cap, earnings date) --------------------------------

    def _get_crumb(self) -> str | None:
        with self._crumb_lock:
            if self._crumb or self._quote_disabled:
                return self._crumb
            try:
                s = _session()
                s.get(COOKIE_URL, timeout=self.timeout)
                r = s.get(CRUMB_URL, timeout=self.timeout)
                if r.status_code == 200 and r.text and "Too Many" not in r.text:
                    self._crumb = r.text.strip()
                else:
                    log.warning("Yahoo crumb unavailable (HTTP %s) — market cap "
                                "and earnings dates will be reported as unknown.",
                                r.status_code)
                    self._quote_disabled = True
            except Exception as exc:
                log.warning("Yahoo crumb handshake failed (%s) — market cap and "
                            "earnings dates will be reported as unknown.", exc)
                self._quote_disabled = True
            return self._crumb

    def quotes(self, symbols: Iterable[str], use_cache: bool = True) -> dict[str, Quote]:
        symbols = [s for s in symbols]
        out: dict[str, Quote] = {}
        pending: list[str] = []

        for s in symbols:
            if use_cache:
                c = self.quote_cache.get(to_yahoo(s))
                if c is not None:
                    out[s] = c
                    continue
            pending.append(s)
        if not pending:
            return out

        crumb = self._get_crumb()
        if not crumb:
            for s in pending:
                out[s] = Quote(symbol=s)
            return out

        fields = ("symbol,marketCap,regularMarketPrice,earningsTimestamp,"
                  "earningsTimestampStart,shortName,longName")
        # Yahoo caps the symbols parameter; batches of 50 stay well inside it.
        for i in range(0, len(pending), 50):
            batch = pending[i:i + 50]
            ymap = {to_yahoo(s): s for s in batch}
            got: dict[str, Quote] = {}
            for attempt in range(self.max_retries):
                try:
                    r = _session().get(
                        QUOTE_URL,
                        params={"symbols": ",".join(ymap), "crumb": crumb, "fields": fields},
                        timeout=self.timeout,
                    )
                    if r.status_code == 200:
                        for item in r.json().get("quoteResponse", {}).get("result", []):
                            ysym = item.get("symbol")
                            orig = ymap.get(ysym)
                            if not orig:
                                continue
                            got[orig] = Quote(
                                symbol=orig,
                                market_cap=item.get("marketCap"),
                                earnings_timestamp=(item.get("earningsTimestamp")
                                                    or item.get("earningsTimestampStart")),
                                price=item.get("regularMarketPrice"),
                                name=item.get("longName") or item.get("shortName"),
                            )
                        break
                    if r.status_code in (401, 403):
                        # Crumb went stale mid-scan; re-handshake once.
                        with self._crumb_lock:
                            self._crumb = None
                        crumb = self._get_crumb()
                        if not crumb:
                            break
                except Exception as exc:
                    log.debug("quote batch failed: %s", exc)
                time.sleep(1.0 * (attempt + 1))

            for s in batch:
                q = got.get(s, Quote(symbol=s))
                out[s] = q
                if s in got:
                    self.quote_cache.set(to_yahoo(s), q)
        return out


IST = timezone(timedelta(hours=5, minutes=30))
MARKET_CLOSE_IST = (15, 30)


def bar_is_live(df: pd.DataFrame, now: datetime | None = None) -> bool:
    """True if the final bar is today's still-forming session.

    This matters for the framework's volume rule, which is explicitly
    "confirmed at end of session": mid-session volume is always below the
    20-day average simply because the day is not finished, so an A-setup
    would be wrongly downgraded. Callers surface this as a warning instead
    of silently failing the check.
    """
    if df is None or df.empty:
        return False
    now = now or datetime.now(IST)
    last = df.index[-1]
    last_date = last.date() if hasattr(last, "date") else last
    if last_date != now.date():
        return False
    close_time = now.replace(hour=MARKET_CLOSE_IST[0], minute=MARKET_CLOSE_IST[1],
                             second=0, microsecond=0)
    # Give the feed a 10-minute grace period after the bell to settle volume.
    return now < close_time + timedelta(minutes=10)


def sessions_until(epoch_seconds: int | None, ref: datetime | None = None) -> int | None:
    """Approximate trading sessions between now and an epoch timestamp.

    Weekends are excluded; NSE trading holidays are not, so this can overstate
    the gap by a session around a holiday. Layer 5C uses it as a blackout
    window, and erring toward "results are near" is the safe direction.
    """
    if not epoch_seconds:
        return None
    target = datetime.fromtimestamp(epoch_seconds, tz=timezone.utc).astimezone(IST).date()
    today = (ref or datetime.now(IST)).date()
    if target < today:
        return None
    sessions, cur = 0, today
    while cur < target:
        cur += timedelta(days=1)
        if cur.weekday() < 5:
            sessions += 1
    return sessions
