"""Candles, indicators and an honest backtest.

Data comes from Yahoo's public chart endpoint, which needs no key and worked
from this host when the obvious alternatives did not: Binance answers 451 from
here (geo-restricted) and Stooq serves a JavaScript challenge instead of a CSV.
Candles are cached in the workspace so a chart or a backtest does not re-fetch
the same two years of daily bars on every question.

Nothing here predicts anything. A backtest says what a rule set would have done
on past data with the spread charged on every trade; it says nothing about the
next candle, and the report is worded so nobody can mistake the two.
"""

from __future__ import annotations

import json
import math
import time
from pathlib import Path

import requests

CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
UA = "Mozilla/5.0 (compatible; Sanad/1.0)"
TIMEOUT = 25
CACHE_SECONDS = 900


class MarketError(Exception):
    pass


def _cache_path(root: Path, symbol: str, interval: str, span: str) -> Path:
    safe = "".join(ch for ch in symbol if ch.isalnum() or ch in "-_=.")[:24] or "symbol"
    return root / f"candles_{safe}_{interval}_{span}.json"


def fetch_candles(
    root: Path,
    symbol: str,
    interval: str = "1d",
    span: str = "2y",
    max_age: int = CACHE_SECONDS,
) -> list[dict]:
    """Candles as [{t, o, h, l, c, v}], cached on disk."""
    cache = _cache_path(root, symbol, interval, span)
    if cache.is_file() and time.time() - cache.stat().st_mtime < max_age:
        try:
            return json.loads(cache.read_text(encoding="utf-8"))
        except Exception:
            pass
    try:
        reply = requests.get(
            CHART_URL.format(symbol=symbol),
            params={"range": span, "interval": interval},
            headers={"User-Agent": UA},
            timeout=TIMEOUT,
        )
    except requests.RequestException as exc:
        raise MarketError(f"network error: {type(exc).__name__}") from exc
    if reply.status_code == 429:
        raise MarketError("the data source is rate limiting (429); try again later")
    if reply.status_code >= 400:
        raise MarketError(f"the data source returned {reply.status_code} for {symbol}")
    try:
        result = reply.json()["chart"]["result"][0]
        stamps = result["timestamp"]
        quote = result["indicators"]["quote"][0]
    except Exception as exc:
        raise MarketError(f"unexpected data for {symbol}") from exc
    candles = []
    for i, stamp in enumerate(stamps):
        close = quote["close"][i]
        if close is None:
            continue
        candles.append(
            {
                "t": int(stamp),
                "o": quote["open"][i] or close,
                "h": quote["high"][i] or close,
                "l": quote["low"][i] or close,
                "c": float(close),
                "v": quote["volume"][i] or 0,
            }
        )
    if not candles:
        raise MarketError(f"no candles came back for {symbol}")
    cache.write_text(json.dumps(candles), encoding="utf-8")
    return candles


def sma(values, period):
    out = []
    running = 0.0
    for i, value in enumerate(values):
        running += value
        if i >= period:
            running -= values[i - period]
        out.append(running / period if i >= period - 1 else None)
    return out


def ema(values, period):
    out = []
    multiplier = 2 / (period + 1)
    previous = None
    for i, value in enumerate(values):
        if i < period - 1:
            out.append(None)
            continue
        if previous is None:
            previous = sum(values[i - period + 1 : i + 1]) / period
        else:
            previous = (value - previous) * multiplier + previous
        out.append(previous)
    return out


def rsi(values, period=14):
    out = [None] * len(values)
    if len(values) <= period:
        return out
    gains = losses = 0.0
    for i in range(1, period + 1):
        change = values[i] - values[i - 1]
        gains += max(change, 0.0)
        losses += max(-change, 0.0)
    avg_gain, avg_loss = gains / period, losses / period
    out[period] = 100.0 if avg_loss == 0 else 100 - 100 / (1 + avg_gain / avg_loss)
    for i in range(period + 1, len(values)):
        change = values[i] - values[i - 1]
        avg_gain = (avg_gain * (period - 1) + max(change, 0.0)) / period
        avg_loss = (avg_loss * (period - 1) + max(-change, 0.0)) / period
        out[i] = 100.0 if avg_loss == 0 else 100 - 100 / (1 + avg_gain / avg_loss)
    return out


def macd(values, fast=12, slow=26, signal=9):
    fast_line = ema(values, fast)
    slow_line = ema(values, slow)
    line = [
        (f - s) if (f is not None and s is not None) else None
        for f, s in zip(fast_line, slow_line)
    ]
    known = [v for v in line if v is not None]
    signal_line = [None] * len(line)
    if known:
        computed = ema(known, signal)
        offset = len(line) - len(known)
        for i, value in enumerate(computed):
            signal_line[offset + i] = value
    histogram = [
        (a - b) if (a is not None and b is not None) else None
        for a, b in zip(line, signal_line)
    ]
    return line, signal_line, histogram


def bollinger(values, period=20, width=2.0):
    middle = sma(values, period)
    upper, lower = [], []
    for i in range(len(values)):
        if middle[i] is None:
            upper.append(None)
            lower.append(None)
            continue
        window = values[i - period + 1 : i + 1]
        mean = middle[i]
        variance = sum((v - mean) ** 2 for v in window) / period
        deviation = math.sqrt(variance)
        upper.append(mean + width * deviation)
        lower.append(mean - width * deviation)
    return upper, middle, lower


def atr(candles, period=14):
    ranges = []
    for i, candle in enumerate(candles):
        if i == 0:
            ranges.append(candle["h"] - candle["l"])
        else:
            previous = candles[i - 1]["c"]
            ranges.append(
                max(
                    candle["h"] - candle["l"],
                    abs(candle["h"] - previous),
                    abs(candle["l"] - previous),
                )
            )
    return sma(ranges, period)


# ------------------------------------------------------------------ analysis
def support_resistance(candles, lookback=5, tolerance=0.004):
    """Swing highs and lows, clustered into levels, strongest first."""
    levels = []
    for i in range(lookback, len(candles) - lookback):
        window = candles[i - lookback : i + lookback + 1]
        high = candles[i]["h"]
        low = candles[i]["l"]
        if high >= max(c["h"] for c in window):
            levels.append(high)
        if low <= min(c["l"] for c in window):
            levels.append(low)
    clusters = []
    for level in sorted(levels):
        if clusters and abs(level - clusters[-1][-1]) / level <= tolerance:
            clusters[-1].append(level)
        else:
            clusters.append([level])
    scored = sorted(((sum(c) / len(c), len(c)) for c in clusters), key=lambda pair: -pair[1])
    return scored[:6]


def patterns(candles, limit=5):
    """A few candle shapes, described plainly, newest first."""
    found = []
    for i in range(len(candles) - 1, max(1, len(candles) - 40), -1):
        candle = candles[i]
        previous = candles[i - 1]
        body = abs(candle["c"] - candle["o"])
        span = max(candle["h"] - candle["l"], 1e-9)
        upper = candle["h"] - max(candle["c"], candle["o"])
        lower = min(candle["c"], candle["o"]) - candle["l"]
        if body / span < 0.1:
            found.append(("doji", candle["t"], "small body, indecision"))
        elif lower > 2 * body and upper < body:
            found.append(("hammer", candle["t"], "long lower wick, buyers defended"))
        elif upper > 2 * body and lower < body:
            found.append(("shooting star", candle["t"], "long upper wick, sellers capped"))
        elif (
            candle["c"] > candle["o"]
            and previous["c"] < previous["o"]
            and candle["c"] > previous["o"]
        ):
            found.append(("bullish engulfing", candle["t"], "green body swallowed the red one"))
        elif (
            candle["c"] < candle["o"]
            and previous["c"] > previous["o"]
            and candle["c"] < previous["o"]
        ):
            found.append(("bearish engulfing", candle["t"], "red body swallowed the green one"))
        if len(found) >= limit:
            break
    return found


def backtest(candles, rule="rsi", spread=0.0002):
    """What a rule would have done, with the spread charged on every trade.

    Long only, one position at a time, entered at the close of the signal candle
    and exited at the close of the exit signal. The spread is charged on entry
    and on exit, so a rule that only looks good because it ignores costs shows
    it here.
    """
    closes = [c["c"] for c in candles]
    if len(closes) < 60:
        raise MarketError("not enough candles to backtest (need 60+)")
    if rule == "rsi":
        indicator = rsi(closes, 14)
        buy_signal = lambda i: indicator[i] is not None and indicator[i] < 30
        sell_signal = lambda i: indicator[i] is not None and indicator[i] > 70
    elif rule == "sma":
        fast = sma(closes, 20)
        slow = sma(closes, 50)
        buy_signal = lambda i: (
            fast[i] is not None
            and slow[i] is not None
            and fast[i] > slow[i]
            and fast[i - 1] is not None
            and slow[i - 1] is not None
            and fast[i - 1] <= slow[i - 1]
        )
        sell_signal = lambda i: (
            fast[i] is not None
            and slow[i] is not None
            and fast[i] < slow[i]
            and fast[i - 1] is not None
            and slow[i - 1] is not None
            and fast[i - 1] >= slow[i - 1]
        )
    else:
        raise MarketError(f"unknown rule {rule!r}; use 'rsi' or 'sma'")

    trades = []
    entry = None
    equity = 1.0
    peak = 1.0
    worst = 0.0
    for i in range(1, len(closes)):
        if entry is None and buy_signal(i):
            entry = closes[i] * (1 + spread)
        elif entry is not None and sell_signal(i):
            exit_price = closes[i] * (1 - spread)
            change = exit_price / entry - 1
            equity *= 1 + change
            trades.append(change)
            entry = None
            peak = max(peak, equity)
            worst = min(worst, equity / peak - 1)
    if entry is not None:
        exit_price = closes[-1] * (1 - spread)
        change = exit_price / entry - 1
        equity *= 1 + change
        trades.append(change)
        peak = max(peak, equity)
        worst = min(worst, equity / peak - 1)

    wins = [t for t in trades if t > 0]
    losses = [t for t in trades if t <= 0]
    gross_win = sum(wins)
    gross_loss = abs(sum(losses))
    return {
        "rule": rule,
        "candles": len(candles),
        "trades": len(trades),
        "win_rate": round(100 * len(wins) / len(trades), 1) if trades else 0.0,
        "max_drawdown": round(100 * worst, 2),
        "profit_factor": round(gross_win / gross_loss, 2) if gross_loss else None,
        "total_return": round(100 * (equity - 1), 2),
        "spread_charged": spread,
    }


def render_chart(root: Path, candles, title: str, path: str = "chart.png") -> Path:
    """Price, two moving averages and RSI, drawn to a PNG."""
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError as exc:
        raise MarketError("charts need matplotlib, which is not installed here") from exc

    closes = [c["c"] for c in candles]
    fast = sma(closes, 20)
    slow = sma(closes, 50)
    strength = rsi(closes, 14)
    target = root / (path if str(path).lower().endswith(".png") else f"{path}.png")

    figure, (top, bottom) = plt.subplots(
        2, 1, figsize=(10, 6), sharex=True, gridspec_kw={"height_ratios": [3, 1]}
    )
    figure.patch.set_facecolor("#0b0f14")
    for axis in (top, bottom):
        axis.set_facecolor("#0b0f14")
        axis.tick_params(colors="#94a3b8")
        for spine in axis.spines.values():
            spine.set_color("#1f2937")
    index = list(range(len(closes)))
    top.plot(index, closes, color="#60a5fa", linewidth=1.4, label="close")
    top.plot(index, fast, color="#f59e0b", linewidth=0.9, label="SMA20")
    top.plot(index, slow, color="#a78bfa", linewidth=0.9, label="SMA50")
    top.set_title(title, color="#e2e8f0")
    legend = top.legend(loc="upper left", facecolor="#0b0f14", edgecolor="#1f2937")
    for text in legend.get_texts():
        text.set_color("#e2e8f0")
    bottom.plot(index, strength, color="#34d399", linewidth=1.0)
    bottom.axhline(70, color="#ef4444", linewidth=0.6, linestyle="--")
    bottom.axhline(30, color="#22c55e", linewidth=0.6, linestyle="--")
    bottom.set_ylim(0, 100)
    bottom.set_ylabel("RSI", color="#94a3b8")
    figure.tight_layout()
    figure.savefig(target, facecolor="#0b0f14", dpi=110)
    plt.close(figure)
    return target

def add_market_tools(tools, workspace) -> None:
    """Register the market tools on a Tools registry."""
    from .tools import Tool, _obj

    root = workspace.root

    def candles(symbol, interval="1d", span="2y"):
        rows = fetch_candles(root, symbol, interval, span)
        last = rows[-1]
        return (
            f"{symbol}: {len(rows)} candles, {interval}, {span}\n"
            f"last close {last['c']:.5f} (high {last['h']:.5f}, low {last['l']:.5f})"
        )

    def analyse(symbol, interval="1d", span="2y"):
        rows = fetch_candles(root, symbol, interval, span)
        closes = [c["c"] for c in rows]
        strength = rsi(closes, 14)[-1]
        fast = sma(closes, 20)[-1]
        slow = sma(closes, 50)[-1]
        upper, middle, lower = bollinger(closes, 20, 2.0)
        line, signal_line, hist = macd(closes)
        width = atr(rows, 14)[-1]
        levels = support_resistance(rows)
        shapes = patterns(rows, 3)
        lines = [
            f"{symbol} {interval} ({len(rows)} candles)",
            f"close {closes[-1]:.5f}",
            f"RSI14 {strength:.1f}" if strength is not None else "RSI14 n/a",
            f"SMA20 {fast:.5f} / SMA50 {slow:.5f}" if fast and slow else "SMAs n/a",
            f"Bollinger {lower[-1]:.5f} - {upper[-1]:.5f}" if lower[-1] else "Bollinger n/a",
            f"MACD {line[-1]:.5f} signal {signal_line[-1]:.5f} hist {hist[-1]:.5f}"
            if line[-1] is not None and signal_line[-1] is not None
            else "MACD n/a",
            f"ATR14 {width:.5f}" if width else "ATR n/a",
        ]
        if levels:
            lines.append(
                "levels: " + ", ".join(f"{level:.5f} ({hits}x)" for level, hits in levels[:4])
            )
        if shapes:
            lines.append("shapes: " + ", ".join(f"{name}" for name, _when, _why in shapes))
        lines.append("These are descriptions of past candles, not a forecast.")
        return "\n".join(lines)

    def chart(symbol, interval="1d", span="2y", path=""):
        rows = fetch_candles(root, symbol, interval, span)
        name = path or f"{symbol.replace('=', '_')}_chart.png"
        target = render_chart(root, rows, f"{symbol} {interval}", name)
        return f"wrote {target.name} ({target.stat().st_size} bytes) - send it with send_file"

    def run_backtest(symbol, rule="rsi", spread=0.0002, interval="1d", span="2y"):
        rows = fetch_candles(root, symbol, interval, span)
        result = backtest(rows, rule, spread)
        return (
            f"{symbol} {rule} over {result['candles']} candles\n"
            f"trades {result['trades']}, win rate {result['win_rate']}%, "
            f"max drawdown {result['max_drawdown']}%, "
            f"profit factor {result['profit_factor']}, "
            f"total {result['total_return']}% after {result['spread_charged']} spread per side\n"
            "A backtest is a test on past data with costs charged; it is not a "
            "prediction and not a promise of profit."
        )

    tools.add(Tool(
        "market_candles",
        "Fetch cached OHLC candles for a symbol (forex like EURUSD=X, crypto like "
        "BTC-USD, or a ticker) and report the last close.",
        _obj({
            "symbol": {"type": "string", "description": "e.g. EURUSD=X or BTC-USD"},
            "interval": {"type": "string", "description": "1d, 1h, 15m (default 1d)"},
            "span": {"type": "string", "description": "1mo, 6mo, 1y, 2y (default 2y)"},
        }, ["symbol"]),
        candles,
    ))
    tools.add(Tool(
        "market_analyse",
        "Indicators for a symbol: RSI, MACD, moving averages, Bollinger, ATR, "
        "support/resistance and recent candle shapes.",
        _obj({
            "symbol": {"type": "string", "description": "e.g. EURUSD=X"},
            "interval": {"type": "string", "description": "1d, 1h, 15m"},
            "span": {"type": "string", "description": "1mo, 6mo, 1y, 2y"},
        }, ["symbol"]),
        analyse,
    ))
    tools.add(Tool(
        "market_chart",
        "Draw a price chart with moving averages and RSI as a PNG in the workspace, "
        "ready for send_file.",
        _obj({
            "symbol": {"type": "string", "description": "e.g. EURUSD=X"},
            "interval": {"type": "string", "description": "1d, 1h, 15m"},
            "span": {"type": "string", "description": "1mo, 6mo, 1y, 2y"},
            "path": {"type": "string", "description": "Output PNG name"},
        }, ["symbol"]),
        chart,
    ))
    tools.add(Tool(
        "market_backtest",
        "Backtest a rule (rsi or sma) over cached candles with the spread charged "
        "per side. Reports trades, win rate, max drawdown, profit factor.",
        _obj({
            "symbol": {"type": "string", "description": "e.g. EURUSD=X"},
            "rule": {"type": "string", "description": "rsi or sma"},
            "spread": {"type": "number", "description": "Per-side cost, e.g. 0.0002"},
            "interval": {"type": "string", "description": "1d, 1h"},
            "span": {"type": "string", "description": "1y, 2y"},
        }, ["symbol"]),
        run_backtest,
    ))
