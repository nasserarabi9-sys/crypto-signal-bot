#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SMC ELITE SIGNAL BOT
Single-file, signals-only SMC scanner for OKX USDT perpetual swaps.

Required environment variables:
  TELEGRAM_BOT_TOKEN
  TELEGRAM_CHAT_ID

Optional environment variables:
  SCAN_INTERVAL_SECONDS=60
  TOP_SYMBOL_COUNT=100
  MIN_SIGNAL_SCORE=80
  RISK_PERCENT=2
  BACKTEST_ENABLED=true
  BACKTEST_SYMBOL_COUNT=10
  BACKTEST_MONTHS=12
  BACKTEST_ON_START=true
  LOG_LEVEL=INFO

Install:
  pip install requests pandas numpy matplotlib

No exchange credentials are used. The bot never places orders.
No signal history is persisted to disk. Runtime state is memory-only.
"""
from __future__ import annotations

import os
import time
import json
import math
import logging
import traceback
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict, List, Tuple, Any

import requests
import numpy as np
import pandas as pd

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    CHARTS_AVAILABLE = True
except Exception:
    CHARTS_AVAILABLE = False


# =========================
# CONFIGURATION
# =========================
OKX_BASE = "https://www.okx.com"
INST_TYPE = "SWAP"
QUOTE_CCY = "USDT"

TOP_SYMBOL_COUNT = int(os.getenv("TOP_SYMBOL_COUNT", "100"))
SCAN_INTERVAL_SECONDS = int(os.getenv("SCAN_INTERVAL_SECONDS", "60"))
MIN_SIGNAL_SCORE = int(os.getenv("MIN_SIGNAL_SCORE", "80"))
RISK_PERCENT = float(os.getenv("RISK_PERCENT", "2"))
BACKTEST_ENABLED = os.getenv("BACKTEST_ENABLED", "true").lower() == "true"
BACKTEST_ON_START = os.getenv("BACKTEST_ON_START", "true").lower() == "true"
BACKTEST_SYMBOL_COUNT = int(os.getenv("BACKTEST_SYMBOL_COUNT", "10"))
BACKTEST_MONTHS = int(os.getenv("BACKTEST_MONTHS", "12"))
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

# These are strategy design constants, not exchange order settings.
SWING_LOOKBACK = 3
ATR_PERIOD = 14
VOLUME_LOOKBACK = 20
MAX_ENTRY_DISTANCE_ATR = 0.65
MIN_STOP_ATR = 0.15
MAX_STOP_ATR = 3.0
LEVERAGE_REFERENCE_NOTIONAL = 1.0  # only a descriptive estimate; no sizing/execution
LEVERAGE_CAP = None                # user selected no fixed cap; display remains advisory
SIGNAL_ONLY = True

logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s | %(levelname)s | %(message)s",
)
log = logging.getLogger("SMC_ELITE")

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "SMC-ELITE-SIGNAL-BOT/1.0"})
HTTP_TIMEOUT = 20

# Volatile runtime state only. It is intentionally not written to disk.
ACTIVE_SIGNALS: Dict[str, dict] = {}
SENT_KEYS: set[str] = set()
LAST_DAILY_REPORT_DATE: Optional[str] = None
LAST_BACKTEST_REPORT: Optional[dict] = None


# =========================
# DATA ACCESS
# =========================
def okx_get(path: str, params: Optional[dict] = None) -> list:
    url = OKX_BASE + path
    response = SESSION.get(url, params=params or {}, timeout=HTTP_TIMEOUT)
    response.raise_for_status()
    payload = response.json()
    if str(payload.get("code")) != "0":
        raise RuntimeError(f"OKX API error: {payload}")
    return payload.get("data", [])


def get_top_symbols(limit: int = TOP_SYMBOL_COUNT) -> List[str]:
    instruments = okx_get("/api/v5/public/instruments", {"instType": INST_TYPE})
    tickers = okx_get("/api/v5/market/tickers", {"instType": INST_TYPE})
    valid = {
        x["instId"] for x in instruments
        if x.get("state") == "live"
        and x.get("settleCcy") == QUOTE_CCY
        and x.get("instId", "").endswith("-USDT-SWAP")
    }
    ranked = []
    for t in tickers:
        inst = t.get("instId")
        if inst not in valid:
            continue
        try:
            quote_vol = float(t.get("volCcy24h") or 0)
            last = float(t.get("last") or 0)
            if quote_vol > 0 and last > 0:
                ranked.append((quote_vol, inst))
        except (TypeError, ValueError):
            continue
    ranked.sort(reverse=True)
    return [s for _, s in ranked[:limit]]


def get_candles(inst_id: str, bar: str, limit: int = 300,
                after: Optional[str] = None) -> pd.DataFrame:
    params = {"instId": inst_id, "bar": bar, "limit": str(min(limit, 300))}
    if after:
        params["after"] = after
    rows = okx_get("/api/v5/market/candles", params)
    if not rows:
        return pd.DataFrame()
    # OKX: ts,o,h,l,c,vol,volCcy,volCcyQuote,confirm
    data = []
    for r in rows:
        if len(r) < 9 or str(r[8]) != "1":
            continue
        data.append({
            "ts": int(r[0]), "open": float(r[1]), "high": float(r[2]),
            "low": float(r[3]), "close": float(r[4]),
            "volume": float(r[5]), "quote_volume": float(r[7]),
        })
    if not data:
        return pd.DataFrame()
    df = pd.DataFrame(data).drop_duplicates("ts").sort_values("ts")
    df["time"] = pd.to_datetime(df["ts"], unit="ms", utc=True)
    return df.reset_index(drop=True)


def get_history(inst_id: str, bar: str, months: int = 12) -> pd.DataFrame:
    """Paginate OKX history candles. API returns at most 300 rows per call."""
    start_ms = int((datetime.now(timezone.utc) - timedelta(days=30 * months)).timestamp() * 1000)
    cursor = None
    chunks = []
    seen_oldest = None
    for _ in range(160):
        params = {"instId": inst_id, "bar": bar, "limit": "300"}
        if cursor:
            params["after"] = cursor
        rows = okx_get("/api/v5/market/history-candles", params)
        if not rows:
            break
        batch = []
        for r in rows:
            if len(r) < 9 or str(r[8]) != "1":
                continue
            ts = int(r[0])
            if ts < start_ms:
                continue
            batch.append({
                "ts": ts, "open": float(r[1]), "high": float(r[2]),
                "low": float(r[3]), "close": float(r[4]),
                "volume": float(r[5]), "quote_volume": float(r[7]),
            })
        if batch:
            chunks.extend(batch)
        oldest = min(int(r[0]) for r in rows)
        if oldest <= start_ms or oldest == seen_oldest:
            break
        seen_oldest = oldest
        cursor = str(oldest)
        time.sleep(0.12)
    if not chunks:
        return pd.DataFrame()
    df = pd.DataFrame(chunks).drop_duplicates("ts").sort_values("ts")
    df["time"] = pd.to_datetime(df["ts"], unit="ms", utc=True)
    return df.reset_index(drop=True)


# =========================
# INDICATORS AND STRUCTURE
# =========================
def atr(df: pd.DataFrame, period: int = ATR_PERIOD) -> pd.Series:
    prev = df["close"].shift(1)
    tr = pd.concat([
        df["high"] - df["low"],
        (df["high"] - prev).abs(),
        (df["low"] - prev).abs()
    ], axis=1).max(axis=1)
    return tr.rolling(period).mean()


def ema(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(span=period, adjust=False).mean()


def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    x = df.copy()
    x["atr"] = atr(x)
    x["ema20"] = ema(x["close"], 20)
    x["ema50"] = ema(x["close"], 50)
    x["vol_sma"] = x["volume"].rolling(VOLUME_LOOKBACK).mean()
    x["body"] = (x["close"] - x["open"]).abs()
    x["range"] = (x["high"] - x["low"]).replace(0, np.nan)
    x["body_ratio"] = x["body"] / x["range"]
    x["close_pos"] = (x["close"] - x["low"]) / x["range"]
    return x


def swing_points(df: pd.DataFrame, left: int = SWING_LOOKBACK,
                 right: int = SWING_LOOKBACK) -> Tuple[List[Tuple[int, float]], List[Tuple[int, float]]]:
    highs, lows = [], []
    if len(df) < left + right + 5:
        return highs, lows
    for i in range(left, len(df) - right):
        h = float(df["high"].iloc[i])
        l = float(df["low"].iloc[i])
        if h >= float(df["high"].iloc[i-left:i+right+1].max()):
            highs.append((i, h))
        if l <= float(df["low"].iloc[i-left:i+right+1].min()):
            lows.append((i, l))
    return highs, lows


def market_structure(df: pd.DataFrame) -> dict:
    highs, lows = swing_points(df)
    close = float(df["close"].iloc[-1])
    last_high = highs[-1][1] if highs else None
    last_low = lows[-1][1] if lows else None
    prior_high = highs[-2][1] if len(highs) >= 2 else None
    prior_low = lows[-2][1] if len(lows) >= 2 else None

    bias = "NEUTRAL"
    if last_high is not None and last_low is not None and prior_high is not None and prior_low is not None:
        if last_high > prior_high and last_low > prior_low:
            bias = "BULLISH"
        elif last_high < prior_high and last_low < prior_low:
            bias = "BEARISH"

    bos = None
    choch = None
    if last_high is not None and close > last_high:
        bos = "BULLISH"
        if bias == "BEARISH":
            choch = "BULLISH"
    elif last_low is not None and close < last_low:
        bos = "BEARISH"
        if bias == "BULLISH":
            choch = "BEARISH"

    return {
        "bias": bias, "last_swing_high": last_high, "last_swing_low": last_low,
        "prior_swing_high": prior_high, "prior_swing_low": prior_low,
        "bos": bos, "choch": choch, "highs": highs, "lows": lows,
    }


def detect_liquidity_sweep(df: pd.DataFrame, structure: dict) -> Optional[dict]:
    c = df.iloc[-1]
    prev = df.iloc[-2]
    sh, sl = structure["last_swing_high"], structure["last_swing_low"]
    if sl is not None and float(c["low"]) < sl and float(c["close"]) > sl:
        return {"direction": "LONG", "level": sl, "kind": "Sell-side liquidity sweep"}
    if sh is not None and float(c["high"]) > sh and float(c["close"]) < sh:
        return {"direction": "SHORT", "level": sh, "kind": "Buy-side liquidity sweep"}
    # A two-candle rejection is not substituted for a confirmed sweep.
    return None


def find_order_block(df: pd.DataFrame, direction: str, lookback: int = 18) -> Optional[dict]:
    start = max(0, len(df) - lookback - 2)
    recent = df.iloc[start:-1]
    if recent.empty:
        return None
    # OB heuristic: last opposite candle before a strong displacement candle.
    for j in range(len(recent) - 1, -1, -1):
        candle = recent.iloc[j]
        nxt_idx = start + j + 1
        if nxt_idx >= len(df):
            continue
        nxt = df.iloc[nxt_idx]
        rng = max(float(nxt["high"] - nxt["low"]), 1e-12)
        body_ratio = abs(float(nxt["close"] - nxt["open"])) / rng
        if body_ratio < 0.60:
            continue
        if direction == "LONG" and candle["close"] < candle["open"] and nxt["close"] > nxt["high"] * 0.999:
            return {"low": float(candle["low"]), "high": float(candle["high"]), "index": start+j}
        if direction == "SHORT" and candle["close"] > candle["open"] and nxt["close"] < nxt["low"] * 1.001:
            return {"low": float(candle["low"]), "high": float(candle["high"]), "index": start+j}
    return None


def find_fvg(df: pd.DataFrame, direction: str, lookback: int = 20) -> Optional[dict]:
    start = max(2, len(df) - lookback)
    for i in range(len(df) - 1, start - 1, -1):
        a = df.iloc[i - 2]
        c = df.iloc[i]
        if direction == "LONG" and float(c["low"]) > float(a["high"]):
            return {"low": float(a["high"]), "high": float(c["low"]), "index": i}
        if direction == "SHORT" and float(c["high"]) < float(a["low"]):
            return {"low": float(c["high"]), "high": float(a["low"]), "index": i}
    return None


def in_premium_discount(price: float, structure: dict, direction: str) -> bool:
    hi, lo = structure["last_swing_high"], structure["last_swing_low"]
    if hi is None or lo is None or hi <= lo:
        return False
    midpoint = (hi + lo) / 2
    return price <= midpoint if direction == "LONG" else price >= midpoint


def candle_confirmation(df: pd.DataFrame, direction: str) -> Tuple[bool, str]:
    if len(df) < 3:
        return False, ""
    c, p = df.iloc[-1], df.iloc[-2]
    o, h, l, close = map(float, (c["open"], c["high"], c["low"], c["close"]))
    po, ph, pl, pc = map(float, (p["open"], p["high"], p["low"], p["close"]))
    body = abs(close - o)
    lower_wick = min(o, close) - l
    upper_wick = h - max(o, close)
    rng = max(h - l, 1e-12)

    if direction == "LONG":
        engulf = close > o and pc < po and close >= po and o <= pc
        pin = lower_wick >= max(body * 2.0, rng * 0.45) and close > l + rng * 0.60
        if engulf: return True, "Bullish Engulfing"
        if pin: return True, "Bullish Pin Bar"
    else:
        engulf = close < o and pc > po and close <= po and o >= pc
        pin = upper_wick >= max(body * 2.0, rng * 0.45) and close < l + rng * 0.40
        if engulf: return True, "Bearish Engulfing"
        if pin: return True, "Bearish Pin Bar"
    return False, ""


def trend_momentum_filter(df4: pd.DataFrame, df1: pd.DataFrame, direction: str) -> bool:
    a, b = df4.iloc[-1], df1.iloc[-1]
    if direction == "LONG":
        return float(a["ema20"]) > float(a["ema50"]) and float(b["ema20"]) > float(b["ema50"])
    return float(a["ema20"]) < float(a["ema50"]) and float(b["ema20"]) < float(b["ema50"])


def volume_filter(df15: pd.DataFrame) -> bool:
    c = df15.iloc[-1]
    if pd.isna(c["vol_sma"]) or float(c["vol_sma"]) <= 0:
        return False
    return float(c["volume"]) >= float(c["vol_sma"]) * 1.10


# =========================
# SIGNAL ENGINE
# =========================
def make_signal(symbol: str, df4: pd.DataFrame, df1: pd.DataFrame,
                df15: pd.DataFrame) -> Optional[dict]:
    min_rows = 70
    if min(len(df4), len(df1), len(df15)) < min_rows:
        return None
    df4, df1, df15 = map(add_indicators, (df4, df1, df15))
    s4 = market_structure(df4)
    s1 = market_structure(df1)
    s15 = market_structure(df15)
    sweep_long = detect_liquidity_sweep(df15, s15)
    candidates = []

    for direction in ("LONG", "SHORT"):
        sweep_ok = bool(sweep_long and sweep_long["direction"] == direction)
        structure_ok = (s1["bos"] == direction or s1["choch"] == direction or
                        s15["bos"] == direction or s15["choch"] == direction)
        ob = find_order_block(df15, direction)
        fvg = find_fvg(df15, direction)
        price = float(df15["close"].iloc[-1])
        pd_ok = in_premium_discount(price, s15, direction)
        zone = ob or fvg
        zone_ok = False
        if zone:
            zone_ok = float(zone["low"]) <= price <= float(zone["high"]) or (
                abs(price - (float(zone["low"])+float(zone["high"]))/2) <=
                float(df15["atr"].iloc[-1]) * MAX_ENTRY_DISTANCE_ATR
            )
        # The five scored confirmations: sweep, structure, OB, FVG, PD.
        confirmations = {
            "Liquidity Sweep": sweep_ok,
            "BOS / CHoCH": structure_ok,
            "Order Block": ob is not None,
            "Fair Value Gap": fvg is not None,
            "Premium / Discount": pd_ok,
        }
        count = sum(confirmations.values())
        if count < 4:
            continue
        trend_ok = trend_momentum_filter(df4, df1, direction)
        vol_ok = volume_filter(df15)
        candle_ok, candle_name = candle_confirmation(df15, direction)
        if not (trend_ok and vol_ok and candle_ok and zone_ok):
            continue

        current = float(df15["close"].iloc[-1])
        atr_val = float(df15["atr"].iloc[-1])
        if not np.isfinite(atr_val) or atr_val <= 0:
            continue

        # Structural stop: choose the more relevant extreme of sweep and OB.
        refs = []
        if sweep_ok and sweep_long:
            refs.append(float(sweep_long["level"]))
        if ob:
            refs.append(float(ob["low"] if direction == "LONG" else ob["high"]))
        if not refs:
            continue
        buffer = atr_val * 0.12
        stop = (min(refs) - buffer) if direction == "LONG" else (max(refs) + buffer)
        risk_dist = abs(current - stop)
        if risk_dist < atr_val * MIN_STOP_ATR or risk_dist > atr_val * MAX_STOP_ATR:
            continue

        # Liquidity-based targets from confirmed swing points; fallback to R multiples.
        highs, lows = s15["highs"], s15["lows"]
        if direction == "LONG":
            targets = sorted({v for _, v in highs if v > current})
            targets += [current + risk_dist * r for r in (1.5, 2.5, 4.0)]
        else:
            targets = sorted({v for _, v in lows if v < current}, reverse=True)
            targets += [current - risk_dist * r for r in (1.5, 2.5, 4.0)]
        # Select ascending distance targets, require strictly increasing reward.
        chosen = []
        for t in targets:
            if direction == "LONG" and t <= current: continue
            if direction == "SHORT" and t >= current: continue
            if not chosen or (direction == "LONG" and t > chosen[-1]) or (direction == "SHORT" and t < chosen[-1]):
                chosen.append(float(t))
            if len(chosen) == 3: break
        if len(chosen) < 3:
            continue

        # Score: five core confirmations (12 each), trend (10), volume (10),
        # candle confirmation (10), zone reaction/entry proximity (10).
        score = count * 12 + 10 + 10 + 10 + (10 if zone_ok else 0)
        score = min(100, int(score))
        if score < MIN_SIGNAL_SCORE:
            continue

        # Smart hybrid entry: market if still close to the valid zone; otherwise limit at zone midpoint.
        entry_type = "MARKET" if zone_ok and abs(current - ((zone["low"]+zone["high"])/2)) <= atr_val*0.20 else "LIMIT"
        entry = current if entry_type == "MARKET" else (float(zone["low"]) + float(zone["high"])) / 2

        # Advisory leverage estimate only. No account balance or order sizing is known.
        stop_pct = abs(entry - stop) / max(entry, 1e-12) * 100
        leverage = (100.0 / (stop_pct * 1.25)) if stop_pct > 0 else 1.0
        if not np.isfinite(leverage):
            leverage = 1.0

        key = f"{symbol}|{direction}|{int(df15['ts'].iloc[-1])}"
        candidates.append({
            "id": key, "symbol": symbol, "direction": direction,
            "score": score, "entry_type": entry_type, "entry": entry,
            "stop": stop, "targets": chosen, "risk_percent": RISK_PERCENT,
            "leverage": leverage, "confirmations": confirmations,
            "confirm_count": count, "trend_ok": trend_ok, "volume_ok": vol_ok,
            "candle": candle_name, "bias4h": s4["bias"], "structure1h": s1["bias"],
            "sweep": sweep_long, "ob": ob, "fvg": fvg,
            "time": str(df15["time"].iloc[-1]), "atr": atr_val,
        })
    if not candidates:
        return None
    return max(candidates, key=lambda x: x["score"])


# =========================
# FORMATTING, CHARTS, TELEGRAM
# =========================
def fmt_price(v: float) -> str:
    if v >= 1000: return f"{v:,.3f}"
    if v >= 1: return f"{v:.5f}".rstrip("0").rstrip(".")
    return f"{v:.8f}".rstrip("0").rstrip(".")


def format_signal(s: dict) -> str:
    t1, t2, t3 = s["targets"]
    conf = "\n".join(f"{'✅' if ok else '❌'} {name}" for name, ok in s["confirmations"].items())
    return (
        f"🚨 <b>SMC ELITE SIGNAL BOT</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"<b>{s['direction']} | {s['symbol']}</b>\n"
        f"⏱ Timeframes: 4H / 1H / 15M\n"
        f"⭐ Quality Score: <b>{s['score']}/100</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"Entry Type: <b>{s['entry_type']}</b>\n"
        f"Entry: <code>{fmt_price(s['entry'])}</code>\n"
        f"Stop Loss: <code>{fmt_price(s['stop'])}</code>\n"
        f"TP1: <code>{fmt_price(t1)}</code>\n"
        f"TP2: <code>{fmt_price(t2)}</code>\n"
        f"TP3: <code>{fmt_price(t3)}</code>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"Risk reference: {s['risk_percent']:.2f}% (manual position sizing)\n"
        f"Advisory leverage: {s['leverage']:.2f}x (not a safety guarantee)\n"
        f"4H Bias: {s['bias4h']} | 1H Structure: {s['structure1h']}\n"
        f"Entry candle: {s['candle']}\n"
        f"Trend/Momentum: PASS | Volume: PASS\n"
        f"<b>SMC confirmations ({s['confirm_count']}/5):</b>\n{conf}\n"
        f"OB: {fmt_price(s['ob']['low']) if s['ob'] else 'N/A'} - {fmt_price(s['ob']['high']) if s['ob'] else 'N/A'}\n"
        f"FVG: {fmt_price(s['fvg']['low']) if s['fvg'] else 'N/A'} - {fmt_price(s['fvg']['high']) if s['fvg'] else 'N/A'}\n"
        f"UTC: {s['time']}\n"
        f"⚠️ Signals only. No orders are placed."
    )


def create_chart(s: dict, df: pd.DataFrame) -> Optional[str]:
    if not CHARTS_AVAILABLE:
        return None
    path = f"/tmp/smc_{abs(hash(s['id']))}.png"
    view = df.tail(80).copy().reset_index(drop=True)
    fig, ax = plt.subplots(figsize=(12, 6))
    for i, row in view.iterrows():
        up = row["close"] >= row["open"]
        color = "#16a34a" if up else "#dc2626"
        ax.vlines(i, row["low"], row["high"], color=color, linewidth=1)
        bottom = min(row["open"], row["close"])
        height = max(abs(row["close"] - row["open"]), 1e-12)
        ax.add_patch(plt.Rectangle((i-0.3, bottom), 0.6, height, color=color, alpha=0.8))
    ax.axhline(s["entry"], linestyle="--", linewidth=1.2, label="Entry")
    ax.axhline(s["stop"], linestyle="--", linewidth=1.2, label="Stop")
    for i, tp in enumerate(s["targets"], 1):
        ax.axhline(tp, linestyle=":", linewidth=1, label=f"TP{i}")
    if s.get("ob"):
        ax.axhspan(s["ob"]["low"], s["ob"]["high"], alpha=0.12, label="Order Block")
    if s.get("fvg"):
        ax.axhspan(s["fvg"]["low"], s["fvg"]["high"], alpha=0.10, label="FVG")
    ax.set_title(f"{s['symbol']} | {s['direction']} | SMC {s['score']}/100")
    ax.set_xlabel("15M candles (latest on right)")
    ax.set_ylabel("Price")
    ax.grid(alpha=0.2)
    ax.legend(loc="best", fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return path


def telegram_send(text: str, photo_path: Optional[str] = None) -> bool:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        log.warning("Telegram not configured; signal remains available in FadeHost logs.")
        return False
    base = f"https://api.telegram.org/bot{token}"
    try:
        if photo_path and os.path.exists(photo_path):
            with open(photo_path, "rb") as f:
                r = SESSION.post(base + "/sendPhoto",
                                 data={"chat_id": chat_id, "caption": text[:1024],
                                       "parse_mode": "HTML"},
                                 files={"photo": f}, timeout=30)
        else:
            r = SESSION.post(base + "/sendMessage",
                             json={"chat_id": chat_id, "text": text,
                                   "parse_mode": "HTML", "disable_web_page_preview": True},
                             timeout=30)
        r.raise_for_status()
        result = r.json()
        if not result.get("ok"):
            log.error("Telegram API rejected message: %s", result)
            return False
        return True
    except Exception as exc:
        log.error("Telegram send failed: %s", exc)
        return False


# =========================
# SIGNAL LIFECYCLE (MEMORY ONLY)
# =========================
def signal_is_invalidated(s: dict, current_price: float) -> bool:
    if s["direction"] == "LONG":
        return current_price <= s["stop"] or current_price >= s["targets"][2]
    return current_price >= s["stop"] or current_price <= s["targets"][2]


def scan_one(symbol: str) -> Optional[dict]:
    d4 = get_candles(symbol, "4H", 220)
    d1 = get_candles(symbol, "1H", 260)
    d15 = get_candles(symbol, "15m", 300)
    if min(len(d4), len(d1), len(d15)) < 70:
        return None
    return make_signal(symbol, d4, d1, d15)


def scan_market() -> None:
    try:
        symbols = get_top_symbols(TOP_SYMBOL_COUNT)
        log.info("Market scan started | symbols=%d", len(symbols))
    except Exception as exc:
        log.error("Could not load OKX universe: %s", exc)
        return

    found = 0
    for idx, symbol in enumerate(symbols, 1):
        try:
            d15 = get_candles(symbol, "15m", 300)
            d1 = get_candles(symbol, "1H", 260)
            d4 = get_candles(symbol, "4H", 220)
            signal = make_signal(symbol, d4, d1, d15)
            if not signal:
                continue

            # Opposite direction invalidates the previous active signal for this symbol.
            old = ACTIVE_SIGNALS.get(symbol)
            if old and old["direction"] != signal["direction"]:
                log.info("Previous %s signal invalidated by opposite structure: %s",
                         old["direction"], symbol)
                ACTIVE_SIGNALS.pop(symbol, None)

            if signal["id"] in SENT_KEYS:
                continue

            ACTIVE_SIGNALS[symbol] = signal
            message = format_signal(signal)
            chart = create_chart(signal, d15)
            log.info("\n%s\n%s\n%s", "=" * 68, message.replace("<b>", "").replace("</b>", "").replace("<code>", "").replace("</code>", ""), "=" * 68)
            telegram_send(message, chart)
            SENT_KEYS.add(signal["id"])
            found += 1
            if chart and os.path.exists(chart):
                try: os.remove(chart)
                except OSError: pass

        except Exception as exc:
            log.warning("Symbol scan failed | %s | %s", symbol, exc)
        if idx % 10 == 0:
            log.info("Scan progress: %d/%d", idx, len(symbols))
        time.sleep(0.08)
    log.info("Market scan finished | new_signals=%d", found)


# =========================
# 12-MONTH HISTORICAL BACKTEST
# =========================
def resample_ohlcv(df15: pd.DataFrame, rule: str) -> pd.DataFrame:
    x = df15.set_index("time")
    out = x.resample(rule, label="right", closed="right").agg({
        "ts": "last", "open": "first", "high": "max", "low": "min",
        "close": "last", "volume": "sum", "quote_volume": "sum"
    }).dropna().reset_index()
    return out


def run_backtest_symbol(symbol: str) -> dict:
    # Historical 15m candles are fetched in pages. This can take time and is rate-limited.
    hist = get_history(symbol, "15m", BACKTEST_MONTHS)
    if len(hist) < 500:
        return {"symbol": symbol, "trades": 0, "wins": 0, "losses": 0, "r_total": 0.0}
    h1 = resample_ohlcv(hist, "1h")
    h4 = resample_ohlcv(hist, "4h")
    # Use only data available at each 15m close. A deliberately simple event-driven
    # walk-forward loop; expensive but avoids look-ahead by slicing all TFs to time.
    trades, wins, losses, r_total = 0, 0, 0, 0.0
    start_i = max(120, int(len(hist) * 0.02))
    for i in range(start_i, len(hist) - 1, 4):  # evaluate every 1 hour to limit runtime
        now = hist["time"].iloc[i]
        d15 = hist.iloc[:i+1].tail(300)
        d1 = h1[h1["time"] <= now].tail(260)
        d4 = h4[h4["time"] <= now].tail(220)
        if min(len(d15), len(d1), len(d4)) < 70:
            continue
        s = make_signal(symbol, d4, d1, d15)
        if not s:
            continue
        # Market/limit entry is approximated at signal close for conservative,
        # reproducible research. Slippage/fees are not modeled in this basic version.
        entry, stop, tps = s["entry"], s["stop"], s["targets"]
        direction = s["direction"]
        risk = abs(entry - stop)
        if risk <= 0:
            continue
        outcome = None
        horizon_end = min(len(hist), i + 97)  # 24h forward window
        for j in range(i+1, horizon_end):
            bar = hist.iloc[j]
            if direction == "LONG":
                hit_sl = float(bar["low"]) <= stop
                hit_tp = float(bar["high"]) >= tps[2]
            else:
                hit_sl = float(bar["high"]) >= stop
                hit_tp = float(bar["low"]) <= tps[2]
            # If SL and TP occur in same candle, count SL first (conservative).
            if hit_sl:
                outcome = -1.0
                break
            if hit_tp:
                outcome = abs(tps[2] - entry) / risk
                break
        if outcome is None:
            continue
        trades += 1
        r_total += outcome
        if outcome > 0: wins += 1
        else: losses += 1
    return {"symbol": symbol, "trades": trades, "wins": wins, "losses": losses,
            "win_rate": (wins / trades * 100 if trades else 0),
            "r_total": r_total, "avg_r": (r_total / trades if trades else 0)}


def run_backtest() -> dict:
    if not BACKTEST_ENABLED:
        return {"enabled": False}
    log.info("12-month backtest starting | symbols=%d | months=%d",
             BACKTEST_SYMBOL_COUNT, BACKTEST_MONTHS)
    try:
        symbols = get_top_symbols(max(BACKTEST_SYMBOL_COUNT, 1))[:BACKTEST_SYMBOL_COUNT]
    except Exception as exc:
        log.error("Backtest universe error: %s", exc)
        return {"error": str(exc)}
    results = []
    for n, symbol in enumerate(symbols, 1):
        try:
            r = run_backtest_symbol(symbol)
            results.append(r)
            log.info("Backtest %d/%d | %s | trades=%s | win_rate=%.1f%% | total_R=%.2f",
                     n, len(symbols), symbol, r.get("trades", 0),
                     r.get("win_rate", 0), r.get("r_total", 0))
        except Exception as exc:
            log.warning("Backtest failed | %s | %s", symbol, exc)
    trades = sum(x.get("trades", 0) for x in results)
    wins = sum(x.get("wins", 0) for x in results)
    losses = sum(x.get("losses", 0) for x in results)
    total_r = sum(x.get("r_total", 0) for x in results)
    summary = {
        "enabled": True, "months": BACKTEST_MONTHS, "symbols": len(results),
        "trades": trades, "wins": wins, "losses": losses,
        "win_rate": wins / trades * 100 if trades else 0,
        "total_r": total_r, "avg_r": total_r / trades if trades else 0,
        "per_symbol": results,
    }
    log.info("BACKTEST SUMMARY | %s", json.dumps(summary, ensure_ascii=False))
    telegram_send(
        "📊 <b>SMC ELITE 12-MONTH BACKTEST</b>\n"
        f"Symbols: {len(results)}\nTrades: {trades}\nWins: {wins}\nLosses: {losses}\n"
        f"Win rate: {summary['win_rate']:.2f}%\nTotal R: {total_r:.2f}\n"
        f"Average R/trade: {summary['avg_r']:.3f}\n"
        "Research estimate only; basic version excludes fees and slippage."
    )
    return summary


# =========================
# DAILY REPORT (VOLATILE SESSION ONLY)
# =========================
def send_daily_report_if_due() -> None:
    global LAST_DAILY_REPORT_DATE
    now = datetime.now(timezone.utc)
    if now.hour != 0 or now.minute > 2:
        return
    day = now.date().isoformat()
    if LAST_DAILY_REPORT_DATE == day:
        return
    active = list(ACTIVE_SIGNALS.values())
    long_count = sum(1 for s in active if s["direction"] == "LONG")
    short_count = sum(1 for s in active if s["direction"] == "SHORT")
    msg = (
        "📊 <b>SMC ELITE DAILY RUNTIME REPORT</b>\n"
        f"UTC date: {day}\n"
        f"Active signals in memory: {len(active)}\n"
        f"LONG: {long_count} | SHORT: {short_count}\n"
        "Historical TP/SL win rate: N/A (history persistence is disabled)\n"
        "No trades are executed by this bot."
    )
    log.info("Daily report: %s", msg.replace("<b>", "").replace("</b>", ""))
    telegram_send(msg)
    LAST_DAILY_REPORT_DATE = day


# =========================
# STARTUP
# =========================
def validate_config() -> None:
    if not SIGNAL_ONLY:
        raise RuntimeError("This project is signals-only; order execution is disabled.")
    if TOP_SYMBOL_COUNT < 1:
        raise ValueError("TOP_SYMBOL_COUNT must be >= 1")
    if MIN_SIGNAL_SCORE < 0 or MIN_SIGNAL_SCORE > 100:
        raise ValueError("MIN_SIGNAL_SCORE must be between 0 and 100")
    if not os.getenv("TELEGRAM_BOT_TOKEN") or not os.getenv("TELEGRAM_CHAT_ID"):
        log.warning("Telegram credentials are missing. Signals will still print in FadeHost logs.")


def startup() -> None:
    validate_config()
    log.info("=" * 68)
    log.info("SMC ELITE SIGNAL BOT | SINGLE-FILE BUILD")
    log.info("Exchange data: OKX public market API | Execution: DISABLED")
    log.info("Universe: TOP %d USDT swaps | Score >= %d | Risk reference %.2f%%",
             TOP_SYMBOL_COUNT, MIN_SIGNAL_SCORE, RISK_PERCENT)
    log.info("Timeframes: 4H bias / 1H structure / 15M entry")
    log.info("Persistent storage: DISABLED | Runtime state: MEMORY ONLY")
    log.info("Telegram configured: %s",
             bool(os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID")))
    # Quick connectivity check
    data = okx_get("/api/v5/public/time")
    log.info("OKX public API connected | server_time=%s", data[0].get("ts") if data else "unknown")
    log.info("=" * 68)


def main() -> None:
    startup()
    if BACKTEST_ENABLED and BACKTEST_ON_START:
        log.warning(
            "Backtest can take a long time. It runs on TOP %d symbols, not all 100, "
            "to keep the host/API workload manageable.",
            BACKTEST_SYMBOL_COUNT
        )
        run_backtest()

    log.info("Live scanner started.")
    while True:
        started = time.time()
        try:
            scan_market()
            send_daily_report_if_due()
        except KeyboardInterrupt:
            log.info("Shutdown requested.")
            break
        except Exception:
            log.error("Main loop error:\n%s", traceback.format_exc())
        elapsed = time.time() - started
        sleep_for = max(5, SCAN_INTERVAL_SECONDS - elapsed)
        log.info("Next scan in %.1f seconds.", sleep_for)
        time.sleep(sleep_for)


if __name__ == "__main__":
    main()
  
