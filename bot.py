def detect_signal(candles):
    """Breakout + spike + pullback, confirmed by push + gap."""
    if len(candles) < 40:
        return None
    breakout, pullback, push = candles[-3:]
    ref = candles[-23:-3]
    resistance = max(c["high"] for c in ref)
    support = min(c["low"] for c in ref)
    avg_volume = sum(c["volume"] for c in ref) / len(ref)
    avg_range = sum(c["high"] - c["low"] for c in ref) / len(ref)

    if not (breakout["volume"] > avg_volume * 1.5
            and breakout["high"] - breakout["low"] > avg_range * 1.2):
        return None

    entry = push["close"]
    if (breakout["close"] > resistance
            and pullback["low"] <= resistance * 1.003
            and pullback["close"] >= resistance
            and push["close"] > push["open"]
            and push["low"] > breakout["high"]
            and push["close"] > pullback["high"]):
        direction, sign = "LONG", 1
        stop = min(pullback["low"], resistance * 0.995)
    elif (breakout["close"] < support
            and pullback["high"] >= support * 0.997
            and pullback["close"] <= support
            and push["close"] < push["open"]
            and push["high"] < breakout["low"]
            and push["close"] < pullback["low"]):
        direction, sign = "SHORT", -1
        stop = max(pullback["high"], support * 1.005)
    else:
        return None

    risk = abs(entry - stop)
    if risk <= 0:
        return None
    return {"direction": direction, "sign": sign, "entry": entry, "stop": stop,
            "risk": risk, "open_time": push["open_time"], "close_time": push["close_time"]}


def build_message(symbol, timeframe, s):
    size = min(CAPITAL * RISK_PERCENT / 100 / s["risk"] * s["entry"], CAPITAL)
    tp = [s["entry"] + s["sign"] * n * s["risk"] for n in (1, 2, 3)]
    when = datetime.fromtimestamp(s["close_time"] / 1000, tz=timezone.utc)
    return (
        f"🚨 {s['direction']} {symbol} | {timeframe}\n"
        f"Candle: {when:%Y-%m-%d %H:%M} UTC\n\n"
        f"Entry: {s['entry']:.8g}\n"
        f"Stop Loss: {s['stop']:.8g}\n"
        f"TP1: {tp[0]:.8g}\n"
        f"TP2: {tp[1]:.8g} (close 50%, move stop to entry)\n"
        f"TP3: {tp[2]:.8g}\n"
        f"Position size: {size:.0f} USDT\n\n"
        "⚠️ Signal only. Not financial advice."
    )


def scan_market():
    if not state["chat_ids"]:
        log.info("No chats registered. Send /start to the bot.")
        return
    for symbol in SYMBOLS:
        try:
            five = get_candles(symbol, "5m")
            frames = {"5m": five, "10m": to_10m(five), "15m": get_candles(symbol, "15m")}
            for timeframe in TIMEFRAMES:
                signal = detect_signal(frames[timeframe])
                if signal is None:
                    continue
                signal_id = f"{symbol}:{timeframe}:{signal['direction']}:{signal['open_time']}"
                for chat_id in state["chat_ids"]:
                    sent = state["sent_signals"].setdefault(str(chat_id), [])
                    if signal_id in sent:
                        continue
                    send_message(chat_id, build_message(symbol, timeframe, signal))
                    sent.append(signal_id)
                    del sent[:-500]
                    save_state()
        except Exception as exc:
            # Do not log request URLs: Telegram URLs contain the token.
            log.error("%s scan failed: %s", symbol, type(exc).name)


def main():
    load_state()
    log.info("Bot started: %d coins, timeframes %s", len(SYMBOLS), ",".join(TIMEFRAMES))
    next_scan = 0
    while True:
        try:
            handle_updates()
            if time.time() >= next_scan:
                scan_market()
                next_scan = time.time() + SCAN_INTERVAL_SECONDS
        except Exception as exc:
            log.error("Main loop error: %s", type(exc).name)
            time.sleep(5)


if name == "main":
    main()
