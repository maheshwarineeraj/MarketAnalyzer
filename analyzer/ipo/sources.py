"""Public IPO sites, for the facts no exchange file carries.

Two sources, with very different properties:

**Chittorgarh** is server-rendered ASP. A plain `curl_cffi` fetch — the same
transport the NSE archive already uses — returns the whole page, so it can run
inside a scheduled scan with no new dependency. Its robots.txt permits it: named
AI crawlers are disallowed, `User-agent: *` is allowed everywhere except the
discussions page, which is not touched here. It supplies issue price and, on the
per-IPO pages, anchor lock-in dates.

**investorgain** renders its table client-side from a Next.js bundle, so an HTTP
fetch returns an empty shell. Reading it needs a real browser, which a headless
launchd job does not have, so it is a manual "refresh IPO facts" action rather
than part of the daily run. Its robots.txt is permissive and explicitly allows
AI input.

Grey-market premium is stored, and read by nothing. Section 11 excludes it:
"predicts listing-day pop, not post-listing drift". It appears on the stock card
as reference and `FIELD_STALENESS_SESSIONS` gives it a one-session budget so a
stale premium is never shown as current.

Everything here writes with `only_if_better`, so a scrape can never overwrite a
figure typed off an RHP.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from html.parser import HTMLParser
from typing import Any

from curl_cffi import requests as curl_requests

from .facts import MANUAL, SCRAPED, FactsStore

log = logging.getLogger(__name__)

CHITTORGARH_SEARCH = "https://www.chittorgarh.com/ipo/ipo_dashboard.asp"
CHITTORGARH_BASE = "https://www.chittorgarh.com"
INVESTORGAIN_LISTED = "https://www.investorgain.com/report/ipo-gmp-live/331/listed/"

MONEY = re.compile(r"₹\s*([\d,]+(?:\.\d+)?)")


@dataclass
class ScrapeResult:
    """What one refresh managed to find."""

    symbol: str
    found: dict[str, Any] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    source: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"symbol": self.symbol, "found": self.found,
                "errors": self.errors, "source": self.source}


class _TableParser(HTMLParser):
    """Minimal table extractor — lxml is not a dependency of this project."""

    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self._table: list[list[str]] | None = None
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag == "table":
            self._table = []
        elif tag == "tr" and self._table is not None:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "table" and self._table is not None:
            self.tables.append(self._table)
            self._table = None
        elif tag == "tr" and self._row is not None:
            if self._row:
                self._table.append(self._row)
            self._row = None
        elif tag in ("td", "th") and self._cell is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)


def _fetch(url: str, timeout: int = 30) -> str | None:
    try:
        r = curl_requests.get(url, impersonate="chrome", timeout=timeout,
                              headers={"Referer": CHITTORGARH_BASE})
        if r.status_code == 200 and r.text.strip():
            return r.text
        log.debug("scrape %s -> HTTP %s", url, r.status_code)
    except Exception as exc:
        log.debug("scrape %s failed: %s", url, exc)
    return None


def _money(text: str) -> float | None:
    m = MONEY.search(text)
    if m:
        try:
            return float(m.group(1).replace(",", ""))
        except ValueError:
            return None
    # Some rows print a band ("₹100 to ₹105"); the upper bound is the price
    # the issue was actually done at whenever it was fully subscribed.
    nums = re.findall(r"([\d,]+(?:\.\d+)?)", text)
    if nums:
        try:
            return float(nums[-1].replace(",", ""))
        except ValueError:
            return None
    return None


def _parse_date(text: str) -> date | None:
    for fmt in ("%d-%b-%Y", "%d %b %Y", "%b %d, %Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(text.strip(), fmt).date()
        except ValueError:
            continue
    return None


def chittorgarh_facts(symbol: str, company: str, timeout: int = 30
                      ) -> ScrapeResult:
    """Look one listing up and read whatever the page states.

    The site keys pages on company name rather than NSE symbol, so the match is
    made on the name from the exchange register. A miss is an ordinary outcome
    and returns an empty result rather than raising — the manual-entry nudge is
    the fallback, and a scraper that throws would take a whole scan with it.
    """
    res = ScrapeResult(symbol=symbol, source="chittorgarh")
    html = _fetch(CHITTORGARH_SEARCH, timeout)
    if html is None:
        res.errors.append("Chittorgarh did not respond.")
        return res

    slug = re.sub(r"[^a-z0-9]+", "-", (company or symbol).lower()).strip("-")
    link = None
    for href, text in re.findall(r'href="(/ipo/[^"]+)"[^>]*>([^<]{3,120})<', html):
        norm = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
        if slug and (slug.startswith(norm[:18]) or norm.startswith(slug[:18])):
            link = href
            break
    if link is None:
        res.errors.append(
            f"No Chittorgarh page matched '{company or symbol}'. Enter the "
            f"issue price by hand on the stock's card.")
        return res

    page = _fetch(CHITTORGARH_BASE + link, timeout)
    if page is None:
        res.errors.append("Chittorgarh IPO page did not respond.")
        return res

    parser = _TableParser()
    parser.feed(page)
    for table in parser.tables:
        for row in table:
            if len(row) < 2:
                continue
            label, value = row[0].lower(), row[1]
            if "issue price" in label or "final price" in label:
                price = _money(value)
                if price:
                    res.found["issue_price"] = price
            elif "lock-in" in label or "lockin" in label:
                when = _parse_date(value)
                if when:
                    res.found.setdefault("lockin_dates", []).append(
                        {"label": row[0], "date": when.isoformat()})
    if not res.found:
        res.errors.append("Found the page but could not read an issue price "
                          "from it — the layout may have changed.")
    return res


def investorgain_gmp(timeout: int = 30) -> dict[str, float]:
    """Grey-market premium per symbol. Display only, never a decision input.

    Returns empty on the ordinary path: the table is client-rendered, so a
    plain fetch sees the empty DataTables shell. Kept as a function so the
    manual refresh in the UI has one place to call once a browser-driven fetch
    is wired to it.
    """
    html = _fetch(INVESTORGAIN_LISTED, timeout)
    if html is None or "No data available" in html:
        return {}
    parser = _TableParser()
    parser.feed(html)
    out: dict[str, float] = {}
    for table in parser.tables:
        if len(table) < 3:
            continue
        header = [h.lower() for h in table[0]]
        try:
            name_col = next(i for i, h in enumerate(header) if "ipo" in h or "name" in h)
            gmp_col = next(i for i, h in enumerate(header) if "gmp" in h)
        except StopIteration:
            continue
        for row in table[1:]:
            if len(row) <= max(name_col, gmp_col):
                continue
            val = _money(row[gmp_col])
            if val is not None:
                out[row[name_col].upper()] = val
    return out


def refresh(store: FactsStore, symbol: str, company: str, cfg: dict
            ) -> ScrapeResult:
    """Fetch and store whatever the enabled sources can supply for one symbol."""
    src = ((cfg.get("ipo", {}) or {}).get("sources", {}) or {})
    res = ScrapeResult(symbol=symbol, source="none")
    if not src.get("chittorgarh", True):
        res.errors.append("Chittorgarh is disabled in config.")
        return res

    res = chittorgarh_facts(symbol, company)
    if "issue_price" in res.found:
        store.put(symbol, "issue_price", float(res.found["issue_price"]),
                  provenance=SCRAPED, note="chittorgarh", only_if_better=True)
    return res


def record_manual(store: FactsStore, symbol: str, values: dict[str, Any],
                  as_of: str | None = None) -> list[str]:
    """Write hand-entered facts. Returns the field names that were stored.

    Manual entry outranks every scraped or computed value, so it is written
    without `only_if_better` — a correction typed by someone reading the filing
    is the whole point of the store.
    """
    written: list[str] = []
    for name, raw in values.items():
        if raw is None or raw == "":
            continue
        try:
            store.put(symbol, name, float(raw), provenance=MANUAL, as_of=as_of)
            written.append(name)
        except (TypeError, ValueError):
            continue
    return written
