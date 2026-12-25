
"""
Crypto Signal Bot V4.4 - Smart Scoring Engine
Binance USDT-M Futures
Dynamic Top 100 pairs by 24h quote volume
15m timeframe only
Telegram signals only - NO automatic trading

Strategy:
Breakout + Spike + Flexible Pullback + Push Gap

Smart scoring:
Breakout strength       20
Spike quality           15
Pullback quality        20
Push Gap quality        20
EMA trend               10
RSI momentum             10
Stop-loss structure      5

Trade management:
TP1 = 1R
TP2 = 2R
Final TP = 25R
At TP2: manually close 50% and move remaining SL to breakeven.

Requires:
    pip install requests

Keep config.py beside this file.
"""

import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
import config as C


# ============================================================
# STRATEGY SETTINGS
# ============================================================

BOT_VERSION = "V4.4"

TIMEFRAME = "15m"
TIMEFRAME_SECONDS = 900

TOP_SYMBOLS_COUNT = 100
UNIVERSE_REFRESH_SECONDS = 1800

CURRENT_SYMBOLS = []
LAST_UNIVERSE_REFRESH = 0

FINAL_TP_R = 25.0
TP2_CLOSE_PERCENT = 50

MIN_PULLBACK_CANDLES = 1
MAX_PULLBACK_CANDLES = 4
MAX_PUSH_GAP_CANDLES = 3

SCORE_WEIGHTS = {
    "breakout": 20,
    "spike": 15,
    "pullback": 20,
    "push_gap": 20,
    "trend": 10,
    "momentum": 10,
    "stop": 5,
}

session = requests.Session()


# ============================================================
# LOGGING
# ============================================================

logging.basicConfig(
    level=getattr(
        logging,
        str(getattr(C, "LOG_LEVEL", "INFO")).upper(),
        logging.INFO,
    ),
    format="%(asctime)s | %(levelname)s | %(message)s",
)

log = logging.getLogger("CryptoBotV4.4")


# ============================================================
# CONFIG VALIDATION
# ============================================================

REQUIRED_CONFIG = [
    "TELEGRAM_TOKEN",
    "MIN_SIGNAL_SCORE",
    "VOLUME_SPIKE_MULTIPLIER",
    "RANGE_SPIKE_MULTIPLIER",
    "PULLBACK_TOLERANCE",
    "STOP_BUFFER",
    "BREAKOUT_LOOKBACK",
    "KLINES_LIMIT",
    "SCAN_INTERVAL_SECONDS",
    "SCAN_DELAY_SECONDS",
    "MAX_SIGNALS_PER_DAY",
    "MAX_SAVED_SIGNAL_IDS",
    "STATE_FILE",
    "RETRY_ATTEMPTS",
    "RETRY_DELAY_SECONDS",
    "REQUEST_TIMEOUT",
    "TELEGRAM_POLL_TIMEOUT",
    "ENABLE_LONG",
    "ENABLE_SHORT",
    "TP1_R",
    "TP2_R",
    "EMA_FAST",
    "EMA_SLOW",
    "RSI_PERIOD",
    "BINANCE_BASE_URL",
    "EXCHANGE_INFO_ENDPOINT",
    "KLINES_ENDPOINT",
    "PUSH_GAP_MIN_RANGE_MULTIPLIER",
    "TICKER_24H_ENDPOINT",
    "QUOTE_ASSET",
    "TOP_SYMBOLS_COUNT",
    "UNIVERSE_REFRESH_SECONDS",
]


def validate_config():

    missing = [
        name for name in REQUIRED_CONFIG
        if not hasattr(C, name)
    ]

    if missing:
        raise RuntimeError(
            "Missing config variables: "
            + ", ".join(missing)
        )

    if not C.TELEGRAM_TOKEN:
        raise RuntimeError("TELEGRAM_TOKEN is empty.")

    if C.TOP_SYMBOLS_COUNT != TOP_SYMBOLS_COUNT:
        raise RuntimeError(
            "TOP_SYMBOLS_COUNT must be 100."
        )

    if C.UNIVERSE_REFRESH_SECONDS < 300:
        raise RuntimeError(
            "Universe refresh interval must be at least 300 seconds."
        )

    if C.TIMEFRAME != TIMEFRAME:
        raise RuntimeError(
            "Only 15m timeframe is supported."
        )

    if not 0 <= C.MIN_SIGNAL_SCORE <= 100:
        raise RuntimeError(
            "MIN_SIGNAL_SCORE must be between 0 and 100."
        )

    if C.KLINES_LIMIT < C.BREAKOUT_LOOKBACK + 60:
        raise RuntimeError("KLINES_LIMIT is too small.")

    if C.MAX_SAVED_SIGNAL_IDS < 1:
        raise RuntimeError(
            "MAX_SAVED_SIGNAL_IDS must be >= 1."
        )

    if C.TP1_R <= 0 or C.TP2_R <= C.TP1_R:
        raise RuntimeError("Invalid TP configuration.")

    if FINAL_TP_R != 25.0:
        raise RuntimeError("Final TP must be 25R.")

    if TP2_CLOSE_PERCENT != 50:
        raise RuntimeError("TP2 close must be 50%.")

    if C.SCAN_DELAY_SECONDS < 0:
        raise RuntimeError("Invalid scan delay.")

    if getattr(C, "AUTO_TRADING", False):
        raise RuntimeError(
            "Automatic trading must remain disabled."
        )

    log.info("Configuration validation successful.")
    log.info("Universe: Dynamic TOP 100 USDT-M Futures")
    log.info("Timeframe: %s", TIMEFRAME)
    log.info("Final TP: %sR", FINAL_TP_R)
    log.info("Minimum score: %s", C.MIN_SIGNAL_SCORE)
    log.info("Automatic trading: DISABLED")


# ============================================================
# STATE MANAGEMENT
# ============================================================

def empty_state():
    return {
        "chat_ids": [],
        "last_update_id": 0,
        "sent": [],
        "daily": {},
    }


def load_state():

    path = Path(C.STATE_FILE)

    if not path.exists():
        return empty_state()

    try:
        with path.open("r", encoding="utf-8") as file:
            data = json.load(file)

        state = empty_state()
        state.update(data)

        if not isinstance(state["chat_ids"], list):
            state["chat_ids"] = []

        if not isinstance(state["sent"], list):
            state["sent"] = []

        if not isinstance(state["daily"], dict):
            state["daily"] = {}

        return state

    except Exception:
        log.exception("Could not read state file.")
        return empty_state()


STATE = load_state()


def save_state():

    path = Path(C.STATE_FILE)
    temp = path.with_suffix(path.suffix + ".tmp")

    try:
        with temp.open("w", encoding="utf-8") as file:
            json.dump(
                STATE,
                file,
                ensure_ascii=False,
                indent=2,
            )

        temp.replace(path)

    except Exception:
        log.exception("Could not save state.")


def today_key():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def daily_count():
    return int(STATE["daily"].get(today_key(), 0))


def increase_daily_count():

    key = today_key()
    STATE["daily"][key] = daily_count() + 1

    for old_key in list(STATE["daily"]):
        if old_key < key:
            del STATE["daily"][old_key]

    save_state()


def signal_was_sent(signal_key):
    return signal_key in STATE["sent"]


def mark_sent(signal_key):

    STATE["sent"].append(signal_key)

    STATE["sent"] = STATE["sent"][
        -C.MAX_SAVED_SIGNAL_IDS:
    ]

    save_state()


# ============================================================
# HTTP REQUESTS
# ============================================================

def api_get(url, params=None):

    attempts = max(1, int(C.RETRY_ATTEMPTS))

    for attempt in range(attempts):

        try:
            response = session.get(
                url,
                params=params,
                timeout=C.REQUEST_TIMEOUT,
            )

            response.raise_for_status()
            return response.json()

        except Exception as exc:

            log.warning(
                "API request failed (%s/%s): %s",
                attempt + 1,
                attempts,
                exc,
            )

            if attempt + 1 < attempts:
                time.sleep(C.RETRY_DELAY_SECONDS)

    return None


def telegram_request(method, payload=None):

    url = (
        "https://api.telegram.org/bot"
        + C.TELEGRAM_TOKEN
        + "/"
        + method
    )

    attempts = max(1, int(C.RETRY_ATTEMPTS))

    for attempt in range(attempts):

        try:
            response = session.post(
                url,
                json=payload or {},
                timeout=C.REQUEST_TIMEOUT,
            )

            response.raise_for_status()
            data = response.json()

            if data.get("ok"):
                return data.get("result")

            log.warning(
                "Telegram returned an unsuccessful response."
            )

        except Exception as exc:

            log.warning(
                "Telegram request failed (%s/%s): %s",
                attempt + 1,
                attempts,
                exc,
            )

            if attempt + 1 < attempts:
                time.sleep(C.RETRY_DELAY_SECONDS)

    return None


# ============================================================
# TELEGRAM
# ============================================================

def send_message(chat_id, text):

    result = telegram_request(
        "sendMessage",
        {
            "chat_id": chat_id,
            "text": text,
            "disable_web_page_preview": True,
        },
    )

    return result is not None


def broadcast(text):

    successful = 0

    for chat_id in list(STATE["chat_ids"]):
        if send_message(chat_id, text):
            successful += 1

    return successful


def process_telegram_updates():

    result = telegram_request(
        "getUpdates",
        {
            "offset": STATE["last_update_id"] + 1,
            "timeout": C.TELEGRAM_POLL_TIMEOUT,
            "allowed_updates": ["message"],
        },
    )

    if not result:
        return

    for update in result:

        STATE["last_update_id"] = max(
            STATE["last_update_id"],
            int(update.get("update_id", 0)),
        )

        message = update.get("message", {})
        chat = message.get("chat", {})

        chat_id = str(chat.get("id", ""))
        text = str(message.get("text", "")).strip()

        if not chat_id:
            continue

        if text.startswith("/start"):

            if chat_id not in STATE["chat_ids"]:
                STATE["chat_ids"].append(chat_id)

            save_state()

            send_message(
                chat_id,
                "ربات سیگنال کریپتو فعال شد.\n"
                "نسخه: V4.4\n"
                "Universe: TOP 100 Binance USDT-M Futures\n"
                "Strategy: Breakout + Spike + Pullback + Push Gap\n"
                "Timeframe: 15m\n"
                "Automatic trading: OFF\n\n"
                "برای وضعیت ربات دستور /status را بفرست.",
            )

        elif text.startswith("/stop"):

            if chat_id in STATE["chat_ids"]:
                STATE["chat_ids"].remove(chat_id)
                save_state()

            send_message(
                chat_id,
                "اشتراک سیگنال متوقف شد."
            )

        elif text.startswith("/status"):

            send_message(
                chat_id,
                "Crypto Signal Bot V4.4\n"
                "Status: Running\n"
                "Timeframe: 15m\n"
                "Universe: TOP 100 USDT-M Futures\n"
                "Active pairs: "
                + str(len(CURRENT_SYMBOLS))
                + "\n"
                "Minimum score: "
                + str(C.MIN_SIGNAL_SCORE)
                + "\n"
                "Signals today: "
                + str(daily_count())
                + "\n"
                "Subscribers: "
                + str(len(STATE["chat_ids"]))
                + "\nAutomatic trading: DISABLED",
            )

    save_state()


# ============================================================
# BINANCE DYNAMIC MARKET UNIVERSE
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

    exchange_url = (
        C.BINANCE_BASE_URL
        + C.EXCHANGE_INFO_ENDPOINT
    )

    ticker_url = (
        C.BINANCE_BASE_URL
        + C.TICKER_24H_ENDPOINT
    )

    exchange_data = api_get(exchange_url)

    if not exchange_data:
        if CURRENT_SYMBOLS:
            log.warning(
                "Exchange info refresh failed. "
                "Keeping last verified universe."
            )
            return CURRENT_SYMBOLS

        raise RuntimeError(
            "Could not fetch Binance exchange info."
        )

    ticker_data = api_get(ticker_url)

    if (
        not ticker_data
        or not isinstance(ticker_data, list)
    ):
        if CURRENT_SYMBOLS:
            log.warning(
                "24h ticker refresh failed. "
                "Keeping last verified universe."
            )
            return CURRENT_SYMBOLS

        raise RuntimeError(
            "Could not fetch Binance 24h ticker data."
        )

    eligible = set()

    for item in exchange_data.get("symbols", []):

        if (
            item.get("quoteAsset") == C.QUOTE_ASSET
            and item.get("contractType") == "PERPETUAL"
            and item.get("status") == "TRADING"
        ):

            symbol = item.get("symbol")

            if symbol:
                eligible.add(symbol)

    ranked = []

    for ticker in ticker_data:

        symbol = ticker.get("symbol")

        if symbol not in eligible:
            continue

        try:
            quote_volume = float(
                ticker.get("quoteVolume", 0)
            )

        except (TypeError, ValueError):
            continue

        if quote_volume <= 0:
            continue

        ranked.append((symbol, quote_volume))

    ranked.sort(
        key=lambda item: item[1],
        reverse=True,
    )

    selected = [
        symbol
        for symbol, volume
        in ranked[:C.TOP_SYMBOLS_COUNT]
    ]

    if len(selected) != TOP_SYMBOLS_COUNT:

        if CURRENT_SYMBOLS:
            log.warning(
                "Only %s eligible symbols found. "
                "Keeping last verified universe.",
                len(selected),
            )
            return CURRENT_SYMBOLS

        raise RuntimeError(
            "Could not build a complete TOP 100 universe."
        )

    CURRENT_SYMBOLS = selected
    LAST_UNIVERSE_REFRESH = now

    log.info(
        "UNIVERSE UPDATED | %s symbols selected",
        len(CURRENT_SYMBOLS),
    )

    for index, (symbol, volume) in enumerate(
        ranked[:TOP_SYMBOLS_COUNT],
        start=1,
    ):

        log.info(
            "TOP %03d | %s | 24h quote volume: %.2f USDT",
            index,
            symbol,
            volume,
        )

    return CURRENT_SYMBOLS


# ============================================================
# BINANCE CANDLES
# ============================================================

def fetch_candles(symbol):

    url = C.BINANCE_BASE_URL + C.KLINES_ENDPOINT

    data = api_get(
        url,
        {
            "symbol": symbol,
            "interval": TIMEFRAME,
            "limit": C.KLINES_LIMIT,
        },
    )

    if not data:
        return None

    now_ms = int(time.time() * 1000)
    candles = []

    for row in data:

        # Ignore currently forming candle.
        if int(row[6]) >= now_ms:
            continue

        candles.append({
            "time": int(row[0]),
            "open": float(row[1]),
            "high": float(row[2]),
            "low": float(row[3]),
            "close": float(row[4]),
            "volume": float(row[5]),
        })

    if len(candles) < C.BREAKOUT_LOOKBACK + 30:
        return None

    return candles


# ============================================================
# INDICATORS
# ============================================================

def ema(values, period):

    if len(values) < period:
        return None

    alpha = 2.0 / (period + 1.0)

    value = sum(values[:period]) / period

    for item in values[period:]:
        value = (
            alpha * item
            + (1 - alpha) * value
        )

    return value


def rsi(values, period):

    if len(values) <= period:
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
            avg_gain * (period - 1)
            + gains[i]
        ) / period

        avg_loss = (
            avg_loss * (period - 1)
            + losses[i]
        ) / period

    if avg_loss == 0:
        return 100.0

    rs = avg_gain / avg_loss

    return 100 - (100 / (1 + rs))


def average_range(data, end_index, period=20):

    start = max(0, end_index - period)
    subset = data[start:end_index]

    if not subset:
        return 0.0

    return sum(
        max(c["high"] - c["low"], 0)
        for c in subset
    ) / len(subset)


def clamp(value, low=0.0, high=1.0):
    return max(low, min(high, value))


def safe_ratio(a, b):

    if b <= 0:
        return 0.0

    return a / b


# ============================================================
# SMART BREAKOUT DETECTION
# ============================================================

def find_breakouts(data):

    """
    Breakout is mandatory.
    Candle must CLOSE outside previous range.
    """

    last_index = len(data) - 1

    first_candidate = max(
        C.BREAKOUT_LOOKBACK,
        last_index
        - MAX_PULLBACK_CANDLES
        - MAX_PUSH_GAP_CANDLES,
    )

    candidates = []

    for index in range(
        first_candidate,
        last_index,
    ):

        candle = data[index]

        previous = data[
            index - C.BREAKOUT_LOOKBACK:index
        ]

        if len(previous) != C.BREAKOUT_LOOKBACK:
            continue

        previous_high = max(
            x["high"] for x in previous
        )

        previous_low = min(
            x["low"] for x in previous
        )

        avg_range = average_range(data, index)

        if avg_range <= 0:
            continue

        candle_range = (
            candle["high"] - candle["low"]
        )

        if candle_range <= 0:
            continue

        body = abs(
            candle["close"] - candle["open"]
        )

        body_ratio = body / candle_range

        if candle["close"] > previous_high:

            direction = "LONG"
            level = previous_high

            close_distance = (
                candle["close"] - previous_high
            ) / avg_range

        elif candle["close"] < previous_low:

            direction = "SHORT"
            level = previous_low

            close_distance = (
                previous_low - candle["close"]
            ) / avg_range

        else:
            continue

        strength = (
            0.60 * clamp(close_distance / 0.50)
            + 0.40 * clamp(body_ratio)
        )

        candidates.append({
            "index": index,
            "direction": direction,
            "level": level,
            "strength": strength,
            "avg_range": avg_range,
        })

    return candidates


# ============================================================
# SPIKE DETECTION
# ============================================================

def evaluate_spike(data, index):

    candle = data[index]

    previous = data[
        max(0, index - 20):index
    ]

    if len(previous) < 10:
        return None

    avg_volume = sum(
        x["volume"] for x in previous
    ) / len(previous)

    avg_candle_range = sum(
        x["high"] - x["low"]
        for x in previous
    ) / len(previous)

    current_range = (
        candle["high"] - candle["low"]
    )

    volume_ratio = safe_ratio(
        candle["volume"],
        avg_volume,
    )

    range_ratio = safe_ratio(
        current_range,
        avg_candle_range,
    )

    # BOTH conditions are mandatory.
    if volume_ratio < C.VOLUME_SPIKE_MULTIPLIER:
        return None

    if range_ratio < C.RANGE_SPIKE_MULTIPLIER:
        return None

    volume_strength = clamp(
        volume_ratio / max(
            C.VOLUME_SPIKE_MULTIPLIER * 2,
            0.01,
        )
    )

    range_strength = clamp(
        range_ratio / max(
            C.RANGE_SPIKE_MULTIPLIER * 2,
            0.01,
        )
    )

    quality = (
        volume_strength * 0.55
        + range_strength * 0.45
    )

    return {
        "volume_ratio": volume_ratio,
        "range_ratio": range_ratio,
        "quality": quality,
    }


# ============================================================
# FLEXIBLE PULLBACK DETECTION
# ============================================================

def find_all_pullbacks(data, breakout, direction):

    """
    Pullback must begin immediately after breakout.
    Consecutive candles only.
    Tests all durations from 1 to 4 candles.
    """

    breakout_index = breakout["index"]
    level = breakout["level"]
    avg_range = breakout["avg_range"]

    tolerance = max(
        avg_range * C.PULLBACK_TOLERANCE,
        1e-12,
    )

    results = []

    for count in range(
        MIN_PULLBACK_CANDLES,
        MAX_PULLBACK_CANDLES + 1,
    ):

        start_index = breakout_index + 1
        end_index = start_index + count - 1

        if end_index + 3 >= len(data):
            continue

        window = data[
            start_index:end_index + 1
        ]

        if len(window) != count:
            continue

        if direction == "LONG":

            touched = any(
                c["low"] <= level + tolerance
                for c in window
            )

            maintained = all(
                c["close"] >= level
                for c in window
            )

            penetration = max(
                0.0,
                level - min(
                    c["low"] for c in window
                ),
            )

            closest_distance = min(
                abs(c["low"] - level)
                for c in window
            )

        else:

            touched = any(
                c["high"] >= level - tolerance
                for c in window
            )

            maintained = all(
                c["close"] <= level
                for c in window
            )

            penetration = max(
                0.0,
                max(
                    c["high"] for c in window
                ) - level,
            )

            closest_distance = min(
                abs(c["high"] - level)
                for c in window
            )

        if not touched or not maintained:
            continue

        proximity_quality = 1.0 - clamp(
            closest_distance / tolerance
        )

        penetration_quality = 1.0 - clamp(
            penetration / tolerance
        )

        duration_quality = 1.0 - (
            (count - 1) / MAX_PULLBACK_CANDLES
        ) * 0.15

        quality = (
            proximity_quality * 0.35
            + penetration_quality * 0.50
            + duration_quality * 0.15
        )

        results.append({
            "start": start_index,
            "end": end_index,
            "count": count,
            "quality": clamp(quality),
            "penetration": penetration,
            "closest_distance": closest_distance,
        })

    return results


# ============================================================
# PUSH GAP DETECTION
# ============================================================

def evaluate_push_gap(
    data,
    pullback,
    direction,
    avg_range,
):

    """
    Three-candle Fair Value Gap.
    All three FVG candles must be AFTER pullback.
    Latest closed candle confirms entry.
    """

    index = len(data) - 1
    first_index = index - 2

    if first_index < 0:
        return None

    if first_index <= pullback["end"]:
        return None

    if index - pullback["end"] > MAX_PUSH_GAP_CANDLES:
        return None

    first = data[first_index]
    previous = data[index - 1]
    current = data[index]

    min_gap = (
        avg_range * C.PUSH_GAP_MIN_RANGE_MULTIPLIER
    )

    current_range = (
        current["high"] - current["low"]
    )

    if current_range <= 0:
        return None

    body_ratio = (
        abs(current["close"] - current["open"])
        / current_range
    )

    if direction == "LONG":

        gap_size = (
            current["low"] - first["high"]
        )

        valid = (
            gap_size >= min_gap
            and current["close"] > current["open"]
            and current["close"] > previous["high"]
        )

    else:

        gap_size = (
            first["low"] - current["high"]
        )

        valid = (
            gap_size >= min_gap
            and current["close"] < current["open"]
            and current["close"] < previous["low"]
        )

    if not valid:
        return None

    gap_strength = clamp(
        gap_size / max(
            avg_range * 0.75,
            1e-12,
        )
    )

    push_strength = clamp(body_ratio)

    quality = (
        gap_strength * 0.60
        + push_strength * 0.40
    )

    return {
        "index": index,
        "gap_size": gap_size,
        "quality": clamp(quality),
        "body_ratio": body_ratio,
    }


# ============================================================
# TREND AND MOMENTUM
# ============================================================

def trend_quality(closes, direction):

    fast = ema(closes, C.EMA_FAST)
    slow = ema(closes, C.EMA_SLOW)

    if fast is None or slow is None:
        return 0.5

    if direction == "LONG":
        return 1.0 if fast > slow else 0.0

    return 1.0 if fast < slow else 0.0


def momentum_quality(closes, direction):

    value = rsi(closes, C.RSI_PERIOD)

    if value is None:
        return 0.5

    if direction == "LONG":
        return clamp((value - 45) / 25)

    return clamp((55 - value) / 25)


# ============================================================
# STOP-LOSS STRUCTURE
# ============================================================

def calculate_stop(
    data,
    breakout,
    pullback,
    direction,
):

    level = breakout["level"]

    window = data[
        pullback["start"]:pullback["end"] + 1
    ]

    buffer = (
        breakout["avg_range"] * C.STOP_BUFFER
    )

    if direction == "LONG":

        structural_low = min(
            c["low"] for c in window
        )

        stop = min(
            structural_low,
            level,
        ) - buffer

        entry = data[-1]["close"]
        risk = entry - stop

    else:

        structural_high = max(
            c["high"] for c in window
        )

        stop = max(
            structural_high,
            level,
        ) + buffer

        entry = data[-1]["close"]
        risk = stop - entry

    if risk <= 0:
        return None

    risk_ratio = (
        risk / max(
            breakout["avg_range"],
            1e-12,
        )
    )

    quality = 1.0 - clamp(
        (risk_ratio - 1.0) / 5.0
    )

    return {
        "entry": entry,
        "stop": stop,
        "risk": risk,
        "quality": quality,
    }


# ============================================================
# SMART SCORING
# ============================================================

def calculate_smart_score(
    breakout,
    spike,
    pullback,
    push_gap,
    trend,
    momentum,
    stop,
):

    components = {
        "breakout": breakout["strength"],
        "spike": spike["quality"],
        "pullback": pullback["quality"],
        "push_gap": push_gap["quality"],
        "trend": trend,
        "momentum": momentum,
        "stop": stop["quality"],
    }

    score = 0.0

    for key, weight in SCORE_WEIGHTS.items():
        score += components[key] * weight

    return round(score, 2), components


# ============================================================
# SETUP ANALYSIS
# ============================================================

def analyze(symbol, data):

    result = {
        "symbol": symbol,
        "approved": False,
        "reason": "Not analyzed",
        "stages": {
            "breakout": False,
            "spike": False,
            "pullback": False,
            "push_gap": False,
        },
        "candidates": 0,
        "rejections": {},
    }

    if (
        not data
        or len(data) < C.BREAKOUT_LOOKBACK + 30
    ):

        result["reason"] = "Insufficient market data"
        return result

    closes = [
        candle["close"]
        for candle in data
    ]

    breakout_candidates = find_breakouts(data)

    result["candidates"] = len(
        breakout_candidates
    )

    if not breakout_candidates:
        result["reason"] = "No breakout in search window"
        return result

    valid_setups = []

    for breakout in breakout_candidates:

        direction = breakout["direction"]

        if direction == "LONG" and not C.ENABLE_LONG:

            result["rejections"]["direction_disabled"] = (
                result["rejections"].get(
                    "direction_disabled", 0
                ) + 1
            )

            continue

        if direction == "SHORT" and not C.ENABLE_SHORT:

            result["rejections"]["direction_disabled"] = (
                result["rejections"].get(
                    "direction_disabled", 0
                ) + 1
            )

            continue

        result["stages"]["breakout"] = True

        spike = evaluate_spike(
            data,
            breakout["index"],
        )

        if spike is None:

            result["rejections"]["spike"] = (
                result["rejections"].get(
                    "spike", 0
                ) + 1
            )

            continue

        result["stages"]["spike"] = True

        pullbacks = find_all_pullbacks(
            data,
            breakout,
            direction,
        )

        if not pullbacks:

            result["rejections"]["pullback"] = (
                result["rejections"].get(
                    "pullback", 0
                ) + 1
            )

            continue

        result["stages"]["pullback"] = True

        for pullback in pullbacks:

            push_gap = evaluate_push_gap(
                data,
                pullback,
                direction,
                breakout["avg_range"],
            )

            if push_gap is None:

                result["rejections"]["push_gap"] = (
                    result["rejections"].get(
                        "push_gap", 0
                    ) + 1
                )

                continue

            result["stages"]["push_gap"] = True

            stop = calculate_stop(
                data,
                breakout,
                pullback,
                direction,
            )

            if stop is None:

                result["rejections"]["stop"] = (
                    result["rejections"].get(
                        "stop", 0
                    ) + 1
                )

                continue

            trend = trend_quality(
                closes,
                direction,
            )

            momentum = momentum_quality(
                closes,
                direction,
            )

            score, components = calculate_smart_score(
                breakout,
                spike,
                pullback,
                push_gap,
                trend,
                momentum,
                stop,
            )

            valid_setups.append({
                "direction": direction,
                "breakout": breakout,
                "spike": spike,
                "pullback": pullback,
                "push_gap": push_gap,
                "stop": stop,
                "trend": trend,
                "momentum": momentum,
                "score": score,
                "components": components,
            })

    if not valid_setups:
        result["reason"] = "No complete valid setup"
        return result

    valid_setups.sort(
        key=lambda x: (
            x["score"],
            x["breakout"]["index"],
            x["pullback"]["quality"],
        ),
        reverse=True,
    )

    best = valid_setups[0]

    result["score"] = best["score"]
    result["components"] = best["components"]

    if best["score"] < C.MIN_SIGNAL_SCORE:

        result["reason"] = (
            "Score below minimum: "
            + str(best["score"])
        )

        return result

    result.update(best)
    result["approved"] = True
    result["reason"] = "Approved"

    return result


# ============================================================
# TARGET CALCULATION
# ============================================================

def calculate_targets(entry, stop, direction):

    risk = abs(entry - stop)

    if direction == "LONG":

        return {
            "tp1": entry + risk * C.TP1_R,
            "tp2": entry + risk * C.TP2_R,
            "final": entry + risk * FINAL_TP_R,
        }

    return {
        "tp1": entry - risk * C.TP1_R,
        "tp2": entry - risk * C.TP2_R,
        "final": entry - risk * FINAL_TP_R,
    }


# ============================================================
# SIGNAL FORMATTING
# ============================================================

def format_price(value):

    if value >= 1000:
        return f"{value:.2f}"

    if value >= 1:
        return f"{value:.5f}"

    return f"{value:.8f}"


def build_signal_message(result):

    symbol = result["symbol"]
    direction = result["direction"]

    stop = result["stop"]
    entry = stop["entry"]
    stop_price = stop["stop"]

    targets = calculate_targets(
        entry,
        stop_price,
        direction,
    )

    score = result["score"]
    components = result["components"]

    if score >= 90:
        quality = "VERY STRONG"

    elif score >= 80:
        quality = "STRONG"

    else:
        quality = "ACCEPTABLE"

    message = (
        "🚨 CRYPTO SIGNAL V4.4\n\n"
        f"Symbol: {symbol}\n"
        f"Direction: {direction}\n"
        f"Timeframe: {TIMEFRAME}\n"
        f"Score: {score}/100\n"
        f"Quality: {quality}\n\n"
        "ENTRY: " + format_price(entry) + "\n"
        "STOP LOSS: " + format_price(stop_price) + "\n\n"
        "TP1 (" + str(C.TP1_R) + "R): "
        + format_price(targets["tp1"]) + "\n"
        "TP2 (" + str(C.TP2_R) + "R): "
        + format_price(targets["tp2"]) + "\n"
        "FINAL TP (25R): "
        + format_price(targets["final"]) + "\n\n"
        "MANAGEMENT:\n"
        "At TP2: manually close 50%.\n"
        "Move remaining SL to breakeven manually.\n\n"
        "SMART SCORE BREAKDOWN:\n"
        f"Breakout: {components['breakout'] * 20:.1f}/20\n"
        f"Spike: {components['spike'] * 15:.1f}/15\n"
        f"Pullback: {components['pullback'] * 20:.1f}/20\n"
        f"Push Gap: {components['push_gap'] * 20:.1f}/20\n"
        f"EMA Trend: {components['trend'] * 10:.1f}/10\n"
        f"RSI Momentum: {components['momentum'] * 10:.1f}/10\n"
        f"Stop Structure: {components['stop'] * 5:.1f}/5\n\n"
        "Strategy: Breakout + Spike + Pullback + Push Gap\n"
        "Universe: TOP 100 Binance USDT-M Futures\n"
        "Automatic trading: DISABLED\n"
        "Signals only."
    )

    return message


# ============================================================
# DIAGNOSTICS
# ============================================================

def scan_report(results):

    totals = {
        "breakout": 0,
        "spike": 0,
        "pullback": 0,
        "push_gap": 0,
    }

    approved = 0
    rejected = 0
    reasons = {}

    for result in results:

        for stage in totals:

            if result["stages"][stage]:
                totals[stage] += 1

        if result["approved"]:
            approved += 1

        else:
            rejected += 1
            reason = result["reason"]

            reasons[reason] = (
                reasons.get(reason, 0) + 1
            )

    log.info(
        "STAGE REPORT | breakout=%s | spike=%s | pullback=%s | push_gap=%s",
        totals["breakout"],
        totals["spike"],
        totals["pullback"],
        totals["push_gap"],
    )

    log.info(
        "SCAN REPORT | scanned=%s | approved=%s | rejected=%s",
        len(results),
        approved,
        rejected,
    )

    log.info(
        "REJECTION REPORT | %s",
        reasons,
    )


# ============================================================
# SIGNAL DEDUPLICATION
# ============================================================

def make_signal_key(symbol, result):

    breakout_time = result["breakout"]["index"]
    push_gap_time = result["push_gap"]["index"]

    return (
        symbol
        + "|"
        + TIMEFRAME
        + "|"
        + result["direction"]
        + "|"
        + str(breakout_time)
        + "|"
        + str(push_gap_time)
    )


# ============================================================
# SCANNER
# ============================================================

def scan_market():

    results = []

    symbols = get_universe()

    log.info(
        "Starting market scan | symbols=%s",
        len(symbols),
    )

    for symbol in symbols:

        try:

            data = fetch_candles(symbol)

            if data is None:

                log.warning(
                    "%s | data unavailable",
                    symbol,
                )

                continue

            result = analyze(symbol, data)
            results.append(result)

            if not result["approved"]:

                log.info(
                    "%s | REJECTED | %s | candidates=%s | details=%s",
                    symbol,
                    result["reason"],
                    result["candidates"],
                    result["rejections"],
                )

                continue

            signal_key = make_signal_key(
                symbol,
                result,
            )

            if signal_was_sent(signal_key):

                log.info(
                    "%s | Duplicate signal skipped.",
                    symbol,
                )

                continue

            if daily_count() >= C.MAX_SIGNALS_PER_DAY:

                log.warning(
                    "Daily signal limit reached."
                )

                break

            message = build_signal_message(result)
            successful = broadcast(message)

            if successful > 0:

                mark_sent(signal_key)
                increase_daily_count()

                log.info(
                    "%s | SIGNAL SENT | direction=%s | score=%s",
                    symbol,
                    result["direction"],
                    result["score"],
                )

            else:

                log.warning(
                    "%s | No successful Telegram delivery.",
                    symbol,
                )

        except Exception:

            log.exception(
                "Error analyzing %s",
                symbol,
            )

        time.sleep(C.SCAN_DELAY_SECONDS)

    scan_report(results)


# ============================================================
# MAIN LOOP
# ============================================================

def main():

    validate_config()

    get_universe(force_refresh=True)

    log.info("Crypto Signal Bot V4.4 started.")
    log.info("Timeframe: %s", TIMEFRAME)
    log.info("Dynamic symbols: %s", len(CURRENT_SYMBOLS))
    log.info(
        "Universe refresh: %s seconds",
        C.UNIVERSE_REFRESH_SECONDS,
    )
    log.info("Automatic trading: DISABLED")

    last_scan = 0

    while True:

        try:

            process_telegram_updates()

            now = time.time()

            if now - last_scan >= C.SCAN_INTERVAL_SECONDS:

                scan_market()
                last_scan = time.time()

            time.sleep(1)

        except KeyboardInterrupt:

            log.info("Bot stopped by user.")
            break

        except Exception:

            log.exception("Main loop error.")
            time.sleep(C.RETRY_DELAY_SECONDS)


if __name__ == "__main__":
    main()
