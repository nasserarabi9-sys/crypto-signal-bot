
import json
import logging
import math
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import requests


# -------------------- Configuration --------------------

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
if not TOKEN:
    raise RuntimeError("TELEGRAM_BOT_TOKEN is missing from environment variables.")

TELEGRAM_API = f"https://api.telegram.org/bot{TOKEN}"
BINANCE_KLINES = "https://fapi.binance.com/fapi/v1/klines"

SYMBOLS = ("BTCUSDT", "ETHUSDT")
TIMEFRAMES = ("5m", "10m", "15m")

SCAN_INTERVAL_SECONDS = 60
CANDLE_LIMIT = 100
REQUEST_TIMEOUT = 15
TELEGRAM_POLL_TIMEOUT = 20

STATE_FILE = Path(os.getenv("BOT_STATE_FILE", "bot_state.json"))

# Position sizing defaults; configurable through environment variables.
CAPITAL = float(os.getenv("CAPITAL", "20"))
RISK_PERCENT = float(os.getenv("RISK_PERCENT", "1"))

# Strategy settings
VOLUME_SPIKE_MULTIPLIER = 1.5
RANGE_SPIKE_MULTIPLIER = 1.2
PULLBACK_TOLERANCE = 0.003
STOP_BUFFER = 0.005

TP1_REWARD_R = 1
TP2_REWARD_R = 2
FINAL_REWARD_R = 50

MAX_SAVED_SIGNALS = 500

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
log = logging.getLogger("crypto_signal_bot")

session = requests.Session()

state = {
    "chat_ids": [],
    "last_update_id": 0,
    "sent_signals": {},
}


# -------------------- Persistent State --------------------

def save_state():
    temp_file = STATE_FILE.with_suffix(".tmp")

    try:
        temp_file.write_text(
            json.dumps(state, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temp_file.replace(STATE_FILE)
    except Exception:
        log.exception("Could not save bot state.")


def load_state():
    global state

    if not STATE_FILE.exists():
        save_state()
        return

    try:
        loaded = json.loads(STATE_FILE.read_text(encoding="utf-8"))

        state["chat_ids"] = loaded.get("chat_ids", [])
        state["last_update_id"] = loaded.get("last_update_id", 0)
        state["sent_signals"] = loaded.get("sent_signals", {})

        if not isinstance(state["chat_ids"], list):
            state["chat_ids"] = []

        if not isinstance(state["sent_signals"], dict):
            state["sent_signals"] = {}

        log.info("Saved state loaded successfully.")

    except Exception:
        log.exception("Could not load saved state.")


# -------------------- HTTP Helpers --------------------

def api_get(url, params=None, timeout=REQUEST_TIMEOUT):
    response = session.get(
        url,
        params=params,
        timeout=timeout,
    )
    response.raise_for_status()
    return response.json()


def telegram_request(method, payload=None, timeout=REQUEST_TIMEOUT):
    url = f"{TELEGRAM_API}/{method}"

    response = session.post(
        url,
        json=payload or {},
        timeout=timeout,
    )
    response.raise_for_status()

    result = response.json()

    if not result.get("ok"):
        raise RuntimeError("Telegram API returned an unsuccessful response.")

    return result.get("result")


# -------------------- Telegram Messaging --------------------

def send_message(chat_id, message):
    try:
        telegram_request(
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": message,
            },
        )
        return True

    except Exception as exc:
        log.error(
            "Telegram send failed: %s",
            type(exc).__name__,
        )
        return False


def help_message():
    return (
        "🤖 Crypto Signal Bot\n\n"
        "Available commands:\n"
        "/start - Register for signals\n"
        "/help - Show commands\n"
        "/status - Bot status\n\n"
        "Enabled coins: BTCUSDT, ETHUSDT\n"
        "Timeframes: 5m, 10m, 15m\n"
        "Scan interval: 60 seconds\n\n"
        "Strategy: Breakout + Spike + Pullback\n"
        "Confirmation: Push + Gap\n"
        "Direction: LONG and SHORT\n\n"
        "Signal only. No automatic trading."
    )


def status_message():
    return (
        "✅ Crypto Signal Bot Status\n\n"
        f"Coins: {len(SYMBOLS)}\n"
        f"Timeframes: {', '.join(TIMEFRAMES)}\n"
        f"Scan interval: {SCAN_INTERVAL_SECONDS} seconds\n"
        f"Registered chats: {len(state['chat_ids'])}\n"
        f"Capital setting: {CAPITAL} USDT\n"
        f"Risk setting: {RISK_PERCENT}%\n"
        "Strategy: Breakout + Spike + Pullback\n"
        "Confirmation: Push + Gap\n"
        "Status: Running"
    )


# -------------------- Telegram Updates --------------------

def handle_updates():
    params = {
        "offset": state["last_update_id"] + 1,
        "timeout": TELEGRAM_POLL_TIMEOUT,
    }

    try:
        updates = api_get(
            f"{TELEGRAM_API}/getUpdates",
            params=params,
            timeout=TELEGRAM_POLL_TIMEOUT + 5,
        )

        for update in updates:
            update_id = update.get("update_id", 0)

            state["last_update_id"] = max(
                state["last_update_id"],
                update_id,
            )

            message = update.get("message", {})
            chat = message.get("chat", {})
            chat_id = chat.get("id")
            text = message.get("text", "")

            if not chat_id or not text:
                continue

            command = text.strip().split()[0].split("@")[0].lower()

            if command == "/start":
                if chat_id not in state["chat_ids"]:
                    state["chat_ids"].append(chat_id)
                    log.info("New Telegram chat registered.")

                save_state()

                send_message(
                    chat_id,
                    "✅ Crypto Signal Bot connected!\n"
                    "BTC and ETH signals are enabled.\n"
                    "Timeframes: 5m, 10m, 15m.\n"
                    "Scanning every 60 seconds.\n\n"
                    "Send /help for commands.",
                )

            elif command == "/help":
                send_message(chat_id, help_message())

            elif command == "/status":
                send_message(chat_id, status_message())

            save_state()

    except requests.RequestException as exc:
        log.error(
            "Telegram update error: %s",
            type(exc).__name__,
        )

    except Exception as exc:
        log.error(
            "Update handler error: %s",
            type(exc).__name__,
        )


# -------------------- Binance Market Data --------------------

def get_candles(symbol, timeframe):
    params = {
        "symbol": symbol,
        "interval": timeframe,
        "limit": CANDLE_LIMIT,
    }

    raw = api_get(BINANCE_KLINES, params=params)

    now_ms = int(time.time() * 1000)
    candles = []

    for item in raw:
        open_time = int(item[0])
        close_time = int(item[6])

        # Ignore unfinished candles.
        if close_time >= now_ms:
            continue

        candles.append({
            "open_time": open_time,
            "close_time": close_time,
            "open": float(item[1]),
            "high": float(item[2]),
            "low": float(item[3]),
            "close": float(item[4]),
            "volume": float(item[5]),
        })

    return candles


# -------------------- 10 Minute Candle Builder --------------------

def to_10m(five_minute_candles):
    """
    Build real 10-minute candles from consecutive completed
    5-minute candles aligned to UTC 10-minute boundaries.
    """

    result = []
    i = 0

    while i + 1 < len(five_minute_candles):
        first = five_minute_candles[i]
        second = five_minute_candles[i + 1]

        aligned = first["open_time"] % 600000 == 0

        consecutive = (
            second["open_time"] == first["open_time"] + 300000
        )

        if aligned and consecutive:
            result.append({
                "open_time": first["open_time"],
                "close_time": second["close_time"],
                "open": first["open"],
                "high": max(first["high"], second["high"]),
                "low": min(first["low"], second["low"]),
                "close": second["close"],
                "volume": first["volume"] + second["volume"],
            })

            i += 2

        else:
            i += 1

    return result


# -------------------- Strategy Engine --------------------

def detect_signal(candles):
    """
    Breakout + Spike + Pullback,
    confirmed by Push + Gap.
    """

    if len(candles) < 40:
        return None

    breakout, pullback, push = candles[-3:]

    ref = candles[-23:-3]

    resistance = max(c["high"] for c in ref)
    support = min(c["low"] for c in ref)

    avg_volume = sum(
        c["volume"] for c in ref
    ) / len(ref)

    avg_range = sum(
        c["high"] - c["low"] for c in ref
    ) / len(ref)

    # Breakout spike confirmation.
    if not (
        breakout["volume"] > avg_volume * VOLUME_SPIKE_MULTIPLIER
        and breakout["high"] - breakout["low"]
        > avg_range * RANGE_SPIKE_MULTIPLIER
    ):
        return None

    entry = push["close"]

    # LONG setup.
    if (
        breakout["close"] > resistance
        and pullback["low"] <= resistance * (1 + PULLBACK_TOLERANCE)
        and pullback["close"] >= resistance
        and push["close"] > push["open"]
        and push["low"] > breakout["high"]
        and push["close"] > pullback["high"]
    ):
        direction, sign = "LONG", 1

        stop = min(
            pullback["low"],
            resistance * (1 - STOP_BUFFER),
        )

    # SHORT setup.
    elif (
        breakout["close"] < support
        and pullback["high"] >= support * (1 - PULLBACK_TOLERANCE)
        and pullback["close"] <= support
        and push["close"] < push["open"]
        and push["high"] < breakout["low"]
        and push["close"] < pullback["low"]
    ):
        direction, sign = "SHORT", -1

        stop = max(
            pullback["high"],
            support * (1 + STOP_BUFFER),
        )

    else:
        return None

    risk = abs(entry - stop)

    if not math.isfinite(risk) or risk <= 0:
        return None

    return {
        "direction": direction,
        "sign": sign,
        "entry": entry,
        "stop": stop,
        "risk": risk,
        "open_time": push["open_time"],
        "close_time": push["close_time"],
    }


# -------------------- Signal Message --------------------

def build_message(symbol, timeframe, s):
    risk_amount = CAPITAL * RISK_PERCENT / 100

    size = min(
        risk_amount / s["risk"] * s["entry"],
        CAPITAL,
    )

    tp1 = (
        s["entry"]
        + s["sign"] * TP1_REWARD_R * s["risk"]
    )

    tp2 = (
        s["entry"]
        + s["sign"] * TP2_REWARD_R * s["risk"]
    )

    tp3 = (
        s["entry"]
        + s["sign"] * FINAL_REWARD_R * s["risk"]
    )

    when = datetime.fromtimestamp(
        s["close_time"] / 1000,
        tz=timezone.utc,
    )

    return (
        f"🚨 CRYPTO SIGNAL 🚨\n\n"
        f"Coin: {symbol}\n"
        f"Direction: {s['direction']}\n"
        f"Timeframe: {timeframe}\n"
        f"Confirmation candle: {when:%Y-%m-%d %H:%M} UTC\n\n"
        f"Entry: {s['entry']:.8g}\n"
        f"Stop Loss: {s['stop']:.8g}\n\n"
        f"TP1 (1R): {tp1:.8g}\n"
        f"TP2 (2R): {tp2:.8g}\n"
        f"TP3 (50R): {tp3:.8g}\n\n"
        f"After TP2:\n"
        f"- Close 50% of position manually.\n"
        f"- Move remaining stop to breakeven.\n\n"
        f"Position size: {size:.4g} USDT\n"
        f"Risk budget: {risk_amount:.4g} USDT\n\n"
        "⚠️ Signal only. No automatic trading.\n"
        "⚠️ Not financial advice."
    )


# -------------------- Market Scanner --------------------

def scan_market():
    if not state["chat_ids"]:
        log.info("No chats registered. Send /start to the bot.")
        return

    for symbol in SYMBOLS:
        try:
            five = get_candles(symbol, "5m")

            frames = {
                "5m": five,
                "10m": to_10m(five),
                "15m": get_candles(symbol, "15m"),
            }

            for timeframe in TIMEFRAMES:
                candles = frames[timeframe]

                signal = detect_signal(candles)

                if signal is None:
                    continue

                signal_id = (
                    f"{symbol}:{timeframe}:"
                    f"{signal['direction']}:"
                    f"{signal['open_time']}"
                )

                for chat_id in list(state["chat_ids"]):
                    sent = state["sent_signals"].setdefault(
                        str(chat_id),
                        [],
                    )

                    if signal_id in sent:
                        continue

                    success = send_message(
                        chat_id,
                        build_message(symbol, timeframe, signal),
                    )

                    if success:
                        sent.append(signal_id)

                        del sent[:-MAX_SAVED_SIGNALS]

                        save_state()

                log.info(
                    "%s %s signal detected: %s",
                    symbol,
                    timeframe,
                    signal["direction"],
                )

        except Exception as exc:
            # Never log Telegram URLs or tokens.
            log.error(
                "%s scan failed: %s",
                symbol,
                type(exc).__name__,
            )


# -------------------- Main Loop --------------------

def main():
    load_state()

    log.info(
        "Crypto Signal Bot started. Symbols=%s timeframes=%s interval=%ss",
        ",".join(SYMBOLS),
        ",".join(TIMEFRAMES),
        SCAN_INTERVAL_SECONDS,
    )

    next_scan = 0

    while True:
        try:
            handle_updates()

            if time.time() >= next_scan:
                scan_market()

                next_scan = (
                    time.time() + SCAN_INTERVAL_SECONDS
                )

        except KeyboardInterrupt:
            log.info("Bot stopped.")
            break

        except Exception as exc:
            log.error(
                "Main loop error: %s",
                type(exc).__name__,
            )

            time.sleep(5)

 if __name__ == "__main__":
    main()
