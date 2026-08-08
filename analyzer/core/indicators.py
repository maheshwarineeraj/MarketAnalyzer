"""Technical indicators.

Written directly against pandas rather than pulling in a TA library, because
the exact smoothing method changes the numbers: RSI, ATR and ADX are all
defined with Wilder's smoothing (an EMA with alpha = 1/period), and libraries
that substitute a simple moving average produce values that disagree with
every charting platform the framework's thresholds were calibrated on.

Every function returns a Series aligned to the input index, with NaN during
the warm-up period rather than a partially-converged value.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd


def sma(series: pd.Series, period: int) -> pd.Series:
    return series.rolling(window=period, min_periods=period).mean()


def ema(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(span=period, adjust=False, min_periods=period).mean()


def wilder(series: pd.Series, period: int) -> pd.Series:
    """Wilder's smoothing: an EMA with alpha = 1/period."""
    return series.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    """Relative Strength Index, Wilder-smoothed."""
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = wilder(gain, period)
    avg_loss = wilder(loss, period)
    rs = avg_gain / avg_loss
    out = 100.0 - (100.0 / (1.0 + rs))
    # A stretch with no down closes gives avg_loss == 0 -> RS is infinite and
    # RSI is exactly 100, which the division above renders as NaN.
    out = out.where(avg_loss != 0, 100.0)
    out = out.where(~((avg_loss == 0) & (avg_gain == 0)), 50.0)
    return out


def true_range(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    prev_close = close.shift(1)
    return pd.concat([
        high - low,
        (high - prev_close).abs(),
        (low - prev_close).abs(),
    ], axis=1).max(axis=1)


def atr(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14) -> pd.Series:
    """Average True Range, Wilder-smoothed."""
    return wilder(true_range(high, low, close), period)


def adx(high: pd.Series, low: pd.Series, close: pd.Series,
        period: int = 14) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Wilder's ADX with the directional indicators.

    Returns (adx, plus_di, minus_di).
    """
    up_move = high.diff()
    down_move = -low.diff()

    # Only the larger of the two moves counts, and only when positive.
    plus_dm = pd.Series(
        np.where((up_move > down_move) & (up_move > 0), up_move, 0.0),
        index=high.index)
    minus_dm = pd.Series(
        np.where((down_move > up_move) & (down_move > 0), down_move, 0.0),
        index=high.index)

    atr_ = wilder(true_range(high, low, close), period)
    # Guard against a flat series producing division by zero.
    safe_atr = atr_.replace(0.0, np.nan)

    plus_di = 100.0 * wilder(plus_dm, period) / safe_atr
    minus_di = 100.0 * wilder(minus_dm, period) / safe_atr

    di_sum = (plus_di + minus_di).replace(0.0, np.nan)
    dx = 100.0 * (plus_di - minus_di).abs() / di_sum
    adx_ = wilder(dx, period)
    return adx_, plus_di, minus_di


def macd(close: pd.Series, fast: int = 12, slow: int = 26,
         signal: int = 9) -> tuple[pd.Series, pd.Series, pd.Series]:
    """MACD. Returns (macd_line, signal_line, histogram).

    The MACD line uses standard EMAs seeded from the first bar (min_periods=1)
    so the signal line is not delayed by the full slow-period warm-up, which
    is how charting platforms compute it.
    """
    ema_fast = close.ewm(span=fast, adjust=False).mean()
    ema_slow = close.ewm(span=slow, adjust=False).mean()
    line = ema_fast - ema_slow
    sig = line.ewm(span=signal, adjust=False).mean()
    hist = line - sig
    # Blank the warm-up so early bars are not mistaken for real signals.
    warmup = slow + signal
    line.iloc[:warmup] = np.nan
    sig.iloc[:warmup] = np.nan
    hist.iloc[:warmup] = np.nan
    return line, sig, hist


def swing_low_pivots(low: pd.Series, pivot_bars: int) -> pd.Series:
    """Bars whose low is the lowest of the `pivot_bars` sessions either side.

    A pivot cannot be known on the day it prints — the bars to its right have
    to exist before anything confirms it — so the final `pivot_bars` entries
    are always False. That lag is the reason a trailing stop follows the move
    rather than tracking it.
    """
    window = 2 * pivot_bars + 1
    local_min = low.rolling(window, center=True, min_periods=window).min()
    return low.eq(local_min) & local_min.notna()


def recent_swing_low(low: pd.Series, pivot_bars: int,
                     since: Any = None) -> tuple[float, str] | None:
    """The most recent confirmed swing low, or None if none has formed.

    `since` restricts the answer to pivots printed on or after that date, which
    is what a trailing stop wants: a low from before the entry describes a move
    the position was not in.
    """
    pivots = swing_low_pivots(low, pivot_bars)
    stamps = list(pivots.index[pivots.to_numpy()])
    if since is not None:
        stamps = [t for t in stamps if _as_date(t) >= since]
    if not stamps:
        return None
    last = stamps[-1]
    return float(low.loc[last]), _label(last)


@dataclass
class Snapshot:
    """Every indicator the framework needs, evaluated at the latest bar."""

    symbol: str
    date: pd.Timestamp
    close: float
    prev_close: float

    ema20: float
    sma50: float
    sma200: float

    rsi: float
    rsi_prev: float          # RSI n sessions ago, for "coming down from higher"

    adx: float
    adx_prev: float          # ADX n sessions ago, for trend-strength trajectory
    plus_di: float
    minus_di: float

    macd_line: float
    macd_signal: float
    macd_hist: float
    macd_hist_prev: float

    atr: float
    volume: float
    avg_volume: float
    turnover_cr: float       # median daily turnover over the lookback, ₹ crore

    ret_3m: float | None     # % return over the RS lookback
    bars: int
    is_live_bar: bool = False

    # Return concentration over the RS lookback — see config
    # relative_strength.spike_filter.
    ret_3m_ex_spike: float | None = None   # return excluding the best block
    spike_ret: float | None = None         # the excluded block's own return
    spike_share: float | None = None       # its share of the total move, %
    spike_date: str | None = None          # last session of the block
    spike_vol_ratio: float | None = None   # block volume vs the period average

    @property
    def ema_band_pct(self) -> float:
        """Price distance above the 20 EMA, in percent."""
        return (self.close - self.ema20) / self.ema20 * 100.0

    @property
    def ema_stack_clean(self) -> bool:
        return self.ema20 > self.sma50 > self.sma200

    @property
    def above_200dma(self) -> bool:
        return self.close > self.sma200

    @property
    def volume_above_avg(self) -> bool:
        return self.volume > self.avg_volume

    @property
    def rsi_falling(self) -> bool:
        return self.rsi < self.rsi_prev

    @property
    def macd_hist_expanding(self) -> bool:
        return self.macd_hist > self.macd_hist_prev

    @property
    def adx_rising(self) -> bool:
        return self.adx > self.adx_prev


class InsufficientData(Exception):
    """Raised when a symbol has too little history to evaluate honestly."""


def return_concentration(close: pd.Series, volume: pd.Series, lookback: int,
                         window: int) -> dict[str, Any]:
    """Find the single `window`-session block that drove a period's return.

    Compounds daily returns over the lookback, locates the contiguous block
    with the largest compounded gain, and recomputes the period return with
    that block's sessions dropped. If the remainder is flat or negative, the
    period's outperformance was one event rather than a trend.
    """
    px = close.tail(lookback + 1)
    rets = px.pct_change().dropna()
    if len(rets) < window + 1:
        return {}

    log1p = np.log1p(rets.to_numpy())
    # Compounded return of every contiguous block of `window` sessions.
    csum = np.concatenate([[0.0], np.cumsum(log1p)])
    blocks = csum[window:] - csum[:-window]
    best = int(np.argmax(blocks))

    total = float(np.expm1(log1p.sum())) * 100.0
    spike = float(np.expm1(blocks[best])) * 100.0
    mask = np.ones(len(log1p), dtype=bool)
    mask[best:best + window] = False
    ex = float(np.expm1(log1p[mask].sum())) * 100.0

    vols = volume.tail(lookback)
    avg_vol = float(vols.mean()) if len(vols) else 0.0
    blk_vol = float(vols.iloc[best:best + window].mean()) if avg_vol else 0.0

    return {
        "ret_3m_ex_spike": ex,
        "spike_ret": spike,
        # Share of the total move attributable to the block. Undefined when the
        # period return is ~flat, so it is reported only when meaningful.
        "spike_share": (spike / total * 100.0) if abs(total) > 1e-9 else None,
        "spike_date": _label(rets.index[min(best + window - 1, len(rets) - 1)]),
        "spike_vol_ratio": (blk_vol / avg_vol) if avg_vol else None,
    }


def _label(idx_value: Any) -> str:
    """Readable label for an index entry, whatever the index type."""
    date = getattr(idx_value, "date", None)
    return str(date()) if callable(date) else str(idx_value)


def _as_date(idx_value: Any) -> Any:
    """Calendar date of an index entry, for comparison against a plain date.

    Bar timestamps carry the exchange timezone; an entry date does not. Reducing
    both to a date is the only comparison that cannot be thrown by that.
    """
    date = getattr(idx_value, "date", None)
    return date() if callable(date) else idx_value


def compute(symbol: str, df: pd.DataFrame, cfg: dict,
            is_live_bar: bool = False) -> Snapshot:
    """Reduce a price history to a Snapshot of the latest bar."""
    s, m, v = cfg["structure"], cfg["momentum"], cfg["volume"]
    rs_look = cfg["relative_strength"]["lookback_sessions"]
    liq = cfg["liquidity"]

    # The 200 SMA needs 200 bars; the RS lookback and ADX warm-up need their
    # own. Anything less and the indicators would be undefined or unconverged.
    need = max(s["sma_slow"], rs_look + 1, m["adx_period"] * 3, v["avg_period"])
    if len(df) < need:
        raise InsufficientData(
            f"{symbol}: {len(df)} bars available, need {need} "
            f"(200 DMA and the {rs_look}-session RS lookback)"
        )

    close, high, low, vol = df["close"], df["high"], df["low"], df["volume"]

    ema20 = ema(close, s["ema_fast"])
    sma50 = sma(close, s["sma_mid"])
    sma200 = sma(close, s["sma_slow"])
    rsi_ = rsi(close, m["rsi_period"])
    adx_, pdi, mdi = adx(high, low, close, m["adx_period"])
    line, sig, hist = macd(close, m["macd_fast"], m["macd_slow"], m["macd_signal"])
    atr_ = atr(high, low, close, cfg["portfolio"]["atr_period"])
    avgvol = sma(vol, v["avg_period"])

    rsi_look = int(m.get("rsi_falling_lookback", 3))
    hist_look = int(m.get("macd_hist_expanding_lookback", 1))

    turnover = (close * vol).tail(int(liq.get("turnover_lookback", 20))).median() / 1e7

    past = close.iloc[-(rs_look + 1)]
    ret_3m = (close.iloc[-1] / past - 1.0) * 100.0 if past and past > 0 else None

    spike_cfg = cfg["relative_strength"].get("spike_filter", {}) or {}
    conc: dict[str, Any] = {}
    if spike_cfg.get("action", "off") != "off" and ret_3m is not None:
        conc = return_concentration(
            close, vol, rs_look, int(spike_cfg.get("window_sessions", 5)))

    def val(series: pd.Series, offset: int = 0) -> float:
        x = series.iloc[-1 - offset]
        return float(x) if pd.notna(x) else float("nan")

    return Snapshot(
        symbol=symbol,
        date=df.index[-1],
        close=val(close),
        prev_close=val(close, 1),
        ema20=val(ema20),
        sma50=val(sma50),
        sma200=val(sma200),
        rsi=val(rsi_),
        rsi_prev=val(rsi_, rsi_look),
        adx=val(adx_),
        adx_prev=val(adx_, rsi_look),
        plus_di=val(pdi),
        minus_di=val(mdi),
        macd_line=val(line),
        macd_signal=val(sig),
        macd_hist=val(hist),
        macd_hist_prev=val(hist, hist_look),
        atr=val(atr_),
        volume=val(vol),
        avg_volume=val(avgvol),
        turnover_cr=float(turnover) if pd.notna(turnover) else 0.0,
        ret_3m=ret_3m,
        bars=len(df),
        is_live_bar=is_live_bar,
        **conc,
    )
