
import os
import time
import json
import html
import logging
import requests

from datetime import datetime, timezone

import config as C


# ============================================================
# CRYPTO SIGNAL BOT V4.8
# BINANCE USDT-M FUTURES
# DYNAMIC TOP 200 BY 24H QUOTE VOLUME
# TELEGRAM SIGNALS ONLY
# ============================================================

VERSION = "V4.8"

TOP_N = 200

BASE_URL = C.BINANCE_BASE_URL.rstrip("/")

EXCHANGE_INFO_URL = (
    BASE_URL + C.EXCHANGE_INFO_ENDPOINT
)

TICKER_24H_URL = (
    BASE_URL + "/fapi/v1/ticker/24hr"
)

KLINES_URL = (
    BASE_URL + C.KLINES_ENDPOINT
)

TIMEFRAME = C.TIMEFRAME

SESSION = requests.Session()

CURRENT_SYMBOLS = []
LAST_UNIVERSE_REFRESH = 0

LAST_SIGNAL_IDS = set()

DAILY_SIGNAL_COUNT = 0
CURRENT_DAY = datetime.now(timezone.utc).date()

STOP_REQUESTED = False


# ============================================================
# LOGGING
# ============================================================

logging.basicConfig(
    level=getattr(logging, C.LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s | %(levelname)s | %(message)s"
)

log = logging.getLogger("CryptoSignalBot")


# ============================================================
# CONFIG VALIDATION
# ============================================================

if C.AUTO_TRADING:
    raise RuntimeError("Automatic trading must remain disabled.")

if not C.SIGNALS_ONLY:
    raise RuntimeError("Signals-only mode must be enabled.")

if C.TIMEFRAME != "15m":
    raise RuntimeError("Only 15m timeframe is supported.")

if C.FINAL_TP_R != 25.0:
    raise RuntimeError("Final TP must be 25R.")

if C.TP2_CLOSE_PERCENT != 50:
    raise RuntimeError("TP2 close percentage must be 50.")

if not C.TELEGRAM_TOKEN:
    raise RuntimeError("TELEGRAM_TOKEN is missing.")

if not C.TELEGRAM_CHAT_ID:
    raise RuntimeError("TELEGRAM_CHAT_ID is missing.")


# ============================================================
# HTTP REQUEST
# ============================================================

def api_get(url, params=None):

    attempts = max(1, int(C.RETRY_ATTEMPTS))

    for attempt in range(attempts):

        try:
            response = SESSION.get(
                url,
                params=params,
                timeout=C.REQUEST_TIMEOUT
            )

            response.raise_for_status()

            return response.json()

        except Exception as exc:

            log.warning(
                "Request failed %s/%s: %s",
                attempt + 1,
                attempts,
                exc
            )

            if attempt + 1 < attempts:
                time.sleep(C.RETRY_DELAY_SECONDS)

    return None


# ============================================================
# TELEGRAM
# ============================================================

def telegram_send(message):

    url = (
        "https://api.telegram.org/bot"
        + C.TELEGRAM_TOKEN
        + "/sendMessage"
    )

    payload = {
        "chat_id": C.TELEGRAM_CHAT_ID,
        "text": message,
        "parse_mode": "HTML",
        "disable_web_page_preview": True
    }

    try:

        response = SESSION.post(
            url,
            json=payload,
            timeout=C.REQUEST_TIMEOUT
        )

        response.raise_for_status()

        result = response.json()

        if not result.get("ok"):
            log.error("Telegram error: %s", result)
            return False

        return True

    except Exception as exc:

        log.error("Telegram send failed: %s", exc)
        return False


# ============================================================
# STATE MANAGEMENT
# ============================================================

def save_state():

    data = {
        "signal_ids": list(LAST_SIGNAL_IDS)[
            -C.MAX_SAVED_SIGNAL_IDS:
        ],
        "daily_signal_count": DAILY_SIGNAL_COUNT,
        "current_day": CURRENT_DAY.isoformat()
    }

    temp_file = C.STATE_FILE + ".tmp"

    try:

        with open(temp_file, "w", encoding="utf-8") as file:
            json.dump(data, file)

        os.replace(temp_file, C.STATE_FILE)

    except Exception as exc:
        log.error("State save error: %s", exc)


def load_state():

    global LAST_SIGNAL_IDS
    global DAILY_SIGNAL_COUNT
    global CURRENT_DAY

    if not os.path.exists(C.STATE_FILE):
        return

    try:

        with open(C.STATE_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)

        LAST_SIGNAL_IDS = set(
            data.get("signal_ids", [])
        )

        DAILY_SIGNAL_COUNT = int(
            data.get("daily_signal_count", 0)
        )

        saved_day = data.get("current_day")

        if saved_day:
            CURRENT_DAY = datetime.fromisoformat(saved_day).date()

        today = datetime.now(timezone.utc).date()

        if today != CURRENT_DAY:
            CURRENT_DAY = today
            DAILY_SIGNAL_COUNT = 0

        LAST_SIGNAL_IDS = set(
            list(LAST_SIGNAL_IDS)[-C.MAX_SAVED_SIGNAL_IDS:]
        )

        log.info(
            "State loaded. Saved signals: %s",
            len(LAST_SIGNAL_IDS)
        )

    except Exception as exc:

        log.error("State load error: %s", exc)


def reset_daily_counter():

    global CURRENT_DAY
    global DAILY_SIGNAL_COUNT

    today = datetime.now(timezone.utc).date()

    if today != CURRENT_DAY:

        CURRENT_DAY = today
        DAILY_SIGNAL_COUNT = 0

        save_state()

        log.info("Daily signal counter reset.")


# ============================================================
# DYNAMIC TOP 200 UNIVERSE
# ============================================================

def get_universe(force_refresh=False):

    global CURRENT_SYMBOLS
    global LAST_UNIVERSE_REFRESH

    now = time.time()

    if (
        CURRENT_SYMBOLS
        and not force_refresh
        and now - LAST_UNIVERSE_REFRESH
        < C.UNIVERSE_REFRESH_SECONDS
    ):
        return CURRENT_SYMBOLS

    log.info("Updating Binance Dynamic TOP 200...")

    exchange_data = api_get(EXCHANGE_INFO_URL)

    if not isinstance(exchange_data, dict):

        log.error("Invalid exchangeInfo response.")

        return CURRENT_SYMBOLS

    exchange_symbols = exchange_data.get("symbols")

    if not isinstance(exchange_symbols, list):

        log.error("Invalid exchangeInfo symbols.")

        return CURRENT_SYMBOLS

    eligible = set()

    for item in exchange_symbols:

        try:

            symbol = str(item.get("symbol", ""))

            if (
                item.get("quoteAsset") == C.QUOTE_ASSET
                and item.get("contractType") == "PERPETUAL"
                and item.get("status") == "TRADING"
                and symbol.isalnum()
            ):

                eligible.add(symbol)

        except Exception:
            continue

    if not eligible:

        log.error("No eligible perpetual contracts found.")

        return CURRENT_SYMBOLS

    ticker_data = api_get(TICKER_24H_URL)

    if not isinstance(ticker_data, list):

        log.error("Invalid 24h ticker response.")

        return CURRENT_SYMBOLS

    ranked = []

    for item in ticker_data:

        try:

            symbol = str(item.get("symbol", ""))

            if symbol not in eligible:
                continue

            volume = float(item.get("quoteVolume", 0))

            if volume < 0:
                continue

            ranked.append((volume, symbol))

        except (ValueError, TypeError, AttributeError):
            continue

    if not ranked:

        log.error("No valid volume records.")

        return CURRENT_SYMBOLS

    ranked.sort(
        key=lambda x: (-x[0], x[1])
    )

    selected = [
        symbol
        for volume, symbol in ranked[:TOP_N]
    ]

    if not selected:

        log.error("TOP 200 list is empty.")

        return CURRENT_SYMBOLS

    CURRENT_SYMBOLS = selected

    LAST_UNIVERSE_REFRESH = now

    log.info(
        "Universe updated: %s symbols",
        len(CURRENT_SYMBOLS)
    )

    log.info(
        "Universe: Dynamic TOP 200 by 24h quoteVolume"
    )

    log.info(
        "Top 10: %s",
        ", ".join(CURRENT_SYMBOLS[:10])
    )

    return CURRENT_SYMBOLS


# ============================================================
# CANDLE DATA
# ============================================================

def get_klines(symbol):

    params = {
        "symbol": symbol,
        "interval": TIMEFRAME,
        "limit": C.KLINES_LIMIT
    }

    data = api_get(
        KLINES_URL,
        params=params
    )

    if not isinstance(data, list):
        return None

    candles = []

    now_ms = int(time.time() * 1000)

    for row in data:

        try:

            candle = {
                "time": int(row[0]),
                "open": float(row[1]),
                "high": float(row[2]),
                "low": float(row[3]),
                "close": float(row[4]),
                "volume": float(row[5]),
                "close_time": int(row[6])
            }

            # فقط کندل بسته شده

            if candle["close_time"] < now_ms:
                candles.append(candle)

        except (ValueError, TypeError, IndexError):
            continue

    if len(candles) < 60:
        return None

    return candles


# ============================================================
# INDICATORS
# ============================================================

def ema(values, period):

    if len(values) < period:
        return None

    result = sum(values[:period]) / period

    multiplier = 2 / (period + 1)

    for value in values[period:]:

        result = (
            value * multiplier
            + result * (1 - multiplier)
        )

    return result


def calculate_rsi(values, period=None):

    if period is None:
        period = C.RSI_PERIOD

    if len(values) < period + 1:
        return None

    gains = []
    losses = []

    for i in range(1, len(values)):

        change = values[i] - values[i - 1]

        gains.append(max(change, 0))
        losses.append(max(-change, 0))

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    for i in range(period, len(gains)):

        avg_gain = (
            avg_gain * (period - 1) + gains[i]
        ) / period

        avg_loss = (
            avg_loss * (period - 1) + losses[i]
        ) / period

    if avg_loss == 0:
        return 100.0

    rs = avg_gain / avg_loss

    return 100 - (100 / (1 + rs))


def average(values):

    if not values:
        return 0

    return sum(values) / len(values)


def candle_range(candle):

    return max(
        candle["high"] - candle["low"],
        0.00000001
    )


def candle_body(candle):

    return abs(
        candle["close"] - candle["open"]
    )


def bullish(candle):

    return candle["close"] > candle["open"]


def bearish(candle):

    return candle["close"] < candle["open"]


# ============================================================
# BREAKOUT DETECTION
# ============================================================

def detect_breakout(candles):

    if not C.ENABLE_BREAKOUT:
        return None

    index = len(candles) - 1

    current = candles[index]

    lookback = C.BREAKOUT_LOOKBACK

    if index < lookback + 5:
        return None

    previous = candles[index - lookback:index]

    resistance = max(
        candle["high"] for candle in previous
    )

    support = min(
        candle["low"] for candle in previous
    )

    long_breakout = (
        current["close"] > resistance
        if C.BREAKOUT_REQUIRE_CLOSE
        else current["high"] > resistance
    )

    short_breakout = (
        current["close"] < support
        if C.BREAKOUT_REQUIRE_CLOSE
        else current["low"] < support
    )

    if long_breakout and C.ENABLE_LONG:

        return {
            "side": "LONG",
            "level": resistance,
            "index": index
        }

    if short_breakout and C.ENABLE_SHORT:

        return {
            "side": "SHORT",
            "level": support,
            "index": index
        }

    return None


# ============================================================
# SPIKE DETECTION
# ============================================================

def detect_spike(candles, index):

    if not C.ENABLE_SPIKE:
        return True

    if index < 25:
        return False

    current = candles[index]

    previous = candles[index - 20:index]

    avg_volume = average([
        x["volume"] for x in previous
    ])

    avg_range = average([
        candle_range(x) for x in previous
    ])

    volume_ok = (
        current["volume"]
        >= avg_volume * C.VOLUME_SPIKE_MULTIPLIER
    )

    range_ok = (
        candle_range(current)
        >= avg_range * C.RANGE_SPIKE_MULTIPLIER
    )

    if C.SPIKE_REQUIRE_BOTH:

        return volume_ok and range_ok

    return volume_ok or range_ok


# ============================================================
# PULLBACK DETECTION
# ============================================================

def detect_pullback(candles, breakout):

    if not C.ENABLE_PULLBACK:
        return True

    side = breakout["side"]

    level = breakout["level"]

    breakout_index = breakout["index"]

    latest_index = len(candles) - 1

    distance = latest_index - breakout_index

    if distance < C.PULLBACK_MIN_CANDLES:
        return False

    if distance > C.PULLBACK_MAX_CANDLES:
        return False

    tolerance = C.PULLBACK_TOLERANCE

    for i in range(
        breakout_index + 1,
        latest_index
    ):

        candle = candles[i]

        if side == "LONG":

            touched = (
                candle["low"]
                <= level * (1 + tolerance)
            )

            held = (
                candle["close"]
                >= level * (1 - tolerance)
            )

            if touched and held:
                return True

        else:

            touched = (
                candle["high"]
                >= level * (1 - tolerance)
            )

            held = (
                candle["close"]
                <= level * (1 + tolerance)
            )

            if touched and held:
                return True

    return False


# ============================================================
# PUSH GAP DETECTION
# ============================================================

def detect_push_gap(candles, side, index):

    if not C.ENABLE_PUSH_GAP:
        return True

    if index < 2:
        return False

    first = candles[index - 2]
    middle = candles[index - 1]
    current = candles[index]

    minimum_gap = (
        candle_range(current)
        * C.PUSH_GAP_MIN_RANGE_MULTIPLIER
    )

    if side == "LONG":

        gap = current["low"] - first["high"]

        direction = (
            bullish(current)
            and current["close"] > middle["high"]
        )

        return (
            gap > 0
            and gap >= minimum_gap
            and direction
        )

    gap = first["low"] - current["high"]

    direction = (
        bearish(current)
        and current["close"] < middle["low"]
    )

    return (
        gap > 0
        and gap >= minimum_gap
        and direction
    )


# ============================================================
# SMART SCORING
# ============================================================

def calculate_signal_score(
    candles,
    breakout,
    spike_ok,
    pullback_ok,
    push_gap_ok
):

    closes = [x["close"] for x in candles]

    fast = ema(closes, C.EMA_FAST)

    slow = ema(closes, C.EMA_SLOW)

    rsi = calculate_rsi(closes)

    side = breakout["side"]

    score = 0

    # Breakout: 20

    if breakout:
        score += 20

    # Spike: 15

    if spike_ok:
        score += 15

    # Pullback: 20

    if pullback_ok:
        score += 20

    # Push Gap: 20

    if push_gap_ok:
        score += 20

    # EMA Trend: 10

    if fast is not None and slow is not None:

        if side == "LONG" and fast > slow:
            score += 10

        elif side == "SHORT" and fast < slow:
            score += 10

    # RSI Momentum: 10

    if rsi is not None:

        if side == "LONG" and 50 <= rsi <= 75:
            score += 10

        elif side == "SHORT" and 25 <= rsi <= 50:
            score += 10

    # Stop Structure: 5

    current = candles[-1]

    previous = candles[-6:-1]

    if side == "LONG":

        if current["low"] > min(
            x["low"] for x in previous
        ):
            score += 5

    else:

        if current["high"] < max(
            x["high"] for x in previous
        ):
            score += 5

    return min(score, 100), rsi, fast, slow


# ============================================================
# STOP LOSS AND TARGETS
# ============================================================

def calculate_targets(candles, side):

    current = candles[-1]

    entry = current["close"]

    structure = candles[-6:]

    if side == "LONG":

        stop_structure = min(
            x["low"] for x in structure
        )

        stop = stop_structure * (1 - C.STOP_BUFFER)

        risk = entry - stop

    else:

        stop_structure = max(
            x["high"] for x in structure
        )

        stop = stop_structure * (1 + C.STOP_BUFFER)

        risk = stop - entry

    if risk <= 0:
        return None

    if risk / entry > 0.10:
        return None

    if side == "LONG":

        tp1 = entry + risk * C.TP1_R

        tp2 = entry + risk * C.TP2_R

        final_tp = entry + risk * C.FINAL_TP_R

    else:

        tp1 = entry - risk * C.TP1_R

        tp2 = entry - risk * C.TP2_R

        final_tp = entry - risk * C.FINAL_TP_R

    risk_amount = (
        C.CAPITAL * C.RISK_PERCENT / 100
    )

    position_size = risk_amount / risk

    return {
        "entry": entry,
        "stop": stop,
        "risk": risk,
        "tp1": tp1,
        "tp2": tp2,
        "final_tp": final_tp,
        "position_size": position_size,
        "risk_amount": risk_amount
    }


# ============================================================
# SIGNAL ID
# ============================================================

def make_signal_id(symbol, side, candle_time):

    return f"{symbol}_{side}_{candle_time}"


# ============================================================
# SIGNAL MESSAGE
# ============================================================

def format_signal(
    symbol,
    side,
    score,
    targets,
    rsi
):

    direction = (
        "🟢 LONG"
        if side == "LONG"
        else "🔴 SHORT"
    )

    entry = targets["entry"]
    stop = targets["stop"]

    tp1 = targets["tp1"]
    tp2 = targets["tp2"]
    final_tp = targets["final_tp"]

    message = f"""
<b>🚀 CRYPTO SIGNAL BOT {VERSION}</b>

<b>Symbol:</b> {html.escape(symbol)}
<b>Direction:</b> {direction}
<b>Timeframe:</b> 15m

━━━━━━━━━━━━━━━━━━

<b>⭐ Smart Score:</b> {score}/100

<b>Entry:</b> {entry:.10g}
<b>Stop Loss:</b> {stop:.10g}

━━━━━━━━━━━━━━━━━━

<b>🎯 TAKE PROFITS</b>

TP1: {tp1:.10g}  (1R)
TP2: {tp2:.10g}  (2R)
FINAL TP: {final_tp:.10g}  (25R)

━━━━━━━━━━━━━━━━━━

<b>📊 MANAGEMENT PLAN</b>

At TP2:
• Close 50% of position.
• Move remaining SL to breakeven.

<b>RSI:</b> {rsi:.2f}

<b>Estimated Risk:</b> {targets["risk_amount"]:.4g}
<b>Estimated Position Size:</b> {targets["position_size"]:.8g}

━━━━━━━━━━━━━━━━━━

<b>Strategy:</b>
Breakout + Spike + Pullback + Push Gap

<b>Universe:</b> Dynamic TOP 200
<b>Exchange:</b> Binance USDT-M Futures

⚠️ Signals only. No automatic trading.
"""

    return message.strip()


# ============================================================
# SIGNAL ANALYSIS
# ============================================================

def analyze_symbol(symbol):

    candles = get_klines(symbol)

    if not candles:
        return None

    breakout = detect_breakout(candles)

    if not breakout:
        return None

    index = len(candles) - 1

    side = breakout["side"]

    spike_ok = detect_spike(
        candles,
        index
    )

    pullback_ok = detect_pullback(
        candles,
        breakout
    )

    push_gap_ok = detect_push_gap(
        candles,
        side,
        index
    )

    if not spike_ok:
        return None

    if not pullback_ok:
        return None

    if not push_gap_ok:
        return None

    score, rsi, fast, slow = calculate_signal_score(
        candles,
        breakout,
        spike_ok,
        pullback_ok,
        push_gap_ok
    )

    if score < C.MIN_SIGNAL_SCORE:
        return None

    targets = calculate_targets(
        candles,
        side
    )

    if not targets:
        return None

    signal_id = make_signal_id(
        symbol,
        side,
        candles[-1]["time"]
    )

    if signal_id in LAST_SIGNAL_IDS:
        return None

    return {
        "symbol": symbol,
        "side": side,
        "score": score,
        "rsi": rsi,
        "targets": targets,
        "signal_id": signal_id,
        "candle_time": candles[-1]["time"]
    }


# ============================================================
# SIGNAL PROCESSING
# ============================================================

def process_signal(signal):

    global DAILY_SIGNAL_COUNT

    if not signal:
        return

    reset_daily_counter()

    if DAILY_SIGNAL_COUNT >= C.MAX_SIGNALS_PER_DAY:

        log.info("Daily signal limit reached.")

        return

    message = format_signal(
        signal["symbol"],
        signal["side"],
        signal["score"],
        signal["targets"],
        signal["rsi"]
    )

    sent = telegram_send(message)

    if not sent:
        return

    LAST_SIGNAL_IDS.add(
        signal["signal_id"]
    )

    while len(LAST_SIGNAL_IDS) > C.MAX_SAVED_SIGNAL_IDS:

        LAST_SIGNAL_IDS.pop()

    DAILY_SIGNAL_COUNT += 1

    save_state()

    log.info(
        "SIGNAL SENT: %s %s | SCORE %s",
        signal["symbol"],
        signal["side"],
        signal["score"]
    )


# ============================================================
# SCANNER
# ============================================================

def scan_market():

    symbols = get_universe()

    if not symbols:

        log.warning("Universe unavailable.")

        return

    log.info(
        "Starting scan: %s symbols | 15m",
        len(symbols)
    )

    found = 0

    for index, symbol in enumerate(symbols, start=1):

        try:

            reset_daily_counter()

            if DAILY_SIGNAL_COUNT >= C.MAX_SIGNALS_PER_DAY:

                log.info("Daily signal limit reached.")

                break

            signal = analyze_symbol(symbol)

            if signal:

                process_signal(signal)

                found += 1

            if index % 20 == 0:

                log.info(
                    "Scan progress: %s/%s",
                    index,
                    len(symbols)
                )

        except Exception as exc:

            log.exception(
                "Symbol scan error %s: %s",
                symbol,
                exc
            )

        if C.SCAN_DELAY_SECONDS > 0:
            time.sleep(C.SCAN_DELAY_SECONDS)

    log.info(
        "Scan completed. Signals found: %s",
        found
    )


# ============================================================
# STARTUP
# ============================================================

def startup():

    log.info("Starting Crypto Signal Bot %s", VERSION)

    log.info("Exchange: Binance USDT-M Futures")

    log.info("Universe: Dynamic TOP 200")

    log.info("Timeframe: 15m")

    log.info("Strategy: Breakout + Spike + Pullback + Push Gap")

    log.info("Minimum Score: %s", C.MIN_SIGNAL_SCORE)

    log.info("Long: %s", C.ENABLE_LONG)

    log.info("Short: %s", C.ENABLE_SHORT)

    log.info("Automatic Trading: OFF")

    load_state()

    telegram_send(
        f"<b>🤖 Crypto Signal Bot {VERSION} Started</b>\n\n"
        f"Exchange: Binance USDT-M Futures\n"
        f"Universe: Dynamic TOP 200\n"
        f"Timeframe: 15m\n"
        f"Minimum Score: {C.MIN_SIGNAL_SCORE}\n"
        f"Strategy: Breakout + Spike + Pullback + Push Gap\n"
        f"Auto Trading: OFF"
    )

    get_universe(force_refresh=True)


# ============================================================
# MAIN LOOP
# ============================================================

def main():

    startup()

    if not CURRENT_SYMBOLS:

        log.warning(
            "Initial universe unavailable. Retrying in main loop."
        )

    while True:

        try:

            reset_daily_counter()

            scan_market()

            log.info(
                "Next scan in %s seconds.",
                C.SCAN_INTERVAL_SECONDS
            )

            time.sleep(
                C.SCAN_INTERVAL_SECONDS
            )

        except KeyboardInterrupt:

            log.info("Bot stopped by user.")

            save_state()

            break

        except Exception as exc:

            log.exception("Main loop error: %s", exc)

            save_state()

            time.sleep(15)


# ============================================================
# ENTRY POINT
# ============================================================

if __name__ == "__main__":

    main()
