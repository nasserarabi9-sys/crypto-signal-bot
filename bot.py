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
TIMEFRAME = "15m"
SCAN_INTERVAL_SECONDS = 60
CANDLE_LIMIT = 100
REQUEST_TIMEOUT = 15
TELEGRAM_LONG_POLL_SECONDS = 20

# Persist registered Telegram chats and sent-signal IDs on the host disk.
STATE_FILE = Path(os.getenv("BOT_STATE_FILE", "bot_state.json"))
MAX_SAVED_SIGNAL_IDS_PER_CHAT = 500

# Strategy thresholds. These preserve the initial strategy idea; they are
# configurable, not proof that the strategy is profitable.
SPIKE_VOLUME_MULTIPLIER = 1.5
SPIKE_RANGE_MULTIPLIER = 1.2
PULLBACK_TOLERANCE = 0.003  # 0.3%
STOP_BUFFER = 0.005         # 0.5%
FINAL_REWARD_R = 50

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("crypto-signal-bot")

session = requests.Session()
session.headers.update({"User-Agent": "CryptoSignalBot/1.0"})

state = {
    "chat_ids": [],
    "last_update_id": None,
    "sent_signals": {},
}


# -------------------- Persistent state --------------------

def load_state():
    global state

    if not STATE_FILE.exists():
        log.info("No saved state file; starting with empty chat list.")
        return

    try:
        loaded = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError("State file root must be a JSON object.")

        chat_ids = loaded.get("chat_ids", [])
        sent_signals = loaded.get("sent_signals", {})
        last_update_id = loaded.get("last_update_id")

        if not isinstance(chat_ids, list):
            chat_ids = []
        if not isinstance(sent_signals, dict):
            sent_signals = {}

        state = {
            "chat_ids": [int(x) for x in chat_ids],
            "last_update_id": (
                int(last_update_id) if last_update_id is not None else None
            ),
            "sent_signals": sent_signals,
        }
        log.info("Loaded state: %d Telegram chat(s).", len(state["chat_ids"]))

    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        log.exception("Could not read state file (%s). Starting with empty state.", exc)


def save_state():
    temp_file = STATE_FILE.with_suffix(STATE_FILE.suffix + ".tmp")
    try:
        temp_file.write_text(
            json.dumps(state, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temp_file.replace(STATE_FILE)
    except OSError:
        log.exception("Could not save state file.")


# -------------------- Telegram helpers --------------------

def telegram_request(method, payload=None, timeout=REQUEST_TIMEOUT):
    response = session.post(
        f"{TELEGRAM_API}/{method}",
        json=payload or {},
        timeout=timeout,
    )
    response.raise_for_status()

    result = response.json()
    if not result.get("ok"):
        raise RuntimeError(
            f"Telegram API error in {method}: {result.get('description', result)}"
        )
    return result.get("result")


def send_message(chat_id, message):
    telegram_request(
        "sendMessage",
        {"chat_id": chat_id, "text": message},
    )


def handle_updates():
    params = {"timeout": TELEGRAM_LONG_POLL_SECONDS}
    if state["last_update_id"] is not None:
        params["offset"] = state["last_update_id"] + 1

    response = session.get(
        f"{TELEGRAM_API}/getUpdates",
        params=params,
        timeout=TELEGRAM_LONG_POLL_SECONDS + 10,
    )
    response.raise_for_status()
    payload = response.json()

    if not payload.get("ok"):
        description = payload.get("description", "Unknown Telegram error")
        if "webhook" in description.lower():
            raise RuntimeError(
                "Telegram webhook is active. getUpdates cannot run until the "
                "webhook is removed in the Telegram bot configuration."
            )
        raise RuntimeError(f"Telegram getUpdates error: {description}")

    for update in payload.get("result", []):
        update_id = update.get("update_id")
        if update_id is not None:
            state["last_update_id"] = int(update_id)

        message = update.get("message") or update.get("edited_message") or {}
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        text = (message.get("text") or "").strip()

        if not chat_id or not text:
            continue

        command = text.split()[0].split("@")[0].lower()

        if command == "/start":
            chat_id = int(chat_id)
            if chat_id not in state["chat_ids"]:
                state["chat_ids"].append(chat_id)
                log.info("Registered Telegram chat %s.", chat_id)

            send_message(
                chat_id,
                "✅ Crypto Signal Bot connected!\n"
                "BTC and ETH signals are enabled.\n"
                f"Timeframe: {TIMEFRAME}\n"
                f"Scanning every {SCAN_INTERVAL_SECONDS} seconds.\n"
                "Signal-only mode: no automatic trading.",
            )

        elif command == "/help":
            send_message(
                chat_id,
                "Commands:\n"
                "/start - Register this chat for signals\n"
                "/status - Show bot settings\n"
                "/help - Show this message",
            )

        elif command == "/status":
            send_message(
                chat_id,
                "Bot status: running\n"
                f"Symbols: {', '.join(SYMBOLS)}\n"
                f"Timeframe: {TIMEFRAME}\n"
                f"Scan interval: {SCAN_INTERVAL_SECONDS} seconds\n"
                "Mode: signals only; no trades are opened.",
            )

    save_state()


# -------------------- Market data --------------------

def get_candles(symbol):
    response = session.get(
        BINANCE_KLINES,
        params={
            "symbol": symbol,
            "interval": TIMEFRAME,
            "limit": CANDLE_LIMIT,
        },
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    raw = response.json()

    if not isinstance(raw, list) or len(raw) < 41:
        raise ValueError(f"Not enough candle data for {symbol}.")

    candles = []
    # Binance's final kline may still be forming. Exclude it.
    for row in raw[:-1]:
        if not isinstance(row, list) or len(row) < 7:
            raise ValueError(f"Malformed candle received for {symbol}.")

        candle = {
            "open_time": int(row[0]),
            "open": float(row[1]),
            "high": float(row[2]),
            "low": float(row[3]),
            "close": float(row[4]),
            "volume": float(row[5]),
            "close_time": int(row[6]),
        }

        values = (
            candle["open"], candle["high"], candle["low"],
            candle["close"], candle["volume"],
        )
        if not all(math.isfinite(value) for value in values):
            raise ValueError(f"Non-finite candle value for {symbol}.")
        if (
            candle["low"] <= 0
            or candle["high"] < candle["low"]
            or candle["volume"] < 0
            or candle["open"] <= 0
            or candle["close"] <= 0
        ):
            raise ValueError(f"Invalid OHLCV values for {symbol}.")

        candles.append(candle)

    candles.sort(key=lambda item: item["open_time"])
    return candles


# -------------------- Strategy engine --------------------

def detect_signal(symbol):
    candles = get_candles(symbol)
    if len(candles) < 40:
        return None

    # Last three fully closed candles:
    # breakout -> pullback -> push/confirmation.
    breakout = candles[-3]
    pullback = candles[-2]
    push = candles[-1]

    # Use candles before the breakout candle to calculate structure.
    reference = candles[-24:-4]
    if len(reference) < 20:
        return None

    resistance = max(candle["high"] for candle in reference)
    support = min(candle["low"] for candle in reference)

    average_volume = sum(c["volume"] for c in reference) / len(reference)
    average_range = sum(c["high"] - c["low"] for c in reference) / len(reference)

    breakout_range = breakout["high"] - breakout["low"]
    spike = (
        average_volume > 0
        and average_range > 0
        and breakout["volume"] > average_volume * SPIKE_VOLUME_MULTIPLIER
        and breakout_range > average_range * SPIKE_RANGE_MULTIPLIER
    )

    # Push + Gap confirmation:
    # long: the push candle is bullish, clears the pullback high, and its
    # low remains above the breakout candle high (positive price gap).
    long_signal = (
        breakout["close"] > resistance
        and spike
        and pullback["low"] <= resistance * (1 + PULLBACK_TOLERANCE)
        and pullback["close"] >= resistance
        and push["close"] > push["open"]
        and push["low"] > breakout["high"]
        and push["close"] > pullback["high"]
    )

    # short: mirrored conditions.
    short_signal = (
        breakout["close"] < support
        and spike
        and pullback["high"] >= support * (1 - PULLBACK_TOLERANCE)
        and pullback["close"] <= support
        and push["close"] < push["open"]
        and push["high"] < breakout["low"]
        and push["close"] < pullback["low"]
    )

    if long_signal:
        direction = "LONG"
        entry = push["close"]
        stop_loss = min(pullback["low"], resistance * (1 - STOP_BUFFER))
        risk = entry - stop_loss
    elif short_signal:
        direction = "SHORT"
        entry = push["close"]
        stop_loss = max(pullback["high"], support * (1 + STOP_BUFFER))
        risk = stop_loss - entry
    else:
        return None

    if (
        not all(math.isfinite(x) for x in (entry, stop_loss, risk))
        or entry <= 0
        or risk <= 0
    ):
        log.warning("Rejected invalid risk/price calculation for %s.", symbol)
        return None

    # Use the confirmation candle's close time as a stable signal identity.
    signal_id = f"{symbol}:{direction}:{push['open_time']}"

    return {
        "id": signal_id,
        "symbol": symbol,
        "direction": direction,
        "entry": entry,
        "stop_loss": stop_loss,
        "risk": risk,
        "candle_time": push["close_time"],
    }


# -------------------- Signal formatting and delivery --------------------

def format_price(value):
    if value >= 1000:
        return f"{value:,.2f}"
    if value >= 1:
        return f"{value:.4f}"
    return f"{value:.8f}"


def build_signal_message(signal):
    entry = signal["entry"]
    risk = signal["risk"]
    direction = signal["direction"]

    if direction == "LONG":
        tp1 = entry + risk
        tp2 = entry + 2 * risk
        final_tp = entry + FINAL_REWARD_R * risk
    else:
        tp1 = entry - risk
        tp2 = entry - 2 * risk
        final_tp = entry - FINAL_REWARD_R * risk

    candle_time = datetime.fromtimestamp(
        signal["candle_time"] / 1000,
        tz=timezone.utc,
    ).strftime("%Y-%m-%d %H:%M UTC")

    return (
        "🚨 CRYPTO SIGNAL 🚨\n\n"
        f"Coin: {signal['symbol']}\n"
        f"Direction: {direction}\n"
        f"Timeframe: {TIMEFRAME}\n"
        f"Confirmation candle: {candle_time}\n\n"
        f"Entry: {format_price(entry)}\n"
        f"Stop Loss: {format_price(signal['stop_loss'])}\n\n"
        f"TP1 (1R): {format_price(tp1)}\n"
        f"TP2 (2R): {format_price(tp2)}\n"
        f"Final TP ({FINAL_REWARD_R}R): {format_price(final_tp)}\n\n"
        "Management plan (manual; bot does not manage trades):\n"
        "- At TP2, close 50% of the position.\n"
        "- Move the remaining stop loss to breakeven.\n\n"
        "Strategy: Breakout + Spike + Pullback\n"
        "Confirmation: Push + Gap\n\n"
        "⚠️ Signal only. No automatic trading. "
        "A 50R target is highly ambitious and is not guaranteed."
    )


def was_sent_to_chat(chat_id, signal_id):
    sent = state["sent_signals"].get(str(chat_id), [])
    return signal_id in sent


def mark_sent_to_chat(chat_id, signal_id):
    key = str(chat_id)
    sent = state["sent_signals"].setdefault(key, [])
    if signal_id not in sent:
        sent.append(signal_id)
        state["sent_signals"][key] = sent[-MAX_SAVED_SIGNAL_IDS_PER_CHAT:]
        save_state()


def scan_market():
    if not state["chat_ids"]:
        log.info("No Telegram chats registered. Send /start to the bot.")
        return

    for symbol in SYMBOLS:
        try:
            signal = detect_signal(symbol)
            if signal is None:
                log.info("%s: no setup on the latest closed candles.", symbol)
                continue

            message = build_signal_message(signal)
            delivered = 0

            for chat_id in list(state["chat_ids"]):
                if was_sent_to_chat(chat_id, signal["id"]):
                    continue

                try:
                    send_message(chat_id, message)
                    mark_sent_to_chat(chat_id, signal["id"])
                    delivered += 1
                except Exception:
                    log.exception(
                        "Could not send %s signal to Telegram chat %s.",
                        symbol,
                        chat_id,
                    )

            if delivered:
                log.info(
                    "Sent %s %s signal to %d chat(s).",
                    symbol,
                    signal["direction"],
                    delivered,
                )
            else:
                log.info("%s setup found, but it was not newly delivered.", symbol)

        except requests.RequestException:
            log.exception("%s market-data/network error.", symbol)
        except Exception:
            log.exception("%s signal scan failed.", symbol)


# -------------------- Main loop --------------------

def main():
    load_state()
    log.info(
        "Crypto Signal Bot started. Symbols=%s timeframe=%s interval=%ss",
        ",".join(SYMBOLS),
        TIMEFRAME,
        SCAN_INTERVAL_SECONDS,
    )

    next_scan = 0

    while True:
        try:
            handle_updates()

            if time.time() >= next_scan:
                scan_market()
                next_scan = time.time() + SCAN_INTERVAL_SECONDS

        except requests.Timeout:
            log.warning("A request timed out; retrying shortly.")
            time.sleep(3)
        except requests.RequestException:
            log.exception("Network/API request failed; retrying shortly.")
            time.sleep(5)
        except Exception:
            log.exception("Main loop error; retrying shortly.")
            time.sleep(5)


if __name__ == "__main__":
    main()
