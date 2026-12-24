
"""Telegram-only Crypto Signal Bot V2.
No order placement or exchange trading.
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
        "TELEGRAM_BOT_TOKEN is missing from hosting environment variables"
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


def api_post(url, data):
    response = SESSION.post(
        url,
        json=data,
        timeout=C.REQUEST_TIMEOUT,
    )
    response.raise_for_status()

    result = response.json()

    if not result.get("ok"):
        raise RuntimeError(
            f"Telegram API returned an unsuccessful response: {result}"
        )

    return result


# -------------------- State --------------------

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
            STATE["daily"] = {"date": "", "count": 0}

        if not isinstance(STATE.get("offset"), int):
            STATE["offset"] = 0

    except Exception:
        log.exception(
            "Could not load state; starting with fresh state"
        )


def save_state():
    temp_path = STATE_PATH.with_suffix(".tmp")

    temp_path.write_text(
        json.dumps(STATE, ensure_ascii=False),
        encoding="utf-8",
    )

    temp_path.replace(STATE_PATH)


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


def daily_count():
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    if STATE.get("daily", {}).get("date") != today:
        STATE["daily"] = {
            "date": today,
            "count": 0,
        }
        save_state()

    return int(STATE["daily"].get("count", 0))


def handle_updates():
    result = api_get(
        f"{TG}/getUpdates",
        {
            "offset": STATE["offset"] + 1,
            "timeout": C.TELEGRAM_LONG_POLL_SECONDS,
        },
        timeout=C.TELEGRAM_LONG_POLL_SECONDS + 10,
    )

    for update in result.get("result", []):
        STATE["offset"] = max(
            STATE["offset"],
            int(update.get("update_id", 0)),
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
                "✅ Crypto Signal Bot V2 connected.\n\n"
                "Timeframes: 5m and 15m\n"
                "Strategy: Breakout + Spike + Pullback + Push Gap\n"
                "Directions: LONG and SHORT\n\n"
                "This bot sends analysis only. "
                "It never opens or manages trades.\n\n"
                "/start - Subscribe\n"
                "/status - Bot status\n"
                "/stop - Unsubscribe",
            )

        elif command == "/status":
            tg_send(
                chat_id,
                "✅ Bot is running\n"
                f"Subscribed chats: {len(STATE['chats'])}\n"
                f"Timeframes: {', '.join(C.TIMEFRAMES)}\n"
                f"Signals today: "
                f"{daily_count()}/{C.MAX_SIGNALS_PER_DAY}\n"
                f"Scan interval: {C.SCAN_INTERVAL_SECONDS} seconds",
            )

        elif command == "/stop":
            if chat_id in STATE["chats"]:
                STATE["chats"].remove(chat_id)

            tg_send(
                chat_id,
                "You are unsubscribed. "
                "Send /start to subscribe again.",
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

    tradable = {
        item["baseAsset"]
        for item in exchange.get("symbols", [])
        if item.get("quoteAsset") == C.QUOTE_ASSET
        and item.get("status") == "TRADING"
        and item.get("contractType") == "PERPETUAL"
        and item.get("baseAsset") not in C.EXCLUDED_BASE_ASSETS
    }

    tickers = api_get(C.BINANCE_TICKER_24H)

    volumes = {}

    for ticker in tickers:
        pair = ticker.get("symbol", "")

        if not pair.endswith(C.QUOTE_ASSET):
            continue

        base = pair[:-len(C.QUOTE_ASSET)]

        if base not in tradable:
            continue

        try:
            quote_volume = float(ticker.get("quoteVolume", 0))

            if quote_volume >= C.MIN_24H_QUOTE_VOLUME_USDT:
                volumes[base] = quote_volume

        except (TypeError, ValueError):
            continue

    if not volumes:
        raise RuntimeError(
            "No eligible USDT perpetual pairs found on Binance"
        )

    # CoinGecko symbols are not unique.
    # Only use market-cap values for symbols with exactly one match.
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

        matches = {}

        for coin in markets:
            base = (coin.get("symbol") or "").upper()
            cap = coin.get("market_cap") or 0

            if base in volumes and cap > 0:
                matches.setdefault(base, []).append(float(cap))

        market_caps = {
            base: caps[0]
            for base, caps in matches.items()
            if len(caps) == 1
        }

    except requests.RequestException:
        log.warning(
            "CoinGecko unavailable; ranking by Binance quote volume"
        )

    max_volume = max(volumes.values())
    max_cap = max(market_caps.values()) if market_caps else 0

    ranked = []

    for base, volume in volumes.items():
        volume_score = volume / max_volume

        if max_cap and base in market_caps:
            score = (
                C.MARKET_CAP_WEIGHT
                * (market_caps[base] / max_cap)
                + C.VOLUME_WEIGHT * volume_score
            )
        else:
            score = volume_score

        ranked.append((score, base))

    ranked.sort(reverse=True)

    symbols = [
        base + C.QUOTE_ASSET
        for _, base in ranked[:C.UNIVERSE_SIZE]
    ]

    UNIVERSE_CACHE.update(
        at=now,
        symbols=symbols,
    )

    log.info(
        "Selected universe: %s",
        ", ".join(symbols),
    )

    return symbols


# -------------------- Candles --------------------

def candles(symbol, interval):
    if interval not in ("5m", "15m"):
        raise ValueError(
            f"Unsupported timeframe: {interval}"
        )

    raw = api_get(
        C.BINANCE_KLINES,
        {
            "symbol": symbol,
            "interval": interval,
            "limit": C.KLINES_LIMIT,
        },
    )

    now_ms = int(time.time() * 1000)
    result = []

    # Keep only fully closed candles.
    for row in raw:
        if int(row[6]) >= now_ms:
            continue

        result.append({
            "time": int(row[0]),
            "close_time": int(row[6]),
            "o": float(row[1]),
            "h": float(row[2]),
            "l": float(row[3]),
            "c": float(row[4]),
            "v": float(row[5]),
        })

    return result


# -------------------- Indicators --------------------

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

    return 100 - 100 / (1 + gains / losses)


# -------------------- Strategy engine --------------------

def analyze(symbol, timeframe):
    data = candles(symbol, timeframe)

    lookback = C.BREAKOUT_LOOKBACK

    if len(data) < lookback + 10:
        return None

    # Sequence:
    # breakout candle -> pullback candle -> push-gap confirmation
    breakout_candle = data[-3]
    pullback_candle = data[-2]
    confirm = data[-1]

    prior = data[-(lookback + 3):-3]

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
        item["h"] - item["l"] for item in prior
    ) / len(prior)

    if avg_volume <= 0 or avg_range <= 0:
        return None

    closes = [item["c"] for item in data]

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

            push_gap = (
                confirm["l"] > breakout_candle["h"]
                and confirm["c"] > confirm["o"]
                and confirm["c"] > pullback_candle["h"]
            )

            trend = confirm["c"] > ema20 > ema50
            momentum = 50 <= rsi_value <= 75

            stop_anchor = min(
                pullback_candle["l"],
                level,
            )

        else:
            pullback = (
                pullback_candle["h"]
                >= level * (1 - C.PULLBACK_TOLERANCE)
                and pullback_candle["c"] <= level
            )

            push_gap = (
                confirm["h"] < breakout_candle["l"]
                and confirm["c"] < confirm["o"]
                and confirm["c"] < pullback_candle["l"]
            )

            trend = confirm["c"] < ema20 < ema50
            momentum = 25 <= rsi_value <= 50

            stop_anchor = max(
                pullback_candle["h"],
                level,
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
            momentum,
        ]

        weights = [35, 25, 25, 10, 5]

        score = sum(
            weight
            for weight, passed in zip(weights, checks)
            if passed
        )

        if score < C.MIN_SIGNAL_SCORE:
            continue

        entry = confirm["c"]

        if bullish:
            stop = stop_anchor * (1 - C.STOP_BUFFER)
        else:
            stop = stop_anchor * (1 + C.STOP_BUFFER)

        risk = abs(entry - stop)

        if risk <= 0 or not math.isfinite(risk):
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
            "candle_time": confirm["time"],
        })

    return (
        max(candidates, key=lambda item: item["score"])
        if candidates else None
    )


# -------------------- Signal message --------------------

def format_signal(signal):
    candle_time = datetime.fromtimestamp(
        signal["candle_time"] / 1000,
        timezone.utc,
    )

    if C.MOVE_STOP_TO_BREAKEVEN:
        management = (
            f"At TP2: manually close {C.TP2_CLOSE_PERCENT}% "
            "of the position and move the remaining stop "
            "to breakeven."
        )
    else:
        management = (
            f"At TP2: manually close "
            f"{C.TP2_CLOSE_PERCENT}% of the position."
        )

    return (
        f"🚨 CRYPTO SIGNAL 🚨\n\n"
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
        f"Management plan: {management}\n\n"
        f"⚠️ Analysis only. No trades are opened or "
        f"managed automatically.\n"
        f"50R is a mathematical target, not a prediction."
    )


# -------------------- Market scanner --------------------

def scan_market():
    if not STATE["chats"]:
        return

    if daily_count() >= C.MAX_SIGNALS_PER_DAY:
        return

    for symbol in get_universe():
        if daily_count() >= C.MAX_SIGNALS_PER_DAY:
            break

        for timeframe in C.TIMEFRAMES:
            if daily_count() >= C.MAX_SIGNALS_PER_DAY:
                break

            try:
                signal = analyze(symbol, timeframe)

                if signal is None:
                    continue

                day = datetime.now(
                    timezone.utc
                ).strftime("%Y-%m-%d")

                key = (
                    f"{day}:{symbol}:"
                    f"{timeframe}:{signal['direction']}"
                )

                if key in STATE["sent"]:
                    continue

                delivered = False
                message = format_signal(signal)

                for chat_id in list(STATE["chats"]):
                    try:
                        tg_send(chat_id, message)
                        delivered = True

                    except Exception:
                        log.exception(
                            "Could not send signal to chat %s",
                            chat_id,
                        )

                if not delivered:
                    continue

                STATE["sent"][key] = int(time.time())

                STATE["daily"]["count"] = (
                    daily_count() + 1
                )

                if len(STATE["sent"]) > C.MAX_SAVED_SIGNAL_IDS:
                    STATE["sent"] = dict(
                        list(STATE["sent"].items())[
                            -C.MAX_SAVED_SIGNAL_IDS:
                        ]
                    )

                save_state()

                log.info(
                    "Signal sent: %s %s %s",
                    symbol,
                    timeframe,
                    signal["direction"],
                )

            except requests.RequestException:
                log.exception(
                    "Market data/network error for %s %s",
                    symbol,
                    timeframe,
                )

            except Exception:
                log.exception(
                    "Signal scan failed for %s %s",
                    symbol,
                    timeframe,
                )

            time.sleep(0.15)


# -------------------- Main loop --------------------

def main():
    load_state()

    log.info(
        "Crypto Signal Bot V2 started; "
        "timeframes=%s; scan=%ss",
        ",".join(C.TIMEFRAMES),
        C.SCAN_INTERVAL_SECONDS,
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
            log.warning("Request timed out; retrying")
            time.sleep(3)

        except requests.RequestException:
            log.exception("Network/API request failed")
            time.sleep(5)

        except Exception:
            log.exception("Main loop error")
            time.sleep(5)


if __name__ == "__main__":
    main()
