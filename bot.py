"""Telegram-only crypto signal bot V2. No order placement or exchange trading."""
import json
import logging
import math
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
import config as C

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("crypto-signal-v2")

if not C.TELEGRAM_BOT_TOKEN:
    raise RuntimeError("TELEGRAM_BOT_TOKEN is missing from environment variables")
TG = f"https://api.telegram.org/bot{C.TELEGRAM_BOT_TOKEN}"
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "CryptoSignalBotV2/1.0"})
STATE_PATH = Path(C.STATE_FILE)
STATE = {"chats": [], "offset": 0, "sent": {}, "daily": {}}
UNIVERSE_CACHE = {"at": 0, "symbols": []}


def api_get(url, params=None, timeout=None):
    r = SESSION.get(url, params=params, timeout=timeout or C.REQUEST_TIMEOUT)
    r.raise_for_status()
    return r.json()


def api_post(url, data=None):
    r = SESSION.post(url, json=data, timeout=C.REQUEST_TIMEOUT)
    r.raise_for_status()
    return r.json()


def load_state():
    global STATE
    if STATE_PATH.exists():
        try:
            saved = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                STATE.update(saved)
        except Exception:
            log.exception("Could not read state file; starting with fresh state")


def save_state():
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(STATE, ensure_ascii=False), encoding="utf-8")
    tmp.replace(STATE_PATH)


def tg_send(chat_id, text):
    api_post(f"{TG}/sendMessage", {"chat_id": chat_id, "text": text, "disable_web_page_preview": True})


def handle_updates():
    data = api_get(f"{TG}/getUpdates", {"offset": STATE.get("offset", 0) + 1, "timeout": C.TELEGRAM_LONG_POLL_SECONDS}, timeout=C.TELEGRAM_LONG_POLL_SECONDS + 10)
    for update in data.get("result", []):
        STATE["offset"] = max(STATE.get("offset", 0), update["update_id"])
        msg = update.get("message") or update.get("edited_message") or {}
        chat = msg.get("chat", {})
        chat_id = chat.get("id")
        command = (msg.get("text") or "").strip().split()[0].lower() if msg.get("text") else ""
        if not chat_id:
            continue
        if command in ("/start", "/help"):
            if chat_id not in STATE["chats"]:
                STATE["chats"].append(chat_id)
            tg_send(chat_id, "✅ Crypto Signal Bot V2 connected.\nBTC/altcoin signals are enabled.\nThis bot sends analysis only and never opens trades.")
        elif command == "/status":
            tg_send(chat_id, f"V2 active | tracked chats: {len(STATE['chats'])} | universe: up to {C.UNIVERSE_SIZE} USDT pairs | scan: {C.SCAN_INTERVAL_SECONDS}s")
        save_state()


def get_universe():
    now = time.time()
    if UNIVERSE_CACHE["symbols"] and now - UNIVERSE_CACHE["at"] < 1800:
        return UNIVERSE_CACHE["symbols"]
    exchange = api_get(C.BINANCE_EXCHANGE_INFO)
    tradable = {s["baseAsset"] for s in exchange.get("symbols", [])
                if s.get("quoteAsset") == C.QUOTE_ASSET and s.get("status") == "TRADING"
                and s.get("contractType") == "PERPETUAL"}
    tickers = api_get(C.BINANCE_TICKER_24H)
    volume = {}
    for t in tickers:
        sym = t.get("symbol", "")
        if sym.endswith(C.QUOTE_ASSET):
            base = sym[:-len(C.QUOTE_ASSET)]
            try:
                volume[base] = float(t.get("quoteVolume", 0))
            except (TypeError, ValueError):
                pass
    markets = api_get(C.COINGECKO_URL, {"vs_currency": "usd", "order": "market_cap_desc", "per_page": 250, "page": 1, "sparkline": "false"})
    rows = []
    for m in markets:
        base = (m.get("symbol") or "").upper()
        mc, vol = m.get("market_cap") or 0, volume.get(base, 0)
        if base not in tradable or base in C.EXCLUDED_BASE_ASSETS or vol < C.MIN_24H_QUOTE_VOLUME_USDT or mc <= 0:
            continue
        rows.append({"base": base, "market_cap": float(mc), "volume": vol})
    if not rows:
        raise RuntimeError("No eligible USDT perpetual symbols found")
    max_mc = max(x["market_cap"] for x in rows)
    max_vol = max(x["volume"] for x in rows)
    for x in rows:
        x["score"] = C.MARKET_CAP_WEIGHT * (x["market_cap"] / max_mc) + C.VOLUME_WEIGHT * (x["volume"] / max_vol)
    rows.sort(key=lambda x: x["score"], reverse=True)
    symbols = [x["base"] + C.QUOTE_ASSET for x in rows[:C.UNIVERSE_SIZE]]
    UNIVERSE_CACHE.update(at=now, symbols=symbols)
    log.info("Selected universe: %s", ",".join(symbols))
    return symbols


def candles(symbol, interval):
    raw = api_get(C.BINANCE_KLINES, {"symbol": symbol, "interval": interval, "limit": C.CANDLE_LIMIT})
    # Ignore the currently forming candle.
    raw = raw[:-1]
    return [{"o": float(x[1]), "h": float(x[2]), "l": float(x[3]), "c": float(x[4]), "v": float(x[5])} for x in raw]


def ema(values, period):
    if len(values) < period:
        return None
    k = 2 / (period + 1)
    out = sum(values[:period]) / period
    for value in values[period:]:
        out = value * k + out * (1 - k)
    return out


def rsi(values, period=14):
    if len(values) <= period:
        return None
    changes = [values[i] - values[i - 1] for i in range(1, len(values))]
    gains = sum(max(x, 0) for x in changes[:period]) / period
    losses = sum(max(-x, 0) for x in changes[:period]) / period
    for change in changes[period:]:
        gains = (gains * (period - 1) + max(change, 0)) / period
        losses = (losses * (period - 1) + max(-change, 0)) / period
    if losses == 0:
        return 100.0
    return 100 - 100 / (1 + gains / losses)


def analyze(symbol):
    e, s, t = candles(symbol, C.ENTRY_TIMEFRAME), candles(symbol, C.STRUCTURE_TIMEFRAME), candles(symbol, C.TREND_TIMEFRAME)
    if min(len(e), len(s), len(t)) < 60:
        return None
    closes = [x["c"] for x in e]
    last, prev = e[-1], e[-2]
    recent = e[-21:-1]
    avg_vol = sum(x["v"] for x in recent) / len(recent)
    avg_range = sum(x["h"] - x["l"] for x in recent) / len(recent)
    high = max(x["h"] for x in e[-21:-3])
    low = min(x["l"] for x in e[-21:-3])
    rsi_val, ema20, ema50 = rsi(closes), ema(closes, 20), ema(closes, 50)
    ema4h20 = ema([x["c"] for x in t], 20)
    ema1h20 = ema([x["c"] for x in s], 20)
    if None in (rsi_val, ema20, ema50, ema4h20, ema1h20):
        return None
    abnormal = (last["h"] - last["l"]) > avg_range * 3.5
    if C.ENABLE_ABNORMAL_VOLATILITY_FILTER and abnormal:
        return None

    candidates = []
    for direction in ("LONG", "SHORT"):
        if direction == "LONG" and not C.ALLOW_LONG or direction == "SHORT" and not C.ALLOW_SHORT:
            continue
        bull = direction == "LONG"
        breakout = prev["c"] > high if bull else prev["c"] < low
        spike = prev["v"] > avg_vol * 1.5 and (prev["h"] - prev["l"]) > avg_range * 1.2
        # Pullback near broken level, then a push candle with a price gap.
        level = high if bull else low
        pullback = (last["l"] <= level * 1.003 and last["c"] > level) if bull else (last["h"] >= level * 0.997 and last["c"] < level)
        push = last["c"] > last["o"] if bull else last["c"] < last["o"]
        push_gap = (last["l"] > e[-3]["h"] and last["c"] > prev["h"]) if bull else (last["h"] < e[-3]["l"] and last["c"] < prev["l"])
        fvg = (last["l"] > e[-3]["h"]) if bull else (last["h"] < e[-3]["l"])
        sweep = (last["l"] < min(x["l"] for x in e[-8:-1]) and last["c"] > min(x["l"] for x in e[-8:-1])) if bull else (last["h"] > max(x["h"] for x in e[-8:-1]) and last["c"] < max(x["h"] for x in e[-8:-1]))
        trend = (t[-1]["c"] > ema4h20 and s[-1]["c"] > ema1h20) if bull else (t[-1]["c"] < ema4h20 and s[-1]["c"] < ema1h20)
        momentum = (last["c"] > ema20 > ema50 and 50 <= rsi_val <= 75) if bull else (last["c"] < ema20 < ema50 and 25 <= rsi_val <= 50)
        checks = [breakout and spike, pullback, push and push_gap, fvg, sweep, trend, momentum]
        score = int(sum([25, 15, 20, 10, 10, 10, 10][i] for i, ok in enumerate(checks) if ok))
        confirmations = sum(checks)
        if score < C.MIN_SIGNAL_SCORE or (C.REQUIRE_MULTI_CONFIRMATION and confirmations < 3):
            continue
        entry = last["c"]
        stop = (min(last["l"], level) * (1 - C.STOP_BUFFER)) if bull else (max(last["h"], level) * (1 + C.STOP_BUFFER))
        risk = abs(entry - stop)
        if risk <= 0 or not math.isfinite(risk):
            continue
        sign = 1 if bull else -1
        candidates.append({"symbol": symbol, "direction": direction, "score": score, "entry": entry, "stop": stop,
                           "tp1": entry + sign * risk * C.TP1_REWARD_R,
                           "tp2": entry + sign * risk * C.TP2_REWARD_R,
                           "final": entry + sign * risk * C.FINAL_REWARD_R,
                           "rsi": rsi_val, "confirmations": confirmations})
    return max(candidates, key=lambda x: x["score"]) if candidates else None


def format_signal(x):
    return (f"🚨 {x['direction']} SIGNAL — {x['symbol']}\n"
            f"Score: {x['score']}/100 | confirmations: {x['confirmations']}\n"
            f"Entry: {x['entry']:.8g}\nStop Loss: {x['stop']:.8g}\n"
            f"TP1 (1R): {x['tp1']:.8g}\nTP2 (2R): {x['tp2']:.8g}\n"
            f"Final target (50R): {x['final']:.8g}\nRSI(14): {x['rsi']:.1f}\n\n"
            f"At TP2: manually close {C.CLOSE_PERCENT_AT_TP2}% and move the remaining stop to breakeven.\n"
            "⚠️ Analysis only — no trades are opened automatically. 50R is an ambitious target, not a forecast.")


def daily_count():
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if STATE.get("daily", {}).get("date") != day:
        STATE["daily"] = {"date": day, "count": 0}
    return STATE["daily"]["count"]


def scan_market():
    if daily_count() >= C.MAX_SIGNALS_PER_DAY:
        return
    for symbol in get_universe():
        if daily_count() >= C.MAX_SIGNALS_PER_DAY:
            break
        try:
            signal = analyze(symbol)
            if not signal:
                continue
            # One signal per symbol per UTC day.
            key = datetime.now(timezone.utc).strftime("%Y-%m-%d") + ":" + symbol + ":" + signal["direction"]
            if key in STATE.setdefault("sent", {}):
                continue
            message = format_signal(signal)
            for chat_id in list(STATE.get("chats", [])):
                try:
                    tg_send(chat_id, message)
                except Exception:
                    log.exception("Telegram send failed for chat %s", chat_id)
            STATE["sent"][key] = int(time.time())
            STATE["daily"]["count"] = daily_count() + 1
            # Keep state bounded.
            if len(STATE["sent"]) > C.MAX_SAVED_SIGNAL_IDS_PER_CHAT:
                STATE["sent"] = dict(list(STATE["sent"].items())[-C.MAX_SAVED_SIGNAL_IDS_PER_CHAT:])
            save_state()
        except requests.RequestException:
            log.exception("%s market-data/network error", symbol)
        except Exception:
            log.exception("%s signal scan failed", symbol)


def main():
    load_state()
    log.info("Crypto Signal Bot V2 started; scan interval=%ss", C.SCAN_INTERVAL_SECONDS)
    next_scan = 0
    while True:
        try:
            handle_updates()
            if time.time() >= next_scan:
                scan_market()
                next_scan = time.time() + C.SCAN_INTERVAL_SECONDS
        except requests.Timeout:
            log.warning("Request timed out; retrying shortly")
            time.sleep(3)
        except requests.RequestException:
            log.exception("Network/API request failed")
            time.sleep(5)
        except Exception:
            log.exception("Main loop error")
            time.sleep(5)


if __name__ == "__main__":
    main()
