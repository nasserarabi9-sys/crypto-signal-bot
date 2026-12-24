
"""Crypto Signal Bot V2 - Telegram only.
No automatic trading or order placement.
"""

import json
import logging
import math
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
import config as C


logging.basicConfig(
    level=getattr(logging, C.LOG_LEVEL, logging.INFO),
    format="%(asctime)s %(levelname)s %(message)s"
)

log = logging.getLogger("crypto-signal-v2")

if not C.TELEGRAM_BOT_TOKEN:
    raise RuntimeError("TELEGRAM_BOT_TOKEN is missing")

TG = f"https://api.telegram.org/bot{C.TELEGRAM_BOT_TOKEN}"

SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "CryptoSignalBotV2/2.0"
})

STATE_PATH = Path(C.STATE_FILE)

STATE = {
    "chats": [],
    "offset": 0,
    "sent": {},
    "daily": {}
}

UNIVERSE_CACHE = {
    "at": 0,
    "symbols": []
}


# -------------------- HTTP --------------------

def api_get(url, params=None, timeout=None):
    response = SESSION.get(
        url,
        params=params,
        timeout=timeout or C.REQUEST_TIMEOUT
    )
    response.raise_for_status()
    return response.json()


def api_post(url, data=None):
    response = SESSION.post(
        url,
        json=data,
        timeout=C.REQUEST_TIMEOUT
    )
    response.raise_for_status()

    result = response.json()

    if not result.get("ok", False):
        raise RuntimeError(f"Telegram API error: {result}")

    return result


# -------------------- Storage --------------------

def load_state():
    global STATE

    if STATE_PATH.exists():
        try:
            saved = json.loads(
                STATE_PATH.read_text(encoding="utf-8")
            )

            if isinstance(saved, dict):
                STATE.update(saved)

        except Exception:
            log.exception("State loading failed")


def save_state():
    temporary = STATE_PATH.with_suffix(".tmp")

    temporary.write_text(
        json.dumps(STATE, ensure_ascii=False),
        encoding="utf-8"
    )

    temporary.replace(STATE_PATH)


# -------------------- Telegram --------------------

def tg_send(chat_id, message):
    api_post(
        f"{TG}/sendMessage",
        {
            "chat_id": chat_id,
            "text": message,
            "disable_web_page_preview": True
        }
    )


def handle_updates():
    data = api_get(
        f"{TG}/getUpdates",
        {
            "offset": STATE.get("offset", 0) + 1,
            "timeout": C.TELEGRAM_LONG_POLL_SECONDS
        },
        timeout=C.TELEGRAM_LONG_POLL_SECONDS + 10
    )

    for update in data.get("result", []):

        STATE["offset"] = max(
            STATE.get("offset", 0),
            update["update_id"]
        )

        msg = update.get("message") or {}
        chat_id = msg.get("chat", {}).get("id")

        if not chat_id:
            continue

        text = (msg.get("text") or "").strip()
        command = text.split()[0].lower() if text else ""

        if command in ("/start", "/help"):

            if chat_id not in STATE["chats"]:
                STATE["chats"].append(chat_id)

            tg_send(
                chat_id,
                "Crypto Signal Bot V2 connected.\n"
                "Timeframes: 5m / 10m / 15m\n"
                "Long and Short enabled.\n"
                "Strategy: Breakout + Spike + Pullback + Push Gap.\n"
                "Analysis only. No automatic trading."
            )

        elif command == "/status":

            tg_send(
                chat_id,
                f"Bot active\n"
                f"Tracked chats: {len(STATE['chats'])}\n"
                f"Universe: {C.UNIVERSE_SIZE}\n"
                f"Timeframes: {', '.join(C.TIMEFRAMES)}\n"
                f"Scan interval: {C.SCAN_INTERVAL_SECONDS}s"
            )

        elif command == "/stop":

            if chat_id in STATE["chats"]:
                STATE["chats"].remove(chat_id)

            tg_send(chat_id, "Notifications disabled.")

        save_state()


# -------------------- Market universe --------------------

def get_universe():

    now = time.time()

    if (
        UNIVERSE_CACHE["symbols"]
        and now - UNIVERSE_CACHE["at"] < 1800
    ):
        return UNIVERSE_CACHE["symbols"]

    base_url = C.BINANCE_FUTURES_URL

    exchange = api_get(
        f"{base_url}/fapi/v1/exchangeInfo"
    )

    tradable = {
        item["baseAsset"]
        for item in exchange.get("symbols", [])
        if item.get("quoteAsset") == C.QUOTE_ASSET
        and item.get("status") == "TRADING"
        and item.get("contractType") == "PERPETUAL"
    }

    tickers = api_get(
        f"{base_url}/fapi/v1/ticker/24hr"
    )

    volume = {}

    for ticker in tickers:

        symbol = ticker.get("symbol", "")

        if not symbol.endswith(C.QUOTE_ASSET):
            continue

        base = symbol[:-len(C.QUOTE_ASSET)]

        try:
            volume[base] = float(
                ticker.get("quoteVolume", 0)
            )
        except (ValueError, TypeError):
            continue

    markets = api_get(
        "https://api.coingecko.com/api/v3/coins/markets",
        {
            "vs_currency": "usd",
            "order": "market_cap_desc",
            "per_page": 250,
            "page": 1,
            "sparkline": "false"
        }
    )

    rows = []

    for market in markets:

        base = (market.get("symbol") or "").upper()

        market_cap = market.get("market_cap") or 0
        quote_volume = volume.get(base, 0)

        if base not in tradable:
            continue

        if base in C.EXCLUDED_BASE_ASSETS:
            continue

        if quote_volume < C.MIN_24H_QUOTE_VOLUME_USDT:
            continue

        if market_cap <= 0:
            continue

        rows.append({
            "base": base,
            "market_cap": float(market_cap),
            "volume": quote_volume
        })

    if not rows:
        raise RuntimeError("No eligible futures symbols")

    max_mc = max(x["market_cap"] for x in rows)
    max_vol = max(x["volume"] for x in rows)

    for item in rows:

        item["score"] = (
            C.MARKET_CAP_WEIGHT
            * item["market_cap"] / max_mc
            +
            C.VOLUME_WEIGHT
            * item["volume"] / max_vol
        )

    rows.sort(
        key=lambda item: item["score"],
        reverse=True
    )

    symbols = [
        item["base"] + C.QUOTE_ASSET
        for item in rows[:C.UNIVERSE_SIZE]
    ]

    UNIVERSE_CACHE.update({
        "at": now,
        "symbols": symbols
    })

    log.info("Universe: %s", ",".join(symbols))

    return symbols


# -------------------- Candles --------------------

def parse_candle(item):

    return {
        "o": float(item[1]),
        "h": float(item[2]),
        "l": float(item[3]),
        "c": float(item[4]),
        "v": float(item[5])
    }


def candles(symbol, timeframe):

    url = f"{C.BINANCE_FUTURES_URL}/fapi/v1/klines"

    if timeframe == "10m":

        raw = api_get(
            url,
            {
                "symbol": symbol,
                "interval": "5m",
                "limit": C.KLINES_LIMIT
            }
        )

        # Only use completed 5m candles.
        now_ms = int(time.time() * 1000)

        raw = [
            item for item in raw
            if int(item[6]) < now_ms
        ]

        parsed = [parse_candle(x) for x in raw]

        result = []

        for i in range(0, len(parsed) - 1, 2):

            first = parsed[i]
            second = parsed[i + 1]

            result.append({
                "o": first["o"],
                "h": max(first["h"], second["h"]),
                "l": min(first["l"], second["l"]),
                "c": second["c"],
                "v": first["v"] + second["v"]
            })

        return result

    raw = api_get(
        url,
        {
            "symbol": symbol,
            "interval": timeframe,
            "limit": C.KLINES_LIMIT
        }
    )

    now_ms = int(time.time() * 1000)

    raw = [
        item for item in raw
        if int(item[6]) < now_ms
    ]

    return [parse_candle(x) for x in raw]


# -------------------- Indicators --------------------

def ema(values, period):

    if len(values) < period:
        return None

    k = 2 / (period + 1)

    result = sum(values[:period]) / period

    for value in values[period:]:
        result = (
            value * k
            + result * (1 - k)
        )

    return result


def rsi(values, period=14):

    if len(values) <= period:
        return None

    changes = [
        values[i] - values[i - 1]
        for i in range(1, len(values))
    ]

    gains = sum(
        max(x, 0) for x in changes[:period]
    ) / period

    losses = sum(
        max(-x, 0) for x in changes[:period]
    ) / period

    for change in changes[period:]:

        gains = (
            gains * (period - 1)
            + max(change, 0)
        ) / period

        losses = (
            losses * (period - 1)
            + max(-change, 0)
        ) / period

    if losses == 0:
        return 100.0

    return 100 - 100 / (1 + gains / losses)


# -------------------- Strategy engine --------------------

def analyze_timeframe(symbol, timeframe):

    data = candles(symbol, timeframe)

    if len(data) < 60:
        return None

    closes = [x["c"] for x in data]

    last = data[-1]
    prev = data[-2]

    recent = data[-21:-1]

    avg_volume = sum(
        x["v"] for x in recent
    ) / len(recent)

    avg_range = sum(
        x["h"] - x["l"] for x in recent
    ) / len(recent)

    if avg_volume <= 0 or avg_range <= 0:
        return None

    high = max(
        x["h"] for x in data[-21:-3]
    )

    low = min(
        x["l"] for x in data[-21:-3]
    )

    rsi_value = rsi(closes)
    ema20 = ema(closes, 20)
    ema50 = ema(closes, 50)

    if None in (rsi_value, ema20, ema50):
        return None

    abnormal = (
        last["h"] - last["l"]
    ) > avg_range * 3.5

    if abnormal:
        return None

    candidates = []

    for direction in ("LONG", "SHORT"):

        if direction == "LONG" and not C.ENABLE_LONG:
            continue

        if direction == "SHORT" and not C.ENABLE_SHORT:
            continue

        bull = direction == "LONG"

        breakout = (
            prev["c"] > high
            if bull
            else prev["c"] < low
        )

        spike = (
            prev["v"] >
            avg_volume * C.VOLUME_SPIKE_MULTIPLIER
            and
            (prev["h"] - prev["l"]) >
            avg_range * C.RANGE_SPIKE_MULTIPLIER
        )

        level = high if bull else low

        pullback = (
            last["l"] <= level * (
                1 + C.PULLBACK_TOLERANCE
            )
            and last["c"] > level
            if bull
            else
            last["h"] >= level * (
                1 - C.PULLBACK_TOLERANCE
            )
            and last["c"] < level
        )

        push = (
            last["c"] > last["o"]
            if bull
            else last["c"] < last["o"]
        )

        push_gap = (
            last["l"] > data[-3]["h"]
            and last["c"] > prev["h"]
            if bull
            else
            last["h"] < data[-3]["l"]
            and last["c"] < prev["l"]
        )

        sweep_low = min(
            x["l"] for x in data[-8:-1]
        )

        sweep_high = max(
            x["h"] for x in data[-8:-1]
        )

        sweep = (
            last["l"] < sweep_low
            and last["c"] > sweep_low
            if bull
            else
            last["h"] > sweep_high
            and last["c"] < sweep_high
        )

        trend = (
            last["c"] > ema20 > ema50
            if bull
            else last["c"] < ema20 < ema50
        )

        momentum = (
            50 <= rsi_value <= 75
            if bull
            else 25 <= rsi_value <= 50
        )

        checks = [
            C.ENABLE_BREAKOUT and breakout,
            C.ENABLE_SPIKE and spike,
            C.ENABLE_PULLBACK and pullback,
            C.ENABLE_PUSH_GAP and push and push_gap,
            sweep,
            trend,
            momentum
        ]

        weights = [20, 15, 15, 20, 10, 10, 10]

        score = sum(
            weight
            for weight, passed in zip(weights, checks)
            if passed
        )

        confirmations = sum(checks)

        if score < C.MIN_SIGNAL_SCORE:
            continue

        entry = last["c"]

        stop = (
            min(last["l"], level)
            * (1 - C.STOP_BUFFER)
            if bull
            else
            max(last["h"], level)
            * (1 + C.STOP_BUFFER)
        )

        risk = abs(entry - stop)

        if risk <= 0 or not math.isfinite(risk):
            continue

        sign = 1 if bull else -1

        candidates.append({
            "symbol": symbol,
            "direction": direction,
            "timeframe": timeframe,
            "score": score,
            "entry": entry,
            "stop": stop,
            "risk": risk,
            "tp1": entry + sign * risk * C.TP1_R,
            "tp2": entry + sign * risk * C.TP2_R,
            "final": entry + sign * risk * C.FINAL_TP_R,
            "rsi": rsi_value,
            "confirmations": confirmations
        })

    return (
        max(candidates, key=lambda x: x["score"])
        if candidates else None
    )


def analyze(symbol):

    results = []

    for timeframe in C.TIMEFRAMES:

        try:
            result = analyze_timeframe(
                symbol,
                timeframe
            )

            if result:
                results.append(result)

        except requests.RequestException:
            log.exception(
                "%s %s data error",
                symbol,
                timeframe
            )

        except Exception:
            log.exception(
                "%s %s analysis error",
                symbol,
                timeframe
            )

    if not results:
        return None

    return max(
        results,
        key=lambda x: x["score"]
    )


# -------------------- Signal message --------------------

def format_signal(signal):

    management = (
        f"At TP2: close {C.TP2_CLOSE_PERCENT}% "
        f"and move remaining stop to breakeven."
        if C.MOVE_STOP_TO_BREAKEVEN
        else "Manage remaining position manually."
    )

    return (
        f"🚨 CRYPTO SIGNAL 🚨\n\n"
        f"Coin: {signal['symbol']}\n"
        f"Direction: {signal['direction']}\n"
        f"Timeframe: {signal['timeframe']}\n"
        f"Score: {signal['score']}/100\n"
        f"Confirmations: {signal['confirmations']}/7\n\n"
        f"Entry: {signal['entry']:.8g}\n"
        f"Stop Loss: {signal['stop']:.8g}\n\n"
        f"TP1 ({C.TP1_R}R): {signal['tp1']:.8g}\n"
        f"TP2 ({C.TP2_R}R): {signal['tp2']:.8g}\n"
        f"Final TP ({C.FINAL_TP_R}R): "
        f"{signal['final']:.8g}\n\n"
        f"{management}\n\n"
        f"RSI: {signal['rsi']:.1f}\n"
        f"Time: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}\n\n"
        f"⚠️ Analysis only. No automatic trading.\n"
        f"50R is a target, not a guaranteed result."
    )


# -------------------- Daily limits --------------------

def daily_count():

    today = datetime.now(
        timezone.utc
    ).strftime("%Y-%m-%d")

    if STATE.get("daily", {}).get("date") != today:
        STATE["daily"] = {
            "date": today,
            "count": 0
        }

    return STATE["daily"]["count"]


# -------------------- Market scanner --------------------

def scan_market():

    if daily_count() >= C.MAX_SIGNALS_PER_DAY:
        return

    symbols = get_universe()

    for symbol in symbols:

        if daily_count() >= C.MAX_SIGNALS_PER_DAY:
            break

        try:

            signal = analyze(symbol)

            if not signal:
                continue

            key = (
                datetime.now(timezone.utc).strftime("%Y-%m-%d")
                + ":"
                + symbol
                + ":"
                + signal["direction"]
                + ":"
                + signal["timeframe"]
            )

            if key in STATE.setdefault("sent", {}):
                continue

            message = format_signal(signal)

            sent_successfully = False

            for chat_id in list(STATE.get("chats", [])):

                try:
                    tg_send(chat_id, message)
                    sent_successfully = True

                except Exception:
                    log.exception(
                        "Telegram delivery failed: %s",
                        chat_id
                    )

            if not sent_successfully:
                continue

            STATE["sent"][key] = int(time.time())

            STATE["daily"]["count"] = daily_count() + 1

            if len(STATE["sent"]) > C.MAX_SAVED_SIGNAL_IDS_PER_CHAT:
                STATE["sent"] = dict(
                    list(STATE["sent"].items())[
                        -C.MAX_SAVED_SIGNAL_IDS_PER_CHAT:
                    ]
                )

            save_state()

            log.info(
                "Signal sent: %s %s %s",
                symbol,
                signal["direction"],
                signal["timeframe"]
            )

        except requests.RequestException:
            log.exception(
                "%s market data error",
                symbol
            )

        except Exception:
            log.exception(
                "%s signal scan failed",
                symbol
            )


# -------------------- Main loop --------------------

def main():

    load_state()

    log.info(
        "Crypto Signal Bot V2 started. "
        "Timeframes=%s Scan=%ss",
        C.TIMEFRAMES,
        C.SCAN_INTERVAL_SECONDS
    )

    next_scan = 0

    while True:

        try:

            handle_updates()

            if time.time() >= next_scan:

                scan_market()

                next_scan = (
                    time.time()
                    + C.SCAN_INTERVAL_SECONDS
                )

        except requests.Timeout:

            log.warning("Request timed out")
            time.sleep(3)

        except requests.RequestException:

            log.exception("Network/API error")
            time.sleep(5)

        except Exception:

            log.exception("Main loop error")
            time.sleep(5)


if __name__ == "__main__":
    main()
