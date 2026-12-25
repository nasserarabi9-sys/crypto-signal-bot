
import os
import time
import json
import html
import logging
import requests

from datetime import datetime, timezone

import config as C


# ============================================================
# CRYPTO SIGNAL BOT V4.9
# OKX USDT LINEAR PERPETUAL SWAPS
# DYNAMIC TOP 150
# TELEGRAM SIGNALS ONLY
# ============================================================

VERSION = "V4.9"

BASE_URL = C.OKX_BASE_URL

INSTRUMENTS_URL = BASE_URL + C.INSTRUMENTS_ENDPOINT
TICKERS_URL = BASE_URL + C.TICKERS_ENDPOINT
KLINES_URL = BASE_URL + C.KLINES_ENDPOINT

TIMEFRAME = C.OKX_BAR

SESSION = requests.Session()

CURRENT_SYMBOLS = []
LAST_UNIVERSE_REFRESH = 0

LAST_SIGNAL_IDS = set()

DAILY_SIGNAL_COUNT = 0
CURRENT_DAY = datetime.now(timezone.utc).date()


# ============================================================
# LOGGING
# ============================================================

logging.basicConfig(
    level=getattr(logging, C.LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s | %(levelname)s | %(message)s"
)

log = logging.getLogger("CryptoSignalBot")


# ============================================================
# VALIDATION
# ============================================================

if C.AUTO_TRADING:
    raise RuntimeError("Automatic trading must remain disabled.")

if not C.SIGNALS_ONLY:
    raise RuntimeError("Signals-only mode must be enabled.")

if C.TIMEFRAME != "15m":
    raise RuntimeError("Only 15m timeframe supported.")

if C.TOP_N != 150:
    raise RuntimeError("TOP 150 required.")

if C.FINAL_TP_R != 25.0:
    raise RuntimeError("Final TP must be 25R.")

if C.TP2_CLOSE_PERCENT != 50:
    raise RuntimeError("TP2 close must be 50%.")

if not C.TELEGRAM_TOKEN:
    raise RuntimeError("TELEGRAM_TOKEN missing.")

if not C.TELEGRAM_CHAT_ID:
    raise RuntimeError("TELEGRAM_CHAT_ID missing.")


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

            result = response.json()

            if not isinstance(result, dict):
                return None

            if result.get("code") != "0":
                log.error(
                    "OKX API error: %s",
                    result.get("msg")
                )
                return None

            return result.get("data")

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
# OKX DYNAMIC TOP 150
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

    log.info("Updating OKX Dynamic TOP 150...")

    instruments = api_get(
        INSTRUMENTS_URL,
        {"instType": C.INST_TYPE}
    )

    if not isinstance(instruments, list):
        log.error("Invalid OKX instruments response.")
        return CURRENT_SYMBOLS

    eligible = set()

    for item in instruments:

        try:

            inst_id = str(item.get("instId", ""))

            if (
                item.get("instType") == "SWAP"
                and item.get("settleCcy") == "USDT"
                and item.get("state") == "live"
                and item.get("ctType") == "linear"
                and inst_id.endswith("-USDT-SWAP")
            ):

                eligible.add(inst_id)

        except Exception:
            continue

    if not eligible:
        log.error("No eligible USDT linear swaps.")
        return CURRENT_SYMBOLS

    tickers = api_get(
        TICKERS_URL,
        {"instType": "SWAP"}
    )

    if not isinstance(tickers, list):
        log.error("Invalid OKX ticker response.")
        return CURRENT_SYMBOLS

    ranked = []

    for item in tickers:

        try:

            symbol = str(item.get("instId", ""))

            if symbol not in eligible:
                continue

            last_price = float(item.get("last", 0))

            base_volume = float(
                item.get("volCcy24h", 0)
            )

            if last_price <= 0 or base_volume <= 0:
                continue

            # Base currency volume * last price
            # = approximate USDT turnover

            quote_volume = base_volume * last_price

            if quote_volume <= 0:
                continue

            ranked.append(
                (quote_volume, symbol)
            )

        except (ValueError, TypeError):
            continue

    if not ranked:
        log.error("No valid ticker volume records.")
        return CURRENT_SYMBOLS

    ranked.sort(
        key=lambda x: (-x[0], x[1])
    )

    selected = [
        symbol
        for volume, symbol in ranked[:C.TOP_N]
    ]

    if not selected:
        log.error("TOP 150 list is empty.")
        return CURRENT_SYMBOLS

    CURRENT_SYMBOLS = selected

    LAST_UNIVERSE_REFRESH = now

    log.info(
        "OKX universe updated: %s symbols",
        len(CURRENT_SYMBOLS)
    )

    log.info(
        "Ranking: 24h estimated USDT turnover"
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
        "instId": symbol,
        "bar": TIMEFRAME,
        "limit": str(C.KLINES_LIMIT)
    }

    data = api_get(
        KLINES_URL,
        params=params
    )

    if not isinstance(data, list):
        return None

    candles = []

    for row in data:

        try:

            if len(row) < 9:
                continue

            # OKX confirm:
            # 0 = incomplete
            # 1 = completed

            if str(row[8]) != "1":
                continue

            candle = {
                "time": int(row[0]),
                "open": float(row[1]),
                "high": float(row[2]),
                "low": float(row[3]),
                "close": float(row[4]),
                "volume": float(row[7]),
                "close_time": (
                    int(row[0]) + C.TIMEFRAME_SECONDS * 1000
                )
            }

            candles.append(candle)

        except (ValueError, TypeError, IndexError):
            continue

    # OKX returns newest candles first.
    # Convert to oldest-first.

    candles.reverse()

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

    latest_index = len(candles) - 1

    if latest_index < C.BREAKOUT_LOOKBACK + 10:
        return None

    if C.ENABLE_PULLBACK:

        earliest = (
            latest_index
            - C.PULLBACK_MAX_CANDLES
            - 1
        )

        latest = (
            latest_index
            - C.PULLBACK_MIN_CANDLES
            - 1
        )

    else:

        earliest = latest_index
        latest = latest_index

    earliest = max(
        earliest,
        C.BREAKOUT_LOOKBACK
    )

    for index in range(latest, earliest - 1, -1):

        current = candles[index]

        previous = candles[
            index - C.BREAKOUT_LOOKBACK:index
        ]

        resistance = max(
            x["high"] for x in previous
        )

        support = min(
            x["low"] for x in previous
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
        avg_volume > 0
        and current["volume"]
        >= avg_volume * C.VOLUME_SPIKE_MULTIPLIER
    )

    range_ok = (
        current["range"] if False else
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

    if breakout:
        score += 20

    if spike_ok:
        score += 15

    if pullback_ok:
        score += 20

    if push_gap_ok:
        score += 20

    if fast is not None and slow is not None:

        if side == "LONG" and fast > slow:
            score += 10

        elif side == "SHORT" and fast < slow:
            score += 10

    if rsi is not None:

        if side == "LONG" and 50 <= rsi <= 75:
            score += 10

        elif side == "SHORT" and 25 <= rsi <= 50:
            score += 10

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

def format_signal(symbol, side, score, targets, rsi):

    direction = (
        "🟢 LONG"
        if side == "LONG"
        else "🔴 SHORT"
    )

    message = f"""
<b>🚀 CRYPTO SIGNAL BOT {VERSION}</b>

<b>Exchange:</b> OKX
<b>Symbol:</b> {html.escape(symbol)}
<b>Direction:</b> {direction}
<b>Timeframe:</b> 15m

━━━━━━━━━━━━━━━━━━

<b>⭐ Smart Score:</b> {score}/100

<b>Entry:</b> {targets["entry"]:.10g}
<b>Stop Loss:</b> {targets["stop"]:.10g}

━━━━━━━━━━━━━━━━━━

<b>🎯 TAKE PROFITS</b>

TP1: {targets["tp1"]:.10g} (1R)
TP2: {targets["tp2"]:.10g} (2R)
FINAL TP: {targets["final_tp"]:.10g} (25R)

━━━━━━━━━━━━━━━━━━

<b>📊 MANAGEMENT PLAN</b>

At TP2:
• Close 50% of position.
• Move remaining SL to breakeven.

<b>RSI:</b> {rsi:.2f}

<b>Estimated Risk:</b> {targets["risk_amount"]:.4g} USDT

<b>Estimated Position Size:</b>
{targets["position_size"]:.8g} base units

━━━━━━━━━━━━━━━━━━

<b>Strategy:</b>
Breakout + Spike + Pullback + Push Gap

<b>Universe:</b> Dynamic TOP 150
<b>Market:</b> USDT Linear Perpetual Swaps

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

    log.info("Exchange: OKX")

    log.info("Market: USDT Linear Perpetual Swaps")

    log.info("Universe: Dynamic TOP 150")

    log.info("Timeframe: 15m")

    log.info(
        "Strategy: Breakout + Spike + Pullback + Push Gap"
    )

    log.info("Minimum Score: %s", C.MIN_SIGNAL_SCORE)

    log.info("Long: %s", C.ENABLE_LONG)

    log.info("Short: %s", C.ENABLE_SHORT)

    log.info("Automatic Trading: OFF")

    load_state()

    telegram_send(
        f"<b>🤖 Crypto Signal Bot {VERSION} Started</b>\n\n"
        f"Exchange: OKX\n"
        f"Market: USDT Linear Perpetual Swaps\n"
        f"Universe: Dynamic TOP 150\n"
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

            log.exception(
                "Main loop error: %s",
                exc
            )

            save_state()

            time.sleep(15)


# ============================================================
# ENTRY POINT
# ============================================================

if __name__ == "__main__":
    main()
