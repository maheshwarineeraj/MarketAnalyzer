"""HTTP API and static host for the dashboard.

Scans run on a worker thread so the browser can poll progress rather than hold
a request open for a 500-symbol sweep. Results live in memory keyed by scan id,
scoped to the user who started them.

Every data endpoint resolves a ProfileContext first, so one user's journal,
positions, screens and settings are never visible to another.
"""

from __future__ import annotations

import logging
import threading
import traceback
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .. import __app_name__, __version__
from ..auth import AuthError, Profile, User
from ..core.config import Screen, save_screen
from ..core.context import (ProfileContext, build_context, editable_schema,
                            load_profile_screens, prune_overrides,
                            resolve_screen)
from ..alerts import service as alert_service
from ..core.universe import INDEX_FILES, Universe
from ..history import compare as history_compare
from ..history import service as history_service
from ..history import analytics as history_analytics
from ..journal import EXIT_REASONS, Journal, JournalError, Trade, analyse, from_scan
from ..core.nsedata import NSEArchive
from ..ipo import exits as ipo_exits
from ..ipo import facts as ipo_facts
from ..ipo import sources as ipo_sources
from ..ipo.scanner import IPOScanner
from ..ipo.store import ModuleStore as IPOModuleStore
from ..swing import exits
from ..swing import report as report_mod
from ..swing.scanner import Scanner, open_book
from .deps import (SESSION_COOKIE, base_config, clear_session_cookie,
                   client_agent, current_admin, current_context,
                   current_profile, current_user, set_profile_cookie,
                   set_session_cookie, store)

log = logging.getLogger(__name__)

app = FastAPI(title=__app_name__, version=__version__, docs_url="/api/docs")

_scans: dict[str, dict[str, Any]] = {}
_ipo_scans: dict[str, dict[str, Any]] = {}
#: In-flight `analyzer watch` runs, same shape and lifetime as _scans.
_watches: dict[str, dict[str, Any]] = {}
_lock = threading.Lock()

STATIC_DIR = Path(__file__).parent / "static"


def _jsonable(obj: Any) -> Any:
    """Coerce numpy scalars to native Python types.

    Indicator values originate in pandas/numpy, so a comparison can yield
    np.bool_ or np.float64 and the JSON encoder rejects both. Fixing each leak
    at its source is right, but one stray value should not turn a completed
    scan into a 500.
    """
    if isinstance(obj, dict):
        return {k: _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    item = getattr(obj, "item", None)
    if callable(item) and obj.__class__.__module__ == "numpy":
        return obj.item()
    return obj


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------

class Credentials(BaseModel):
    username: str
    password: str
    display_name: str | None = None


class PasswordChange(BaseModel):
    current_password: str
    new_password: str


class IPOScanIn(BaseModel):
    no_cache: bool = False


class IPOFactsIn(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    as_of: str | None = None


class IPOUnlockIn(BaseModel):
    event_type: str
    unlock_date: str
    released_shares: float | None = None
    pct_of_equity: float | None = None
    holder_count: int | None = None
    source: str = "RHP"


class ProfileIn(BaseModel):
    slug: str
    label: str = ""


class ProfileRename(BaseModel):
    label: str


class SettingsIn(BaseModel):
    overrides: dict[str, Any] = Field(default_factory=dict)


class ScreenIn(BaseModel):
    name: str
    label: str = ""
    description: str = ""
    source: str = "symbols"
    index: str | None = None
    symbols: list[str] = Field(default_factory=list)
    min_mcap_cr: float | None = None
    min_turnover_cr: float | None = None


class SimulateIn(BaseModel):
    """A hypothetical stock, for the Education playground."""
    close: float = 110.0
    ema20: float = 108.0
    sma50: float = 104.0
    sma200: float = 100.0
    rsi: float = 55.0
    rsi_prev: float = 54.0
    adx: float = 30.0
    adx_prev: float = 28.0
    plus_di: float = 30.0
    minus_di: float = 15.0
    macd_line: float = 2.0
    macd_hist: float = 0.5
    macd_hist_prev: float = 0.3
    atr: float = 3.0
    volume: float = 2e6
    avg_volume: float = 1e6
    stock_return_3m: float = 20.0
    nifty_return_3m: float = 2.0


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
    scan_id: str | None = None


class CloseIn(BaseModel):
    exit_price: float
    exit_date: str | None = None
    exit_reason: str = "manual"
    notes: str | None = None


# ---------------------------------------------------------------------------
# Scan worker
# ---------------------------------------------------------------------------

# The funnel the UI animates. Order matters: it is the order stocks are tested.
FUNNEL_STAGES = [
    {"id": "universe", "label": "Universe",
     "hint": "Symbols in the screen"},
    {"id": "liquidity", "label": "Liquidity",
     "hint": "Market cap and turnover gate"},
    {"id": "layer1", "label": "Layer 1 · Relative strength",
     "hint": "Outperforming Nifty over three months"},
    {"id": "layer2", "label": "Layer 2 · Structure",
     "hint": "Above the 200 DMA, near the 20 EMA, stack aligned"},
    {"id": "layer3", "label": "Layer 3 · Momentum",
     "hint": "RSI, ADX and MACD in agreement"},
    {"id": "layer4", "label": "Layer 4 · Classification",
     "hint": "Graded A or B"},
    {"id": "layer5", "label": "Layer 5 · Risk",
     "hint": "Position, sector and total-risk caps"},
]


def _run_scan(scan_id: str, screen_name: str, no_cache: bool,
              ctx: ProfileContext) -> None:
    def progress(stage: str, done: int, total: int,
                 funnel: dict | None = None) -> None:
        with _lock:
            s = _scans.get(scan_id)
            if s:
                s.update(stage=stage, done=done, total=total)
                if funnel:
                    s["funnel"] = funnel

    try:
        cfg = ctx.config
        screen = resolve_screen(ctx, screen_name)
        scanner = Scanner(cfg)
        result = scanner.scan(screen, use_cache=not no_cache,
                              progress=progress, ctx=ctx)
        include = cfg["output"]["include_in_report"]
        path = report_mod.write(result, ctx.reports_dir, include)
        payload = result.to_dict(include=include)
        with _lock:
            funnel = dict(_scans[scan_id].get("funnel") or {})
            _scans[scan_id].update(
                status="done", stage="Done",
                result=payload,
                report=str(path),
                finished=datetime.now().isoformat(timespec="seconds"),
            )
        # After the result is visible, not before: archiving also marks every
        # setup whose horizon has printed, which costs a history fetch per
        # symbol and is no reason to keep the user waiting on a finished scan.
        archived = history_service.record_scan(ctx, payload, scan_id=scan_id,
                                               funnel=funnel, feed=scanner.feed)
        with _lock:
            _scans[scan_id]["archived"] = archived
    except Exception as exc:
        log.exception("scan failed")
        with _lock:
            _scans[scan_id].update(status="error", stage="Failed",
                                   error=str(exc), trace=traceback.format_exc())


def _owned_scan(scan_id: str, user: User) -> dict:
    with _lock:
        s = _scans.get(scan_id)
    # A scan belonging to someone else is reported as missing, not forbidden —
    # existence itself is not something to leak.
    if s is None or s.get("user_id") != user.id:
        raise HTTPException(404, "No such scan")
    return s


# ---------------------------------------------------------------------------
# Bootstrap + auth
# ---------------------------------------------------------------------------

@app.get("/api/bootstrap")
def api_bootstrap() -> dict:
    """Everything the client needs before it can render anything."""
    return {
        "app": {"name": __app_name__, "version": __version__},
        "needs_setup": not store().has_users,
        "funnel_stages": FUNNEL_STAGES,
        "modules": MODULES,
        "planned_modules": PLANNED_MODULES,
    }


@app.post("/api/auth/setup")
def api_setup(body: Credentials, response: Response, request: Request) -> dict:
    s = store()
    if s.has_users:
        raise HTTPException(409, "Setup has already been completed")
    try:
        user = s.create_user(body.username, body.password, body.display_name)
    except AuthError as exc:
        raise HTTPException(400, str(exc))
    set_session_cookie(response, s.create_session(user.id, client_agent(request)))
    profiles = s.list_profiles(user.id)
    set_profile_cookie(response, profiles[0].id)
    return {"user": user.to_dict(), "profiles": [p.to_dict() for p in profiles]}


@app.post("/api/auth/login")
def api_login(body: Credentials, response: Response, request: Request) -> dict:
    s = store()
    try:
        user = s.authenticate(body.username, body.password)
    except AuthError as exc:
        raise HTTPException(401, str(exc))
    set_session_cookie(response, s.create_session(user.id, client_agent(request)))
    profiles = s.list_profiles(user.id)
    if profiles:
        set_profile_cookie(response, profiles[0].id)
    return {"user": user.to_dict(), "profiles": [p.to_dict() for p in profiles]}


@app.post("/api/auth/logout")
def api_logout(request: Request, response: Response) -> dict:
    store().destroy_session(request.cookies.get(SESSION_COOKIE))
    clear_session_cookie(response)
    return {"ok": True}


@app.get("/api/auth/me")
def api_me(user: User = Depends(current_user),
           profile: Profile = Depends(current_profile)) -> dict:
    return {
        "user": user.to_dict(),
        "profiles": [p.to_dict() for p in store().list_profiles(user.id)],
        "active_profile": profile.to_dict(),
    }


@app.post("/api/auth/password")
def api_change_password(body: PasswordChange,
                        user: User = Depends(current_user)) -> dict:
    s = store()
    try:
        s.authenticate(user.username, body.current_password)
        s.set_password(user.id, body.new_password)
    except AuthError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True}


# --- user administration ---------------------------------------------------

@app.get("/api/users")
def api_users(_: User = Depends(current_admin)) -> dict:
    return {"users": [u.to_dict() for u in store().list_users()]}


@app.post("/api/users")
def api_create_user(body: Credentials, _: User = Depends(current_admin)) -> dict:
    try:
        u = store().create_user(body.username, body.password,
                                body.display_name, is_admin=False)
    except AuthError as exc:
        raise HTTPException(400, str(exc))
    return u.to_dict()


@app.delete("/api/users/{user_id}")
def api_delete_user(user_id: int, admin: User = Depends(current_admin)) -> dict:
    if user_id == admin.id:
        raise HTTPException(400, "You cannot delete your own account")
    try:
        store().delete_user(user_id)
    except AuthError as exc:
        raise HTTPException(400, str(exc))
    return {"deleted": user_id}


# ---------------------------------------------------------------------------
# Profiles
# ---------------------------------------------------------------------------

@app.get("/api/profiles")
def api_profiles(user: User = Depends(current_user),
                 active: Profile = Depends(current_profile)) -> dict:
    return {"profiles": [p.to_dict() for p in store().list_profiles(user.id)],
            "active_id": active.id}


@app.post("/api/profiles")
def api_create_profile(body: ProfileIn, response: Response,
                       user: User = Depends(current_user)) -> dict:
    try:
        p = store().create_profile(user.id, body.slug, body.label or body.slug)
    except AuthError as exc:
        raise HTTPException(400, str(exc))
    set_profile_cookie(response, p.id)
    return p.to_dict()


@app.post("/api/profiles/{profile_id}/activate")
def api_activate_profile(profile_id: int, response: Response,
                         user: User = Depends(current_user)) -> dict:
    p = store().get_profile(user.id, profile_id)
    if p is None:
        raise HTTPException(404, "No such profile")
    set_profile_cookie(response, p.id)
    return p.to_dict()


@app.patch("/api/profiles/{profile_id}")
def api_rename_profile(profile_id: int, body: ProfileRename,
                       user: User = Depends(current_user)) -> dict:
    try:
        return store().rename_profile(user.id, profile_id, body.label).to_dict()
    except AuthError as exc:
        raise HTTPException(400, str(exc))


@app.delete("/api/profiles/{profile_id}")
def api_delete_profile(profile_id: int,
                       user: User = Depends(current_user)) -> dict:
    try:
        store().delete_profile(user.id, profile_id)
    except AuthError as exc:
        raise HTTPException(400, str(exc))
    return {"deleted": profile_id}


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

def _resolve(cfg: dict, path: list[str]) -> Any:
    cur: Any = cfg
    for k in path:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(k)
    return cur


@app.get("/api/settings")
def api_settings(profile: Profile = Depends(current_profile),
                 ctx: ProfileContext = Depends(current_context)) -> dict:
    schema = editable_schema(base_config())
    return {
        "schema": schema,
        "overrides": profile.overrides,
        "effective": {f["key"]: _resolve(ctx.config, f["path"])
                      for g in schema for f in g["fields"]},
        "profile": profile.to_dict(),
    }


@app.put("/api/settings")
def api_save_settings(body: SettingsIn, user: User = Depends(current_user),
                      profile: Profile = Depends(current_profile)) -> dict:
    pruned = prune_overrides(body.overrides)
    # Validate by building a context: an override that breaks an invariant
    # fails here rather than skewing every later scan.
    try:
        build_context(user.id, profile.id, profile.slug,
                      store().profile_dir(user.id, profile.slug),
                      overrides=pruned, base=base_config())
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return store().set_overrides(user.id, profile.id, pruned).to_dict()


@app.post("/api/settings/reset")
def api_reset_settings(user: User = Depends(current_user),
                       profile: Profile = Depends(current_profile)) -> dict:
    return store().set_overrides(user.id, profile.id, {}).to_dict()


# ---------------------------------------------------------------------------
# Screens
# ---------------------------------------------------------------------------

@app.get("/api/screens")
def api_screens(ctx: ProfileContext = Depends(current_context)) -> dict:
    return {"screens": [s.to_dict() for s in load_profile_screens(ctx)],
            "indices": sorted(INDEX_FILES)}


@app.post("/api/screens")
def api_save_screen(body: ScreenIn,
                    ctx: ProfileContext = Depends(current_context)) -> dict:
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
        label=body.label or body.name, description=body.description,
        source=body.source, index=body.index,
        symbols=[s.strip().upper() for s in body.symbols if s.strip()],
        overrides=overrides,
    )
    try:
        # Written into the profile's own directory, never the shared one.
        path = save_screen(screen, ctx.screens_dir)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"saved": screen.name, "path": str(path)}


@app.delete("/api/screens/{name}")
def api_delete_screen(name: str,
                      ctx: ProfileContext = Depends(current_context)) -> dict:
    if "/" in name or "\\" in name or ".." in name:
        raise HTTPException(400, "invalid screen name")
    path = (ctx.screens_dir / f"{name}.yaml").resolve()
    if not str(path).startswith(str(ctx.screens_dir.resolve())):
        raise HTTPException(400, "invalid screen name")
    if not path.exists():
        raise HTTPException(404, f"'{name}' is a built-in screen, not one of "
                                 f"yours — built-ins cannot be deleted")
    path.unlink()
    return {"deleted": name}


# ---------------------------------------------------------------------------
# Regime, positions, scanning
# ---------------------------------------------------------------------------

@app.get("/api/regime")
def api_regime(ctx: ProfileContext = Depends(current_context)) -> dict:
    try:
        return Scanner(ctx.config).regime().to_dict()
    except Exception as exc:
        raise HTTPException(503, f"Could not evaluate the market regime: {exc}")


@app.get("/api/patterns")
def api_patterns(ctx: ProfileContext = Depends(current_context)) -> dict:
    """The chart patterns this profile reports, with what each one means.

    Served from the detector's own definitions for the same reason /api/simulate
    runs the real evaluator: a lesson kept beside the engine cannot teach what
    the engine used to do.
    """
    from ..core.patterns import DEFAULTS, catalogue
    pcfg = ctx.config.get("patterns") or {}
    look = {**DEFAULTS["lookback"], **(pcfg.get("lookback") or {})}
    return {
        "enabled": bool(pcfg.get("enabled", True)),
        "timeframes": pcfg.get("timeframes", DEFAULTS["timeframes"]),
        # How far back a shape is still reported, which is the difference
        # between "this printed today" and "this printed and has since been
        # overtaken" — the detail screen states the bar, the lesson states the
        # window.
        "lookback": look,
        "patterns": catalogue(ctx.config),
    }


@app.get("/api/positions")
def api_positions(ctx: ProfileContext = Depends(current_context)) -> dict:
    sectors = Universe(ctx.config).sector_map()
    d = open_book(ctx.config, sectors, ctx).to_dict()
    d["source"] = ("journal" if (ctx.config.get("journal", {}) or {})
                   .get("use_as_positions") else "positions.json")
    return d


@app.get("/api/positions/review")
def api_positions_review(no_cache: bool = False,
                         ctx: ProfileContext = Depends(current_context)
                         ) -> JSONResponse:
    """The open book measured against the framework's stop and exit rules.

    Prices every held symbol, so it is slower than /api/positions and the UI
    shows a spinner for it. Layer 5 only needs entry and stop; this needs the
    bars since entry.
    """
    scanner = Scanner(ctx.config)
    try:
        regime = scanner.regime(use_cache=not no_cache)
    except Exception as exc:
        raise HTTPException(503, f"Could not evaluate the market regime: {exc}")

    book = open_book(ctx.config, Universe(ctx.config).sector_map(), ctx)
    review = exits.review_book(book, regime, ctx.config, scanner.feed,
                               use_cache=not no_cache)
    out = review.to_dict()
    out["portfolio"] = book.to_dict()
    out["source"] = ("journal" if (ctx.config.get("journal", {}) or {})
                     .get("use_as_positions") else "positions.json")
    return JSONResponse(_jsonable(out))


@app.post("/api/scan")
def api_scan(body: ScanIn, user: User = Depends(current_user),
             ctx: ProfileContext = Depends(current_context)) -> dict:
    try:
        resolve_screen(ctx, body.screen)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))

    scan_id = uuid.uuid4().hex[:12]
    with _lock:
        _scans[scan_id] = {
            "id": scan_id, "user_id": user.id, "profile_id": ctx.profile_id,
            "status": "running", "stage": "Starting", "done": 0, "total": 0,
            "screen": body.screen, "funnel": {},
            "started": datetime.now().isoformat(timespec="seconds"),
        }
    threading.Thread(target=_run_scan, daemon=True,
                     args=(scan_id, body.screen, body.no_cache, ctx)).start()
    return {"scan_id": scan_id}


@app.get("/api/scan/{scan_id}")
def api_scan_status(scan_id: str, user: User = Depends(current_user)) -> dict:
    s = _owned_scan(scan_id, user)
    return _jsonable({k: v for k, v in s.items()
                      if k not in ("result", "trace", "user_id")})


@app.get("/api/scan/{scan_id}/result")
def api_scan_result(scan_id: str,
                    user: User = Depends(current_user)) -> JSONResponse:
    s = _owned_scan(scan_id, user)
    if s["status"] != "done":
        raise HTTPException(409, f"Scan is {s['status']}")
    return JSONResponse(_jsonable(s["result"]))


@app.post("/api/simulate")
def api_simulate(body: SimulateIn,
                 ctx: ProfileContext = Depends(current_context)) -> dict:
    """Evaluate a hypothetical stock against this profile's thresholds.

    Runs the real engine rather than a second copy of the rules, so what the
    Education playground teaches cannot drift from what the scanner does.
    """
    import pandas as pd

    from ..core.indicators import Snapshot
    from ..swing.evaluate import evaluate
    from ..swing.ranking import annotate

    snap = Snapshot(
        symbol="EXAMPLE", date=pd.Timestamp.now(tz="Asia/Kolkata"),
        close=body.close, prev_close=body.close,
        ema20=body.ema20, sma50=body.sma50, sma200=body.sma200,
        rsi=body.rsi, rsi_prev=body.rsi_prev,
        adx=body.adx, adx_prev=body.adx_prev,
        plus_di=body.plus_di, minus_di=body.minus_di,
        macd_line=body.macd_line, macd_signal=body.macd_line - body.macd_hist,
        macd_hist=body.macd_hist, macd_hist_prev=body.macd_hist_prev,
        atr=body.atr, volume=body.volume, avg_volume=body.avg_volume,
        turnover_cr=body.close * body.volume / 1e7,
        ret_3m=body.stock_return_3m, bars=500, is_live_bar=False,
    )
    ev = evaluate(snap, body.nifty_return_3m, ctx.config,
                  name="Example", sector="Example")
    ev.risk = {"tradeable": True}
    annotate([ev], ctx.config)
    return _jsonable(ev.to_dict())


# ---------------------------------------------------------------------------
# Alerts and the watchlist
# ---------------------------------------------------------------------------

class WatchIn(BaseModel):
    screen: str | None = None
    no_cache: bool = False
    scan: bool = True


def _run_watch(watch_id: str, body: WatchIn, ctx: ProfileContext) -> None:
    def progress(stage: str) -> None:
        with _lock:
            run = _watches.get(watch_id)
            if run:
                run["stage"] = stage

    try:
        out = alert_service.run(
            ctx, screen=body.screen, use_cache=not body.no_cache,
            run_scan=body.scan, progress=progress)
        with _lock:
            _watches[watch_id].update(
                status="done", stage="Done", result=_jsonable(out),
                finished=datetime.now().isoformat(timespec="seconds"))
    except Exception as exc:
        log.exception("watch failed")
        with _lock:
            _watches[watch_id].update(status="error", stage="Failed",
                                      error=str(exc))


@app.post("/api/watch")
def api_watch(body: WatchIn, user: User = Depends(current_user),
              ctx: ProfileContext = Depends(current_context)) -> dict:
    """Run the unprompted check now.

    A full check scans the universe, so this returns immediately and the UI
    polls — the same shape as /api/scan, for the same reason.
    """
    watch_id = uuid.uuid4().hex[:12]
    with _lock:
        # One at a time per profile. A second run would duplicate the scan and
        # race the first one writing the alert file.
        for run in _watches.values():
            if run["status"] == "running" and run["profile_id"] == ctx.profile_id:
                raise HTTPException(409, "A check is already running")
        _watches[watch_id] = {
            "id": watch_id, "user_id": user.id, "profile_id": ctx.profile_id,
            "status": "running", "stage": "Starting",
            "started": datetime.now().isoformat(timespec="seconds"),
        }
    threading.Thread(target=_run_watch, daemon=True,
                     args=(watch_id, body, ctx)).start()
    return {"watch_id": watch_id}


@app.get("/api/watch/{watch_id}")
def api_watch_status(watch_id: str,
                     user: User = Depends(current_user)) -> JSONResponse:
    with _lock:
        run = _watches.get(watch_id)
    if run is None or run.get("user_id") != user.id:
        raise HTTPException(404, "No such check")
    return JSONResponse(_jsonable(run))


@app.get("/api/alerts")
def api_alerts(limit: int = 50, unread: bool = False,
               ctx: ProfileContext = Depends(current_context)) -> JSONResponse:
    store = alert_service.open_store(ctx)
    rows = store.unread() if unread else store.recent(limit)
    return JSONResponse(_jsonable({
        "alerts": [a.to_dict() for a in
                   sorted(rows, key=lambda a: a.created_at or "", reverse=True)],
        "summary": store.summary(),
        "settings": alert_service.settings(ctx.config),
        "schedule": _schedule_state(),
    }))


def _schedule_state() -> dict[str, Any]:
    """What the desktop app has set up, if anything.

    Read-only from here. The launchd agent belongs to this Mac rather than to
    a profile, and only the app can install it — a dashboard that could be
    open on a second machine has no business claiming otherwise.
    """
    try:
        from ..desktop import launchagent
        from ..desktop.settings import DesktopSettings
        s = DesktopSettings.load()
        return {
            "available": True,
            "enabled": bool(s.scheduled_checks),
            "times": list(s.schedule),
            "installed": launchagent.is_installed(launchagent.SCHEDULE_LABEL),
            "loaded": launchagent.is_loaded(launchagent.SCHEDULE_LABEL),
        }
    except Exception:
        # No desktop extra installed, or not macOS. The rest of the page works.
        return {"available": False, "enabled": False, "times": [],
                "installed": False, "loaded": False}


@app.post("/api/alerts/read")
def api_alerts_read(ctx: ProfileContext = Depends(current_context)) -> dict:
    store = alert_service.open_store(ctx)
    n = store.mark_all_read()
    store.save()
    return {"marked": n}


@app.get("/api/watchlist")
def api_watchlist(screen: str | None = None,
                  ctx: ProfileContext = Depends(current_context)) -> JSONResponse:
    """The newest archived scan's near misses, nearest first."""
    history = _history(ctx)
    rows = history_compare.watchlist(history, screen=screen)
    latest = history.latest(screen=screen)
    upgrades = None
    if latest is not None:
        try:
            upgrades = history_compare.near_miss_upgrades(history, latest.id)
        except ValueError:
            upgrades = None
    return JSONResponse(_jsonable({
        "watchlist": rows,
        "scan": latest.to_dict() if latest else None,
        "upgraded": (upgrades or {}).get("upgraded", []),
        "closer": (upgrades or {}).get("closer", []),
    }))


# ---------------------------------------------------------------------------
# Scan history
# ---------------------------------------------------------------------------

def _history(ctx: ProfileContext):
    return history_service.open_history(ctx)


@app.get("/api/history/scans")
def api_history_scans(screen: str | None = None, limit: int = 60,
                      since: str | None = None,
                      ctx: ProfileContext = Depends(current_context)) -> JSONResponse:
    history = _history(ctx)
    return JSONResponse(_jsonable({
        "scans": [s.to_dict() for s in
                  history.scans(screen=screen, limit=limit, since=since)],
        "counts": history.counts(screen=screen),
        # Unfiltered, because this is what the screen picker is built from.
        "screens": history.screens(),
        "settings": history_service.settings(ctx.config),
    }))


@app.get("/api/history/scans/{scan_rowid}")
def api_history_scan(scan_rowid: int, full: bool = False,
                     ctx: ProfileContext = Depends(current_context)) -> JSONResponse:
    history = _history(ctx)
    scan = history.scan(scan_rowid)
    if scan is None:
        raise HTTPException(404, "No such archived scan")
    out: dict[str, Any] = {"scan": scan.to_dict()}
    if full:
        # None when the blob has been pruned; the summary and setups survive,
        # so the UI shows those rather than reporting the scan as missing.
        out["result"] = history.result(scan_rowid)
    out["setups"] = [s.to_dict() for s in
                     history.setups(scan_rowid=scan_rowid, with_marks=True)]
    return JSONResponse(_jsonable(out))


@app.get("/api/history/diff")
def api_history_diff(current: int | None = None, previous: int | None = None,
                     screen: str | None = None,
                     ctx: ProfileContext = Depends(current_context)) -> JSONResponse:
    history = _history(ctx)
    if current is None:
        latest = history.latest(screen=screen)
        if latest is None:
            raise HTTPException(404, "Nothing archived yet")
        current = latest.id
    try:
        return JSONResponse(_jsonable(
            history_compare.diff(history, current, previous)))
    except ValueError as exc:
        raise HTTPException(404, str(exc))


@app.get("/api/history/streaks")
def api_history_streaks(screen: str | None = None, lookback: int = 20,
                        ctx: ProfileContext = Depends(current_context)) -> JSONResponse:
    return JSONResponse(_jsonable(
        history_compare.streaks(_history(ctx), screen=screen, lookback=lookback)))


@app.get("/api/history/regime")
def api_history_regime(limit: int = 120, screen: str | None = None,
                       ctx: ProfileContext = Depends(current_context)) -> JSONResponse:
    return JSONResponse(_jsonable(
        history_compare.regime_series(_history(ctx), limit=limit, screen=screen)))


@app.get("/api/history/performance")
def api_history_performance(horizon: int = 20, screen: str | None = None,
                            since: str | None = None,
                            ctx: ProfileContext = Depends(current_context)
                            ) -> JSONResponse:
    history = _history(ctx)
    out = history_analytics.analyse(history, horizon=horizon, screen=screen,
                                    since=since)
    out["horizons"] = history_service.settings(ctx.config)["horizons"]
    out["best"] = history_analytics.leaderboard(history, horizon=horizon,
                                                screen=screen, since=since)
    out["worst"] = history_analytics.leaderboard(history, horizon=horizon,
                                                 screen=screen, since=since,
                                                 worst=True)
    return JSONResponse(_jsonable(out))


@app.get("/api/history/symbol/{symbol}")
def api_history_symbol(symbol: str,
                       ctx: ProfileContext = Depends(current_context)) -> JSONResponse:
    """Every time this symbol has been named, and what followed each time."""
    setups = _history(ctx).setups(symbol=symbol.upper(), with_marks=True,
                                  limit=500)
    return JSONResponse(_jsonable({"symbol": symbol.upper(),
                                   "setups": [s.to_dict() for s in setups]}))


# ---------------------------------------------------------------------------
# Journal
# ---------------------------------------------------------------------------

def _journal(ctx: ProfileContext) -> Journal:
    return Journal(ctx.journal_path)


@app.get("/api/journal/trades")
def api_trades(status: str = "all", symbol: str | None = None,
               ctx: ProfileContext = Depends(current_context)) -> dict:
    trades = _journal(ctx).list(status=status, symbol=symbol)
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
def api_add_trade(body: TradeIn, user: User = Depends(current_user),
                  ctx: ProfileContext = Depends(current_context)) -> dict:
    jr = _journal(ctx)
    row = result = None
    if body.scan_id:
        with _lock:
            s = _scans.get(body.scan_id)
            if s and s.get("user_id") == user.id:
                result = s.get("result")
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
        trade = Trade(symbol=body.symbol.upper(), setup=body.setup.upper(),
                      entry_date=body.entry_date or date.today().isoformat(),
                      entry_price=body.entry_price, stop_price=body.stop_price,
                      quantity=body.quantity)
    if body.notes:
        trade.notes = body.notes

    try:
        tid = jr.add(trade)
    except JournalError as exc:
        raise HTTPException(400, str(exc))
    return {"id": tid, "trade": jr.get(tid).to_dict(),
            "captured_from_scan": row is not None}


@app.post("/api/journal/trades/{trade_id}/close")
def api_close_trade(trade_id: int, body: CloseIn,
                    ctx: ProfileContext = Depends(current_context)) -> dict:
    try:
        t = _journal(ctx).close(trade_id, exit_price=body.exit_price,
                                exit_date=body.exit_date,
                                exit_reason=body.exit_reason, notes=body.notes)
    except JournalError as exc:
        raise HTTPException(400, str(exc))
    return t.to_dict()


@app.delete("/api/journal/trades/{trade_id}")
def api_delete_trade(trade_id: int,
                     ctx: ProfileContext = Depends(current_context)) -> dict:
    if not _journal(ctx).delete(trade_id):
        raise HTTPException(404, f"no trade with id {trade_id}")
    return {"deleted": trade_id}


@app.get("/api/journal/stats")
def api_journal_stats(ctx: ProfileContext = Depends(current_context)) -> dict:
    return analyse(_journal(ctx))


# ---------------------------------------------------------------------------
# IPO Tracker
#
# The scan runs on a worker thread like the swing scan, and for the same
# reason: two hundred symbols plus seventy daily NSE files is not a request to
# hold open. Results are kept per user under their own id space.
# ---------------------------------------------------------------------------

def _run_ipo_scan(scan_id: str, no_cache: bool, ctx: ProfileContext) -> None:
    def progress(stage: str, done: int = 0, total: int = 0,
                 funnel: dict | None = None) -> None:
        with _lock:
            s = _ipo_scans.get(scan_id)
            if s:
                s.update(stage=stage, done=done, total=total)
                if funnel:
                    s["funnel"] = funnel

    try:
        result = IPOScanner(ctx.config).scan(ctx=ctx, use_cache=not no_cache,
                                             progress=progress)
        with _lock:
            _ipo_scans[scan_id].update(
                status="done", stage="Done", result=result.to_dict(),
                finished=datetime.now().isoformat(timespec="seconds"))
    except Exception as exc:
        log.exception("IPO scan failed")
        with _lock:
            _ipo_scans[scan_id].update(status="error", stage="Failed",
                                       error=str(exc),
                                       trace=traceback.format_exc())


def _owned_ipo_scan(scan_id: str, user: User) -> dict:
    with _lock:
        s = _ipo_scans.get(scan_id)
    if s is None or s.get("user_id") != user.id:
        raise HTTPException(404, "No such scan")
    return s


@app.post("/api/ipo/scan")
def api_ipo_scan(body: IPOScanIn, user: User = Depends(current_user),
                 ctx: ProfileContext = Depends(current_context)) -> dict:
    scan_id = uuid.uuid4().hex[:12]
    with _lock:
        _ipo_scans[scan_id] = {
            "id": scan_id, "user_id": user.id, "profile_id": ctx.profile_id,
            "status": "running", "stage": "Starting", "done": 0, "total": 0,
            "funnel": {},
            "started": datetime.now().isoformat(timespec="seconds"),
        }
    threading.Thread(target=_run_ipo_scan, daemon=True,
                     args=(scan_id, body.no_cache, ctx)).start()
    return {"scan_id": scan_id}


@app.get("/api/ipo/scan/{scan_id}")
def api_ipo_scan_status(scan_id: str, user: User = Depends(current_user)) -> dict:
    s = _owned_ipo_scan(scan_id, user)
    return _jsonable({k: v for k, v in s.items()
                      if k not in ("result", "trace", "user_id")})


@app.get("/api/ipo/scan/{scan_id}/result")
def api_ipo_scan_result(scan_id: str,
                        user: User = Depends(current_user)) -> JSONResponse:
    s = _owned_ipo_scan(scan_id, user)
    if s["status"] != "done":
        raise HTTPException(409, f"Scan is {s['status']}")
    return JSONResponse(_jsonable(s["result"]))


def _ipo_facts_payload(store, symbol: str, **extra: Any) -> dict:
    """One shape for every facts response.

    The editor replaces its whole state from whatever a call returns, so a
    response that omitted `form` or `event_types` blanked the entry fields and
    emptied the unlock dropdown — the save appeared to work and the form
    vanished. Every route that can be the source of that state returns the
    same payload.
    """
    sym = symbol.upper()
    return _jsonable({
        **store.load([sym])[sym].to_dict(),
        "form": ipo_facts.entry_form(),
        "event_types": [{"value": t, "label": ipo_facts.EVENT_LABELS[t]}
                        for t in ipo_facts.EVENT_TYPES],
        **extra,
    })


@app.get("/api/ipo/facts/{symbol}")
def api_ipo_facts(symbol: str,
                  ctx: ProfileContext = Depends(current_context)) -> dict:
    return _ipo_facts_payload(ipo_facts.FactsStore(ctx.ipo_facts_path), symbol)


@app.put("/api/ipo/facts/{symbol}")
def api_ipo_save_facts(symbol: str, body: IPOFactsIn,
                       ctx: ProfileContext = Depends(current_context)) -> dict:
    store = ipo_facts.FactsStore(ctx.ipo_facts_path)
    written = ipo_sources.record_manual(store, symbol.upper(), body.values,
                                        as_of=body.as_of)
    return _ipo_facts_payload(store, symbol, written=written)


@app.post("/api/ipo/facts/{symbol}/fetch")
def api_ipo_fetch_facts(symbol: str,
                        ctx: ProfileContext = Depends(current_context)) -> dict:
    """Pull what the public IPO sites state. Never overwrites manual entry."""
    store = ipo_facts.FactsStore(ctx.ipo_facts_path)
    sym = symbol.upper()
    listing = next((l for l in NSEArchive(ctx.config).listings()
                    if l.symbol == sym), None)
    res = ipo_sources.refresh(store, sym, listing.name if listing else sym,
                              ctx.config)
    return _ipo_facts_payload(store, sym, found=res.found, errors=res.errors,
                              source=res.source)


@app.post("/api/ipo/unlocks/{symbol}")
def api_ipo_add_unlock(symbol: str, body: IPOUnlockIn,
                       ctx: ProfileContext = Depends(current_context)) -> dict:
    store = ipo_facts.FactsStore(ctx.ipo_facts_path)
    try:
        store.put_unlock(ipo_facts.UnlockEvent(
            symbol=symbol.upper(), event_type=body.event_type,
            unlock_date=date.fromisoformat(body.unlock_date),
            released_shares=body.released_shares, pct_of_equity=body.pct_of_equity,
            holder_count=body.holder_count, source=body.source, computed=False))
    except (ipo_facts.FactsError, ValueError) as exc:
        raise HTTPException(400, str(exc))
    return _ipo_facts_payload(store, symbol)


@app.delete("/api/ipo/unlocks/{event_id}")
def api_ipo_delete_unlock(event_id: int,
                          ctx: ProfileContext = Depends(current_context)) -> dict:
    ipo_facts.FactsStore(ctx.ipo_facts_path).delete_unlock(event_id)
    return {"ok": True}


@app.get("/api/ipo/trades")
def api_ipo_trades(mode: str = "shadow", limit: int = 200,
                   ctx: ProfileContext = Depends(current_context)) -> dict:
    store = IPOModuleStore(ctx.ipo_trades_path)
    return _jsonable({
        "summary": store.summary(mode),
        "trades": [t.to_dict() for t in store.all_trades(limit)],
        "kill_switches": {
            k: v.to_dict() for k, v in ipo_exits.evaluate_kill_switches(
                [t.to_dict() for t in store.closed_trades(mode)],
                ctx.config).items()},
        "benchmark": ipo_exits.benchmark_test(
            [t.to_dict() for t in store.closed_trades(mode)], ctx.config),
    })


# ---------------------------------------------------------------------------
# Module registry — what the shell renders in its navigation.
#
# A new analysis module needs one entry here plus its own view; the shell,
# routing and navigation need no changes.
# ---------------------------------------------------------------------------

MODULES = [
    {"id": "scan", "label": "Swing Scanner", "icon": "scan", "group": "Analyse",
     "description": "Run the five-layer swing framework over a screen"},
    {"id": "journal", "label": "Journal", "icon": "book", "group": "Analyse",
     "description": "Record trades and measure what actually worked"},
    {"id": "positions", "label": "Positions", "icon": "layers", "group": "Analyse",
     "description": "The open book Layer 5 enforces against"},
    {"id": "history", "label": "History", "icon": "clock", "group": "Analyse",
     "description": "Every past scan, what changed, and how the picks did"},
    {"id": "watchlist", "label": "Watchlist", "icon": "bell", "group": "Analyse",
     "description": "Names one check away, and what the last check turned up"},
    {"id": "screens", "label": "Screens", "icon": "filter", "group": "Configure",
     "description": "Define the universes you scan"},
    {"id": "settings", "label": "Settings", "icon": "sliders", "group": "Configure",
     "description": "Thresholds, ranking and account, per profile"},
    {"id": "learn", "label": "Learn", "icon": "book", "group": "Understand",
     "description": "What every term means, and how the rules fit together"},
]

if (base_config().get("ipo", {}) or {}).get("enabled", False):
    MODULES.insert(1, {
        "id": "ipo", "label": "IPO Tracker", "icon": "sparkle",
        "group": "Analyse",
        "description": "Listings under 200 sessions old, on their own rules",
    })

PLANNED_MODULES: list[dict] = []


# ---------------------------------------------------------------------------
# Static frontend
# ---------------------------------------------------------------------------

if (STATIC_DIR / "assets").exists():
    app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"),
              name="assets")


@app.get("/{path:path}")
def spa(path: str) -> Response:
    """Serve the built single-page app, letting it own client-side routing."""
    index = STATIC_DIR / "index.html"
    if not index.exists():
        return HTMLResponse(
            "<h1>Frontend not built</h1><p>Run "
            "<code>npm --prefix frontend install &amp;&amp; "
            "npm --prefix frontend run build</code>, then reload.</p>",
            status_code=503)
    # A real file (favicon, manifest) wins; anything else is a client route.
    candidate = (STATIC_DIR / path).resolve()
    if path and str(candidate).startswith(str(STATIC_DIR.resolve())) \
            and candidate.is_file():
        return FileResponse(candidate)
    return FileResponse(index)
