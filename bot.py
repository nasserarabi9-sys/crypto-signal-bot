
"""Crypto Signal Bot V2
Telegram signals only. It never places or manages exchange orders.
"""

import json
import logging
import math
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
import config as C


# -------------------- Setup --------------------

logging.basicConfig(
    level=getattr(logging, C.LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("crypto-signal-v2")

if not C.TELEGRAM_BOT_TOKEN:
    raise RuntimeError(
        "TELEGRAM_BOT_TOKEN is missing. Set it in your hosting environment."
    )

TG = f"https://api.telegram.org/bot{C.TELEGRAM_BOT_TOKEN}"

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "CryptoSignalBotV2/2.0"})

STATE_PATH = Path(C.STATE_FILE)

STATE = {
    "chats": [],
    "offset": 0,
    "sent": {},
    "daily": {"date": "", "count": 0},
}

UNIVERSE_CACHE = {"at": 0, "symbols": []}


# -------------------- HTTP --------------------

def api_get(url, params=None, timeout=None):
    response = SESSION.get(
        url,
        params=params,
        timeout=timeout or C.REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    return response.json()


def api_post(url, data=None):
    response = SESSION.post(
        url,
        json=data,
        timeout=C.REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    result = response.json()

    if not result.get("ok", False):
        raise RuntimeError(f"Telegram API error: {result}")

    return result


# -------------------- State --------------------

def load_state():
    global STATE

    if not STATE_PATH.exists():
        return

    try:
        saved = json.loads(STATE_PATH.read_text(encoding="utf-8"))

        if isinstance(saved, dict):
            for key in STATE:
                if key in saved:
                    STATE[key] = saved[key]

        if not isinstance(STATE.get("chats"), list):
            STATE["chats"] = []

        if not isinstance(STATE.get("sent"), dict):
            STATE["sent"] = {}

        if not isinstance(STATE.get("daily"), dict):
            STATE["daily"] = {"date": "", "count": 0}

        if not isinstance(STATE.get("offset"), int):
            STATE["offset"] = 0

    except Exception:
        log.exception("Could not load state. Starting with fresh state.")


def save_state():
    temporary = STATE_PATH.with_suffix(".tmp")

    temporary.write_text(
        json.dumps(STATE, ensure_ascii=False),
        encoding="utf-8",
    )

    temporary.replace(STATE_PATH)


# -------------------- Telegram --------------------

def tg_send(chat_id, message):
    api_post(
        f"{TG}/sendMessage",
        {
            "chat_id": chat_id,
            "text": message,
            "disable_web_page_preview": True,
        },
    )


def handle_updates():
    data = api_get(
        f"{TG}/getUpdates",
        {
            "offset": STATE["offset"] + 1,
            "timeout": C.TELEGRAM_LONG_POLL_SECONDS,
        },
        timeout=C.TELEGRAM_LONG_POLL_SECONDS + 10,
    )

    for update in data.get("result", []):
        STATE["offset"] = max(
            STATE["offset"],
            update.get("update_id", 0),
        )

        message = update.get("message") or {}
        chat_id = message.get("chat", {}).get("id")

        if not chat_id:
            continue

        text = (message.get("text") or "").strip()
        command = text.split()[0].lower() if text else ""

        if command in ("/start", "/help"):
            if chat_id not in STATE["chats"]:
                STATE["chats"].append(chat_id)

            tg_send(
                chat_id,
                "✅ Crypto Signal Bot V2 connected.\n\n"
                "Signals: LONG and SHORT\n"
                "Timeframes: 5m, 10m, 15m\n"
                "Strategy: Breakout + Spike + Pullback + Push Gap\n\n"
                "This bot provides analysis only. "
                "It never opens trades automatically.\n\n"
                "Commands:\n/start - Subscribe\n/status - Bot status\n/stop - Unsubscribe",
            )

        elif command == "/status":
            tg_send(
                chat_id,
                f"✅ Bot is running.\n"
                f"Tracked chats: {len(STATE['chats'])}\n"
                f"Universe: up to {C.UNIVERSE_SIZE} USDT pairs\n"
                f"Timeframes: {', '.join(C.TIMEFRAMES)}\n"
                f"Scan interval: {C.SCAN_INTERVAL_SECONDS} seconds\n"
                f"Signals today: {daily_count()}/{C.MAX_SIGNALS_PER_DAY}"
            )

        elif command == "/stop":
            if chat_id in STATE["chats"]:
                STATE["chats"].remove(chat_id)

            tg_send(
                chat_id,
                "You have been unsubscribed. Send /start to subscribe again.",
            )

        save_state()


# -------------------- Market universe --------------------

def get_universe():
    now = time.time()

    if (
        UNIVERSE_CACHE["symbols"]
        and now - UNIVERSE_CACHE["at"] < 1800
    ):
        return UNIVERSE_CACHE["symbols"]

    exchange = api_get(C.BINANCE_EXCHANGE_INFO)

    tradable = set()

    for item in exchange.get("symbols", []):
        if (
            item.get("quoteAsset") == C.QUOTE_ASSET
            and item.get("status") == "TRADING"
            and item.get("contractType") == "PERPETUAL"
        ):
            base = item.get("baseAsset")

            if base and base not in C.EXCLUDED_BASE_ASSETS:
                tradable.add(base)

    tickers = api_get(C.BINANCE_TICKER_24H)

    volumes = {}

    for ticker in tickers:
        symbol = ticker.get("symbol", "")

        if not symbol.endswith(C.QUOTE_ASSET):
            continue

        base = symbol[:-len(C.QUOTE_ASSET)]

        if base not in tradable:
            continue

        try:
            volumes[base] = float(ticker.get("quoteVolume", 0))
        except (TypeError, ValueError):
            continue

    eligible = {
        base: volume
        for base, volume in volumes.items()
        if volume >= C.MIN_24H_QUOTE_VOLUME_USDT
    }

    if not eligible:
        raise RuntimeError("No eligible Binance USDT perpetual pairs found.")

    # CoinGecko symbols are not unique.
    # Ambiguous symbols are deliberately excluded from market-cap matching.
    market_caps = {}

    try:
        markets = api_get(
            C.COINGECKO_URL,
            {
                "vs_currency": "usd",
                "order": "market_cap_desc",
                "per_page": 250,
                "page": 1,
                "sparkline": "false",
            },
        )

        candidates = {}

        for coin in markets:
            base = (coin.get("symbol") or "").upper()
            market_cap = coin.get("market_cap") or 0

            if base not in eligible or market_cap <= 0:
                continue

            candidates.setdefault(base, []).append(float(market_cap))

        for base, values in candidates.items():
            if len(values) == 1:
                market_caps[base] = values[0]

    except requests.RequestException:
        log.warning("CoinGecko unavailable. Using volume ranking fallback.")

    rows = []

    for base, volume in eligible.items():
        rows.append({
            "base": base,
            "volume": volume,
            "market_cap": market_caps.get(base, 0),
        })

    if market_caps:
        max_mc = max(market_caps.values())
        max_volume = max(x["volume"] for x in rows)

        for item in rows:
            mc_score = (
                item["market_cap"] / max_mc
                if item["market_cap"] > 0
                else 0
            )

            volume_score = item["volume"] / max_volume

            item["score"] = (
                C.MARKET_CAP_WEIGHT * mc_score
                + C.VOLUME_WEIGHT * volume_score
            )

    else:
        max_volume = max(x["volume"] for x in rows)

        for item in rows:
            item["score"] = item["volume"] / max_volume

    rows.sort(key=lambda x: x["score"], reverse=True)

    symbols = [
        item["base"] + C.QUOTE_ASSET
        for item in rows[:C.UNIVERSE_SIZE]
    ]

    UNIVERSE_CACHE.update(
        at=now,
        symbols=symbols,
    )

    log.info("Selected universe: %s", ", ".join(symbols))

    return symbols


# -------------------- Candles --------------------

def parse_candle(raw):
    return {
        "time": int(raw[0]),
        "close_time": int(raw[6]),
        "o": float(raw[1]),
        "h": float(raw[2]),
        "l": float(raw[3]),
        "c": float(raw[4]),
        "v": float(raw[5]),
    }


def fetch_5m_candles(symbol, limit):
    raw = api_get(
        C.BINANCE_KLINES,
        {
            "symbol": symbol,
            "interval": "5m",
            "limit": min(limit, 1500),
        },
    )

    now_ms = int(time.time() * 1000)

    candles = [
        parse_candle(item)
        for item in raw
        if int(item[6]) < now_ms
    ]

    return candles


def aggregate_10m(candles):
    buckets = {}

    for candle in candles:
        bucket = candle["time"] // 600000

        buckets.setdefault(bucket, []).append(candle)

    result = []
    now_ms = int(time.time() * 1000)

    for bucket in sorted(buckets):
        group = sorted(
            buckets[bucket],
            key=lambda x: x["time"],
        )

        # A complete 10m candle must contain exactly two
        # consecutive 5m candles aligned to the 10m boundary.
        if len(group) != 2:
            continue

        start = bucket * 600000

        if group[0]["time"] != start:
            continue

        if group[1]["time"] != start + 300000:
            continue

        if group[1]["close_time"] >= now_ms:
            continue

        result.append({
            "time": start,
            "close_time": group[1]["close_time"],
            "o": group[0]["o"],
            "h": max(x["h"] for x in group),
            "l": min(x["l"] for x in group),
            "c": group[1]["c"],
            "v": group[0]["v"] + group[1]["v"],
        })

    return result


def candles(symbol, timeframe):
    if timeframe == "5m":
        return fetch_5m_candles(symbol, C.KLINES_LIMIT)

    if timeframe == "10m":
        raw = fetch_5m_candles(
            symbol,
            min(C.KLINES_LIMIT * 2 + 10, 1500),
        )
        return aggregate_10m(raw)

    if timeframe == "15m":
        raw = api_get(
            C.BINANCE_KLINES,
            {
                "symbol": symbol,
                "interval": "15m",
                "limit": C.KLINES_LIMIT,
            },
        )

        now_ms = int(time.time() * 1000)

        return [
            parse_candle(item)
            for item in raw
            if int(item[6]) < now_ms
        ]

    raise ValueError(f"Unsupported timeframe: {timeframe}")


# -------------------- Indicators --------------------

def ema(values, period):
    if len(values) < period:
        return None

    multiplier = 2 / (period + 1)
    result = sum(values[:period]) / period

    for value in values[period:]:
        result = value * multiplier + result * (1 - multiplier)

    return result


def rsi(values, period=14):
    if len(values) <= period:
        return None

    changes = [
        values[i] - values[i - 1]
        for i in range(1, len(values))
    ]

    gains = sum(max(x, 0) for x in changes[:period]) / period
    losses = sum(max(-x, 0) for x in changes[:period]) / period

    for change in changes[period:]:
        gains = (
            gains * (period - 1) + max(change, 0)
        ) / period

        losses = (
            losses * (period - 1) + max(-change, 0)
        ) / period

    if losses == 0:
        return 100.0

    return 100 - 100 / (1 + gains / losses)


# -------------------- Strategy engine --------------------

def analyze(symbol, timeframe):
    data = candles(symbol, timeframe)

    lookback = C.BREAKOUT_LOOKBACK

    if len(data) < lookback + 10:
        return None

    closes = [x["c"] for x in data]

    rsi_value = rsi(closes)
    ema20 = ema(closes, 20)
    ema50 = ema(closes, 50)

    if None in (rsi_value, ema20, ema50):
        return None

    # Sequence:
    # -3 = breakout candle
    # -2 = pullback candle
    # -1 = push-gap confirmation candle
    breakout_candle = data[-3]
    pullback_candle = data[-2]
    last = data[-1]

    previous_range = data[-(lookback + 3):-3]

    if len(previous_range) < lookback:
        return None

    range_high = max(x["h"] for x in previous_range)
    range_low = min(x["l"] for x in previous_range)

    avg_volume = sum(
        x["v"] for x in previous_range
    ) / len(previous_range)

    avg_range = sum(
        x["h"] - x["l"] for x in previous_range
    ) / len(previous_range)

    if avg_range <= 0 or avg_volume <= 0:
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
        bull = direction == "LONG"

        if bull and not C.ENABLE_LONG:
            continue

        if not bull and not C.ENABLE_SHORT:
            continue

        if bull:
            breakout_level = range_high

            breakout = (
                breakout_candle["c"] > breakout_level
            )

            pullback = (
                pullback_candle["l"]
                <= breakout_level * (1 + C.PULLBACK_TOLERANCE)
                and pullback_candle["c"] >= breakout_level
            )

            push_gap = (
                last["l"] > breakout_candle["h"]
                and last["c"] > last["o"]
                and last["c"] > pullback_candle["h"]
            )

            sweep_level = min(
                x["l"] for x in data[-8:-3]
            )

            sweep = (
                pullback_candle["l"] < sweep_level
                and pullback_candle["c"] > sweep_level
            )

            trend = last["c"] > ema50
            momentum = (
                last["c"] > ema20 > ema50
                and 50 <= rsi_value <= 75
            )

            stop_reference = min(
                pullback_candle["l"],
                breakout_level,
            )

        else:
            breakout_level = range_low

            breakout = (
                breakout_candle["c"] < breakout_level
            )

            pullback = (
                pullback_candle["h"]
                >= breakout_level * (1 - C.PULLBACK_TOLERANCE)
                and pullback_candle["c"] <= breakout_level
            )

            push_gap = (
                last["h"] < breakout_candle["l"]
                and last["c"] < last["o"]
                and last["c"] < pullback_candle["l"]
            )

            sweep_level = max(
                x["h"] for x in data[-8:-3]
            )

            sweep = (
                pullback_candle["h"] > sweep_level
                and pullback_candle["c"] < sweep_level
            )

            trend = last["c"] < ema50
            momentum = (
                last["c"] < ema20 < ema50
                and 25 <= rsi_value <= 50
            )

            stop_reference = max(
                pullback_candle["h"],
                breakout_level,
            )

        breakout_spike = (
            breakout if not C.ENABLE_SPIKE
            else breakout and spike
        )

        checks = [
            breakout_spike,
            pullback if C.ENABLE_PULLBACK else True,
            push_gap if C.ENABLE_PUSH_GAP else True,
            sweep,
            trend,
            momentum,
        ]

        weights = [25, 20, 20, 10, 15, 10]

        score = sum(
            weight
            for weight, passed in zip(weights, checks)
            if passed
        )

        confirmations = sum(bool(x) for x in checks)

        if score < C.MIN_SIGNAL_SCORE:
            continue

        if C.REQUIRE_MULTI_CONFIRMATION and confirmations < 3:
            continue

        entry = last["c"]

        if bull:
            stop = stop_reference * (1 - C.STOP_BUFFER)
        else:
            stop = stop_reference * (1 + C.STOP_BUFFER)

        risk = abs(entry - stop)

        if risk <= 0 or not math.isfinite(risk):
            continue

        sign = 1 if bull else -1

        candidates.append({
            "symbol": symbol,
            "direction": direction,
            "timeframe": timeframe,
            "score": score,
            "confirmations": confirmations,
            "entry": entry,
            "stop": stop,
            "risk": risk,
            "tp1": entry + sign * risk * C.TP1_R,
            "tp2": entry + sign * risk * C.TP2_R,
            "final": entry + sign * risk * C.FINAL_TP_R,
            "rsi": rsi_value,
            "candle_time": last["time"],
        })

    if not candidates:
        return None

    return max(candidates, key=lambda x: x["score"])


# -------------------- Signal message --------------------

def format_signal(signal):
    return (
        f"🚨 CRYPTO SIGNAL 🚨\n\n"
        f"Coin: {signal['symbol']}\n"
        f"Direction: {signal['direction']}\n"
        f"Timeframe: {signal['timeframe']}\n"
        f"Score: {signal['score']}/100\n"
        f"Confirmations: {signal['confirmations']}/6\n\n"
        f"Entry: {signal['entry']:.8g}\n"
        f"Stop Loss: {signal['stop']:.8g}\n\n"
        f"TP1 (1R): {signal['tp1']:.8g}\n"
        f"TP2 (2R): {signal['tp2']:.8g}\n"
        f"Final TP (50R): {signal['final']:.8g}\n\n"
        f"RSI(14): {signal['rsi']:.1f}\n\n"
        f"Management plan:\n"
        f"At TP2: close {C.TP2_CLOSE_PERCENT}% of the position.\n"
        f"Move the remaining stop loss to breakeven.\n\n"
        f"Confirmation candle: "
        f"{datetime.fromtimestamp(signal['candle_time'] / 1000, timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}\n\n"
        f"⚠️ Analysis only. No trades are opened automatically.\n"
        f"50R is a target calculation, not a prediction."
    )


# -------------------- Daily limits --------------------

def daily_count():
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    if STATE.get("daily", {}).get("date") != today:
        STATE["daily"] = {
            "date": today,
            "count": 0,
        }
        save_state()

    return int(STATE["daily"].get("count", 0))


# -------------------- Market scanner --------------------

def scan_market():
    if not STATE.get("chats"):
        return

    if daily_count() >= C.MAX_SIGNALS_PER_DAY:
        return

    symbols = get_universe()

    for symbol in symbols:
        if daily_count() >= C.MAX_SIGNALS_PER_DAY:
            break

        for timeframe in C.TIMEFRAMES:
            if daily_count() >= C.MAX_SIGNALS_PER_DAY:
                break

            try:
                signal = analyze(symbol, timeframe)

                if not signal:
                    continue

                day = datetime.now(timezone.utc).strftime("%Y-%m-%d")

                key = (
                    f"{day}:{symbol}:"
                    f"{timeframe}:{signal['direction']}"
                )

                if key in STATE.setdefault("sent", {}):
                    continue

                message = format_signal(signal)
                sent_to_at_least_one_chat = False

                for chat_id in list(STATE["chats"]):
                    try:
                        tg_send(chat_id, message)
                        sent_to_at_least_one_chat = True

                    except Exception:
                        log.exception(
                            "Telegram send failed for chat %s",
                            chat_id,
                        )

                if not sent_to_at_least_one_chat:
                    continue

                STATE["sent"][key] = int(time.time())
                STATE["daily"]["count"] = daily_count() + 1

                max_saved = C.MAX_SAVED_SIGNAL_IDS_PER_CHAT

                if len(STATE["sent"]) > max_saved:
                    STATE["sent"] = dict(
                        list(STATE["sent"].items())[-max_saved:]
                    )

                save_state()

                log.info(
                    "Signal sent: %s %s %s score=%s",
                    symbol,
                    timeframe,
                    signal["direction"],
                    signal["score"],
                )

            except requests.RequestException:
                log.exception(
                    "%s %s market-data/network error",
                    symbol,
                    timeframe,
                )

            except Exception:
                log.exception(
                    "%s %s signal scan failed",
                    symbol,
                    timeframe,
                )

            # Small pause to reduce API pressure.
            time.sleep(0.15)


# -------------------- Main loop --------------------

def main():
    load_state()

    log.info(
        "Crypto Signal Bot V2 started. "
        "Timeframes=%s scan_interval=%ss",
        ",".join(C.TIMEFRAMES),
        C.SCAN_INTERVAL_SECONDS,
    )

    next_scan = 0

    while True:
        try:
            handle_updates()

            if time.time() >= next_scan:
                scan_market()
                next_scan = time.time() + C.SCAN_INTERVAL_SECONDS

        except requests.Timeout:
            log.warning("Request timed out. Retrying shortly.")
            time.sleep(3)

        except requests.RequestException:
            log.exception("Network/API request failed.")
            time.sleep(5)

        except Exception:
            log.exception("Main loop error.")
            time.sleep(5)


if __name__ == "__main__":
    main()
