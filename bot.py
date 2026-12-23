

import os
import time
import requests
from datetime import datetime, timezone

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
if not TOKEN:
    raise RuntimeError("TELEGRAM_BOT_TOKEN is missing")

TG = f"https://api.telegram.org/bot{TOKEN}"
BINANCE = "https://fapi.binance.com/fapi/v1/klines"

SYMBOLS = ["BTCUSDT", "ETHUSDT"]
TIMEFRAME = "15m"
chat_ids = set()
last_signals = {}
offset = None

def send(chat_id, message):
    requests.post(
        f"{TG}/sendMessage",
        json={"chat_id": chat_id, "text": message},
        timeout=15
    ).raise_for_status()

def get_candles(symbol):
    r = requests.get(
        BINANCE,
        params={"symbol": symbol, "interval": TIMEFRAME, "limit": 100},
        timeout=15
    )
    r.raise_for_status()
    data = r.json()[:-1]  # فقط کندل‌های بسته‌شده
    return [
        {
            "open": float(x[1]),
            "high": float(x[2]),
            "low": float(x[3]),
            "close": float(x[4]),
            "volume": float(x[5])
        }
        for x in data
    ]

def detect_signal(symbol):
    c = get_candles(symbol)
    if len(c) < 40:
        return None

    breakout = c[-3]
    pullback = c[-2]
    push = c[-1]

    previous = c[-24:-4]
    resistance = max(x["high"] for x in previous)
    support = min(x["low"] for x in previous)

    avg_volume = sum(x["volume"] for x in previous) / len(previous)
    avg_range = sum(x["high"] - x["low"] for x in previous) / len(previous)

    spike = (
        breakout["volume"] > avg_volume * 1.5
        and breakout["high"] - breakout["low"] > avg_range * 1.2
    )

    long_signal = (
        breakout["close"] > resistance
        and spike
        and pullback["low"] <= resistance * 1.003
        and pullback["close"] >= resistance
        and push["close"] > push["open"]
        and push["low"] > breakout["high"]
        and push["close"] > pullback["high"]
    )

    short_signal = (
        breakout["close"] < support
        and spike
        and pullback["high"] >= support * 0.997
        and pullback["close"] <= support
        and push["close"] < push["open"]
        and push["high"] < breakout["low"]
        and push["close"] < pullback["low"]
    )

    if long_signal:
        entry = push["close"]
        sl = min(pullback["low"], resistance * 0.995)
        risk = entry - sl
        if risk <= 0:
            return None
        return ("LONG", entry, sl, risk)

    if short_signal:
        entry = push["close"]
        sl = max(pullback["high"], support * 1.005)
        risk = sl - entry
        if risk <= 0:
            return None
        return ("SHORT", entry, sl, risk)

    return None

def scan():
    for symbol in SYMBOLS:
        try:
            result = detect_signal(symbol)
            if not result:
                continue

            direction, entry, sl, risk = result
            key = (symbol, direction)

            if last_signals.get(symbol) == key:
                continue

            if direction == "LONG":
                tp1 = entry + risk
                tp2 = entry + 2 * risk
                tp50 = entry + 50 * risk
            else:
                tp1 = entry - risk
                tp2 = entry - 2 * risk
                tp50 = entry - 50 * risk

            message = (
                f"🚨 CRYPTO SIGNAL 🚨\n\n"
                f"Coin: {symbol}\n"
                f"Direction: {direction}\n"
                f"Timeframe: {TIMEFRAME}\n\n"
                f"Entry: {entry:.4f}\n"
                f"Stop Loss: {sl:.4f}\n\n"
                f"TP1 (1R): {tp1:.4f}\n"
                f"TP2 (2R): {tp2:.4f}\n"
                f"Final TP (50R): {tp50:.4f}\n\n"
                f"Management:\n"
                f"- At TP2 close 50% of position.\n"
                f"- Move remaining SL to breakeven.\n\n"
                f"Strategy: Breakout + Spike + Pullback\n"
                f"Confirmation: Push + Gap\n\n"
                f"⚠️ Signal only. No automatic trading."
            )

            for chat_id in list(chat_ids):
                try:
                    send(chat_id, message)
                except Exception as e:
                    print("Telegram send error:", e)

            last_signals[symbol] = key

        except Exception as e:
            print(symbol, "scan error:", e)

def main():
    global offset

    print("Crypto Signal Bot started")

    next_scan = 0

    while True:
        try:
            r = requests.get(
                f"{TG}/getUpdates",
                params={"offset": offset, "timeout": 20},
                timeout=30
            )
            r.raise_for_status()

            for update in r.json().get("result", []):
                offset = update["update_id"] + 1
                msg = update.get("message", {})
                chat_id = msg.get("chat", {}).get("id")
                command = msg.get("text", "")

                if chat_id and command.startswith("/start"):
                    chat_ids.add(chat_id)
                    send(
                        chat_id,
                        "✅ Crypto Signal Bot connected!\n"
                        "BTC and ETH signals are enabled.\n"
                        "Scanning every 60 seconds."
                    )

            if time.time() >= next_scan:
                scan()
                next_scan = time.time() + 60

        except Exception as e:
            print("Main error:", e)
            time.sleep(10)

if __name__ == "__main__":
    main()
