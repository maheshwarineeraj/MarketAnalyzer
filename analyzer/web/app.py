"""FastAPI dashboard.

Scans run on a worker thread so the browser can poll progress instead of
holding a request open for the duration of a 500-symbol sweep. Results are
kept in memory keyed by scan id — this is a single-user local tool, so there
is deliberately no database.
"""

from __future__ import annotations

import logging
import threading
import traceback
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from ..swing import report as report_mod
from ..core.config import (PROJECT_ROOT, Screen, list_screens,
                      load_config, load_screen, save_screen)
from ..journal import (EXIT_REASONS, Journal, JournalError, Trade, analyse,
                       from_scan)
from ..swing.scanner import Scanner, open_book
from ..core.universe import INDEX_FILES, Universe

log = logging.getLogger(__name__)

app = FastAPI(title="Swing Scanner", docs_url="/api/docs")

_scans: dict[str, dict[str, Any]] = {}
_lock = threading.Lock()


def _cfg() -> dict:
    return load_config()


def _jsonable(obj: Any) -> Any:
    """Coerce numpy scalars to native Python types.

    Indicator values originate in pandas/numpy, so a comparison can yield
    np.bool_ or np.float64 and the JSON encoder rejects both. Fixing each leak
    at its source is right, but one stray value should not turn a completed
    scan into a 500 — so the payload is normalised on the way out too.
    """
    if isinstance(obj, dict):
        return {k: _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    item = getattr(obj, "item", None)          # numpy scalars expose .item()
    if callable(item) and obj.__class__.__module__ == "numpy":
        return obj.item()
    return obj


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------

class ScreenIn(BaseModel):
    name: str
    label: str = ""
    description: str = ""
    source: str = "symbols"
    index: str | None = None
    symbols: list[str] = Field(default_factory=list)
    min_mcap_cr: float | None = None
    min_turnover_cr: float | None = None


class ScanIn(BaseModel):
    screen: str
    no_cache: bool = False


class TradeIn(BaseModel):
    symbol: str
    setup: str = "A"
    entry_date: str | None = None
    entry_price: float
    stop_price: float
    quantity: int
    notes: str | None = None
    # When present, the full entry snapshot is captured from that scan's row
    # rather than retyped — the journal's value depends on those fields being
    # complete and accurate.
    scan_id: str | None = None


class CloseIn(BaseModel):
    exit_price: float
    exit_date: str | None = None
    exit_reason: str = "manual"
    notes: str | None = None


# ---------------------------------------------------------------------------
# Scan worker
# ---------------------------------------------------------------------------

def _run_scan(scan_id: str, screen_name: str, no_cache: bool) -> None:
    def progress(stage: str, done: int, total: int) -> None:
        with _lock:
            s = _scans.get(scan_id)
            if s:
                s["stage"] = stage
                s["done"] = done
                s["total"] = total

    try:
        cfg = _cfg()
        screen = load_screen(screen_name)
        result = Scanner(cfg).scan(screen, use_cache=not no_cache, progress=progress)
        include = cfg["output"]["include_in_report"]
        path = report_mod.write(result, PROJECT_ROOT / cfg["output"]["reports_dir"], include)
        with _lock:
            _scans[scan_id].update(
                status="done", stage="Done",
                result=result.to_dict(include=include),
                report=str(path),
                finished=datetime.now().isoformat(timespec="seconds"),
            )
    except Exception as exc:
        log.exception("scan failed")
        with _lock:
            _scans[scan_id].update(
                status="error", stage="Failed",
                error=str(exc), trace=traceback.format_exc(),
            )


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

@app.get("/api/screens")
def api_screens() -> dict:
    return {
        "screens": [s.to_dict() for s in list_screens()],
        "indices": sorted(INDEX_FILES),
    }


@app.post("/api/screens")
def api_save_screen(body: ScreenIn) -> dict:
    if body.source not in ("index", "symbols"):
        raise HTTPException(400, "source must be 'index' or 'symbols'")
    if body.source == "index" and not body.index:
        raise HTTPException(400, "an index screen needs an index")
    if body.source == "symbols" and not body.symbols:
        raise HTTPException(400, "a symbols screen needs at least one symbol")

    overrides: dict[str, Any] = {}
    liq = {}
    if body.min_mcap_cr is not None:
        liq["min_mcap_cr"] = body.min_mcap_cr
    if body.min_turnover_cr is not None:
        liq["min_turnover_cr"] = body.min_turnover_cr
    if liq:
        overrides["liquidity"] = liq

    screen = Screen(
        name=body.name.strip().lower().replace(" ", "-"),
        label=body.label or body.name,
        description=body.description,
        source=body.source,
        index=body.index,
        symbols=[s.strip().upper() for s in body.symbols if s.strip()],
        overrides=overrides,
    )
    try:
        path = save_screen(screen)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"saved": screen.name, "path": str(path)}


@app.delete("/api/screens/{name}")
def api_delete_screen(name: str) -> dict:
    # Only touch files inside screens/, and never a name with path separators.
    if "/" in name or "\\" in name or ".." in name:
        raise HTTPException(400, "invalid screen name")
    path = (PROJECT_ROOT / "screens" / f"{name}.yaml").resolve()
    if not str(path).startswith(str((PROJECT_ROOT / "screens").resolve())):
        raise HTTPException(400, "invalid screen name")
    if not path.exists():
        raise HTTPException(404, f"screen '{name}' not found")
    path.unlink()
    return {"deleted": name}


@app.get("/api/regime")
def api_regime() -> dict:
    cfg = _cfg()
    try:
        return Scanner(cfg).regime().to_dict()
    except Exception as exc:
        raise HTTPException(503, f"Could not evaluate the market regime: {exc}")


@app.get("/api/positions")
def api_positions() -> dict:
    cfg = _cfg()
    sectors = Universe(cfg).sector_map()
    pf = open_book(cfg, sectors)
    d = pf.to_dict()
    d["source"] = ("journal" if (cfg.get("journal", {}) or {}).get("use_as_positions")
                   else "positions.json")
    return d


@app.get("/api/config")
def api_config() -> dict:
    cfg = _cfg()
    return {
        "account_size": cfg["account"]["size"],
        "risk_per_trade_pct": cfg["account"]["risk_per_trade_pct"],
        "liquidity": cfg["liquidity"],
        "ranking": cfg.get("ranking", {}),
        "regime_caps": cfg["regime"]["caps"],
        "structure": cfg["structure"],
        "momentum": cfg["momentum"],
        "portfolio": cfg["portfolio"],
        "spike_filter": cfg["relative_strength"].get("spike_filter", {}),
        "max_soft_conditions_for_B":
            cfg.get("classification", {}).get("max_soft_conditions_for_B", 0),
        "journal": cfg.get("journal", {}),
    }


@app.post("/api/scan")
def api_scan(body: ScanIn) -> dict:
    try:
        load_screen(body.screen)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))

    scan_id = uuid.uuid4().hex[:12]
    with _lock:
        _scans[scan_id] = {
            "id": scan_id, "status": "running", "stage": "Starting",
            "done": 0, "total": 0, "screen": body.screen,
            "started": datetime.now().isoformat(timespec="seconds"),
        }
        # Keep memory bounded on a long-running server.
        for old in sorted(_scans, key=lambda k: _scans[k]["started"])[:-10]:
            _scans.pop(old, None)

    threading.Thread(target=_run_scan, args=(scan_id, body.screen, body.no_cache),
                     daemon=True).start()
    return {"scan_id": scan_id}


@app.get("/api/scan/{scan_id}")
def api_scan_status(scan_id: str) -> JSONResponse:
    with _lock:
        s = _scans.get(scan_id)
        if not s:
            raise HTTPException(404, "unknown scan id")
        # Progress polls should not ship the whole result payload every second.
        light = {k: v for k, v in s.items() if k not in ("result", "trace")}
        light["has_result"] = "result" in s
    return JSONResponse(_jsonable(light))


@app.get("/api/scan/{scan_id}/result")
def api_scan_result(scan_id: str) -> JSONResponse:
    with _lock:
        s = _scans.get(scan_id)
        if not s:
            raise HTTPException(404, "unknown scan id")
        if s["status"] == "error":
            raise HTTPException(500, s.get("error", "scan failed"))
        if "result" not in s:
            raise HTTPException(409, "scan is still running")
        return JSONResponse(_jsonable(s["result"]))


# ---------------------------------------------------------------------------
# Journal
# ---------------------------------------------------------------------------

def _journal() -> Journal:
    cfg = _cfg()
    j = cfg.get("journal", {}) or {}
    return Journal(PROJECT_ROOT / j.get("path", "journal.db"))


@app.get("/api/journal/trades")
def api_trades(status: str = "all", symbol: str | None = None) -> dict:
    trades = _journal().list(status=status, symbol=symbol)
    return {
        "trades": [t.to_dict() for t in trades],
        "exit_reasons": EXIT_REASONS,
        "totals": {
            "open": sum(1 for t in trades if t.is_open),
            "closed": sum(1 for t in trades if not t.is_open),
            "total_r": round(sum(t.r_multiple for t in trades
                                 if t.r_multiple is not None), 2),
        },
    }


@app.post("/api/journal/trades")
def api_add_trade(body: TradeIn) -> dict:
    jr = _journal()

    row = None
    if body.scan_id:
        with _lock:
            s = _scans.get(body.scan_id)
            result = s.get("result") if s else None
        if result:
            row = next((e for e in result["a_setups"] + result["b_setups"]
                        if e["symbol"] == body.symbol.upper()), None)

    if row is not None:
        trade = from_scan(row, result["regime"], entry_price=body.entry_price,
                          quantity=body.quantity, entry_date=body.entry_date)
        trade.stop_price = body.stop_price
        trade.capital_at_risk = round(
            max(body.entry_price - body.stop_price, 0) * body.quantity, 2)
    else:
        trade = Trade(
            symbol=body.symbol.upper(), setup=body.setup.upper(),
            entry_date=body.entry_date or date.today().isoformat(),
            entry_price=body.entry_price, stop_price=body.stop_price,
            quantity=body.quantity,
        )
    if body.notes:
        trade.notes = body.notes

    try:
        tid = jr.add(trade)
    except JournalError as exc:
        raise HTTPException(400, str(exc))
    return {"id": tid, "trade": jr.get(tid).to_dict(),
            "captured_from_scan": row is not None}


@app.post("/api/journal/trades/{trade_id}/close")
def api_close_trade(trade_id: int, body: CloseIn) -> dict:
    try:
        t = _journal().close(trade_id, exit_price=body.exit_price,
                             exit_date=body.exit_date, exit_reason=body.exit_reason,
                             notes=body.notes)
    except JournalError as exc:
        raise HTTPException(400, str(exc))
    return t.to_dict()


@app.delete("/api/journal/trades/{trade_id}")
def api_delete_trade(trade_id: int) -> dict:
    if not _journal().delete(trade_id):
        raise HTTPException(404, f"no trade with id {trade_id}")
    return {"deleted": trade_id}


@app.get("/api/journal/stats")
def api_journal_stats() -> dict:
    return analyse(_journal())


# ---------------------------------------------------------------------------
# Module registry — what the shell renders in its navigation.
#
# Future engines (IPO tracking, additional rule engines) register here and the
# UI picks them up without any change to its shell or routing.
# ---------------------------------------------------------------------------

MODULES = [
    {"id": "scan", "label": "Scanner", "icon": "◎", "group": "Trade",
     "description": "Run the 5-layer framework over a screen"},
    {"id": "journal", "label": "Journal", "icon": "▤", "group": "Trade",
     "description": "Record trades and analyse what actually worked"},
    {"id": "positions", "label": "Positions", "icon": "▣", "group": "Trade",
     "description": "The open book Layer 5 enforces against"},
    {"id": "screens", "label": "Screens", "icon": "▦", "group": "Configure",
     "description": "Define the universes you scan"},
    {"id": "settings", "label": "Settings", "icon": "⚙", "group": "Configure",
     "description": "Thresholds, ranking mode, and account"},
]

PLANNED_MODULES = [
    {"id": "ipo", "label": "IPO Tracker", "icon": "◈", "group": "Coming",
     "description": "Recent listings — no 200 DMA, so they need their own rules"},
]


@app.get("/api/modules")
def api_modules() -> dict:
    return {"modules": MODULES, "planned": PLANNED_MODULES}


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return (Path(__file__).parent / "templates" / "index.html").read_text()
