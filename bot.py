"""
Crypto Signal Bot V3.1
Fixed 15 Binance USDT-M Futures pairs.
Telegram signals only. No automatic trading.
"""

import json
import logging
import math
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
import config as C


# ==================== Setup ====================

logging.basicConfig(
    level=getattr(logging, C.LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s %(message)s",
)

log = logging.getLogger("crypto-signal-v3.1")

if not C.TELEGRAM_BOT_TOKEN:
    raise RuntimeError("TELEGRAM_BOT_TOKEN is missing")

if len(C.FIXED_SYMBOLS) != 15 or len(set(C.FIXED_SYMBOLS)) != 15:
    raise RuntimeError("Exactly 15 unique symbols required")

if C.TIMEFRAMES != ["5m", "10m", "15m"]:
    raise RuntimeError("Timeframes must be 5m, 10m and 15m")

if not 0 <= C.MIN_SIGNAL_SCORE <= 100:
    raise RuntimeError("Invalid signal score")

if C.TP2_CLOSE_PERCENT != 50:
    raise RuntimeError("TP2 close percentage must be 50")

TG = f"https://api.telegram.org/bot{C.TELEGRAM_BOT_TOKEN}"

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "CryptoSignalBotV3.1"})

STATE_PATH = Path(C.STATE_FILE)

STATE = {
    "chats": [],
    "offset": 0,
    "sent": {},
    "daily": {"date": "", "count": 0}
}

UNIVERSE_CACHE = {"at": 0, "symbols": []}


# ==================== HTTP ====================

def api_get(url, params=None, timeout=None):
    attempts = max(1, C.API_RETRY_ATTEMPTS)

    for attempt in range(attempts):
        try:
            response = SESSION.get(
                url,
                params=params,
                timeout=timeout or C.REQUEST_TIMEOUT
            )

            if response.status_code in (418, 429):
                wait = response.headers.get("Retry-After")

                try:
                    wait = float(wait)
                except (TypeError, ValueError):
                    wait = C.API_RETRY_DELAY * (attempt + 1)

                log.warning("Rate limited. Waiting %.1f seconds", wait)
                time.sleep(min(wait, 60))
                continue

            response.raise_for_status()
            return response.json()

        except requests.RequestException:
            if attempt == attempts - 1:
                raise

            time.sleep(C.API_RETRY_DELAY * (attempt + 1))

    raise RuntimeError("API request failed")


def api_post(url, data):
    response = SESSION.post(
        url,
        json=data,
        timeout=C.REQUEST_TIMEOUT
    )

    response.raise_for_status()
    result = response.json()

    if not result.get("ok"):
        raise RuntimeError(f"Telegram error: {result}")

    return result


# ==================== State ====================

def load_state():
    global STATE

    if not STATE_PATH.exists():
        return

    try:
        saved = json.loads(
            STATE_PATH.read_text(encoding="utf-8")
        )

        if not isinstance(saved, dict):
            return

        chats = saved.get("chats", [])
        sent = saved.get("sent", {})
        daily = saved.get("daily", {})
        offset = saved.get("offset", 0)

        STATE["chats"] = (
            list(dict.fromkeys(chats))
            if isinstance(chats, list)
            else []
        )

        STATE["sent"] = (
            sent if isinstance(sent, dict) else {}
        )

        STATE["daily"] = (
            daily if isinstance(daily, dict)
            else {"date": "", "count": 0}
        )

        STATE["offset"] = (
            offset if isinstance(offset, int) else 0
        )

    except Exception:
        log.exception("State loading failed")


def save_state():
    temp = STATE_PATH.with_suffix(".tmp")

    temp.write_text(
        json.dumps(STATE, ensure_ascii=False),
        encoding="utf-8"
    )

    temp.replace(STATE_PATH)


# ==================== Telegram ====================

def tg_send(chat_id, message):
    api_post(
        f"{TG}/sendMessage",
        {
            "chat_id": chat_id,
            "text": message,
            "disable_web_page_preview": True
        }
    )


def utc_today():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def daily_count():
    today = utc_today()

    if STATE["daily"].get("date") != today:
        STATE["daily"] = {
            "date": today,
            "count": 0
        }
        save_state()

    try:
        return max(0, int(STATE["daily"].get("count", 0)))
    except (TypeError, ValueError):
        STATE["daily"]["count"] = 0
        save_state()
        return 0


def handle_updates():
    result = api_get(
        f"{TG}/getUpdates",
        {
            "offset": STATE["offset"] + 1,
            "timeout": C.TELEGRAM_LONG_POLL_SECONDS
        },
        timeout=C.TELEGRAM_LONG_POLL_SECONDS + 10
    )

    for update in result.get("result", []):
        STATE["offset"] = max(
            STATE["offset"],
            int(update.get("update_id", 0))
        )

        message = (
            update.get("message")
            or update.get("edited_message")
            or {}
        )

        chat_id = (message.get("chat") or {}).get("id")
        text = (message.get("text") or "").strip()

        command = text.split()[0].lower() if text else ""

        if not chat_id:
            continue

        if command in ("/start", "/help"):
            if chat_id not in STATE["chats"]:
                STATE["chats"].append(chat_id)

            tg_send(
                chat_id,
                "✅ Crypto Signal Bot V3.1 connected.\n\n"
                "Exchange: Binance USDT-M Futures\n"
                "Pairs: Exactly 15 fixed symbols\n"
                "Timeframes: 5m, 10m, 15m\n"
                "Strategy: Breakout + Spike + Pullback + Push Gap\n"
                "Directions: LONG and SHORT\n\n"
                f"TP1: {C.TP1_R}R\n"
                f"TP2: {C.TP2_R}R\n"
                f"Final TP: {C.FINAL_TP_R}R\n\n"
                f"At TP2: Close {C.TP2_CLOSE_PERCENT}% manually.\n"
                "Move remaining stop to breakeven.\n\n"
                "Analysis only. No automatic trading.\n\n"
                "/start - Subscribe\n"
                "/status - Bot status\n"
                "/stop - Unsubscribe"
            )

        elif command == "/status":
            tg_send(
                chat_id,
                "✅ Bot is running\n"
                f"Subscribed chats: {len(STATE['chats'])}\n"
                f"Fixed pairs: {len(C.FIXED_SYMBOLS)}\n"
                f"Timeframes: {', '.join(C.TIMEFRAMES)}\n"
                f"Signals today: {daily_count()}/{C.MAX_SIGNALS_PER_DAY}\n"
                f"Scan interval: {C.SCAN_INTERVAL_SECONDS} seconds"
            )

        elif command == "/stop":
            if chat_id in STATE["chats"]:
                STATE["chats"].remove(chat_id)

            tg_send(
                chat_id,
                "You are unsubscribed.\n"
                "Send /start to subscribe again."
            )

        save_state()


# ==================== Fixed Universe ====================

def get_universe():
    now = time.time()

    if (
        UNIVERSE_CACHE["symbols"]
        and now - UNIVERSE_CACHE["at"] < C.UNIVERSE_CACHE_SECONDS
    ):
        return UNIVERSE_CACHE["symbols"]

    symbols = list(C.FIXED_SYMBOLS)

    if len(symbols) != 15 or len(set(symbols)) != 15:
        raise RuntimeError("Invalid fixed symbol list")

    exchange = api_get(C.BINANCE_EXCHANGE_INFO)

    tradable = {
        item["symbol"]
        for item in exchange.get("symbols", [])
        if item.get("quoteAsset") == "USDT"
        and item.get("status") == "TRADING"
        and item.get("contractType") == "PERPETUAL"
    }

    invalid = [s for s in symbols if s not in tradable]

    if invalid:
        raise RuntimeError(
            "Unavailable Binance Futures symbols: "
            + ", ".join(invalid)
        )

    UNIVERSE_CACHE.update(
        at=now,
        symbols=symbols
    )

    log.info("Fixed symbols: %s", ", ".join(symbols))

    return symbols


# ==================== Candle Processing ====================

def fetch_raw_candles(symbol, interval):
    return api_get(
        C.BINANCE_KLINES,
        {
            "symbol": symbol,
            "interval": interval,
            "limit": C.KLINES_LIMIT
        }
    )


def parse_candle(row):
    return {
        "time": int(row[0]),
        "close_time": int(row[6]),
        "o": float(row[1]),
        "h": float(row[2]),
        "l": float(row[3]),
        "c": float(row[4]),
        "v": float(row[5])
    }


def candles(symbol, interval):
    if interval not in C.TIMEFRAMES:
        raise ValueError(f"Unsupported timeframe: {interval}")

    now_ms = int(time.time() * 1000)

    if interval in ("5m", "15m"):
        raw = fetch_raw_candles(symbol, interval)

        result = [
            parse_candle(row)
            for row in raw
            if int(row[6]) < now_ms
        ]

        return result

    # Build complete 10m candles from 5m candles.

    raw = fetch_raw_candles(symbol, "5m")

    groups = {}
    ten_minutes = 600000
    five_minutes = 300000

    for row in raw:
        candle = parse_candle(row)

        if candle["close_time"] >= now_ms:
            continue

        group_time = (
            candle["time"] // ten_minutes
        ) * ten_minutes

        groups.setdefault(group_time, []).append(candle)

    result = []

    for group_time in sorted(groups):
        group = sorted(
            groups[group_time],
            key=lambda x: x["time"]
        )

        if len(group) != 2:
            continue

        first, second = group

        if first["time"] != group_time:
            continue

        if second["time"] != group_time + five_minutes:
            continue

        if first["close_time"] != group_time + five_minutes - 1:
            continue

        if second["close_time"] != group_time + ten_minutes - 1:
            continue

        result.append({
            "time": group_time,
            "close_time": second["close_time"],
            "o": first["o"],
            "h": max(first["h"], second["h"]),
            "l": min(first["l"], second["l"]),
            "c": second["c"],
            "v": first["v"] + second["v"]
        })

    return result


# ==================== Indicators ====================

def ema(values, period):
    if len(values) < period:
        return None

    multiplier = 2 / (period + 1)

    value = sum(values[:period]) / period

    for item in values[period:]:
        value = (
            item * multiplier
            + value * (1 - multiplier)
        )

    return value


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
            gains * (period - 1) + max(change, 0)
        ) / period

        losses = (
            losses * (period - 1) + max(-change, 0)
        ) / period

    if losses == 0:
        return 100.0

    return 100 - (100 / (1 + gains / losses))


# ==================== Strategy Scoring ====================

def calculate_score(checks):
    weights = {
        "breakout_spike": 35,
        "pullback": 25,
        "push_gap": 25,
        "trend": 10,
        "momentum": 5
    }

    active = []

    if C.ENABLE_BREAKOUT or C.ENABLE_SPIKE:
        active.append("breakout_spike")

    if C.ENABLE_PULLBACK:
        active.append("pullback")

    if C.ENABLE_PUSH_GAP:
        active.append("push_gap")

    active.extend(["trend", "momentum"])

    maximum = sum(weights[key] for key in active)

    if maximum <= 0:
        return 0

    earned = sum(
        weights[key]
        for key in active
        if checks.get(key, False)
    )

    return round(earned / maximum * 100)


# ==================== Strategy Engine ====================

def analyze(symbol, timeframe):
    data = candles(symbol, timeframe)

    lookback = C.BREAKOUT_LOOKBACK

    if len(data) < lookback + 50:
        return None

    # Only completed candles are used.

    breakout_candle = data[-3]
    pullback_candle = data[-2]
    confirm = data[-1]

    prior = data[-(lookback + 3):-3]

    if len(prior) != lookback:
        return None

    range_high = max(x["h"] for x in prior)
    range_low = min(x["l"] for x in prior)

    avg_volume = sum(
        x["v"] for x in prior
    ) / len(prior)

    avg_range = sum(
        x["h"] - x["l"] for x in prior
    ) / len(prior)

    if avg_volume <= 0 or avg_range <= 0:
        return None

    closes = [x["c"] for x in data]

    ema20 = ema(closes, 20)
    ema50 = ema(closes, 50)
    rsi_value = rsi(closes)

    if ema20 is None or ema50 is None or rsi_value is None:
        return None

    spike = (
        breakout_candle["v"]
        >= avg_volume * C.VOLUME_SPIKE_MULTIPLIER
        and
        breakout_candle["h"] - breakout_candle["l"]
        >= avg_range * C.RANGE_SPIKE_MULTIPLIER
    )

    candidates = []

    for direction in ("LONG", "SHORT"):

        bullish = direction == "LONG"

        if bullish and not C.ENABLE_LONG:
            continue

        if not bullish and not C.ENABLE_SHORT:
            continue

        level = range_high if bullish else range_low

        breakout = (
            breakout_candle["c"] > level
            if bullish
            else breakout_candle["c"] < level
        )

        if C.ENABLE_BREAKOUT and not breakout:
            continue

        if C.ENABLE_SPIKE and not spike:
            continue

        if bullish:

            pullback = (
                pullback_candle["l"]
                <= level * (1 + C.PULLBACK_TOLERANCE)
                and pullback_candle["c"] >= level
            )

            # Three-candle bullish push gap.

            push_gap = (
                confirm["l"] > breakout_candle["h"]
                and confirm["c"] > confirm["o"]
                and confirm["c"] > pullback_candle["h"]
            )

            trend = confirm["c"] > ema20 > ema50
            momentum = 50 <= rsi_value <= 75

            stop_anchor = min(
                pullback_candle["l"],
                level
            )

            stop = stop_anchor * (1 - C.STOP_BUFFER)

        else:

            pullback = (
                pullback_candle["h"]
                >= level * (1 - C.PULLBACK_TOLERANCE)
                and pullback_candle["c"] <= level
            )

            # Three-candle bearish push gap.

            push_gap = (
                confirm["h"] < breakout_candle["l"]
                and confirm["c"] < confirm["o"]
                and confirm["c"] < pullback_candle["l"]
            )

            trend = confirm["c"] < ema20 < ema50
            momentum = 25 <= rsi_value <= 50

            stop_anchor = max(
                pullback_candle["h"],
                level
            )

            stop = stop_anchor * (1 + C.STOP_BUFFER)

        if C.ENABLE_PULLBACK and not pullback:
            continue

        if C.ENABLE_PUSH_GAP and not push_gap:
            continue

        checks = {
            "breakout_spike": (
                (breakout or not C.ENABLE_BREAKOUT)
                and (spike or not C.ENABLE_SPIKE)
            ),
            "pullback": pullback,
            "push_gap": push_gap,
            "trend": trend,
            "momentum": momentum
        }

        score = calculate_score(checks)

        if score < C.MIN_SIGNAL_SCORE:
            continue

        entry = confirm["c"]

        if bullish and stop >= entry:
            continue

        if not bullish and stop <= entry:
            continue

        risk = abs(entry - stop)

        if risk <= 0 or not math.isfinite(risk):
            continue

        sign = 1 if bullish else -1

        tp1 = entry + sign * risk * C.TP1_R
        tp2 = entry + sign * risk * C.TP2_R
        final = entry + sign * risk * C.FINAL_TP_R

        values = [entry, stop, tp1, tp2, final]

        if not all(math.isfinite(x) for x in values):
            continue

        candidates.append({
            "symbol": symbol,
            "direction": direction,
            "timeframe": timeframe,
            "score": score,
            "entry": entry,
            "stop": stop,
            "risk": risk,
            "tp1": tp1,
            "tp2": tp2,
            "final": final,
            "rsi": rsi_value,
            "candle_time": confirm["time"]
        })

    return (
        max(candidates, key=lambda x: x["score"])
        if candidates else None
    )


# ==================== Signal Formatting ====================

def format_signal(signal):
    candle_time = datetime.fromtimestamp(
        signal["candle_time"] / 1000,
        timezone.utc
    )

    management = (
        f"At TP2: Close {C.TP2_CLOSE_PERCENT}% manually "
        "and move remaining stop to breakeven."
        if C.MOVE_STOP_TO_BREAKEVEN
        else f"At TP2: Close {C.TP2_CLOSE_PERCENT}% manually."
    )

    return (
        "🚨 CRYPTO SIGNAL V3.1 🚨\n\n"
        f"Coin: {signal['symbol']}\n"
        f"Direction: {signal['direction']}\n"
        f"Timeframe: {signal['timeframe']}\n"
        f"Score: {signal['score']}/100\n\n"
        f"Entry: {signal['entry']:.8g}\n"
        f"Stop Loss: {signal['stop']:.8g}\n\n"
        f"TP1 ({C.TP1_R}R): {signal['tp1']:.8g}\n"
        f"TP2 ({C.TP2_R}R): {signal['tp2']:.8g}\n"
        f"Final TP ({C.FINAL_TP_R}R): {signal['final']:.8g}\n\n"
        f"RSI(14): {signal['rsi']:.1f}\n"
        f"Confirmation candle: {candle_time:%Y-%m-%d %H:%M UTC}\n\n"
        f"Management: {management}\n\n"
        "⚠️ Analysis only. No automatic trading.\n"
        "50R is a mathematical target, not a prediction."
    )


# ==================== Signal Deduplication ====================

def signal_key(signal):
    return (
        f"{signal['symbol']}:"
        f"{signal['timeframe']}:"
        f"{signal['direction']}:"
        f"{signal['candle_time']}"
    )


def register_signal(key):
    STATE["sent"][key] = int(time.time())

    if len(STATE["sent"]) > C.MAX_SAVED_SIGNAL_IDS:
        ordered = sorted(
            STATE["sent"].items(),
            key=lambda item: item[1]
        )

        STATE["sent"] = dict(
            ordered[-C.MAX_SAVED_SIGNAL_IDS:]
        )

    STATE["daily"]["date"] = utc_today()
    STATE["daily"]["count"] = daily_count() + 1

    save_state()


# ==================== Market Scanner ====================

def scan_market():
    if not STATE["chats"]:
        return

    if daily_count() >= C.MAX_SIGNALS_PER_DAY:
        return

    symbols = get_universe()

    log.info(
        "Scanning exactly %s symbols",
        len(symbols)
    )

    for symbol in symbols:

        if daily_count() >= C.MAX_SIGNALS_PER_DAY:
            break

        for timeframe in C.TIMEFRAMES:

            if daily_count() >= C.MAX_SIGNALS_PER_DAY:
                break

            try:
                signal = analyze(symbol, timeframe)

                if signal is None:
                    continue

                key = signal_key(signal)

                if key in STATE["sent"]:
                    continue

                message = format_signal(signal)

                delivered = False

                for chat_id in list(STATE["chats"]):
                    try:
                        tg_send(chat_id, message)
                        delivered = True

                    except Exception:
                        log.exception(
                            "Telegram delivery failed: %s",
                            chat_id
                        )

                if not delivered:
                    continue

                register_signal(key)

                log.info(
                    "Signal sent: %s %s %s score=%s",
                    symbol,
                    timeframe,
                    signal["direction"],
                    signal["score"]
                )

            except requests.RequestException:
                log.exception(
                    "Market API error: %s %s",
                    symbol,
                    timeframe
                )

            except Exception:
                log.exception(
                    "Analysis error: %s %s",
                    symbol,
                    timeframe
                )

            time.sleep(C.SCAN_SYMBOL_DELAY)


# ==================== Main ====================

def main():
    load_state()

    log.info(
        "Crypto Signal Bot V3.1 started. "
        "Timeframes=%s Scan=%ss FixedPairs=%s",
        ",".join(C.TIMEFRAMES),
        C.SCAN_INTERVAL_SECONDS,
        len(C.FIXED_SYMBOLS)
    )

    next_scan = 0

    while True:
        try:
            handle_updates()

            if time.time() >= next_scan:
                scan_market()
                next_scan = (
                    time.time() + C.SCAN_INTERVAL_SECONDS
                )

        except requests.Timeout:
            log.warning("Request timeout; retrying")
            time.sleep(3)

        except requests.RequestException:
            log.exception("Network/API error")
            time.sleep(5)

        except Exception:
            log.exception("Main loop error")
            time.sleep(5)


if __name__ == "__main__":
    main()
