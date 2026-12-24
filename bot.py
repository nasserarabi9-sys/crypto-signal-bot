"""Crypto Signal Bot V3
Binance USDT-M Futures market scanner.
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

log = logging.getLogger("crypto-signal-v3")

if not C.TELEGRAM_BOT_TOKEN:
    raise RuntimeError("TELEGRAM_BOT_TOKEN is missing")

TG = f"https://api.telegram.org/bot{C.TELEGRAM_BOT_TOKEN}"

SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "CryptoSignalBotV3/3.0"
})

STATE_PATH = Path(C.STATE_FILE)

STATE = {
    "chats": [],
    "offset": 0,
    "sent": {},
    "daily": {
        "date": "",
        "count": 0
    }
}

UNIVERSE_CACHE = {
    "at": 0,
    "symbols": []
}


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

                log.warning(
                    "API rate limit. Waiting %.1f seconds",
                    wait
                )

                time.sleep(min(wait, 60))
                continue

            response.raise_for_status()
            return response.json()

        except requests.RequestException:

            if attempt == attempts - 1:
                raise

            wait = C.API_RETRY_DELAY * (attempt + 1)

            log.warning(
                "API request failed. Retry in %s seconds",
                wait
            )

            time.sleep(wait)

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
        raise RuntimeError(
            f"Telegram error: {result}"
        )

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

        if isinstance(saved, dict):

            for key in STATE:
                if key in saved:
                    STATE[key] = saved[key]

        if not isinstance(STATE.get("chats"), list):
            STATE["chats"] = []

        if not isinstance(STATE.get("sent"), dict):
            STATE["sent"] = {}

        if not isinstance(STATE.get("daily"), dict):
            STATE["daily"] = {
                "date": "",
                "count": 0
            }

        if not isinstance(STATE.get("offset"), int):
            STATE["offset"] = 0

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


def daily_count():

    today = datetime.now(
        timezone.utc
    ).strftime("%Y-%m-%d")

    if STATE["daily"].get("date") != today:

        STATE["daily"] = {
            "date": today,
            "count": 0
        }

        save_state()

    return int(STATE["daily"].get("count", 0))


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

        chat_id = (
            message.get("chat") or {}
        ).get("id")

        text = (
            message.get("text") or ""
        ).strip()

        command = (
            text.split()[0].lower()
            if text else ""
        )

        if not chat_id:
            continue

        if command in ("/start", "/help"):

            if chat_id not in STATE["chats"]:
                STATE["chats"].append(chat_id)

            tg_send(
                chat_id,
                "✅ Crypto Signal Bot V3 connected.\n\n"
                "Exchange: Binance USDT-M Futures\n"
                "Market: All eligible USDT perpetual pairs\n"
                "Timeframes: 5m, 10m, 15m\n"
                "Strategy: Breakout + Spike + Pullback + Push Gap\n"
                "Directions: LONG and SHORT\n\n"
                "TP1: 1R\n"
                "TP2: 2R\n"
                "Final TP: 50R\n"
                "At TP2: Close 50% and move stop to breakeven.\n\n"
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
                f"Timeframes: {', '.join(C.TIMEFRAMES)}\n"
                f"Signals today: "
                f"{daily_count()}/{C.MAX_SIGNALS_PER_DAY}\n"
                f"Scan interval: "
                f"{C.SCAN_INTERVAL_SECONDS} seconds"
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


# ==================== Market Universe ====================

def get_universe():

    now = time.time()

    if (
        UNIVERSE_CACHE["symbols"]
        and now - UNIVERSE_CACHE["at"]
        < C.UNIVERSE_CACHE_SECONDS
    ):
        return UNIVERSE_CACHE["symbols"]

    log.info("Refreshing Binance Futures market universe")

    exchange = api_get(C.BINANCE_EXCHANGE_INFO)

    tradable = {}

    for item in exchange.get("symbols", []):

        if item.get("quoteAsset") != C.QUOTE_ASSET:
            continue

        if item.get("status") != "TRADING":
            continue

        if item.get("contractType") != "PERPETUAL":
            continue

        if item.get("baseAsset") in C.EXCLUDED_BASE_ASSETS:
            continue

        symbol = item.get("symbol")

        if symbol:
            tradable[symbol] = item.get("baseAsset")

    tickers = api_get(C.BINANCE_TICKER_24H)

    volumes = {}

    for ticker in tickers:

        symbol = ticker.get("symbol", "")

        if symbol not in tradable:
            continue

        try:
            volume = float(
                ticker.get("quoteVolume", 0)
            )

        except (TypeError, ValueError):
            continue

        if (
            math.isfinite(volume)
            and volume >= C.MIN_24H_QUOTE_VOLUME_USDT
        ):
            volumes[symbol] = volume

    if not volumes:
        raise RuntimeError(
            "No eligible Binance Futures pairs found"
        )

    # Optional market-cap ranking.
    market_caps = {}

    try:

        markets = api_get(
            C.COINGECKO_URL,
            {
                "vs_currency": "usd",
                "order": "market_cap_desc",
                "per_page": 250,
                "page": 1,
                "sparkline": "false"
            }
        )

        matches = {}

        for coin in markets:

            base = (
                coin.get("symbol") or ""
            ).upper()

            cap = coin.get("market_cap") or 0

            if base not in tradable.values():
                continue

            if cap > 0:
                matches.setdefault(
                    base, []
                ).append(float(cap))

        market_caps = {
            base: caps[0]
            for base, caps in matches.items()
            if len(caps) == 1
        }

    except Exception:
        log.warning(
            "CoinGecko unavailable; ranking by volume"
        )

    max_volume = max(volumes.values())

    max_cap = (
        max(market_caps.values())
        if market_caps else 0
    )

    ranked = []

    for symbol, volume in volumes.items():

        base = tradable[symbol]

        volume_score = volume / max_volume

        if max_cap and base in market_caps:

            score = (
                C.MARKET_CAP_WEIGHT
                * market_caps[base] / max_cap
                +
                C.VOLUME_WEIGHT * volume_score
            )

        else:
            score = volume_score

        ranked.append((score, volume, symbol))

    ranked.sort(
        key=lambda x: (x[0], x[1]),
        reverse=True
    )

    symbols = [
        item[2] for item in ranked
    ]

    # Zero means no symbol-count limit.
    if C.UNIVERSE_SIZE > 0:
        symbols = symbols[:C.UNIVERSE_SIZE]

    UNIVERSE_CACHE.update(
        at=now,
        symbols=symbols
    )

    log.info(
        "Eligible Binance pairs: %s",
        len(symbols)
    )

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

    if interval not in ("5m", "10m", "15m"):
        raise ValueError(
            f"Unsupported timeframe: {interval}"
        )

    now_ms = int(time.time() * 1000)

    # Native Binance intervals.
    if interval in ("5m", "15m"):

        raw = fetch_raw_candles(
            symbol,
            interval
        )

        result = []

        for row in raw:

            if int(row[6]) >= now_ms:
                continue

            result.append(parse_candle(row))

        return result

    # Binance does not provide native 10m candles.
    # Build 10m candles from two consecutive 5m candles.

    raw = fetch_raw_candles(
        symbol,
        "5m"
    )

    groups = {}

    ten_minutes = 10 * 60 * 1000
    five_minutes = 5 * 60 * 1000

    for row in raw:

        candle = parse_candle(row)

        if candle["close_time"] >= now_ms:
            continue

        group_time = (
            candle["time"] // ten_minutes
        ) * ten_minutes

        groups.setdefault(
            group_time, []
        ).append(candle)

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

    value = sum(
        values[:period]
    ) / period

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

    gains = (
        sum(max(x, 0) for x in changes[:period])
        / period
    )

    losses = (
        sum(max(-x, 0) for x in changes[:period])
        / period
    )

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

    return 100 - (
        100 / (1 + gains / losses)
    )


# ==================== Strategy Engine ====================

def analyze(symbol, timeframe):

    data = candles(symbol, timeframe)

    lookback = C.BREAKOUT_LOOKBACK

    if len(data) < lookback + 50:
        return None

    # Three-candle sequence:
    # Breakout -> Pullback -> Confirmation

    breakout_candle = data[-3]
    pullback_candle = data[-2]
    confirm = data[-1]

    prior = data[
        -(lookback + 3):-3
    ]

    if len(prior) < lookback:
        return None

    range_high = max(
        item["h"] for item in prior
    )

    range_low = min(
        item["l"] for item in prior
    )

    avg_volume = sum(
        item["v"] for item in prior
    ) / len(prior)

    avg_range = sum(
        item["h"] - item["l"]
        for item in prior
    ) / len(prior)

    if avg_volume <= 0 or avg_range <= 0:
        return None

    closes = [
        item["c"] for item in data
    ]

    ema20 = ema(closes, 20)
    ema50 = ema(closes, 50)
    rsi_value = rsi(closes)

    if (
        ema20 is None
        or ema50 is None
        or rsi_value is None
    ):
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

        level = (
            range_high if bullish
            else range_low
        )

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
                <= level * (
                    1 + C.PULLBACK_TOLERANCE
                )
                and
                pullback_candle["c"] >= level
            )

            push_gap = (
                confirm["l"] > breakout_candle["h"]
                and confirm["c"] > confirm["o"]
                and confirm["c"] > pullback_candle["h"]
            )

            trend = (
                confirm["c"] > ema20 > ema50
            )

            momentum = (
                50 <= rsi_value <= 75
            )

            stop_anchor = min(
                pullback_candle["l"],
                level
            )

        else:

            pullback = (
                pullback_candle["h"]
                >= level * (
                    1 - C.PULLBACK_TOLERANCE
                )
                and
                pullback_candle["c"] <= level
            )

            push_gap = (
                confirm["h"] < breakout_candle["l"]
                and confirm["c"] < confirm["o"]
                and confirm["c"] < pullback_candle["l"]
            )

            trend = (
                confirm["c"] < ema20 < ema50
            )

            momentum = (
                25 <= rsi_value <= 50
            )

            stop_anchor = max(
                pullback_candle["h"],
                level
            )

        if C.ENABLE_PULLBACK and not pullback:
            continue

        if C.ENABLE_PUSH_GAP and not push_gap:
            continue

        checks = [
            breakout and spike,
            pullback,
            push_gap,
            trend,
            momentum
        ]

        weights = [
            35,
            25,
            25,
            10,
            5
        ]

        score = sum(
            weight
            for weight, passed in zip(
                weights, checks
            )
            if passed
        )

        if score < C.MIN_SIGNAL_SCORE:
            continue

        entry = confirm["c"]

        if bullish:

            stop = (
                stop_anchor
                * (1 - C.STOP_BUFFER)
            )

        else:

            stop = (
                stop_anchor
                * (1 + C.STOP_BUFFER)
            )

        risk = abs(entry - stop)

        if (
            risk <= 0
            or not math.isfinite(risk)
        ):
            continue

        sign = 1 if bullish else -1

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
            "candle_time": confirm["time"]
        })

    return (
        max(
            candidates,
            key=lambda x: x["score"]
        )
        if candidates else None
    )


# ==================== Signal Formatting ====================

def format_signal(signal):

    candle_time = datetime.fromtimestamp(
        signal["candle_time"] / 1000,
        timezone.utc
    )

    if C.MOVE_STOP_TO_BREAKEVEN:

        management = (
            f"At TP2: close "
            f"{C.TP2_CLOSE_PERCENT}% manually "
            "and move remaining stop to breakeven."
        )

    else:

        management = (
            f"At TP2: close "
            f"{C.TP2_CLOSE_PERCENT}% manually."
        )

    return (
        "🚨 CRYPTO SIGNAL V3 🚨\n\n"
        f"Coin: {signal['symbol']}\n"
        f"Direction: {signal['direction']}\n"
        f"Timeframe: {signal['timeframe']}\n"
        f"Score: {signal['score']}/100\n\n"
        f"Entry: {signal['entry']:.8g}\n"
        f"Stop Loss: {signal['stop']:.8g}\n\n"
        f"TP1 (1R): {signal['tp1']:.8g}\n"
        f"TP2 (2R): {signal['tp2']:.8g}\n"
        f"Final TP (50R): {signal['final']:.8g}\n\n"
        f"RSI(14): {signal['rsi']:.1f}\n"
        f"Confirmation candle: "
        f"{candle_time:%Y-%m-%d %H:%M UTC}\n\n"
        f"Management: {management}\n\n"
        "⚠️ Analysis only. No automatic trading.\n"
        "50R is a mathematical target, not a prediction."
    )


# ==================== Market Scanner ====================

def scan_market():

    if not STATE["chats"]:
        return

    if daily_count() >= C.MAX_SIGNALS_PER_DAY:
        return

    symbols = get_universe()

    log.info(
        "Starting scan of %s eligible pairs",
        len(symbols)
    )

    for symbol in symbols:

        if daily_count() >= C.MAX_SIGNALS_PER_DAY:
            break

        for timeframe in C.TIMEFRAMES:

            if daily_count() >= C.MAX_SIGNALS_PER_DAY:
                break

            try:

                signal = analyze(
                    symbol,
                    timeframe
                )

                if signal is None:
                    continue

                day = datetime.now(
                    timezone.utc
                ).strftime("%Y-%m-%d")

                key = (
                    f"{day}:{symbol}:"
                    f"{timeframe}:"
                    f"{signal['direction']}"
                )

                if key in STATE["sent"]:
                    continue

                message = format_signal(signal)

                delivered = False

                for chat_id in list(STATE["chats"]):

                    try:

                        tg_send(
                            chat_id,
                            message
                        )

                        delivered = True

                    except Exception:

                        log.exception(
                            "Telegram delivery failed: %s",
                            chat_id
                        )

                if not delivered:
                    continue

                STATE["sent"][key] = int(time.time())

                STATE["daily"]["count"] = (
                    daily_count() + 1
                )

                if (
                    len(STATE["sent"])
                    > C.MAX_SAVED_SIGNAL_IDS
                ):

                    STATE["sent"] = dict(
                        list(
                            STATE["sent"].items()
                        )[-C.MAX_SAVED_SIGNAL_IDS:]
                    )

                save_state()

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
        "Crypto Signal Bot V3 started. "
        "Timeframes=%s Scan=%ss",
        ",".join(C.TIMEFRAMES),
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

            log.warning(
                "Request timeout; retrying"
            )

            time.sleep(3)

        except requests.RequestException:

            log.exception(
                "Network/API error"
            )

            time.sleep(5)

        except Exception:

            log.exception(
                "Main loop error"
            )

            time.sleep(5)


if __name__ == "__main__":
    main()
