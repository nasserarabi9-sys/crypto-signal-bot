
"""
Crypto Signal Bot V3.3
15 fixed Binance USDT-M perpetual pairs.
15m timeframe ONLY.
Telegram signals only. No automatic trading.

Strategy:
Breakout + Spike + Pullback + Push Gap

Management:
TP1 / TP2 / Final TP = 25R
Close 50% manually at TP2.
Move remaining stop to breakeven manually.

Requires:
    pip install requests

Keep config.py beside this file.
"""

import json
import logging
import math
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
import config as C


# ==================================================
# CONSTANTS
# ==================================================

EXPECTED_SYMBOLS = [
    "BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT",
    "DOGEUSDT", "LINKUSDT", "AVAXUSDT", "ADAUSDT", "SUIUSDT",
    "LTCUSDT", "NEARUSDT", "ENAUSDT", "ONDOUSDT", "AAVEUSDT",
]

TIMEFRAMES = ["15m"]
TIMEFRAME_SECONDS = {"15m": 900}

FINAL_TP_R = 25.0
TP2_CLOSE_PERCENT = 50


# ==================================================
# CONFIG VALIDATION
# ==================================================

def validate_config():

    required = [
        "TELEGRAM_BOT_TOKEN",
        "FIXED_SYMBOLS",
        "MIN_SIGNAL_SCORE",
        "TP1_R",
        "TP2_R",
        "VOLUME_SPIKE_MULTIPLIER",
        "RANGE_SPIKE_MULTIPLIER",
        "PULLBACK_TOLERANCE",
        "STOP_BUFFER",
        "LOG_LEVEL",
        "STATE_FILE",
        "API_RETRY_ATTEMPTS",
        "API_RETRY_DELAY",
        "REQUEST_TIMEOUT",
        "TELEGRAM_LONG_POLL_SECONDS",
        "BINANCE_EXCHANGE_INFO",
        "BINANCE_KLINES",
        "KLINES_LIMIT",
        "UNIVERSE_CACHE_SECONDS",
        "BREAKOUT_LOOKBACK",
        "SCAN_INTERVAL_SECONDS",
        "MAX_SIGNALS_PER_DAY",
        "SCAN_SYMBOL_DELAY",
        "MAX_SAVED_SIGNAL_IDS",
        "ENABLE_LONG",
        "ENABLE_SHORT",
        "ENABLE_BREAKOUT",
        "ENABLE_SPIKE",
        "ENABLE_PULLBACK",
        "ENABLE_PUSH_GAP",
        "MOVE_STOP_TO_BREAKEVEN",
    ]

    missing = [
        name for name in required
        if not hasattr(C, name)
    ]

    if missing:
        raise RuntimeError(
            "Missing config.py settings: "
            + ", ".join(missing)
        )

    if not C.TELEGRAM_BOT_TOKEN:
        raise RuntimeError("Telegram token is missing")

    if list(C.FIXED_SYMBOLS) != EXPECTED_SYMBOLS:
        raise RuntimeError(
            "FIXED_SYMBOLS must match the approved 15 symbols"
        )

    if not 0 <= int(C.MIN_SIGNAL_SCORE) <= 100:
        raise RuntimeError("MIN_SIGNAL_SCORE must be 0-100")

    if float(C.TP1_R) <= 0:
        raise RuntimeError("TP1_R must be positive")

    if float(C.TP2_R) <= 0:
        raise RuntimeError("TP2_R must be positive")

    if FINAL_TP_R <= float(C.TP2_R):
        raise RuntimeError("Final TP must be greater than TP2")

    if float(C.VOLUME_SPIKE_MULTIPLIER) <= 1:
        raise RuntimeError("Invalid volume spike multiplier")

    if float(C.RANGE_SPIKE_MULTIPLIER) <= 1:
        raise RuntimeError("Invalid range spike multiplier")

    if not 0 < float(C.PULLBACK_TOLERANCE) < 0.05:
        raise RuntimeError("Invalid pullback tolerance")

    if float(C.STOP_BUFFER) < 0:
        raise RuntimeError("STOP_BUFFER cannot be negative")

    if int(C.BREAKOUT_LOOKBACK) < 5:
        raise RuntimeError("BREAKOUT_LOOKBACK must be at least 5")

    if int(C.KLINES_LIMIT) < int(C.BREAKOUT_LOOKBACK) + 60:
        raise RuntimeError("KLINES_LIMIT is too small")

    if int(C.MAX_SIGNALS_PER_DAY) < 1:
        raise RuntimeError("MAX_SIGNALS_PER_DAY must be positive")

    if int(C.API_RETRY_ATTEMPTS) < 1:
        raise RuntimeError("API_RETRY_ATTEMPTS must be positive")


# ==================================================
# LOGGING
# ==================================================

logging.basicConfig(
    level=getattr(
        logging,
        str(C.LOG_LEVEL).upper(),
        logging.INFO
    ),
    format="%(asctime)s %(levelname)s %(message)s",
)

log = logging.getLogger("crypto-signal-v3.3")

validate_config()


# ==================================================
# CONNECTIONS
# ==================================================

TG = (
    "https://api.telegram.org/bot"
    + C.TELEGRAM_BOT_TOKEN
)

SESSION = requests.Session()

SESSION.headers.update({
    "User-Agent": "CryptoSignalBotV3.3"
})


# ==================================================
# STATE
# ==================================================

STATE_PATH = Path(C.STATE_FILE)

STATE = {
    "chats": [],
    "offset": 0,
    "sent": {},
    "daily": {
        "date": "",
        "count": 0
    },
}

UNIVERSE_CACHE = {
    "at": 0.0,
    "symbols": []
}


# ==================================================
# HTTP REQUESTS
# ==================================================

def api_get(url, params=None, timeout=None):

    attempts = max(
        1,
        int(C.API_RETRY_ATTEMPTS)
    )

    last_error = None

    for attempt in range(attempts):

        try:

            response = SESSION.get(
                url,
                params=params,
                timeout=timeout or C.REQUEST_TIMEOUT,
            )

            if response.status_code in (418, 429):

                retry_after = response.headers.get(
                    "Retry-After"
                )

                try:
                    wait = float(retry_after)
                except (TypeError, ValueError):
                    wait = (
                        float(C.API_RETRY_DELAY)
                        * (attempt + 1)
                    )

                log.warning(
                    "Rate limited. Waiting %.1f seconds",
                    wait
                )

                if attempt == attempts - 1:
                    response.raise_for_status()

                time.sleep(
                    min(max(wait, 1.0), 60.0)
                )

                continue

            response.raise_for_status()

            return response.json()

        except requests.RequestException as exc:

            last_error = exc

            if attempt == attempts - 1:
                raise

            time.sleep(
                float(C.API_RETRY_DELAY)
                * (attempt + 1)
            )

    if last_error:
        raise last_error

    raise RuntimeError("API request failed")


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
            f"Telegram error: {result}"
        )

    return result


# ==================================================
# SAVE / LOAD STATE
# ==================================================

def save_state():

    STATE_PATH.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    temp_path = STATE_PATH.with_suffix(
        STATE_PATH.suffix + ".tmp"
    )

    temp_path.write_text(
        json.dumps(
            STATE,
            ensure_ascii=False
        ),
        encoding="utf-8"
    )

    temp_path.replace(STATE_PATH)


def load_state():

    global STATE

    if not STATE_PATH.exists():
        return

    try:

        saved = json.loads(
            STATE_PATH.read_text(
                encoding="utf-8"
            )
        )

        if not isinstance(saved, dict):
            return

        chats = saved.get("chats", [])
        sent = saved.get("sent", {})
        daily = saved.get("daily", {})
        offset = saved.get("offset", 0)

        STATE["chats"] = (
            list(dict.fromkeys(
                chat for chat in chats
                if isinstance(chat, (int, str))
                and not isinstance(chat, bool)
            ))
            if isinstance(chats, list)
            else []
        )

        STATE["sent"] = (
            sent if isinstance(sent, dict)
            else {}
        )

        if isinstance(daily, dict):

            try:
                count = max(
                    0,
                    int(daily.get("count", 0))
                )
            except (TypeError, ValueError):
                count = 0

            STATE["daily"] = {
                "date": str(
                    daily.get("date", "")
                ),
                "count": count,
            }

        try:
            STATE["offset"] = max(
                0,
                int(offset)
            )
        except (TypeError, ValueError):
            STATE["offset"] = 0

    except (OSError, ValueError, TypeError):

        log.exception(
            "State loading failed"
        )


# ==================================================
# DAILY LIMIT
# ==================================================

def utc_today():

    return datetime.now(
        timezone.utc
    ).strftime("%Y-%m-%d")


def daily_count():

    today = utc_today()

    if STATE["daily"].get("date") != today:

        STATE["daily"] = {
            "date": today,
            "count": 0
        }

        save_state()

    try:

        return max(
            0,
            int(STATE["daily"].get("count", 0))
        )

    except (TypeError, ValueError):

        STATE["daily"] = {
            "date": today,
            "count": 0
        }

        save_state()

        return 0


# ==================================================
# TELEGRAM
# ==================================================

def tg_send(chat_id, message):

    api_post(
        f"{TG}/sendMessage",
        {
            "chat_id": chat_id,
            "text": message,
            "disable_web_page_preview": True,
        }
    )


def handle_updates():

    result = api_get(
        f"{TG}/getUpdates",
        {
            "offset": STATE["offset"] + 1,
            "timeout": C.TELEGRAM_LONG_POLL_SECONDS,
        },
        timeout=(
            C.TELEGRAM_LONG_POLL_SECONDS + 10
        ),
    )

    for update in result.get("result", []):

        try:
            update_id = int(
                update.get("update_id", 0)
            )
        except (TypeError, ValueError):
            continue

        message = (
            update.get("message")
            or update.get("edited_message")
            or {}
        )

        chat_id = (
            message.get("chat") or {}
        ).get("id")

        message_text = (
            message.get("text") or ""
        ).strip()

        try:

            if chat_id is not None:

                command = (
                    message_text.split()[0].lower()
                    if message_text
                    else ""
                )

                command = command.split("@", 1)[0]

                if command in ("/start", "/help"):

                    if chat_id not in STATE["chats"]:
                        STATE["chats"].append(chat_id)

                    save_state()

                    tg_send(
                        chat_id,
                        "✅ Crypto Signal Bot V3.3 connected.\n\n"
                        "Exchange: Binance USDT-M Futures\n"
                        "Pairs: 15 approved fixed symbols\n"
                        "Timeframe: 15m ONLY\n"
                        "Strategy: Breakout + Spike + Pullback + Push Gap\n"
                        "Directions: LONG and SHORT\n\n"
                        f"TP1: {C.TP1_R}R\n"
                        f"TP2: {C.TP2_R}R\n"
                        f"Final TP: {FINAL_TP_R}R\n\n"
                        f"At TP2: Close {TP2_CLOSE_PERCENT}% manually.\n"
                        "Move remaining stop to breakeven manually.\n\n"
                        "Analysis only. No automatic trading.\n\n"
                        "/start - Subscribe\n"
                        "/status - Bot status\n"
                        "/stop - Unsubscribe"
                    )

                elif command == "/status":

                    tg_send(
                        chat_id,
                        "✅ Bot is running\n"
                        f"Subscribed chats: {len(STATE['chats'])}\n"
                        f"Fixed pairs: {len(EXPECTED_SYMBOLS)}\n"
                        "Timeframe: 15m ONLY\n"
                        f"Signals today: {daily_count()}/"
                        f"{C.MAX_SIGNALS_PER_DAY}\n"
                        f"Scan interval: "
                        f"{C.SCAN_INTERVAL_SECONDS} seconds\n"
                        f"Final TP: {FINAL_TP_R}R"
                    )

                elif command == "/stop":

                    if chat_id in STATE["chats"]:
                        STATE["chats"].remove(chat_id)

                    save_state()

                    tg_send(
                        chat_id,
                        "You are unsubscribed.\n"
                        "Send /start to subscribe again."
                    )

        except Exception:

            log.exception(
                "Telegram update processing failed"
            )

        finally:

            # Avoid processing the same update forever.
            STATE["offset"] = max(
                STATE["offset"],
                update_id
            )

            save_state()


# ==================================================
# FIXED BINANCE UNIVERSE
# ==================================================

def get_universe():

    now = time.time()

    if (
        UNIVERSE_CACHE["symbols"]
        and now - UNIVERSE_CACHE["at"]
        < C.UNIVERSE_CACHE_SECONDS
    ):

        return list(
            UNIVERSE_CACHE["symbols"]
        )

    exchange_info = api_get(
        C.BINANCE_EXCHANGE_INFO
    )

    tradable = {

        item.get("symbol")

        for item in exchange_info.get(
            "symbols", []
        )

        if item.get("quoteAsset") == "USDT"
        and item.get("status") == "TRADING"
        and item.get("contractType") == "PERPETUAL"
    }

    invalid = [
        symbol
        for symbol in EXPECTED_SYMBOLS
        if symbol not in tradable
    ]

    if invalid:

        raise RuntimeError(
            "Unavailable Binance symbols: "
            + ", ".join(invalid)
        )

    UNIVERSE_CACHE.update(
        at=now,
        symbols=list(EXPECTED_SYMBOLS)
    )

    log.info(
        "Validated fixed symbols: %s",
        ", ".join(EXPECTED_SYMBOLS)
    )

    return list(EXPECTED_SYMBOLS)


# ==================================================
# CANDLE DATA - 15 MINUTES ONLY
# ==================================================

def parse_candle(row):

    if (
        not isinstance(row, (list, tuple))
        or len(row) < 7
    ):

        raise ValueError(
            "Invalid Binance kline row"
        )

    return {
        "time": int(row[0]),
        "close_time": int(row[6]),
        "o": float(row[1]),
        "h": float(row[2]),
        "l": float(row[3]),
        "c": float(row[4]),
        "v": float(row[5]),
    }


def candles(symbol, timeframe):

    if timeframe != "15m":

        raise ValueError(
            "Only 15m timeframe is supported"
        )

    now_ms = int(
        time.time() * 1000
    )

    raw = api_get(
        C.BINANCE_KLINES,
        {
            "symbol": symbol,
            "interval": "15m",
            "limit": C.KLINES_LIMIT,
        }
    )

    parsed = [
        parse_candle(row)
        for row in raw
    ]

    completed = [
        item for item in parsed
        if item["close_time"] < now_ms
    ]

    completed.sort(
        key=lambda item: item["time"]
    )

    unique = {}

    for item in completed:
        unique[item["time"]] = item

    return list(
        unique.values()
    )


# ==================================================
# INDICATORS
# ==================================================

def ema(values, period):

    if len(values) < period:
        return None

    multiplier = 2.0 / (
        period + 1.0
    )

    value = sum(
        values[:period]
    ) / period

    for item in values[period:]:

        value = (
            item * multiplier
            + value * (1.0 - multiplier)
        )

    return value


def rsi(values, period=14):

    if len(values) <= period:
        return None

    changes = [
        values[i] - values[i - 1]
        for i in range(1, len(values))
    ]

    gains = sum(
        max(change, 0.0)
        for change in changes[:period]
    ) / period

    losses = sum(
        max(-change, 0.0)
        for change in changes[:period]
    ) / period

    for change in changes[period:]:

        gains = (
            gains * (period - 1)
            + max(change, 0.0)
        ) / period

        losses = (
            losses * (period - 1)
            + max(-change, 0.0)
        ) / period

    if losses == 0:
        return 100.0

    relative_strength = (
        gains / losses
    )

    return 100.0 - (
        100.0 / (1.0 + relative_strength)
    )


def clamp(value, low=0.0, high=1.0):

    return max(
        low,
        min(high, value)
    )


def threshold_quality(
    value,
    minimum,
    full_score_at
):

    if value < minimum:
        return 0.0

    if full_score_at <= minimum:
        return 1.0

    return clamp(
        (value - minimum)
        / (full_score_at - minimum)
    )


# ==================================================
# SCORE
# ==================================================

def calculate_score(qualities):

    weights = {
        "breakout": 20,
        "spike": 20,
        "pullback": 20,
        "push_gap": 20,
        "trend": 10,
        "momentum": 10,
    }

    return int(round(
        sum(
            weights[name]
            * clamp(qualities.get(name, 0.0))
            for name in weights
        )
    ))


# ==================================================
# STRATEGY ENGINE
# ==================================================

def analyze(symbol, timeframe):

    data = candles(
        symbol,
        timeframe
    )

    lookback = int(
        C.BREAKOUT_LOOKBACK
    )

    if len(data) < lookback + 50:

        log.info(
            "Rejected %s: insufficient candles (%s)",
            symbol,
            len(data)
        )

        return None

    # Last three completed candles:
    # Breakout -> Pullback -> Confirmation

    breakout_candle = data[-3]
    pullback_candle = data[-2]
    confirm = data[-1]

    age_ms = (
        int(time.time() * 1000)
        - confirm["close_time"]
    )

    allowed_age_ms = (
        TIMEFRAME_SECONDS[timeframe]
        + int(C.SCAN_INTERVAL_SECONDS)
        + 60
    ) * 1000

    if (
        age_ms < 0
        or age_ms > allowed_age_ms
    ):

        log.info(
            "Rejected %s: stale setup age=%.1fs",
            symbol,
            age_ms / 1000
        )

        return None

    prior = data[
        -(lookback + 3):-3
    ]

    if len(prior) != lookback:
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
        item["h"] - item["l"]
        for item in prior
    ) / len(prior)

    if (
        avg_volume <= 0
        or avg_range <= 0
    ):
        return None

    closes = [
        item["c"] for item in data
    ]

    ema20 = ema(closes, 20)
    ema50 = ema(closes, 50)
    rsi_value = rsi(closes)

    if (
        ema20 is None
        or ema50 is None
        or rsi_value is None
    ):
        return None

    volume_ratio = (
        breakout_candle["v"]
        / avg_volume
    )

    breakout_range = (
        breakout_candle["h"]
        - breakout_candle["l"]
    )

    range_ratio = (
        breakout_range
        / avg_range
    )

    spike_ok = (
        volume_ratio
        >= float(C.VOLUME_SPIKE_MULTIPLIER)
        and range_ratio
        >= float(C.RANGE_SPIKE_MULTIPLIER)
    )

    candidates = []

    tolerance = float(
        C.PULLBACK_TOLERANCE
    )

    for direction in ("LONG", "SHORT"):

        bullish = direction == "LONG"

        if bullish and not C.ENABLE_LONG:
            continue

        if not bullish and not C.ENABLE_SHORT:
            continue

        level = (
            range_high
            if bullish
            else range_low
        )

        breakout_ok = (
            breakout_candle["c"] > level
            if bullish
            else breakout_candle["c"] < level
        )

        if (
            C.ENABLE_BREAKOUT
            and not breakout_ok
        ):
            log.debug(
                "%s %s rejected: no breakout",
                symbol,
                direction
            )
            continue

        if (
            C.ENABLE_SPIKE
            and not spike_ok
        ):
            log.debug(
                "%s %s rejected: no spike",
                symbol,
                direction
            )
            continue

        if bullish:

            pullback_ok = (
                pullback_candle["l"]
                <= level * (1.0 + tolerance)
                and pullback_candle["l"]
                >= level * (1.0 - tolerance)
                and pullback_candle["c"] >= level
            )

            # Bullish Push Gap
            gap_size = (
                confirm["l"]
                - breakout_candle["h"]
            )

            push_gap_ok = (
                gap_size > 0
                and confirm["c"] > confirm["o"]
                and confirm["c"] > pullback_candle["h"]
            )

            trend_ok = (
                confirm["c"] > ema20 > ema50
            )

            momentum_ok = (
                50.0 <= rsi_value <= 75.0
            )

            stop_anchor = min(
                pullback_candle["l"],
                level
            )

            stop = (
                stop_anchor
                * (1.0 - float(C.STOP_BUFFER))
            )

            breakout_distance = (
                breakout_candle["c"] - level
            )

            pullback_distance = abs(
                pullback_candle["l"] - level
            )

        else:

            pullback_ok = (
                pullback_candle["h"]
                >= level * (1.0 - tolerance)
                and pullback_candle["h"]
                <= level * (1.0 + tolerance)
                and pullback_candle["c"] <= level
            )

            # Bearish Push Gap
            gap_size = (
                breakout_candle["l"]
                - confirm["h"]
            )

            push_gap_ok = (
                gap_size > 0
                and confirm["c"] < confirm["o"]
                and confirm["c"] < pullback_candle["l"]
            )

            trend_ok = (
                confirm["c"] < ema20 < ema50
            )

            momentum_ok = (
                25.0 <= rsi_value <= 50.0
            )

            stop_anchor = max(
                pullback_candle["h"],
                level
            )

            stop = (
                stop_anchor
                * (1.0 + float(C.STOP_BUFFER))
            )

            breakout_distance = (
                level - breakout_candle["c"]
            )

            pullback_distance = abs(
                pullback_candle["h"] - level
            )

        if (
            C.ENABLE_PULLBACK
            and not pullback_ok
        ):
            log.debug(
                "%s %s rejected: no pullback",
                symbol,
                direction
            )
            continue

        if (
            C.ENABLE_PUSH_GAP
            and not push_gap_ok
        ):
            log.debug(
                "%s %s rejected: no push gap",
                symbol,
                direction
            )
            continue

        breakout_quality = clamp(
            breakout_distance
            / (0.50 * avg_range)
        )

        spike_quality = (
            threshold_quality(
                volume_ratio,
                float(C.VOLUME_SPIKE_MULTIPLIER),
                max(
                    float(C.VOLUME_SPIKE_MULTIPLIER)
                    + 0.01,
                    2.5
                )
            )
            +
            threshold_quality(
                range_ratio,
                float(C.RANGE_SPIKE_MULTIPLIER),
                max(
                    float(C.RANGE_SPIKE_MULTIPLIER)
                    + 0.01,
                    2.0
                )
            )
        ) / 2.0

        pullback_quality = clamp(
            1.0
            - pullback_distance
            / max(
                level * tolerance,
                1e-12
            )
        )

        push_gap_quality = clamp(
            gap_size
            / (0.50 * avg_range)
        )

        if bullish:

            trend_distance = max(
                0.0,
                (confirm["c"] - ema20)
                / avg_range
            )

            momentum_distance = clamp(
                (rsi_value - 50.0) / 25.0
            )

        else:

            trend_distance = max(
                0.0,
                (ema20 - confirm["c"])
                / avg_range
            )

            momentum_distance = clamp(
                (50.0 - rsi_value) / 25.0
            )

        trend_quality = (
            1.0
            if trend_ok
            else clamp(
                trend_distance / 0.50
            ) * 0.5
        )

        momentum_quality = (
            1.0
            if momentum_ok
            else clamp(momentum_distance) * 0.5
        )

        qualities = {

            "breakout": (
                breakout_quality
                if C.ENABLE_BREAKOUT
                else 1.0
            ),

            "spike": (
                spike_quality
                if C.ENABLE_SPIKE
                else 1.0
            ),

            "pullback": (
                pullback_quality
                if C.ENABLE_PULLBACK
                else 1.0
            ),

            "push_gap": (
                push_gap_quality
                if C.ENABLE_PUSH_GAP
                else 1.0
            ),

            "trend": trend_quality,
            "momentum": momentum_quality,
        }

        score = calculate_score(
            qualities
        )

        if score < int(C.MIN_SIGNAL_SCORE):

            log.debug(
                "%s %s rejected: score %s below minimum %s",
                symbol,
                direction,
                score,
                C.MIN_SIGNAL_SCORE
            )

            continue

        entry = confirm["c"]

        if bullish and stop >= entry:
            continue

        if not bullish and stop <= entry:
            continue

        risk = abs(
            entry - stop
        )

        if (
            risk <= 0
            or not math.isfinite(risk)
        ):
            continue

        sign = (
            1.0 if bullish else -1.0
        )

        tp1 = (
            entry
            + sign * risk * float(C.TP1_R)
        )

        tp2 = (
            entry
            + sign * risk * float(C.TP2_R)
        )

        final_tp = (
            entry
            + sign * risk * FINAL_TP_R
        )

        price_values = (
            entry,
            stop,
            risk,
            tp1,
            tp2,
            final_tp
        )

        if not all(
            math.isfinite(value)
            for value in price_values
        ):
            continue

        candidates.append({

            "symbol": symbol,
            "direction": direction,
            "timeframe": timeframe,
            "score": score,

            "entry": entry,
            "stop": stop,
            "risk": risk,

            "tp1": tp1,
            "tp2": tp2,
            "final": final_tp,

            "rsi": rsi_value,

            "candle_time": confirm["time"],
            "close_time": confirm["close_time"],

        })

    if not candidates:
        log.info(
            "%s %s: no valid setup",
            symbol,
            timeframe
        )

        return None

    return max(
        candidates,
        key=lambda item: item["score"]
    )


# ==================================================
# SIGNAL MESSAGE
# ==================================================

def format_signal(signal):

    candle_time = datetime.fromtimestamp(
        signal["candle_time"] / 1000,
        timezone.utc
    )

    management = (
        f"At TP2: Manually close "
        f"{TP2_CLOSE_PERCENT}% of the position.\n"
        "Then manually move the remaining stop "
        "loss to breakeven."
        if C.MOVE_STOP_TO_BREAKEVEN
        else
        f"At TP2: Manually close "
        f"{TP2_CLOSE_PERCENT}% of the position."
    )

    return (

        "🚨 CRYPTO SIGNAL V3.3 🚨\n\n"

        f"Coin: {signal['symbol']}\n"
        f"Direction: {signal['direction']}\n"
        "Timeframe: 15m\n"
        f"Score: {signal['score']}/100\n\n"

        f"Entry: {signal['entry']:.8g}\n"
        f"Stop Loss: {signal['stop']:.8g}\n\n"

        f"TP1 ({C.TP1_R}R): "
        f"{signal['tp1']:.8g}\n"

        f"TP2 ({C.TP2_R}R): "
        f"{signal['tp2']:.8g}\n"

        f"Final TP ({FINAL_TP_R}R): "
        f"{signal['final']:.8g}\n\n"

        f"RSI(14): {signal['rsi']:.1f}\n"

        f"Confirmation candle: "
        f"{candle_time:%Y-%m-%d %H:%M UTC}\n\n"

        f"Management:\n{management}\n\n"

        "⚠️ Analysis only. No automatic trading.\n"
        "25R is a mathematical target, not a prediction."

    )


# ==================================================
# SIGNAL DEDUPLICATION
# ==================================================

def signal_key(signal):

    return (
        f"{signal['symbol']}:"
        f"{signal['timeframe']}:"
        f"{signal['direction']}:"
        f"{signal['candle_time']}"
    )


def register_signal(key):

    current_count = daily_count() + 1

    STATE["sent"][key] = int(
        time.time()
    )

    max_saved = max(
        1,
        int(C.MAX_SAVED_SIGNAL_IDS)
    )

    if len(STATE["sent"]) > max_saved:

        ordered = sorted(
            STATE["sent"].items(),
            key=lambda item: item[1]
        )

        STATE["sent"] = dict(
            ordered[-max_saved:]
        )

    STATE["daily"] = {
        "date": utc_today(),
        "count": current_count
    }

    save_state()


# ==================================================
# MARKET SCANNER
# ==================================================

def scan_market():

    if not STATE["chats"]:
        return

    if daily_count() >= int(
        C.MAX_SIGNALS_PER_DAY
    ):
        return

    symbols = get_universe()

    log.info(
        "Scanning exactly %s symbols on 15m",
        len(symbols)
    )

    for symbol in symbols:

        if daily_count() >= int(
            C.MAX_SIGNALS_PER_DAY
        ):
            break

        try:

            signal = analyze(
                symbol,
                "15m"
            )

            if signal is None:
                time.sleep(
                    float(C.SCAN_SYMBOL_DELAY)
                )
                continue

            key = signal_key(
                signal
            )

            if key in STATE["sent"]:

                log.info(
                    "Duplicate skipped: %s",
                    key
                )

                time.sleep(
                    float(C.SCAN_SYMBOL_DELAY)
                )

                continue

            message = format_signal(
                signal
            )

            chats = list(
                STATE["chats"]
            )

            delivered = []
            failed = []

            for chat_id in chats:

                try:

                    tg_send(
                        chat_id,
                        message
                    )

                    delivered.append(
                        chat_id
                    )

                except Exception:

                    failed.append(
                        chat_id
                    )

                    log.exception(
                        "Telegram delivery failed: %s",
                        chat_id
                    )

            if not delivered:

                log.warning(
                    "Signal not registered: no successful delivery"
                )

                time.sleep(
                    float(C.SCAN_SYMBOL_DELAY)
                )

                continue

            register_signal(
                key
            )

            log.info(
                "Signal sent: %s %s score=%s delivered=%s failed=%s",
                symbol,
                signal["direction"],
                signal["score"],
                len(delivered),
                len(failed)
            )

        except requests.RequestException:

            log.exception(
                "Market API error: %s",
                symbol
            )

        except Exception:

            log.exception(
                "Analysis error: %s",
                symbol
            )

        time.sleep(
            float(C.SCAN_SYMBOL_DELAY)
        )


# ==================================================
# MAIN
# ==================================================

def main():

    load_state()

    log.info(
        "Crypto Signal Bot V3.3 started"
    )

    log.info(
        "Timeframe: 15m ONLY"
    )

    log.info(
        "Fixed pairs: %s",
        len(EXPECTED_SYMBOLS)
    )

    log.info(
        "Final TP: %sR",
        FINAL_TP_R
    )

    next_scan = 0.0

    while True:

        try:

            handle_updates()

            if time.time() >= next_scan:

                scan_market()

                next_scan = (
                    time.time()
                    + float(C.SCAN_INTERVAL_SECONDS)
                )

        except requests.Timeout:

            log.warning(
                "Request timeout; retrying"
            )

            time.sleep(3)

        except requests.RequestException:

            log.exception(
                "Network/API error"
            )

            time.sleep(5)

        except Exception:

            log.exception(
                "Main loop error"
            )

            time.sleep(5)


if __name__ == "__main__":

    main()
