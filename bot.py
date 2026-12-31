# -*- coding: utf-8 -*-
"""
CRYPTO SIGNAL BOT V5.4
OKX - DYNAMIC TOP 100 USDT PERPETUAL SWAPS
TIMEFRAME: 15m
SIGNALS ONLY - AUTO TRADING DISABLED

Strategy:
Breakout + Flexible Volume/Range Spike
+ 1..4 Candle Pullback
+ Push Gap / FVG
+ Confirmation
+ Real Weighted Score

Risk:
TP1 = 1R
TP2 = 2R
FINAL TP = 25R
At TP2: close 50%, move remaining SL to breakeven.

Requires:
pip install requests
"""

import html
import json
import logging
import math
import os
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import requests
import config as C


# ============================================================
# VERSION AND CONFIGURATION
# ============================================================

VERSION = "V5.4-OKX-TOP100-FLEXIBLE-15M"

BASE_URL = getattr(
    C, "OKX_BASE_URL", "https://www.okx.com"
).rstrip("/")

INSTRUMENTS_URL = getattr(
    C, "OKX_INSTRUMENTS_URL",
    BASE_URL + "/api/v5/public/instruments"
)

CANDLES_URL = getattr(
    C, "OKX_CANDLES_URL",
    BASE_URL + "/api/v5/market/candles"
)

TICKERS_URL = getattr(
    C, "OKX_TICKERS_URL",
    BASE_URL + "/api/v5/market/tickers"
)

TIMEFRAME = "15m"
TOP_SYMBOL_COUNT = 100

REQUEST_TIMEOUT = int(getattr(C, "REQUEST_TIMEOUT", 20))
API_RETRY_ATTEMPTS = int(getattr(C, "API_RETRY_ATTEMPTS", 3))
API_RETRY_DELAY = float(getattr(C, "API_RETRY_DELAY", 2))

SCAN_INTERVAL_SECONDS = int(
    getattr(C, "SCAN_INTERVAL_SECONDS", 180)
)

SCAN_SYMBOL_DELAY = float(
    getattr(C, "SCAN_SYMBOL_DELAY", 0.15)
)

UNIVERSE_CACHE_SECONDS = int(
    getattr(C, "UNIVERSE_CACHE_SECONDS", 1800)
)

UNIVERSE_RETRY_SECONDS = int(
    getattr(C, "UNIVERSE_RETRY_SECONDS", 60)
)

KLINES_LIMIT = int(getattr(C, "KLINES_LIMIT", 200))

MIN_SIGNAL_SCORE = int(
    getattr(C, "MIN_SIGNAL_SCORE", 70)
)

SIGNALS_ONLY = True
AUTO_TRADING = False

TP1_R = float(getattr(C, "TP1_R", 1))
TP2_R = float(getattr(C, "TP2_R", 2))
FINAL_TP_R = float(getattr(C, "FINAL_TP_R", 25))

TP2_CLOSE_PERCENT = float(
    getattr(C, "TP2_CLOSE_PERCENT", 50)
)

MAX_SIGNALS_PER_DAY = int(
    getattr(C, "MAX_SIGNALS_PER_DAY", 10)
)

MAX_SAVED_SIGNAL_IDS = int(
    getattr(C, "MAX_SAVED_SIGNAL_IDS", 500)
)

STATE_FILE = Path(
    getattr(C, "STATE_FILE", "bot_state.json")
)

ENABLE_LONG = bool(getattr(C, "ENABLE_LONG", True))
ENABLE_SHORT = bool(getattr(C, "ENABLE_SHORT", True))

ENABLE_BREAKOUT = bool(
    getattr(C, "ENABLE_BREAKOUT", True)
)

ENABLE_SPIKE = bool(
    getattr(C, "ENABLE_SPIKE", True)
)

ENABLE_PULLBACK = bool(
    getattr(C, "ENABLE_PULLBACK", True)
)

ENABLE_PUSH_GAP = bool(
    getattr(C, "ENABLE_PUSH_GAP", True)
)

BREAKOUT_LOOKBACK = int(
    getattr(C, "BREAKOUT_LOOKBACK", 20)
)

VOLUME_SPIKE_MULTIPLIER = float(
    getattr(C, "VOLUME_SPIKE_MULTIPLIER", 1.40)
)

RANGE_SPIKE_MULTIPLIER = float(
    getattr(C, "RANGE_SPIKE_MULTIPLIER", 1.15)
)

MIN_BODY_RATIO = float(
    getattr(C, "MIN_BODY_RATIO", 0.45)
)

MIN_CLOSE_POSITION = float(
    getattr(C, "MIN_CLOSE_POSITION", 0.60)
)

PULLBACK_TOLERANCE = float(
    getattr(C, "PULLBACK_TOLERANCE", 0.003)
)

MAX_PULLBACK_DEPTH = float(
    getattr(C, "MAX_PULLBACK_DEPTH", 1.40)
)

MAX_PULLBACK_BARS = int(
    getattr(C, "MAX_PULLBACK_BARS", 4)
)

MIN_PUSH_GAP_ATR = float(
    getattr(C, "MIN_PUSH_GAP_ATR", 0.03)
)

PUSH_MIN_BODY_RATIO = float(
    getattr(C, "PUSH_MIN_BODY_RATIO", 0.35)
)

PUSH_MIN_CLOSE_POSITION = float(
    getattr(C, "PUSH_MIN_CLOSE_POSITION", 0.60)
)

FVG_CONFIRM_MIN_BODY_RATIO = float(
    getattr(C, "FVG_CONFIRM_MIN_BODY_RATIO", 0.25)
)

FVG_CONFIRM_MIN_CLOSE_POSITION = float(
    getattr(C, "FVG_CONFIRM_MIN_CLOSE_POSITION", 0.55)
)

EMA_FAST = int(getattr(C, "EMA_FAST", 20))
EMA_SLOW = int(getattr(C, "EMA_SLOW", 50))

EMA_SLOPE_PERIOD = int(
    getattr(
        C,
        "TREND_SLOPE_LOOKBACK",
        getattr(C, "EMA_SLOPE_PERIOD", 5)
    )
)

RSI_PERIOD = int(getattr(C, "RSI_PERIOD", 14))

ATR_PERIOD = int(getattr(C, "ATR_PERIOD", 14))

LONG_RSI_MIN = float(getattr(C, "LONG_RSI_MIN", 50))
LONG_RSI_MAX = float(getattr(C, "LONG_RSI_MAX", 75))

SHORT_RSI_MIN = float(getattr(C, "SHORT_RSI_MIN", 25))
SHORT_RSI_MAX = float(getattr(C, "SHORT_RSI_MAX", 50))

MIN_STOP_ATR = float(getattr(C, "MIN_STOP_ATR", 0.15))
MAX_STOP_ATR = float(getattr(C, "MAX_STOP_ATR", 2.5))

STOP_BUFFER = float(getattr(C, "STOP_BUFFER", 0.005))

TELEGRAM_TOKEN = (
    getattr(C, "TELEGRAM_BOT_TOKEN", "")
    or getattr(C, "BOT_TOKEN", "")
    or os.getenv("TELEGRAM_BOT_TOKEN", "")
    or ""
).strip()

TELEGRAM_API = (
    f"https://api.telegram.org/bot{TELEGRAM_TOKEN}"
    if TELEGRAM_TOKEN else ""
)

POLLING_INTERVAL = int(
    getattr(C, "TELEGRAM_LONG_POLL_SECONDS", 20)
)

DIAGNOSTICS_ENABLED = bool(
    getattr(C, "DIAGNOSTICS_ENABLED", True)
)

LOG_LEVEL = getattr(C, "LOG_LEVEL", "INFO")


# ============================================================
# LOGGING
# ============================================================

logging.basicConfig(
    level=getattr(
        logging,
        str(LOG_LEVEL).upper(),
        logging.INFO
    ),
    format="%(asctime)s | %(levelname)s | %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(
            "bot.log",
            encoding="utf-8"
        )
    ]
)

log = logging.getLogger("CryptoSignalBot")


# ============================================================
# GLOBAL STATE
# ============================================================

session = requests.Session()

session.headers.update({
    "User-Agent": "CryptoSignalBot/5.4"
})

universe = []
universe_last_update = 0
universe_last_attempt = 0

state = {
    "offset": 0,
    "chats": [],
    "sent_signals": [],
    "daily_counts": {},
    "last_scan": 0
}

diagnostics = Counter()
symbol_diagnostics = Counter()


# ============================================================
# GENERAL HELPERS
# ============================================================

def now_utc():
    return datetime.now(timezone.utc)


def today_key():
    return now_utc().strftime("%Y-%m-%d")


def safe_float(value, default=0.0):
    try:
        result = float(value)

        if not math.isfinite(result):
            return default

        return result

    except (TypeError, ValueError):
        return default


def load_state():
    global state

    if not STATE_FILE.exists():
        save_state()
        return

    try:
        with STATE_FILE.open(
            "r",
            encoding="utf-8"
        ) as f:
            loaded = json.load(f)

        if isinstance(loaded, dict):
            state.update(loaded)

        for key, default in {
            "offset": 0,
            "chats": [],
            "sent_signals": [],
            "daily_counts": {},
            "last_scan": 0
        }.items():

            if key not in state:
                state[key] = default

        if not isinstance(state["chats"], list):
            state["chats"] = []

        if not isinstance(state["sent_signals"], list):
            state["sent_signals"] = []

        if not isinstance(state["daily_counts"], dict):
            state["daily_counts"] = {}

        log.info("State loaded successfully.")

    except Exception as exc:
        log.exception(
            "Could not load state: %s",
            exc
        )


def save_state():
    try:
        temp_file = STATE_FILE.with_suffix(".tmp")

        with temp_file.open(
            "w",
            encoding="utf-8"
        ) as f:

            json.dump(
                state,
                f,
                ensure_ascii=False,
                indent=2
            )

        temp_file.replace(STATE_FILE)

    except Exception as exc:
        log.exception(
            "Could not save state: %s",
            exc
        )


def request_json(url, params=None):
    last_error = None

    for attempt in range(API_RETRY_ATTEMPTS):

        try:
            response = session.get(
                url,
                params=params,
                timeout=REQUEST_TIMEOUT
            )

            response.raise_for_status()

            data = response.json()

            if not isinstance(data, dict):
                raise ValueError(
                    "Invalid API response"
                )

            if str(data.get("code", "0")) != "0":
                raise ValueError(
                    "OKX API error: "
                    + str(data.get("msg", "Unknown"))
                )

            return data

        except Exception as exc:

            last_error = exc

            log.warning(
                "Request failed (%s/%s): %s",
                attempt + 1,
                API_RETRY_ATTEMPTS,
                exc
            )

            if attempt + 1 < API_RETRY_ATTEMPTS:
                time.sleep(API_RETRY_DELAY)

    raise RuntimeError(
        f"API request failed: {last_error}"
    )


# ============================================================
# TELEGRAM
# ============================================================

def telegram_call(method, payload=None):

    if not TELEGRAM_API:
        return None

    payload = payload or {}

    timeout = REQUEST_TIMEOUT

    if method == "getUpdates":
        timeout = max(
            REQUEST_TIMEOUT,
            POLLING_INTERVAL + 10
        )

    try:
        response = session.post(
            f"{TELEGRAM_API}/{method}",
            json=payload,
            timeout=timeout
        )

        response.raise_for_status()

        result = response.json()

        if not result.get("ok"):
            log.warning(
                "Telegram error: %s",
                result
            )

        return result

    except Exception as exc:

        log.warning(
            "Telegram request failed: %s",
            exc
        )

        return None


def send_telegram(chat_id, message):

    result = telegram_call(
        "sendMessage",
        {
            "chat_id": chat_id,
            "text": message,
            "parse_mode": "HTML",
            "disable_web_page_preview": True
        }
    )

    return bool(
        result and result.get("ok")
    )


def broadcast(message):

    chats = list(state.get("chats", []))

    if not chats:
        log.warning(
            "No Telegram subscribers. Signal not delivered."
        )

        return False

    successful = 0

    for chat_id in chats:

        if send_telegram(chat_id, message):
            successful += 1

        time.sleep(0.1)

    log.info(
        "Telegram delivery: %s/%s",
        successful,
        len(chats)
    )

    return successful > 0


def add_chat(chat_id):

    chat_id = str(chat_id)

    if chat_id not in state["chats"]:
        state["chats"].append(chat_id)
        save_state()


def remove_chat(chat_id):

    chat_id = str(chat_id)

    state["chats"] = [
        item for item in state["chats"]
        if str(item) != chat_id
    ]

    save_state()


# ============================================================
# CONFIG VALIDATION
# ============================================================

def validate_config():

    errors = []

    if not TELEGRAM_TOKEN:
        errors.append(
            "Telegram token is missing."
        )

    if TOP_SYMBOL_COUNT != 100:
        errors.append(
            "TOP_SYMBOL_COUNT must be 100."
        )

    if MIN_SIGNAL_SCORE < 0 or MIN_SIGNAL_SCORE > 100:
        errors.append(
            "Invalid minimum score."
        )

    if FINAL_TP_R <= TP2_R:
        errors.append(
            "FINAL_TP_R must be greater than TP2_R."
        )

    if MAX_PULLBACK_BARS < 1:
        errors.append(
            "MAX_PULLBACK_BARS must be at least 1."
        )

    if BREAKOUT_LOOKBACK < 5:
        errors.append(
            "BREAKOUT_LOOKBACK is too small."
        )

    if MIN_STOP_ATR <= 0 or MAX_STOP_ATR <= MIN_STOP_ATR:
        errors.append(
            "Invalid stop-loss ATR settings."
        )

    if not all([
        ENABLE_BREAKOUT,
        ENABLE_SPIKE,
        ENABLE_PULLBACK,
        ENABLE_PUSH_GAP
    ]):
        errors.append(
            "All strategy components must remain enabled."
        )

    if not ENABLE_LONG and not ENABLE_SHORT:
        errors.append(
            "At least one direction must be enabled."
        )

    if not SIGNALS_ONLY or AUTO_TRADING:
        errors.append(
            "Automatic trading must remain OFF."
        )

    if errors:

        for error in errors:
            log.error(
                "CONFIG ERROR: %s",
                error
            )

        raise RuntimeError(
            "Configuration validation failed."
        )

    log.info("Configuration validated.")
    log.info("Exchange: OKX")
    log.info("Universe: Dynamic TOP 100 USDT swaps")
    log.info("Timeframe: 15m")
    log.info("Minimum score: %s", MIN_SIGNAL_SCORE)
    log.info("Automatic trading: OFF")


# ============================================================
# OKX DYNAMIC TOP 100
# ============================================================

def get_exchange_symbols():

    instruments_data = request_json(
        INSTRUMENTS_URL,
        {"instType": "SWAP"}
    )

    ticker_data = request_json(
        TICKERS_URL,
        {"instType": "SWAP"}
    )

    instruments = instruments_data.get("data", [])
    tickers = ticker_data.get("data", [])

    ticker_map = {
        item.get("instId"): item
        for item in tickers
        if item.get("instId")
    }

    candidates = []

    for instrument in instruments:

        inst_id = instrument.get("instId", "")

        if instrument.get("state") != "live":
            continue

        if not inst_id.endswith("-USDT-SWAP"):
            continue

        if instrument.get("settleCcy") != "USDT":
            continue

        if instrument.get("ctType") != "linear":
            continue

        ticker = ticker_map.get(inst_id)

        if not ticker:
            continue

        last_price = safe_float(
            ticker.get("last")
        )

        base_volume = safe_float(
            ticker.get("volCcy24h")
        )

        turnover = 0

        if last_price > 0 and base_volume > 0:
            turnover = last_price * base_volume

        if turnover <= 0:

            contract_value = safe_float(
                instrument.get("ctVal")
            )

            contract_multiplier = safe_float(
                instrument.get("ctMult"),
                1.0
            )

            contract_volume = safe_float(
                ticker.get("vol24h")
            )

            value_currency = instrument.get(
                "ctValCcy"
            )

            base_currency = inst_id.split("-")[0]

            if (
                last_price > 0
                and contract_value > 0
                and contract_volume > 0
                and value_currency == base_currency
            ):

                turnover = (
                    contract_volume
                    * contract_value
                    * contract_multiplier
                    * last_price
                )

        if turnover <= 0:
            continue

        candidates.append({
            "symbol": inst_id,
            "turnover": turnover
        })

    candidates.sort(
        key=lambda item: item["turnover"],
        reverse=True
    )

    selected = candidates[:TOP_SYMBOL_COUNT]

    if len(selected) < TOP_SYMBOL_COUNT:

        raise RuntimeError(
            f"Only {len(selected)} eligible symbols found."
        )

    result = [
        item["symbol"]
        for item in selected
    ]

    log.info(
        "Universe refreshed: %s symbols.",
        len(result)
    )

    log.info(
        "Highest turnover: %s",
        result[0]
    )

    return result


def refresh_universe(force=False):

    global universe
    global universe_last_update
    global universe_last_attempt

    current_time = time.time()

    if (
        not force
        and universe
        and current_time - universe_last_update
        < UNIVERSE_CACHE_SECONDS
    ):
        return universe

    if (
        not force
        and current_time - universe_last_attempt
        < UNIVERSE_RETRY_SECONDS
    ):
        return universe

    universe_last_attempt = current_time

    try:

        new_universe = get_exchange_symbols()

        if len(new_universe) != TOP_SYMBOL_COUNT:
            raise RuntimeError(
                "Invalid universe size."
            )

        universe = new_universe
        universe_last_update = current_time

        return universe

    except Exception as exc:

        log.error(
            "Universe refresh failed: %s",
            exc
        )

        if universe:
            log.warning(
                "Keeping previous valid universe."
            )

            return universe

        raise


# ============================================================
# MARKET DATA
# ============================================================

def fetch_klines(symbol, limit=KLINES_LIMIT):

    data = request_json(
        CANDLES_URL,
        {
            "instId": symbol,
            "bar": TIMEFRAME,
            "limit": str(limit)
        }
    )

    raw = data.get("data", [])

    candles = []

    for row in reversed(raw):

        if len(row) < 9:
            continue

        if str(row[8]) != "1":
            continue

        candle = {
            "timestamp": int(row[0]),
            "open": safe_float(row[1]),
            "high": safe_float(row[2]),
            "low": safe_float(row[3]),
            "close": safe_float(row[4]),
            "volume": safe_float(row[5])
        }

        if min(
            candle["open"],
            candle["high"],
            candle["low"],
            candle["close"]
        ) <= 0:
            continue

        if candle["high"] < candle["low"]:
            continue

        candles.append(candle)

    return candles


def candles_are_contiguous(candles):

    if len(candles) < 2:
        return False

    expected = 15 * 60 * 1000

    # Check recent 100 candles instead of rejecting
    # a symbol because of an old historical data gap.
    recent = candles[-100:]

    for i in range(1, len(recent)):

        difference = (
            recent[i]["timestamp"]
            - recent[i - 1]["timestamp"]
        )

        if difference != expected:
            return False

    return True


# ============================================================
# INDICATORS
# ============================================================

def ema(values, period):

    if len(values) < period:
        return None

    multiplier = 2 / (period + 1)

    result = sum(values[:period]) / period

    for value in values[period:]:

        result = (
            value * multiplier
            + result * (1 - multiplier)
        )

    return result


def ema_series(values, period):

    if len(values) < period:
        return []

    multiplier = 2 / (period + 1)

    current = sum(values[:period]) / period

    result = [None] * (period - 1)
    result.append(current)

    for value in values[period:]:

        current = (
            value * multiplier
            + current * (1 - multiplier)
        )

        result.append(current)

    return result


def calculate_rsi(values, period=14):

    if len(values) <= period:
        return None

    gains = []
    losses = []

    for i in range(1, len(values)):

        change = values[i] - values[i - 1]

        gains.append(max(change, 0))
        losses.append(max(-change, 0))

    average_gain = sum(gains[:period]) / period
    average_loss = sum(losses[:period]) / period

    for i in range(period, len(gains)):

        average_gain = (
            average_gain * (period - 1)
            + gains[i]
        ) / period

        average_loss = (
            average_loss * (period - 1)
            + losses[i]
        ) / period

    if average_loss == 0:
        return 100.0

    if average_gain == 0:
        return 0.0

    rs = average_gain / average_loss

    return 100 - (100 / (1 + rs))


def calculate_atr(candles, period=14):

    if len(candles) <= period:
        return None

    true_ranges = []

    for i in range(1, len(candles)):

        current = candles[i]
        previous = candles[i - 1]

        tr = max(
            current["high"] - current["low"],
            abs(
                current["high"]
                - previous["close"]
            ),
            abs(
                current["low"]
                - previous["close"]
            )
        )

        true_ranges.append(tr)

    if len(true_ranges) < period:
        return None

    value = sum(
        true_ranges[:period]
    ) / period

    for tr in true_ranges[period:]:

        value = (
            value * (period - 1) + tr
        ) / period

    return value


def candle_metrics(candle):

    total_range = (
        candle["high"] - candle["low"]
    )

    if total_range <= 0:

        return {
            "body_ratio": 0,
            "close_position": 0.5,
            "range": 0
        }

    body = abs(
        candle["close"] - candle["open"]
    )

    close_position = (
        candle["close"] - candle["low"]
    ) / total_range

    return {
        "body_ratio": body / total_range,
        "close_position": close_position,
        "range": total_range
    }


# ============================================================
# SPIKE DETECTION
# ============================================================

def calculate_spike(candles, index):

    if index < 20:
        return {
            "volume_ok": False,
            "range_ok": False,
            "volume_ratio": 0,
            "range_ratio": 0,
            "score": 0
        }

    candle = candles[index]

    previous = candles[index - 20:index]

    average_volume = sum(
        x["volume"] for x in previous
    ) / len(previous)

    average_range = sum(
        x["high"] - x["low"]
        for x in previous
    ) / len(previous)

    current_range = (
        candle["high"] - candle["low"]
    )

    volume_ratio = (
        candle["volume"] / average_volume
        if average_volume > 0 else 0
    )

    range_ratio = (
        current_range / average_range
        if average_range > 0 else 0
    )

    volume_ok = (
        volume_ratio >= VOLUME_SPIKE_MULTIPLIER
    )

    range_ok = (
        range_ratio >= RANGE_SPIKE_MULTIPLIER
    )

    score = 0

    if volume_ok:
        score += 10
    elif volume_ratio >= 1.10:
        score += 6
    elif volume_ratio >= 0.90:
        score += 3

    if range_ok:
        score += 10
    elif range_ratio >= 1.00:
        score += 6
    elif range_ratio >= 0.85:
        score += 3

    return {
        "volume_ok": volume_ok,
        "range_ok": range_ok,
        "volume_ratio": volume_ratio,
        "range_ratio": range_ratio,
        "score": score
    }


# ============================================================
# BREAKOUT
# ============================================================

def check_breakout(candles, index):

    if index < BREAKOUT_LOOKBACK:
        return None

    candle = candles[index]

    previous = candles[
        index - BREAKOUT_LOOKBACK:index
    ]

    previous_high = max(
        x["high"] for x in previous
    )

    previous_low = min(
        x["low"] for x in previous
    )

    metrics = candle_metrics(candle)

    bullish = (
        candle["close"] > previous_high
        and candle["close"] > candle["open"]
        and metrics["body_ratio"] >= MIN_BODY_RATIO
        and metrics["close_position"] >= MIN_CLOSE_POSITION
    )

    bearish = (
        candle["close"] < previous_low
        and candle["close"] < candle["open"]
        and metrics["body_ratio"] >= MIN_BODY_RATIO
        and metrics["close_position"]
        <= 1 - MIN_CLOSE_POSITION
    )

    if bullish:

        return {
            "direction": "LONG",
            "level": previous_high,
            "index": index,
            "high": candle["high"],
            "low": candle["low"]
        }

    if bearish:

        return {
            "direction": "SHORT",
            "level": previous_low,
            "index": index,
            "high": candle["high"],
            "low": candle["low"]
        }

    return None


# ============================================================
# FLEXIBLE PULLBACK
# ============================================================

def check_flexible_pullback(
    candles,
    breakout,
    pullback_start,
    pullback_end,
    atr
):

    direction = breakout["direction"]

    pullback = candles[
        pullback_start:pullback_end + 1
    ]

    if not pullback:
        return None

    if len(pullback) < 1:
        return None

    if len(pullback) > MAX_PULLBACK_BARS:
        return None

    level = breakout["level"]

    tolerance = max(
        atr * 0.05,
        abs(level) * PULLBACK_TOLERANCE
    )

    if direction == "LONG":

        extreme = min(
            candle["low"] for candle in pullback
        )

        depth = (
            breakout["high"] - extreme
        )

        if extreme < (
            level - atr * MAX_PULLBACK_DEPTH
        ):
            return None

        if pullback[-1]["close"] < (
            level - tolerance
        ):
            return None

    else:

        extreme = max(
            candle["high"] for candle in pullback
        )

        depth = (
            extreme - breakout["low"]
        )

        if extreme > (
            level + atr * MAX_PULLBACK_DEPTH
        ):
            return None

        if pullback[-1]["close"] > (
            level + tolerance
        ):
            return None

    depth = max(0, depth)

    return {
        "bars": len(pullback),
        "extreme": extreme,
        "depth": depth,
        "candles": pullback
    }


# ============================================================
# PUSH GAP / FVG
# ============================================================

def check_push_fvg(
    direction,
    candle_a,
    push,
    confirmation,
    atr
):

    push_metrics = candle_metrics(push)

    confirm_metrics = candle_metrics(
        confirmation
    )

    if push_metrics["body_ratio"] < PUSH_MIN_BODY_RATIO:
        return None

    if direction == "LONG":

        if push["close"] <= push["open"]:
            return None

        if (
            push_metrics["close_position"]
            < PUSH_MIN_CLOSE_POSITION
        ):
            return None

        gap = (
            push["low"] - candle_a["high"]
        )

        if gap < atr * MIN_PUSH_GAP_ATR:
            return None

        if confirmation["close"] <= candle_a["high"]:
            return None

        if (
            confirm_metrics["body_ratio"]
            < FVG_CONFIRM_MIN_BODY_RATIO
        ):
            return None

        if (
            confirm_metrics["close_position"]
            < FVG_CONFIRM_MIN_CLOSE_POSITION
        ):
            return None

        if confirmation["close"] <= confirmation["open"]:
            return None

        return {
            "gap": gap,
            "gap_low": candle_a["high"],
            "gap_high": push["low"]
        }

    if push["close"] >= push["open"]:
        return None

    if (
        push_metrics["close_position"]
        > 1 - PUSH_MIN_CLOSE_POSITION
    ):
        return None

    gap = (
        candle_a["low"] - push["high"]
    )

    if gap < atr * MIN_PUSH_GAP_ATR:
        return None

    if confirmation["close"] >= candle_a["low"]:
        return None

    if (
        confirm_metrics["body_ratio"]
        < FVG_CONFIRM_MIN_BODY_RATIO
    ):
        return None

    if (
        confirm_metrics["close_position"]
        > 1 - FVG_CONFIRM_MIN_CLOSE_POSITION
    ):
        return None

    if confirmation["close"] >= confirmation["open"]:
        return None

    return {
        "gap": gap,
        "gap_low": push["high"],
        "gap_high": candle_a["low"]
    }


# ============================================================
# TREND SCORING
# ============================================================

def trend_score(closes, direction):

    fast_series = ema_series(
        closes,
        EMA_FAST
    )

    slow_series = ema_series(
        closes,
        EMA_SLOW
    )

    if not fast_series or not slow_series:
        return 0

    fast_now = fast_series[-1]
    slow_now = slow_series[-1]

    if fast_now is None or slow_now is None:
        return 0

    slope_index = max(
        0,
        len(fast_series) - 1 - EMA_SLOPE_PERIOD
    )

    fast_previous = fast_series[slope_index]

    if fast_previous is None:
        return 0

    score = 0

    if direction == "LONG":

        if fast_now > slow_now:
            score += 6

        if fast_now > fast_previous:
            score += 4

    else:

        if fast_now < slow_now:
            score += 6

        if fast_now < fast_previous:
            score += 4

    return score


# ============================================================
# MOMENTUM SCORING
# ============================================================

def momentum_score(closes, direction):

    rsi = calculate_rsi(
        closes,
        RSI_PERIOD
    )

    if rsi is None:
        return 0, None

    if direction == "LONG":

        if LONG_RSI_MIN <= rsi <= LONG_RSI_MAX:
            return 10, rsi

        if 45 <= rsi < LONG_RSI_MIN:
            return 7, rsi

        if LONG_RSI_MAX < rsi <= 80:
            return 6, rsi

        if 40 <= rsi < 45:
            return 3, rsi

        return 0, rsi

    else:

        if SHORT_RSI_MIN <= rsi <= SHORT_RSI_MAX:
            return 10, rsi

        if SHORT_RSI_MAX < rsi <= 55:
            return 7, rsi

        if 20 <= rsi < SHORT_RSI_MIN:
            return 6, rsi

        if 55 < rsi <= 60:
            return 3, rsi

        return 0, rsi


# ============================================================
# DIAGNOSTICS
# ============================================================

def diagnostic(stage, reason, symbol=None):

    if not DIAGNOSTICS_ENABLED:
        return

    diagnostics[f"{stage}:{reason}"] += 1

    if symbol:
        symbol_diagnostics[
            f"{symbol}:{stage}:{reason}"
        ] += 1


def diagnostic_report():

    if not diagnostics:
        return "No diagnostic data."

    lines = []

    for key, value in diagnostics.most_common(30):
        lines.append(
            f"{key}: {value}"
        )

    return "\n".join(lines)


# ============================================================
# SIGNAL ANALYSIS
# ============================================================

def analyze(symbol, candles):

    minimum_candles = max(
        100,
        BREAKOUT_LOOKBACK + 30
    )

    if len(candles) < minimum_candles:

        diagnostic(
            "DATA",
            "INSUFFICIENT_CANDLES",
            symbol
        )

        return None

    if not candles_are_contiguous(candles):

        diagnostic(
            "DATA",
            "NON_CONTIGUOUS_CANDLES",
            symbol
        )

        return None

    closes = [
        candle["close"]
        for candle in candles
    ]

    atr = calculate_atr(
        candles,
        ATR_PERIOD
    )

    if atr is None or atr <= 0:

        diagnostic(
            "DATA",
            "INVALID_ATR",
            symbol
        )

        return None

    # Last three CLOSED candles:
    # A = first gap candle
    # B = push candle
    # C = confirmation candle

    candle_a = candles[-3]
    push = candles[-2]
    confirmation = candles[-1]

    confirmation_index = len(candles) - 1
    candle_a_index = confirmation_index - 2

    candidates = []

    # Breakout must precede:
    # 1..4 pullback candles
    # followed by A, B and C.

    for pullback_count in range(
        1,
        MAX_PULLBACK_BARS + 1
    ):

        breakout_index = (
            candle_a_index - pullback_count - 1
        )

        if breakout_index < BREAKOUT_LOOKBACK:
            continue

        breakout = check_breakout(
            candles,
            breakout_index
        )

        if not breakout:
            continue

        spike = calculate_spike(
            candles,
            breakout_index
        )

        pullback_start = breakout_index + 1
        pullback_end = candle_a_index - 1

        pullback = check_flexible_pullback(
            candles,
            breakout,
            pullback_start,
            pullback_end,
            atr
        )

        if not pullback:
            diagnostic(
                "PULLBACK",
                "FAILED",
                symbol
            )

            continue

        candidates.append({
            "breakout": breakout,
            "pullback": pullback,
            "spike": spike
        })

    if not candidates:

        diagnostic(
            "SETUP",
            "NO_BREAKOUT_PULLBACK",
            symbol
        )

        return None

    # Most recent valid breakout.
    setup = candidates[-1]

    breakout = setup["breakout"]
    pullback = setup["pullback"]
    spike = setup["spike"]

    direction = breakout["direction"]

    if direction == "LONG" and not ENABLE_LONG:

        diagnostic(
            "DIRECTION",
            "LONG_DISABLED",
            symbol
        )

        return None

    if direction == "SHORT" and not ENABLE_SHORT:

        diagnostic(
            "DIRECTION",
            "SHORT_DISABLED",
            symbol
        )

        return None

    # Push Gap remains a required entry condition.

    gap = check_push_fvg(
        direction,
        candle_a,
        push,
        confirmation,
        atr
    )

    if not gap:

        diagnostic(
            "PUSH_GAP",
            "FAILED",
            symbol
        )

        return None

    # --------------------------------------------------------
    # STOP LOSS
    # --------------------------------------------------------

    if direction == "LONG":

        stop = min(
            pullback["extreme"],
            candle_a["low"]
        ) - atr * STOP_BUFFER

        entry = confirmation["close"]

        risk = entry - stop

    else:

        stop = max(
            pullback["extreme"],
            candle_a["high"]
        ) + atr * STOP_BUFFER

        entry = confirmation["close"]

        risk = stop - entry

    if risk <= 0:

        diagnostic(
            "STOP",
            "INVALID_RISK",
            symbol
        )

        return None

    stop_atr = risk / atr

    if stop_atr < MIN_STOP_ATR:

        diagnostic(
            "STOP",
            "TOO_TIGHT",
            symbol
        )

        return None

    if stop_atr > MAX_STOP_ATR:

        diagnostic(
            "STOP",
            "TOO_WIDE",
            symbol
        )

        return None

    # --------------------------------------------------------
    # REAL WEIGHTED SCORE
    # --------------------------------------------------------

    score = 0

    # Breakout quality: 25 points
    breakout_candle = candles[
        breakout["index"]
    ]

    breakout_metrics = candle_metrics(
        breakout_candle
    )

    score += 15

    if breakout_metrics["body_ratio"] >= 0.60:
        score += 5

    if (
        breakout_metrics["close_position"] >= 0.75
        if direction == "LONG"
        else breakout_metrics["close_position"] <= 0.25
    ):
        score += 5

    # Spike quality: 20 points
    score += spike["score"]

    # Pullback quality: 15 points
    if pullback["bars"] <= 2:
        score += 15
    elif pullback["bars"] == 3:
        score += 12
    else:
        score += 10

    if pullback["depth"] <= atr * 0.8:
        score += 0

    # Push Gap and confirmation: 20 points
    score += 15

    if (
        candle_metrics(confirmation)["body_ratio"]
        >= 0.45
    ):
        score += 5

    # Trend: 10 points
    trend_points = trend_score(
        closes,
        direction
    )

    score += trend_points

    # Momentum: 10 points
    momentum_points, rsi = momentum_score(
        closes,
        direction
    )

    score += momentum_points

    score = min(
        100,
        max(0, int(score))
    )

    diagnostic(
        "SCORE",
        f"GENERATED_{score}",
        symbol
    )

    if score < MIN_SIGNAL_SCORE:

        diagnostic(
            "SCORE",
            "BELOW_MINIMUM",
            symbol
        )

        return None

    # --------------------------------------------------------
    # TAKE PROFITS
    # --------------------------------------------------------

    if direction == "LONG":

        tp1 = entry + risk * TP1_R
        tp2 = entry + risk * TP2_R

        final_tp = (
            entry + risk * FINAL_TP_R
        )

    else:

        tp1 = entry - risk * TP1_R
        tp2 = entry - risk * TP2_R

        final_tp = (
            entry - risk * FINAL_TP_R
        )

    signal_id = (
        f"{symbol}_{direction}_"
        f"{confirmation['timestamp']}"
    )

    diagnostic(
        "RESULT",
        "SIGNAL_CREATED",
        symbol
    )

    return {
        "id": signal_id,
        "symbol": symbol,
        "direction": direction,
        "timeframe": TIMEFRAME,
        "entry": entry,
        "stop": stop,
        "risk": risk,
        "stop_atr": stop_atr,
        "tp1": tp1,
        "tp2": tp2,
        "final_tp": final_tp,
        "score": score,
        "rsi": rsi,
        "atr": atr,
        "gap": gap["gap"],
        "pullback_bars": pullback["bars"],
        "timestamp": confirmation["timestamp"],
        "volume_ratio": spike["volume_ratio"],
        "range_ratio": spike["range_ratio"],
        "trend_score": trend_points,
        "momentum_score": momentum_points
    }


# ============================================================
# SIGNAL MESSAGE
# ============================================================

def format_price(value):

    if value >= 1000:
        return f"{value:,.4f}"

    if value >= 1:
        return f"{value:.5f}"

    if value >= 0.01:
        return f"{value:.6f}"

    return f"{value:.8f}"


def build_signal_message(signal):

    direction = signal["direction"]

    direction_text = (
        "🟢 LONG"
        if direction == "LONG"
        else "🔴 SHORT"
    )

    timestamp = datetime.fromtimestamp(
        signal["timestamp"] / 1000,
        tz=timezone.utc
    ).strftime(
        "%Y-%m-%d %H:%M UTC"
    )

    message = (
        "🚨 <b>NEW CRYPTO SIGNAL V5.4</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"📊 <b>Symbol:</b> "
        f"{html.escape(signal['symbol'])}\n"
        f"📈 <b>Direction:</b> {direction_text}\n"
        "⏱ <b>Timeframe:</b> 15m\n"
        f"⭐ <b>Score:</b> {signal['score']}/100\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"🎯 <b>Entry:</b> "
        f"<code>{format_price(signal['entry'])}</code>\n"
        f"🛑 <b>Stop Loss:</b> "
        f"<code>{format_price(signal['stop'])}</code>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"🥉 <b>TP1 ({TP1_R:g}R):</b> "
        f"<code>{format_price(signal['tp1'])}</code>\n"
        f"🥈 <b>TP2 ({TP2_R:g}R):</b> "
        f"<code>{format_price(signal['tp2'])}</code>\n"
        f"🏆 <b>Final TP ({FINAL_TP_R:g}R):</b> "
        f"<code>{format_price(signal['final_tp'])}</code>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"📐 <b>RSI:</b> {signal['rsi']:.2f}\n"
        f"📏 <b>Stop ATR:</b> {signal['stop_atr']:.2f}\n"
        f"🧩 <b>Pullback:</b> "
        f"{signal['pullback_bars']} candles\n"
        f"⚡ <b>Push Gap:</b> "
        f"{format_price(signal['gap'])}\n"
        f"📊 <b>Volume ratio:</b> "
        f"{signal['volume_ratio']:.2f}x\n"
        f"📊 <b>Range ratio:</b> "
        f"{signal['range_ratio']:.2f}x\n"
        f"🕒 <b>Time:</b> {timestamp}\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "📌 <b>Trade management:</b>\n"
        f"• TP1: {TP1_R:g}R\n"
        f"• TP2: close {TP2_CLOSE_PERCENT:.0f}%\n"
        "• Remaining SL: breakeven\n"
        f"• Final target: {FINAL_TP_R:g}R\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "⚠️ Signals only. No automatic trading."
    )

    return message


# ============================================================
# SIGNAL STORAGE
# ============================================================

def signal_already_sent(signal_id):

    return signal_id in state["sent_signals"]


def mark_signal_sent(signal_id):

    state["sent_signals"].append(
        signal_id
    )

    state["sent_signals"] = state[
        "sent_signals"
    ][-MAX_SAVED_SIGNAL_IDS:]

    save_state()


def daily_signal_count():

    return int(
        state["daily_counts"].get(
            today_key(),
            0
        )
    )


def increment_daily_count():

    key = today_key()

    state["daily_counts"][key] = (
        int(
            state["daily_counts"].get(key, 0)
        ) + 1
    )

    keys = sorted(
        state["daily_counts"].keys()
    )

    for old_key in keys[:-14]:

        state["daily_counts"].pop(
            old_key,
            None
        )

    save_state()


# ============================================================
# MARKET SCANNER
# ============================================================

def scan_market(available):

    if not available:

        log.warning(
            "No available symbols."
        )

        return

    diagnostics.clear()
    symbol_diagnostics.clear()

    log.info(
        "Starting scan of %s symbols.",
        len(available)
    )

    found = 0
    scanned = 0
    failed = 0

    for symbol in available:

        try:

            candles = fetch_klines(symbol)

            scanned += 1

            signal = analyze(
                symbol,
                candles
            )

            if not signal:
                time.sleep(SCAN_SYMBOL_DELAY)
                continue

            if signal_already_sent(signal["id"]):

                diagnostic(
                    "DELIVERY",
                    "ALREADY_SENT",
                    symbol
                )

                time.sleep(SCAN_SYMBOL_DELAY)
                continue

            if daily_signal_count() >= MAX_SIGNALS_PER_DAY:

                log.info(
                    "Daily signal limit reached."
                )

                break

            message = build_signal_message(
                signal
            )

            delivered = broadcast(message)

            if not delivered:

                diagnostic(
                    "DELIVERY",
                    "FAILED",
                    symbol
                )

                log.warning(
                    "Signal not marked as sent: %s",
                    signal["id"]
                )

                time.sleep(SCAN_SYMBOL_DELAY)
                continue

            mark_signal_sent(
                signal["id"]
            )

            increment_daily_count()

            found += 1

            log.info(
                "SIGNAL: %s %s score=%s",
                symbol,
                signal["direction"],
                signal["score"]
            )

        except Exception as exc:

            failed += 1

            log.warning(
                "Scan failed for %s: %s",
                symbol,
                exc
            )

        time.sleep(SCAN_SYMBOL_DELAY)

    log.info(
        "Scan completed | scanned=%s | "
        "signals=%s | errors=%s",
        scanned,
        found,
        failed
    )

    log.info(
        "Daily signals: %s/%s",
        daily_signal_count(),
        MAX_SIGNALS_PER_DAY
    )

    if DIAGNOSTICS_ENABLED:

        log.info(
            "========== DIAGNOSTIC REPORT =========="
        )

        log.info(
            "\n%s",
            diagnostic_report()
        )

        log.info(
            "========== END DIAGNOSTICS ============="
        )

        if symbol_diagnostics:

            log.info(
                "Top symbol rejections:"
            )

            for key, value in (
                symbol_diagnostics.most_common(15)
            ):

                log.info(
                    "%s: %s",
                    key,
                    value
                )


# ============================================================
# TELEGRAM COMMANDS
# ============================================================

def status_message():

    return (
        "🤖 <b>CRYPTO SIGNAL BOT</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"Version: {VERSION}\n"
        "Exchange: OKX\n"
        "Universe: TOP 100\n"
        "Timeframe: 15m\n"
        "Strategy: Breakout + Spike + "
        "Pullback + Push Gap\n"
        f"Minimum score: {MIN_SIGNAL_SCORE}\n"
        f"Symbols loaded: {len(universe)}\n"
        f"Subscribers: {len(state['chats'])}\n"
        f"Signals today: "
        f"{daily_signal_count()}/{MAX_SIGNALS_PER_DAY}\n"
        f"TP1: {TP1_R:g}R\n"
        f"TP2: {TP2_R:g}R\n"
        f"Final TP: {FINAL_TP_R:g}R\n"
        "Automatic trading: OFF\n"
        "━━━━━━━━━━━━━━━━━━"
    )


def handle_command(chat_id, text):

    command = text.strip().split()[0].lower()

    if command in ("/start", "/subscribe"):

        add_chat(chat_id)

        send_telegram(
            chat_id,
            "✅ Subscription activated.\n"
            "You will receive new trading signals."
        )

    elif command == "/stop":

        remove_chat(chat_id)

        send_telegram(
            chat_id,
            "Subscription stopped."
        )

    elif command == "/status":

        send_telegram(
            chat_id,
            status_message()
        )

    elif command == "/help":

        send_telegram(
            chat_id,
            "Commands:\n"
            "/start - Subscribe\n"
            "/subscribe - Subscribe\n"
            "/stop - Unsubscribe\n"
            "/status - Bot status\n"
            "/help - Help"
        )


def poll_telegram():

    if not TELEGRAM_API:
        return

    try:

        result = telegram_call(
            "getUpdates",
            {
                "offset": state.get("offset", 0),
                "timeout": POLLING_INTERVAL,
                "allowed_updates": ["message"]
            }
        )

        if not result or not result.get("ok"):
            return

        for update in result.get("result", []):

            state["offset"] = (
                update["update_id"] + 1
            )

            message = update.get(
                "message",
                {}
            )

            chat = message.get(
                "chat",
                {}
            )

            chat_id = chat.get("id")

            text = message.get(
                "text",
                ""
            )

            if chat_id and text.startswith("/"):
                handle_command(
                    chat_id,
                    text
                )

        save_state()

    except Exception as exc:

        log.warning(
            "Telegram polling failed: %s",
            exc
        )


# ============================================================
# MAIN LOOP
# ============================================================

def main():

    log.info("=" * 60)
    log.info("%s", VERSION)
    log.info("Starting crypto signal bot...")
    log.info("=" * 60)

    validate_config()

    load_state()

    try:

        refresh_universe(
            force=True
        )

    except Exception as exc:

        log.error(
            "Initial universe loading failed: %s",
            exc
        )

        raise

    broadcast(
        "🤖 <b>Crypto Signal Bot Started</b>\n"
        f"Version: {VERSION}\n"
        "Exchange: OKX\n"
        "Universe: Dynamic TOP 100\n"
        "Timeframe: 15m\n"
        "Automatic trading: OFF"
    )

    last_scan = 0

    while True:

        try:

            poll_telegram()

            current_time = time.time()

            if (
                current_time - last_scan
                >= SCAN_INTERVAL_SECONDS
            ):

                try:

                    available = refresh_universe()

                except Exception as exc:

                    log.error(
                        "Could not refresh market universe: %s",
                        exc
                    )

                    available = universe

                if available:
                    scan_market(available)

                last_scan = time.time()

                state["last_scan"] = last_scan

                save_state()

            time.sleep(1)

        except KeyboardInterrupt:

            log.info(
                "Bot stopped by user."
            )

            break

        except Exception as exc:

            log.exception(
                "Main loop error: %s",
                exc
            )

            time.sleep(10)

    save_state()


# ============================================================
# ENTRY POINT
# ============================================================

if __name__ == "__main__":

    main()
