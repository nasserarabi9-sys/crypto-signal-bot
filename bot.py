
"""
Crypto Signal Bot V4 - Flexible Pullback + Push Gap
Binance USDT-M Futures
15 fixed pairs - 15m only
Telegram signals only - No automatic trading

Strategy:
Breakout + Spike + Flexible Pullback + Push Gap

Management:
TP1 / TP2 / Final TP = configured R multiples / 25R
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


# =========================================================
# CONSTANTS
# =========================================================

EXPECTED_SYMBOLS = [
    "BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT",
    "DOGEUSDT", "LINKUSDT", "AVAXUSDT", "ADAUSDT", "SUIUSDT",
    "LTCUSDT", "NEARUSDT", "ENAUSDT", "ONDOUSDT", "AAVEUSDT"
]

TIMEFRAME = "15m"
TIMEFRAME_SECONDS = 900

FINAL_TP_R = 25.0
TP2_CLOSE_PERCENT = 50

MAX_PULLBACK_CANDLES = 4
MAX_PUSH_GAP_CANDLES = 3

BASE_URL = C.BINANCE_BASE_URL.rstrip("/")

logging.basicConfig(
    level=getattr(logging, C.LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s | %(levelname)s | %(message)s"
)

log = logging.getLogger("CryptoSignalBot")

SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "CryptoSignalBot-V4"
})


# =========================================================
# CONFIG VALIDATION
# =========================================================

def validate_config():

    required = [
        "TELEGRAM_TOKEN",
        "SYMBOLS",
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
        "LOG_LEVEL",
        "PUSH_GAP_MIN_RANGE_MULTIPLIER"
    ]

    for item in required:
        if not hasattr(C, item):
            raise ValueError(f"Missing config setting: {item}")

    if not C.TELEGRAM_TOKEN:
        raise ValueError("TELEGRAM_TOKEN is missing.")

    if list(C.SYMBOLS) != EXPECTED_SYMBOLS:
        raise ValueError("The fixed symbol list was changed.")

    if not C.ENABLE_LONG and not C.ENABLE_SHORT:
        raise ValueError("Both LONG and SHORT are disabled.")

    if not 0 <= C.MIN_SIGNAL_SCORE <= 100:
        raise ValueError("Invalid MIN_SIGNAL_SCORE.")

    if C.TP1_R <= 0 or C.TP2_R <= C.TP1_R:
        raise ValueError("Invalid TP configuration.")

    if FINAL_TP_R <= C.TP2_R:
        raise ValueError("Final TP must be greater than TP2.")

    if C.BREAKOUT_LOOKBACK < 5:
        raise ValueError("BREAKOUT_LOOKBACK is too small.")

    if C.KLINES_LIMIT < C.BREAKOUT_LOOKBACK + 60:
        raise ValueError("KLINES_LIMIT is too small.")

    if C.MAX_SIGNALS_PER_DAY < 1:
        raise ValueError("MAX_SIGNALS_PER_DAY must be positive.")

    if C.RETRY_ATTEMPTS < 1:
        raise ValueError("RETRY_ATTEMPTS must be at least 1.")

    if C.REQUEST_TIMEOUT < 1:
        raise ValueError("REQUEST_TIMEOUT must be positive.")

    if C.TELEGRAM_POLL_TIMEOUT < 1:
        raise ValueError("TELEGRAM_POLL_TIMEOUT must be positive.")

    if C.EMA_FAST < 1 or C.EMA_SLOW <= C.EMA_FAST:
        raise ValueError("Invalid EMA configuration.")

    if C.RSI_PERIOD < 2:
        raise ValueError("RSI_PERIOD must be at least 2.")

    if C.PULLBACK_TOLERANCE <= 0:
        raise ValueError("PULLBACK_TOLERANCE must be positive.")

    if C.STOP_BUFFER < 0:
        raise ValueError("STOP_BUFFER cannot be negative.")

    if C.PUSH_GAP_MIN_RANGE_MULTIPLIER < 0:
        raise ValueError("Invalid minimum Push Gap size.")

    log.info("Configuration validation successful.")


# =========================================================
# STATE
# =========================================================

STATE_PATH = Path(C.STATE_FILE)


def default_state():

    return {
        "chats": [],
        "offset": 0,
        "sent": [],
        "daily_date": "",
        "daily_count": 0
    }


def load_state():

    if not STATE_PATH.exists():
        return default_state()

    try:

        data = json.loads(
            STATE_PATH.read_text(encoding="utf-8")
        )

        if not isinstance(data, dict):
            return default_state()

        base = default_state()
        base.update(data)

        if not isinstance(base["chats"], list):
            base["chats"] = []

        if not isinstance(base["sent"], list):
            base["sent"] = []

        if not isinstance(base["offset"], int):
            base["offset"] = 0

        return base

    except Exception:

        log.exception("Could not load state file.")
        return default_state()


STATE = load_state()


def save_state():

    try:

        STATE_PATH.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        temp = STATE_PATH.with_suffix(".tmp")

        temp.write_text(
            json.dumps(
                STATE,
                ensure_ascii=False,
                indent=2
            ),
            encoding="utf-8"
        )

        temp.replace(STATE_PATH)

    except Exception:

        log.exception("Could not save state.")


# =========================================================
# NETWORK
# =========================================================

def api_get(url, params=None):

    for attempt in range(max(1, C.RETRY_ATTEMPTS)):

        try:

            response = SESSION.get(
                url,
                params=params,
                timeout=C.REQUEST_TIMEOUT
            )

            if response.status_code in (418, 429):

                wait = min(
                    30,
                    C.RETRY_DELAY_SECONDS * (2 ** attempt)
                )

                log.warning(
                    "Binance rate limit. Waiting %s seconds.",
                    wait
                )

                time.sleep(wait)
                continue

            response.raise_for_status()
            return response.json()

        except requests.RequestException as exc:

            log.warning(
                "Binance GET attempt %s/%s failed: %s",
                attempt + 1,
                C.RETRY_ATTEMPTS,
                exc
            )

            if attempt + 1 < C.RETRY_ATTEMPTS:

                time.sleep(
                    min(
                        C.RETRY_DELAY_SECONDS * (2 ** attempt),
                        30
                    )
                )

    return None


def telegram_request(method, payload=None):

    url = (
        f"https://api.telegram.org/"
        f"bot{C.TELEGRAM_TOKEN}/{method}"
    )

    is_polling = method == "getUpdates"

    if is_polling:

        timeout = (
            10,
            max(
                C.REQUEST_TIMEOUT,
                C.TELEGRAM_POLL_TIMEOUT + 10
            )
        )

    else:

        timeout = (
            10,
            max(C.REQUEST_TIMEOUT, 30)
        )

    for attempt in range(max(1, C.RETRY_ATTEMPTS)):

        try:

            response = SESSION.post(
                url,
                json=payload or {},
                timeout=timeout
            )

            if response.status_code == 429:

                retry_after = 5

                try:

                    retry_after = int(
                        response.json()
                        .get("parameters", {})
                        .get("retry_after", 5)
                    )

                except (ValueError, TypeError):
                    pass

                wait = min(max(retry_after, 1), 60)

                log.warning(
                    "Telegram rate limit. Waiting %s seconds.",
                    wait
                )

                time.sleep(wait)
                continue

            response.raise_for_status()

            result = response.json()

            if not result.get("ok"):

                log.warning(
                    "Telegram API error: %s",
                    result.get("description", "Unknown error")
                )

                return None

            return result.get("result")

        except requests.RequestException as exc:

            log.warning(
                "Telegram %s attempt %s/%s failed: %s",
                method,
                attempt + 1,
                C.RETRY_ATTEMPTS,
                exc
            )

            if attempt + 1 < C.RETRY_ATTEMPTS:

                time.sleep(
                    min(
                        C.RETRY_DELAY_SECONDS * (2 ** attempt),
                        30
                    )
                )

    log.error("Telegram request permanently failed: %s", method)
    return None


def send_message(chat_id, text):

    result = telegram_request(
        "sendMessage",
        {
            "chat_id": chat_id,
            "text": text,
            "disable_web_page_preview": True
        }
    )

    return result is not None


# =========================================================
# TELEGRAM COMMANDS
# =========================================================

def handle_update(update):

    message = update.get("message")

    if not message:
        return

    chat_id = message.get("chat", {}).get("id")
    text = message.get("text", "").strip()

    if not chat_id or not text:
        return

    command = text.split()[0].lower()

    if command in ("/start", "/help"):

        if chat_id not in STATE["chats"]:
            STATE["chats"].append(chat_id)
            save_state()

        send_message(
            chat_id,
            "Crypto Signal Bot V4 فعال شد.\n\n"
            "Exchange: Binance USDT-M Futures\n"
            "Pairs: 15 fixed pairs\n"
            "Timeframe: 15m\n"
            "Strategy: Breakout + Spike + Flexible Pullback + Push Gap\n"
            "Direction: LONG and SHORT\n\n"
            "/start - Activate\n"
            "/status - Status\n"
            "/stop - Unsubscribe\n"
            "/help - Help\n\n"
            "Manual signals only. No automatic trading."
        )

    elif command == "/status":

        send_message(
            chat_id,
            f"Crypto Signal Bot V4\n"
            f"Status: Running\n"
            f"Pairs: {len(EXPECTED_SYMBOLS)}\n"
            f"Timeframe: 15m\n"
            f"Subscribers: {len(STATE['chats'])}\n"
            f"Today's signals: "
            f"{daily_count()}/{C.MAX_SIGNALS_PER_DAY}"
        )

    elif command == "/stop":

        if chat_id in STATE["chats"]:
            STATE["chats"].remove(chat_id)
            save_state()

        send_message(chat_id, "Subscription cancelled.")


def poll_telegram():

    result = telegram_request(
        "getUpdates",
        {
            "offset": STATE["offset"] + 1,
            "timeout": C.TELEGRAM_POLL_TIMEOUT,
            "allowed_updates": ["message"]
        }
    )

    if result is None:
        return

    for update in result:

        STATE["offset"] = update["update_id"]

        try:
            handle_update(update)

        except Exception:
            log.exception("Could not handle Telegram update.")

        save_state()


# =========================================================
# DAILY LIMIT
# =========================================================

def utc_date():

    return datetime.now(
        timezone.utc
    ).strftime("%Y-%m-%d")


def daily_count():

    if STATE["daily_date"] != utc_date():

        STATE["daily_date"] = utc_date()
        STATE["daily_count"] = 0
        save_state()

    return int(STATE["daily_count"])


def increase_daily_count():

    daily_count()
    STATE["daily_count"] += 1
    save_state()


# =========================================================
# BINANCE MARKET DATA
# =========================================================

def get_universe():

    data = api_get(
        BASE_URL + C.EXCHANGE_INFO_ENDPOINT
    )

    if not data:
        raise RuntimeError("Could not retrieve Binance exchange information.")

    available = {}

    for item in data.get("symbols", []):

        if (
            item.get("contractType") == "PERPETUAL"
            and item.get("quoteAsset") == "USDT"
            and item.get("status") == "TRADING"
        ):
            available[item["symbol"]] = True

    missing = [
        symbol
        for symbol in EXPECTED_SYMBOLS
        if symbol not in available
    ]

    if missing:
        raise RuntimeError(f"Unavailable fixed pairs: {missing}")

    log.info("All %s fixed Binance pairs verified.", len(EXPECTED_SYMBOLS))

    return EXPECTED_SYMBOLS


def candles(symbol):

    raw = api_get(
        BASE_URL + C.KLINES_ENDPOINT,
        {
            "symbol": symbol,
            "interval": TIMEFRAME,
            "limit": C.KLINES_LIMIT
        }
    )

    if not raw:
        return None

    now_ms = int(time.time() * 1000)

    result = []

    for row in raw:

        # Only fully closed candles are accepted.
        if int(row[6]) >= now_ms:
            continue

        result.append({
            "time": int(row[0]),
            "open": float(row[1]),
            "high": float(row[2]),
            "low": float(row[3]),
            "close": float(row[4]),
            "volume": float(row[5])
        })

    if len(result) < C.BREAKOUT_LOOKBACK + 60:
        return None

    return result


# =========================================================
# INDICATORS
# =========================================================

def ema(values, period):

    if len(values) < period:
        return None

    alpha = 2 / (period + 1)

    value = sum(values[:period]) / period

    for price in values[period:]:
        value = price * alpha + value * (1 - alpha)

    return value


def rsi(values, period=14):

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

    # Wilder's smoothing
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


# =========================================================
# SCORING
# =========================================================

def clamp(value, low=0, high=1):

    return max(low, min(high, value))


def calculate_score(
    breakout_quality,
    spike_quality,
    pullback_quality,
    gap_quality,
    trend_quality,
    momentum_quality
):

    score = (
        breakout_quality * 20
        + spike_quality * 20
        + pullback_quality * 20
        + gap_quality * 20
        + trend_quality * 10
        + momentum_quality * 10
    )

    return round(clamp(score, 0, 100), 1)


# =========================================================
# FLEXIBLE PULLBACK ENGINE
# =========================================================

def find_pullback(data, breakout_index, direction, level, avg_range):

    tolerance = max(
        level * C.PULLBACK_TOLERANCE,
        avg_range * 0.15
    )

    end = min(
        breakout_index + MAX_PULLBACK_CANDLES,
        len(data) - 1
    )

    for index in range(breakout_index + 1, end + 1):

        window = data[breakout_index + 1:index + 1]

        # A pullback must touch or approach the breakout level.
        if direction == "LONG":

            touched = any(
                candle["low"] <= level + tolerance
                and candle["high"] >= level - tolerance
                for candle in window
            )

            maintained = all(
                candle["close"] >= level
                for candle in window
            )

            distance = max(
                0,
                min(c["low"] for c in window) - level
            )

        else:

            touched = any(
                candle["high"] >= level - tolerance
                and candle["low"] <= level + tolerance
                for candle in window
            )

            maintained = all(
                candle["close"] <= level
                for candle in window
            )

            distance = max(
                0,
                level - max(c["high"] for c in window)
            )

        if touched and maintained:

            quality = clamp(
                1 - distance / max(tolerance, 1e-12)
            )

            return {
                "index": index,
                "candles": window,
                "quality": quality,
                "distance": distance,
                "tolerance": tolerance
            }

    return None


# =========================================================
# FLEXIBLE PUSH GAP ENGINE
# =========================================================

def find_push_gap(
    data,
    pullback_index,
    direction,
    avg_range,
    entry_reference
):

    min_gap = max(
        avg_range * C.PUSH_GAP_MIN_RANGE_MULTIPLIER,
        entry_reference * 0.00001
    )

    end = min(
        pullback_index + MAX_PUSH_GAP_CANDLES,
        len(data) - 1
    )

    for index in range(pullback_index + 1, end + 1):

        current = data[index]
        previous = data[index - 1]
        two_back = data[index - 2]

        if direction == "LONG":

            gap_size = current["low"] - two_back["high"]

            valid = (
                gap_size >= min_gap
                and current["close"] > current["open"]
                and current["close"] > previous["high"]
            )

        else:

            gap_size = two_back["low"] - current["high"]

            valid = (
                gap_size >= min_gap
                and current["close"] < current["open"]
                and current["close"] < previous["low"]
            )

        if valid:

            quality = clamp(
                gap_size / max(avg_range * 0.5, 1e-12)
            )

            return {
                "index": index,
                "gap_size": gap_size,
                "quality": quality,
                "min_gap": min_gap
            }

    return None


# =========================================================
# ANALYSIS ENGINE
# =========================================================

def analyze(symbol):

    result = {
        "symbol": symbol,
        "passed": False,
        "reason": "Not analyzed",
        "stages": {
            "breakout": False,
            "spike": False,
            "pullback": False,
            "push_gap": False
        }
    }

    data = candles(symbol)

    if not data:
        result["reason"] = "Insufficient candle data"
        return result

    closes = [c["close"] for c in data]

    last_index = len(data) - 1

    # The confirmation must be the latest fully closed candle.
    # This prevents delayed/stale signals.
    latest_confirm = data[last_index]

    # Search only recent possible breakout locations.
    first_candidate = max(
        C.BREAKOUT_LOOKBACK,
        last_index - (
            MAX_PULLBACK_CANDLES
            + MAX_PUSH_GAP_CANDLES
        )
    )

    rejection_reasons = []

    for breakout_index in range(
        first_candidate,
        last_index
    ):

        breakout = data[breakout_index]

        lookback = data[
            breakout_index - C.BREAKOUT_LOOKBACK:
            breakout_index
        ]

        if len(lookback) < C.BREAKOUT_LOOKBACK:
            continue

        previous_high = max(c["high"] for c in lookback)
        previous_low = min(c["low"] for c in lookback)

        avg_volume = sum(
            c["volume"] for c in lookback
        ) / len(lookback)

        avg_range = sum(
            c["high"] - c["low"] for c in lookback
        ) / len(lookback)

        if avg_volume <= 0 or avg_range <= 0:
            continue

        # -------------------------------------------------
        # BREAKOUT
        # -------------------------------------------------

        long_breakout = breakout["close"] > previous_high
        short_breakout = breakout["close"] < previous_low

        direction = None

        if long_breakout and C.ENABLE_LONG:
            direction = "LONG"

        elif short_breakout and C.ENABLE_SHORT:
            direction = "SHORT"

        if not direction:
            continue

        result["stages"]["breakout"] = True

        level = (
            previous_high
            if direction == "LONG"
            else previous_low
        )

        breakout_quality = clamp(
            abs(breakout["close"] - level)
            / max(avg_range, 1e-12)
        )

        # -------------------------------------------------
        # SPIKE
        # Both volume and range remain mandatory.
        # -------------------------------------------------

        volume_ratio = breakout["volume"] / avg_volume

        range_ratio = (
            breakout["high"] - breakout["low"]
        ) / avg_range

        spike_ok = (
            volume_ratio >= C.VOLUME_SPIKE_MULTIPLIER
            and range_ratio >= C.RANGE_SPIKE_MULTIPLIER
        )

        if not spike_ok:
            rejection_reasons.append("Spike rejected")
            continue

        result["stages"]["spike"] = True

        spike_quality = (
            clamp(
                volume_ratio /
                (C.VOLUME_SPIKE_MULTIPLIER * 2)
            )
            +
            clamp(
                range_ratio /
                (C.RANGE_SPIKE_MULTIPLIER * 2)
            )
        ) / 2

        # -------------------------------------------------
        # PULLBACK
        # -------------------------------------------------

        pullback = find_pullback(
            data,
            breakout_index,
            direction,
            level,
            avg_range
        )

        if not pullback:
            rejection_reasons.append("Pullback rejected")
            continue

        result["stages"]["pullback"] = True

        # The confirmation must be within the allowed
        # 1-3 closed candles after pullback completion.
        if not (
            pullback["index"] < last_index
            <= pullback["index"] + MAX_PUSH_GAP_CANDLES
        ):
            rejection_reasons.append("Push Gap window expired")
            continue

        # -------------------------------------------------
        # PUSH GAP
        # -------------------------------------------------

        push_gap = find_push_gap(
            data,
            pullback["index"],
            direction,
            avg_range,
            latest_confirm["close"]
        )

        if not push_gap or push_gap["index"] != last_index:
            rejection_reasons.append("Push Gap rejected")
            continue

        result["stages"]["push_gap"] = True

        # -------------------------------------------------
        # TREND AND MOMENTUM - SOFT SCORING
        # -------------------------------------------------

        ema_fast = ema(closes, C.EMA_FAST)
        ema_slow = ema(closes, C.EMA_SLOW)
        current_rsi = rsi(closes, C.RSI_PERIOD)

        if (
            ema_fast is None
            or ema_slow is None
            or current_rsi is None
        ):
            result["reason"] = "Indicator calculation failed"
            return result

        if direction == "LONG":

            trend_quality = (
                1 if ema_fast > ema_slow else 0.3
            )

            if 50 <= current_rsi <= 75:
                momentum_quality = 1
            elif current_rsi > 75:
                momentum_quality = 0.3
            else:
                momentum_quality = 0.5

        else:

            trend_quality = (
                1 if ema_fast < ema_slow else 0.3
            )

            if 25 <= current_rsi <= 50:
                momentum_quality = 1
            elif current_rsi < 25:
                momentum_quality = 0.3
            else:
                momentum_quality = 0.5

        # -------------------------------------------------
        # FINAL SCORE
        # -------------------------------------------------

        score = calculate_score(
            breakout_quality,
            spike_quality,
            pullback["quality"],
            push_gap["quality"],
            trend_quality,
            momentum_quality
        )

        result["score"] = score

        if score < C.MIN_SIGNAL_SCORE:

            result["reason"] = f"Score below minimum: {score}"
            return result

        # -------------------------------------------------
        # STOP LOSS AND TARGETS
        # -------------------------------------------------

        pullback_candles = pullback["candles"]

        if direction == "LONG":

            stop_anchor = min(
                min(c["low"] for c in pullback_candles),
                level
            )

            stop_loss = stop_anchor * (1 - C.STOP_BUFFER)

            entry = latest_confirm["close"]
            risk = entry - stop_loss

            if risk <= 0:
                result["reason"] = "Invalid LONG risk"
                return result

            tp1 = entry + risk * C.TP1_R
            tp2 = entry + risk * C.TP2_R
            final_tp = entry + risk * FINAL_TP_R

        else:

            stop_anchor = max(
                max(c["high"] for c in pullback_candles),
                level
            )

            stop_loss = stop_anchor * (1 + C.STOP_BUFFER)

            entry = latest_confirm["close"]
            risk = stop_loss - entry

            if risk <= 0:
                result["reason"] = "Invalid SHORT risk"
                return result

            tp1 = entry - risk * C.TP1_R
            tp2 = entry - risk * C.TP2_R
            final_tp = entry - risk * FINAL_TP_R

        result.update({
            "passed": True,
            "reason": "Signal approved",
            "direction": direction,
            "entry": entry,
            "stop": stop_loss,
            "tp1": tp1,
            "tp2": tp2,
            "final_tp": final_tp,
            "risk": risk,
            "rsi": current_rsi,
            "ema_fast": ema_fast,
            "ema_slow": ema_slow,
            "breakout_time": breakout["time"],
            "candle_time": latest_confirm["time"],
            "pullback_candles": len(pullback_candles),
            "push_gap_candles": last_index - pullback["index"],
            "gap_size": push_gap["gap_size"]
        })

        return result

    if rejection_reasons:
        result["reason"] = rejection_reasons[-1]
    else:
        result["reason"] = "No complete valid setup"

    return result


# =========================================================
# SIGNAL MESSAGE
# =========================================================

def format_price(value):

    if value >= 1000:
        return f"{value:.2f}"

    if value >= 1:
        return f"{value:.5f}"

    return f"{value:.8f}"


def format_signal(signal):

    direction = signal["direction"]

    emoji = "🟢" if direction == "LONG" else "🔴"

    return (
        f"🚨 CRYPTO SIGNAL V4 🚨\n\n"
        f"{emoji} {direction} | {signal['symbol']}\n"
        f"⏱ Timeframe: 15m\n"
        f"📊 Strategy: Breakout + Spike + Pullback\n"
        f"✅ Entry confirmation: Push Gap\n\n"
        f"📍 Pullback candles: {signal['pullback_candles']}\n"
        f"📍 Push Gap delay: {signal['push_gap_candles']} candle(s)\n"
        f"📏 Gap size: {format_price(signal['gap_size'])}\n\n"
        f"🎯 Entry: {format_price(signal['entry'])}\n"
        f"🛑 Stop Loss: {format_price(signal['stop'])}\n\n"
        f"TP1 ({C.TP1_R}R): {format_price(signal['tp1'])}\n"
        f"TP2 ({C.TP2_R}R): {format_price(signal['tp2'])}\n"
        f"Final TP (25R): {format_price(signal['final_tp'])}\n\n"
        f"⭐ Signal Score: {signal['score']}/100\n"
        f"📈 RSI: {signal['rsi']:.1f}\n\n"
        f"📌 MANAGEMENT PLAN\n"
        f"1. At TP1: monitor position.\n"
        f"2. At TP2: close 50% manually.\n"
        f"3. Move remaining SL to breakeven.\n"
        f"4. Final target: 25R.\n\n"
        f"⚠️ Manual execution only.\n"
        f"Bot does not place trades."
    )


# =========================================================
# SIGNAL DEDUPLICATION
# =========================================================

def signal_key(signal):

    # Deduplicate by the original breakout candle,
    # not by the later confirmation candle.
    return (
        f"{signal['symbol']}:"
        f"{TIMEFRAME}:"
        f"{signal['direction']}:"
        f"{signal['breakout_time']}"
    )


def already_sent(signal):

    return signal_key(signal) in STATE["sent"]


def mark_sent(signal):

    STATE["sent"].append(signal_key(signal))

    STATE["sent"] = STATE["sent"][
        -C.MAX_SAVED_SIGNAL_IDS:
    ]

    save_state()


# =========================================================
# SCAN DIAGNOSTICS
# =========================================================

def new_diagnostics():

    return {
        "scanned": 0,
        "data_errors": 0,
        "breakout": 0,
        "spike": 0,
        "pullback": 0,
        "push_gap": 0,
        "approved": 0,
        "low_score": 0,
        "rejected": 0,
        "reject_breakout": 0,
        "reject_spike": 0,
        "reject_pullback": 0,
        "reject_push_gap": 0,
        "reject_score": 0,
        "reject_other": 0
    }


def update_diagnostics(stats, result):

    stats["scanned"] += 1

    stages = result.get("stages", {})

    for name in (
        "breakout",
        "spike",
        "pullback",
        "push_gap"
    ):

        if stages.get(name):
            stats[name] += 1

    if result.get("passed"):
        stats["approved"] += 1
        return

    stats["rejected"] += 1

    reason = result.get("reason", "").lower()

    if "candle data" in reason:
        stats["data_errors"] += 1
        stats["reject_other"] += 1

    elif "indicator calculation" in reason:
        stats["data_errors"] += 1
        stats["reject_other"] += 1

    elif "spike rejected" in reason:
        stats["reject_spike"] += 1

    elif "pullback rejected" in reason:
        stats["reject_pullback"] += 1

    elif "push gap" in reason:
        stats["reject_push_gap"] += 1

    elif "score below minimum" in reason:
        stats["low_score"] += 1
        stats["reject_score"] += 1

    elif "no complete valid setup" in reason:
        stats["reject_breakout"] += 1

    else:
        stats["reject_other"] += 1


def log_diagnostics(stats):

    log.info(
        "SCAN REPORT | scanned=%s | approved=%s | rejected=%s",
        stats["scanned"],
        stats["approved"],
        stats["rejected"]
    )

    log.info(
        "STAGE REPORT | breakout=%s | spike=%s | "
        "pullback=%s | push_gap=%s",
        stats["breakout"],
        stats["spike"],
        stats["pullback"],
        stats["push_gap"]
    )

    log.info(
        "REJECTION REPORT | breakout=%s | spike=%s | "
        "pullback=%s | push_gap=%s | score=%s | "
        "other=%s | data_errors=%s",
        stats["reject_breakout"],
        stats["reject_spike"],
        stats["reject_pullback"],
        stats["reject_push_gap"],
        stats["reject_score"],
        stats["reject_other"],
        stats["data_errors"]
    )


# =========================================================
# MARKET SCANNER
# =========================================================

def scan_market():

    if daily_count() >= C.MAX_SIGNALS_PER_DAY:
        log.info("Daily signal limit reached.")
        return

    stats = new_diagnostics()
    sent_this_scan = 0

    for symbol in EXPECTED_SYMBOLS:

        try:

            result = analyze(symbol)
            update_diagnostics(stats, result)

            if not result.get("passed"):

                log.info(
                    "%s rejected: %s",
                    symbol,
                    result.get("reason")
                )

                time.sleep(C.SCAN_DELAY_SECONDS)
                continue

            if already_sent(result):

                log.info(
                    "%s duplicate breakout signal skipped.",
                    symbol
                )

                time.sleep(C.SCAN_DELAY_SECONDS)
                continue

            if daily_count() >= C.MAX_SIGNALS_PER_DAY:
                break

            message = format_signal(result)

            delivered = False

            for chat_id in list(STATE["chats"]):

                if send_message(chat_id, message):
                    delivered = True

            if delivered:

                mark_sent(result)
                increase_daily_count()
                sent_this_scan += 1

                log.info(
                    "SIGNAL SENT | %s | %s | score=%s",
                    symbol,
                    result["direction"],
                    result["score"]
                )

            else:

                log.warning(
                    "Signal found for %s but no Telegram "
                    "delivery succeeded.",
                    symbol
                )

        except Exception:

            stats["rejected"] += 1
            stats["reject_other"] += 1

            log.exception("Analysis error for %s", symbol)

        time.sleep(C.SCAN_DELAY_SECONDS)

    log_diagnostics(stats)

    log.info(
        "Scan completed. Signals delivered this scan: %s",
        sent_this_scan
    )


# =========================================================
# MAIN
# =========================================================

def main():

    validate_config()
    get_universe()

    log.info("=" * 50)
    log.info("Crypto Signal Bot V4 started.")
    log.info("Exchange: Binance USDT-M Futures")
    log.info("Pairs: %s", len(EXPECTED_SYMBOLS))
    log.info("Timeframe: 15m")
    log.info("Pullback window: 1-4 candles")
    log.info("Push Gap window: 1-3 candles")
    log.info("Final TP: 25R")
    log.info("Automatic trading: DISABLED")
    log.info("=" * 50)

    for chat_id in STATE["chats"]:

        send_message(
            chat_id,
            "Crypto Signal Bot V4 connected.\n"
            "15m | 15 fixed pairs | LONG + SHORT\n"
            "Flexible Pullback + Push Gap\n"
            "Final TP: 25R"
        )

    last_scan = 0

    while True:

        try:

            poll_telegram()

            now = time.time()

            if now - last_scan >= C.SCAN_INTERVAL_SECONDS:

                log.info("Starting market scan...")

                scan_market()

                last_scan = time.time()

        except KeyboardInterrupt:

            log.info("Bot stopped by user.")
            break

        except Exception:

            log.exception("Main loop error.")
            time.sleep(5)

        time.sleep(1)


if __name__ == "__main__":
    main()
