
import os
import time
import json
import html
import logging
import threading
import requests

from datetime import datetime, timezone

import config as C


# ============================================================
# CRYPTO SIGNAL BOT V5.7
# FIXED 73 SYMBOLS
# OKX USDT SWAP
# DETAILED SIGNAL REJECTION REPORTING
# TELEGRAM SIGNALS ONLY - AUTO TRADING OFF
# ============================================================

VERSION = "V5.7"
EXPECTED_SYMBOLS = 73

OKX_BASE_URL = getattr(
    C, "OKX_BASE_URL", "https://www.okx.com"
).rstrip("/")

OKX_INSTRUMENTS = OKX_BASE_URL + "/api/v5/public/instruments"
OKX_CANDLES = OKX_BASE_URL + "/api/v5/market/candles"

TIMEFRAME = getattr(C, "TIMEFRAME", "15m")
TOP_N = EXPECTED_SYMBOLS

SYMBOLS = list(getattr(C, "OKX_SYMBOLS", []))

SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "Mozilla/5.0 CryptoSignalBot/5.7",
    "Accept": "application/json"
})

OKX_SYMBOL_MAP = {}
CURRENT_SYMBOLS = []

LAST_SIGNAL_IDS = set()
DAILY_SIGNAL_COUNT = 0
CURRENT_DAY = datetime.now(timezone.utc).date()

TELEGRAM_OFFSET = None
SCAN_REQUESTED = threading.Event()
STATE_LOCK = threading.Lock()


# ============================================================
# CONFIG HELPERS
# ============================================================

def cfg(name, default):
    return getattr(C, name, default)


# ============================================================
# LOGGING
# ============================================================

logging.basicConfig(
    level=getattr(
        logging,
        str(cfg("LOG_LEVEL", "INFO")).upper(),
        logging.INFO
    ),
    format="%(asctime)s | %(levelname)s | %(message)s"
)

log = logging.getLogger("CryptoSignalBot")


# ============================================================
# VALIDATION
# ============================================================

if cfg("AUTO_TRADING", False):
    raise RuntimeError("Automatic trading must remain disabled.")

if not cfg("SIGNALS_ONLY", True):
    raise RuntimeError("Signals-only mode must be enabled.")

if cfg("ENABLE_ORDER_EXECUTION", False):
    raise RuntimeError("Order execution must remain disabled.")

if TIMEFRAME != "15m":
    raise RuntimeError("TIMEFRAME must be 15m.")

if len(SYMBOLS) != EXPECTED_SYMBOLS:
    raise RuntimeError(
        f"config.py must contain exactly {EXPECTED_SYMBOLS} "
        f"OKX_SYMBOLS. Found: {len(SYMBOLS)}"
    )

if len(set(SYMBOLS)) != EXPECTED_SYMBOLS:
    raise RuntimeError("Duplicate symbols found in OKX_SYMBOLS.")

if float(cfg("FINAL_TP_R", 25.0)) != 25.0:
    raise RuntimeError("FINAL_TP_R must be 25.")

if int(cfg("TP2_CLOSE_PERCENT", 50)) != 50:
    raise RuntimeError("TP2_CLOSE_PERCENT must be 50.")

if not cfg("TELEGRAM_TOKEN", ""):
    raise RuntimeError("Telegram token missing.")

if not cfg("TELEGRAM_CHAT_ID", ""):
    raise RuntimeError("Telegram chat ID missing.")


# ============================================================
# HTTP
# ============================================================

def http_get(url, params=None):

    attempts = max(
        1,
        int(cfg(
            "RETRY_ATTEMPTS",
            cfg("API_RETRY_ATTEMPTS", 3)
        ))
    )

    retry_delay = float(
        cfg("RETRY_DELAY", cfg("API_RETRY_DELAY", 2))
    )

    for attempt in range(attempts):

        try:
            response = SESSION.get(
                url,
                params=params,
                timeout=cfg("REQUEST_TIMEOUT", 20)
            )

            if response.status_code in (403, 451):
                log.error(
                    "HTTP %s: %s",
                    response.status_code,
                    response.text[:300]
                )
                return None

            if response.status_code == 429:
                log.warning("HTTP 429 rate limit.")

            response.raise_for_status()
            return response.json()

        except requests.exceptions.RequestException as exc:
            log.warning(
                "HTTP attempt %s/%s failed: %s",
                attempt + 1,
                attempts,
                exc
            )

        except ValueError as exc:
            log.error("Invalid JSON: %s", exc)
            return None

        if attempt + 1 < attempts:
            time.sleep(retry_delay)

    return None


def okx_get(url, params=None):

    result = http_get(url, params)

    if not isinstance(result, dict):
        return None

    if str(result.get("code")) != "0":
        log.error(
            "OKX API error %s: %s",
            result.get("code"),
            result.get("msg")
        )
        return None

    return result.get("data", [])


# ============================================================
# OKX CONNECTION
# ============================================================

def test_connection():

    log.info("Testing OKX API...")

    result = okx_get(
        OKX_INSTRUMENTS,
        {"instType": "SWAP"}
    )

    if not isinstance(result, list) or not result:
        log.error("OKX connection FAILED.")
        return False

    log.info("OKX connection PASSED.")
    return True


# ============================================================
# TELEGRAM
# ============================================================

def telegram_api(method, payload=None, timeout=None):

    url = (
        "https://api.telegram.org/bot"
        + cfg("TELEGRAM_TOKEN", "")
        + "/"
        + method
    )

    response = SESSION.post(
        url,
        json=payload or {},
        timeout=timeout or cfg("REQUEST_TIMEOUT", 20)
    )

    response.raise_for_status()

    result = response.json()

    if not result.get("ok"):
        raise RuntimeError(
            result.get("description", "Telegram error")
        )

    return result


def telegram_send(message):

    try:
        telegram_api(
            "sendMessage",
            {
                "chat_id": cfg("TELEGRAM_CHAT_ID", ""),
                "text": message,
                "parse_mode": "HTML",
                "disable_web_page_preview": True
            }
        )

        log.info("Telegram message sent.")
        return True

    except Exception as exc:
        log.error("Telegram send failed: %s", exc)
        return False


# ============================================================
# TELEGRAM COMMANDS
# ============================================================

def telegram_help():

    return (
        f"<b>🤖 CRYPTO SIGNAL BOT {VERSION}</b>\n\n"
        "ربات فعال است.\n\n"
        "<b>دستورات:</b>\n"
        "/start - شروع ربات\n"
        "/help - راهنما\n"
        "/status - وضعیت ربات\n"
        "/scan - اسکن فوری\n\n"
        "<b>Universe:</b> Fixed 73 Symbols\n"
        "<b>Analysis:</b> OKX USDT SWAP\n"
        "<b>Timeframe:</b> 15m\n"
        "<b>Strategy:</b> Breakout + Spike + Pullback + Push Gap\n\n"
        "⚠️ Signals only. Auto Trading OFF."
    )


def telegram_status():

    with STATE_LOCK:
        daily = DAILY_SIGNAL_COUNT
        symbols = len(CURRENT_SYMBOLS)

    return (
        f"<b>🤖 BOT STATUS {VERSION}</b>\n\n"
        "<b>Status:</b> RUNNING\n"
        "<b>Universe:</b> Fixed 73 Symbols\n"
        "<b>Analysis:</b> OKX USDT SWAP\n"
        f"<b>Matched Symbols:</b> {symbols}/73\n"
        "<b>Timeframe:</b> 15m\n"
        f"<b>Daily Signals:</b> {daily}\n"
        f"<b>Minimum Score:</b> {cfg('MIN_SIGNAL_SCORE', 70)}\n"
        "<b>Long:</b> ON\n"
        "<b>Short:</b> ON\n"
        "<b>Auto Trading:</b> OFF"
    )


def handle_telegram_command(message):

    chat_id = str(message.get("chat", {}).get("id", ""))
    command_text = message.get("text", "").strip()

    if not command_text:
        return

    if chat_id != str(cfg("TELEGRAM_CHAT_ID", "")):
        return

    command = command_text.split()[0].split("@")[0].lower()

    if command in ("/start", "/help"):
        telegram_send(telegram_help())

    elif command == "/status":
        telegram_send(telegram_status())

    elif command == "/scan":

        if SCAN_REQUESTED.is_set():
            telegram_send("درخواست اسکن قبلاً ثبت شده است.")
        else:
            SCAN_REQUESTED.set()
            telegram_send("✅ اسکن فوری ثبت شد.")

    else:
        telegram_send("دستور نامعتبر است. /help")


# ============================================================
# TELEGRAM POLLING
# ============================================================

def telegram_polling_loop():

    global TELEGRAM_OFFSET

    try:
        me = telegram_api("getMe")

        username = me.get("result", {}).get(
            "username", "unknown"
        )

        log.info("Telegram connected: @%s", username)

        telegram_api(
            "deleteWebhook",
            {"drop_pending_updates": False}
        )

    except Exception as exc:
        log.error("Telegram initialization failed: %s", exc)
        return

    while True:

        try:
            poll_timeout = int(
                cfg("TELEGRAM_LONG_POLL_SECONDS", 20)
            )

            params = {
                "timeout": poll_timeout,
                "allowed_updates": json.dumps(["message"])
            }

            if TELEGRAM_OFFSET is not None:
                params["offset"] = TELEGRAM_OFFSET

            response = SESSION.get(
                "https://api.telegram.org/bot"
                + cfg("TELEGRAM_TOKEN", "")
                + "/getUpdates",
                params=params,
                timeout=poll_timeout + 10
            )

            response.raise_for_status()
            result = response.json()

            if not result.get("ok"):
                time.sleep(5)
                continue

            for update in result.get("result", []):

                TELEGRAM_OFFSET = update["update_id"] + 1

                message = update.get("message")

                if message:
                    try:
                        handle_telegram_command(message)
                    except Exception:
                        log.exception("Telegram command error")

        except Exception as exc:
            log.error("Telegram polling error: %s", exc)
            time.sleep(5)


# ============================================================
# STATE
# ============================================================

def save_state():

    with STATE_LOCK:
        data = {
            "signal_ids": list(LAST_SIGNAL_IDS)[
                -int(cfg("MAX_SAVED_SIGNAL_IDS", 1000)):
            ],
            "daily_signal_count": DAILY_SIGNAL_COUNT,
            "current_day": CURRENT_DAY.isoformat()
        }

    try:
        state_file = cfg("STATE_FILE", "bot_state.json")
        temp = state_file + ".tmp"

        with open(temp, "w", encoding="utf-8") as file:
            json.dump(data, file)

        os.replace(temp, state_file)

    except Exception as exc:
        log.error("State save error: %s", exc)


def load_state():

    global LAST_SIGNAL_IDS
    global DAILY_SIGNAL_COUNT
    global CURRENT_DAY

    state_file = cfg("STATE_FILE", "bot_state.json")

    if not os.path.exists(state_file):
        return

    try:
        with open(state_file, "r", encoding="utf-8") as file:
            data = json.load(file)

        LAST_SIGNAL_IDS = set(data.get("signal_ids", []))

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

        limit = int(cfg("MAX_SAVED_SIGNAL_IDS", 1000))

        LAST_SIGNAL_IDS = set(
            list(LAST_SIGNAL_IDS)[-limit:]
        )

        log.info("State loaded.")

    except Exception as exc:
        log.error("State load error: %s", exc)


def reset_daily_counter():

    global CURRENT_DAY
    global DAILY_SIGNAL_COUNT

    today = datetime.now(timezone.utc).date()

    with STATE_LOCK:
        if today != CURRENT_DAY:
            CURRENT_DAY = today
            DAILY_SIGNAL_COUNT = 0
            changed = True
        else:
            changed = False

    if changed:
        save_state()


# ============================================================
# SYMBOL NORMALIZATION
# ============================================================

def normalize_symbol(symbol):

    symbol = str(symbol).strip().upper()

    if symbol.endswith("-USDT-SWAP"):
        return symbol.replace("-USDT-SWAP", "USDT")

    if symbol.endswith("-USDT"):
        return symbol.replace("-USDT", "USDT")

    return symbol


# ============================================================
# FIXED 73 SYMBOLS -> OKX CONTRACT MAPPING
# ============================================================

def get_okx_symbol_map():

    log.info("Loading OKX USDT perpetual contracts...")

    instruments = okx_get(
        OKX_INSTRUMENTS,
        {"instType": "SWAP"}
    )

    if not isinstance(instruments, list):
        log.error("OKX instruments unavailable.")
        return None

    available = {}

    for item in instruments:

        try:
            inst_id = str(item.get("instId", "")).upper()

            if not inst_id.endswith("-USDT-SWAP"):
                continue

            if item.get("state") != "live":
                continue

            parts = inst_id.split("-")

            if len(parts) != 3:
                continue

            base = parts[0]

            if not base:
                continue

            symbol = base + "USDT"

            available[symbol] = inst_id
            available[inst_id] = inst_id

        except Exception:
            continue

    mapping = {}

    for symbol in SYMBOLS:

        normalized = normalize_symbol(symbol)

        inst_id = available.get(normalized)

        if not inst_id:
            inst_id = available.get(
                str(symbol).strip().upper()
            )

        if inst_id:
            mapping[symbol] = inst_id

    unmatched = [
        symbol for symbol in SYMBOLS
        if symbol not in mapping
    ]

    log.info(
        "OKX matched symbols: %s/%s",
        len(mapping),
        EXPECTED_SYMBOLS
    )

    if unmatched:
        log.warning(
            "Unmatched symbols (%s): %s",
            len(unmatched),
            ", ".join(unmatched)
        )

    return mapping


def get_universe(force_refresh=False):

    global CURRENT_SYMBOLS
    global OKX_SYMBOL_MAP

    if CURRENT_SYMBOLS and not force_refresh:
        return CURRENT_SYMBOLS

    mapping = get_okx_symbol_map()

    if not mapping:
        log.error("OKX mapping failed.")
        return CURRENT_SYMBOLS

    matched = [
        symbol for symbol in SYMBOLS
        if symbol in mapping
    ]

    if not matched:
        log.error("No matching OKX contracts.")
        return CURRENT_SYMBOLS

    OKX_SYMBOL_MAP = mapping
    CURRENT_SYMBOLS = matched

    log.info(
        "Universe ready: %s/%s symbols.",
        len(CURRENT_SYMBOLS),
        EXPECTED_SYMBOLS
    )

    log.info(
        "Matched symbols: %s",
        ", ".join(CURRENT_SYMBOLS)
    )

    return CURRENT_SYMBOLS


# ============================================================
# OKX CANDLE DATA
# ============================================================

def get_klines(symbol):

    inst_id = OKX_SYMBOL_MAP.get(symbol)

    if not inst_id:
        return None

    params = {
        "instId": inst_id,
        "bar": TIMEFRAME,
        "limit": str(cfg("KLINES_LIMIT", 200))
    }

    data = okx_get(OKX_CANDLES, params)

    if not isinstance(data, list):
        return None

    candles = []
    now_ms = int(time.time() * 1000)

    timeframe_seconds = int(
        cfg("TIMEFRAME_SECONDS", 900)
    )

    for row in data:

        try:
            if len(row) < 9:
                continue

            open_time = int(row[0])
            close_time = (
                open_time + timeframe_seconds * 1000
            )

            if str(row[8]) != "1":
                continue

            if close_time > now_ms:
                continue

            candles.append({
                "time": open_time,
                "open": float(row[1]),
                "high": float(row[2]),
                "low": float(row[3]),
                "close": float(row[4]),
                "volume": float(row[5]),
                "quote_volume": float(row[7]),
                "close_time": close_time
            })

        except (ValueError, TypeError, IndexError):
            continue

    candles.sort(key=lambda x: x["time"])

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
        period = int(cfg("RSI_PERIOD", 14))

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
    return sum(values) / len(values) if values else 0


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
# BREAKOUT
# ============================================================

def detect_breakout(candles):

    if not cfg("ENABLE_BREAKOUT", True):
        return None

    latest_index = len(candles) - 1
    lookback = int(cfg("BREAKOUT_LOOKBACK", 20))

    if latest_index < lookback + 10:
        return None

    if cfg("ENABLE_PULLBACK", True):
        minimum = int(cfg("PULLBACK_MIN_CANDLES", 1))
        maximum = int(cfg("PULLBACK_MAX_CANDLES", 4))

        earliest = latest_index - maximum - 1
        latest = latest_index - minimum - 1

    else:
        earliest = latest_index
        latest = latest_index

    earliest = max(earliest, lookback)
    latest = min(latest, latest_index)

    for index in range(latest, earliest - 1, -1):

        current = candles[index]
        previous = candles[index - lookback:index]

        resistance = max(x["high"] for x in previous)
        support = min(x["low"] for x in previous)

        if cfg("BREAKOUT_REQUIRE_CLOSE", True):
            long_breakout = current["close"] > resistance
            short_breakout = current["close"] < support
        else:
            long_breakout = current["high"] > resistance
            short_breakout = current["low"] < support

        if long_breakout and cfg("ENABLE_LONG", True):
            return {
                "side": "LONG",
                "level": resistance,
                "index": index
            }

        if short_breakout and cfg("ENABLE_SHORT", True):
            return {
                "side": "SHORT",
                "level": support,
                "index": index
            }

    return None


# ============================================================
# SPIKE
# ============================================================

def detect_spike(candles, index):

    if not cfg("ENABLE_SPIKE", True):
        return True

    if index < 25:
        return False

    current = candles[index]
    previous = candles[index - 20:index]

    avg_volume = average([
        x["quote_volume"] for x in previous
    ])

    avg_range = average([
        candle_range(x) for x in previous
    ])

    volume_ok = (
        avg_volume > 0
        and current["quote_volume"]
        >= avg_volume * float(
            cfg("VOLUME_SPIKE_MULTIPLIER", 1.5)
        )
    )

    range_ok = (
        candle_range(current)
        >= avg_range * float(
            cfg("RANGE_SPIKE_MULTIPLIER", 1.2)
        )
    )

    if cfg("SPIKE_REQUIRE_BOTH", True):
        return volume_ok and range_ok

    return volume_ok or range_ok


# ============================================================
# PULLBACK
# ============================================================

def detect_pullback(candles, breakout):

    if not cfg("ENABLE_PULLBACK", True):
        return True

    side = breakout["side"]
    level = breakout["level"]
    breakout_index = breakout["index"]

    latest_index = len(candles) - 1
    distance = latest_index - breakout_index

    minimum = int(cfg("PULLBACK_MIN_CANDLES", 1))
    maximum = int(cfg("PULLBACK_MAX_CANDLES", 4))

    if distance < minimum or distance > maximum:
        return False

    tolerance = float(cfg("PULLBACK_TOLERANCE", 0.003))

    for i in range(breakout_index + 1, latest_index):

        candle = candles[i]

        if side == "LONG":
            touched = (
                candle["low"] <= level * (1 + tolerance)
            )
            held = (
                candle["close"] >= level * (1 - tolerance)
            )

        else:
            touched = (
                candle["high"] >= level * (1 - tolerance)
            )
            held = (
                candle["close"] <= level * (1 + tolerance)
            )

        if touched and held:
            return True

    return False


# ============================================================
# PUSH GAP
# ============================================================

def detect_push_gap(candles, side, index):

    if not cfg("ENABLE_PUSH_GAP", True):
        return True

    if index < 2:
        return False

    first = candles[index - 2]
    middle = candles[index - 1]
    current = candles[index]

    minimum_gap = (
        candle_range(current)
        * float(
            cfg("PUSH_GAP_MIN_RANGE_MULTIPLIER", 0.10)
        )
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

    fast = ema(closes, int(cfg("EMA_FAST", 20)))
    slow = ema(closes, int(cfg("EMA_SLOW", 50)))
    rsi = calculate_rsi(closes)

    side = breakout["side"]
    score = 0

    score += 20
    score += 15 if spike_ok else 0
    score += 20 if pullback_ok else 0
    score += 20 if push_gap_ok else 0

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

    if previous:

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

        stop = stop_structure * (
            1 - float(cfg("STOP_BUFFER", 0.005))
        )

        risk = entry - stop

    else:

        stop_structure = max(
            x["high"] for x in structure
        )

        stop = stop_structure * (
            1 + float(cfg("STOP_BUFFER", 0.005))
        )

        risk = stop - entry

    if risk <= 0:
        return None

    if risk / entry > 0.10:
        return None

    tp1_r = float(cfg("TP1_R", 1.0))
    tp2_r = float(cfg("TP2_R", 2.0))
    final_r = float(cfg("FINAL_TP_R", 25.0))

    if side == "LONG":
        tp1 = entry + risk * tp1_r
        tp2 = entry + risk * tp2_r
        final_tp = entry + risk * final_r

    else:
        tp1 = entry - risk * tp1_r
        tp2 = entry - risk * tp2_r
        final_tp = entry - risk * final_r

    capital = float(cfg("CAPITAL", 20))
    risk_percent = float(cfg("RISK_PERCENT", 1))

    risk_amount = capital * risk_percent / 100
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
    inst_id,
    side,
    score,
    targets,
    rsi
):

    direction = (
        "🟢 LONG" if side == "LONG" else "🔴 SHORT"
    )

    message = f"""
<b>🚀 CRYPTO SIGNAL BOT {VERSION}</b>

<b>Symbol:</b> {html.escape(symbol)}
<b>OKX Contract:</b> {html.escape(inst_id)}

<b>Direction:</b> {direction}
<b>Timeframe:</b> 15m

━━━━━━━━━━━━━━━━━━

<b>⭐ Smart Score:</b> {score}/100

<b>Entry:</b> {targets["entry"]:.10g}
<b>Stop Loss:</b> {targets["stop"]:.10g}

━━━━━━━━━━━━━━━━━━

<b>🎯 TAKE PROFITS</b>

TP1: {targets["tp1"]:.10g} ({cfg("TP1_R", 1.0)}R)
TP2: {targets["tp2"]:.10g} ({cfg("TP2_R", 2.0)}R)
FINAL TP: {targets["final_tp"]:.10g} (25R)

━━━━━━━━━━━━━━━━━━

<b>📊 MANAGEMENT PLAN</b>

At TP2:
• Close 50% of position.
• Move remaining SL to breakeven.

<b>RSI:</b> {rsi:.2f}

<b>Estimated Risk:</b>
{targets["risk_amount"]:.4g} USDT

<b>Estimated Position Size:</b>
{targets["position_size"]:.8g} base units

━━━━━━━━━━━━━━━━━━

<b>Strategy:</b>
Breakout + Spike + Pullback + Push Gap

<b>Universe:</b> Fixed 73 Symbols
<b>Analysis:</b> OKX USDT SWAP

⚠️ Signals only. No automatic trading.
"""

    return message.strip()


# ============================================================
# REJECTION REPORTING
# ============================================================

REJECTION_LABELS = {
    "CANDLE_DATA_FAILED": "Candle data unavailable",
    "NO_BREAKOUT": "No valid breakout",
    "SPIKE_FAILED": "Spike confirmation failed",
    "PULLBACK_FAILED": "Pullback confirmation failed",
    "PUSH_GAP_FAILED": "Push Gap confirmation failed",
    "SCORE_BELOW_MINIMUM": "Score below minimum",
    "INVALID_TARGETS": "Invalid Stop Loss / Targets",
    "DUPLICATE_SIGNAL": "Duplicate signal"
}


def reject_symbol(symbol, reason, detail=""):

    label = REJECTION_LABELS.get(reason, reason)

    if detail:
        log.info(
            "REJECTED: %s | %s | %s",
            symbol,
            label,
            detail
        )
    else:
        log.info(
            "REJECTED: %s | %s",
            symbol,
            label
        )

    return None, reason


# ============================================================
# ANALYSIS
# Returns: (signal, rejection_reason)
# ============================================================

def analyze_symbol(symbol):

    candles = get_klines(symbol)

    if not candles:
        return reject_symbol(
            symbol,
            "CANDLE_DATA_FAILED",
            "No valid closed candles or API data unavailable"
        )

    breakout = detect_breakout(candles)

    if not breakout:
        return reject_symbol(
            symbol,
            "NO_BREAKOUT",
            "No valid LONG or SHORT breakout found"
        )

    index = len(candles) - 1
    side = breakout["side"]

    spike_ok = detect_spike(candles, index)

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
        return reject_symbol(
            symbol,
            "SPIKE_FAILED",
            f"Direction={side}"
        )

    if not pullback_ok:
        return reject_symbol(
            symbol,
            "PULLBACK_FAILED",
            f"Direction={side}"
        )

    if not push_gap_ok:
        return reject_symbol(
            symbol,
            "PUSH_GAP_FAILED",
            f"Direction={side}"
        )

    score, rsi, fast, slow = calculate_signal_score(
        candles,
        breakout,
        spike_ok,
        pullback_ok,
        push_gap_ok
    )

    minimum_score = int(cfg("MIN_SIGNAL_SCORE", 70))

    if score < minimum_score:
        return reject_symbol(
            symbol,
            "SCORE_BELOW_MINIMUM",
            f"Score={score}/{minimum_score} | "
            f"RSI={rsi if rsi is not None else 'N/A'}"
        )

    targets = calculate_targets(candles, side)

    if not targets:
        return reject_symbol(
            symbol,
            "INVALID_TARGETS",
            "Risk <= 0 or risk exceeds 10% of entry"
        )

    signal_id = make_signal_id(
        symbol,
        side,
        candles[-1]["time"]
    )

    with STATE_LOCK:
        duplicate = signal_id in LAST_SIGNAL_IDS

    if duplicate:
        return reject_symbol(
            symbol,
            "DUPLICATE_SIGNAL",
            f"Already processed: {signal_id}"
        )

    signal = {
        "symbol": symbol,
        "side": side,
        "score": score,
        "rsi": rsi,
        "targets": targets,
        "signal_id": signal_id,
        "candle_time": candles[-1]["time"]
    }

    return signal, None


# ============================================================
# PROCESS SIGNAL
# ============================================================

def process_signal(signal):

    global DAILY_SIGNAL_COUNT

    if not signal:
        return False

    reset_daily_counter()

    with STATE_LOCK:

        if DAILY_SIGNAL_COUNT >= int(
            cfg("MAX_SIGNALS_PER_DAY", 10)
        ):
            return False

        if signal["signal_id"] in LAST_SIGNAL_IDS:
            return False

    inst_id = OKX_SYMBOL_MAP.get(signal["symbol"])

    if not inst_id:
        return False

    message = format_signal(
        signal["symbol"],
        inst_id,
        signal["side"],
        signal["score"],
        signal["targets"],
        signal["rsi"]
    )

    if not telegram_send(message):
        return False

    with STATE_LOCK:

        LAST_SIGNAL_IDS.add(signal["signal_id"])

        limit = int(cfg("MAX_SAVED_SIGNAL_IDS", 1000))

        while len(LAST_SIGNAL_IDS) > limit:
            LAST_SIGNAL_IDS.pop()

        DAILY_SIGNAL_COUNT += 1

    save_state()

    log.info(
        "SIGNAL SENT: %s | %s | SCORE %s | OKX %s",
        signal["symbol"],
        signal["side"],
        signal["score"],
        inst_id
    )

    return True


# ============================================================
# SCAN REPORT
# ============================================================

def print_scan_report(stats, total, scanned, sent):

    log.info("")
    log.info("=" * 60)
    log.info("CRYPTO SIGNAL BOT %s - SCAN REPORT", VERSION)
    log.info("=" * 60)

    log.info("Total Symbols: %s", total)
    log.info("Analyzed Symbols: %s", scanned)
    log.info("Signals Sent: %s", sent)

    rejected_total = sum(stats.values())

    log.info("Rejected Symbols: %s", rejected_total)
    log.info("-" * 60)
    log.info("REJECTION BREAKDOWN:")

    for reason, label in REJECTION_LABELS.items():

        count = stats.get(reason, 0)

        log.info(
            "%-35s : %s",
            label,
            count
        )

    log.info("-" * 60)

    if scanned < total:
        log.warning(
            "Scan incomplete: %s symbols were not analyzed.",
            total - scanned
        )

    log.info("Scan report completed.")
    log.info("=" * 60)
    log.info("")


# ============================================================
# SCANNER
# ============================================================

def scan_market():

    symbols = get_universe()

    if not symbols:
        log.warning("Universe unavailable. Scan skipped.")
        return

    log.info(
        "Starting OKX scan: %s matched symbols | 15m",
        len(symbols)
    )

    stats = {
        reason: 0
        for reason in REJECTION_LABELS
    }

    found = 0
    scanned = 0
    total = len(symbols)

    for index, symbol in enumerate(symbols, start=1):

        try:
            reset_daily_counter()

            with STATE_LOCK:
                daily_limit_reached = (
                    DAILY_SIGNAL_COUNT >= int(
                        cfg("MAX_SIGNALS_PER_DAY", 10)
                    )
                )

            if daily_limit_reached:
                log.warning(
                    "Daily signal limit reached. Remaining scan stopped."
                )
                break

            signal, rejection_reason = analyze_symbol(symbol)
            scanned += 1

            if rejection_reason:
                stats[rejection_reason] += 1

            elif signal:

                if process_signal(signal):
                    found += 1
                else:
                    log.warning(
                        "SIGNAL NOT SENT: %s | %s | "
                        "Daily limit, Telegram failure or processing issue",
                        symbol,
                        signal["side"]
                    )

        except Exception as exc:
            scanned += 1
            log.exception(
                "Symbol scan error %s: %s",
                symbol,
                exc
            )

        if index % 20 == 0:
            log.info(
                "Scan progress: %s/%s",
                index,
                total
            )

        delay = float(cfg("SCAN_SYMBOL_DELAY", 0.15))

        if delay > 0:
            time.sleep(delay)

    print_scan_report(
        stats=stats,
        total=total,
        scanned=scanned,
        sent=found
    )


# ============================================================
# STARTUP
# ============================================================

def startup():

    log.info("Starting Crypto Signal Bot %s", VERSION)

    log.info("Universe: FIXED 73 SYMBOLS")
    log.info("Universe source: config.py")
    log.info("Analysis exchange: OKX")
    log.info("Market: USDT Linear SWAP")
    log.info("Timeframe: 15m")

    log.info(
        "Strategy: Breakout + Spike + Pullback + Push Gap"
    )

    log.info(
        "Minimum Score: %s",
        cfg("MIN_SIGNAL_SCORE", 70)
    )

    log.info("Long: %s", cfg("ENABLE_LONG", True))
    log.info("Short: %s", cfg("ENABLE_SHORT", True))
    log.info("Automatic Trading: OFF")

    log.info("Detailed rejection reporting: ON")

    load_state()

    if not test_connection():

        telegram_send(
            "⚠️ <b>OKX API connection failed</b>\n\n"
            "اتصال به OKX برقرار نشد.\n"
            "جزئیات خطا در Console ثبت شده است."
        )

        return False

    symbols = get_universe(force_refresh=True)

    if not symbols:

        telegram_send(
            "⚠️ <b>Universe unavailable</b>\n"
            "تطبیق نمادها با قراردادهای OKX ناموفق بود."
        )

        return False

    telegram_send(
        f"<b>🤖 Crypto Signal Bot {VERSION} Started</b>\n\n"
        f"Universe: Fixed 73 Symbols\n"
        f"OKX Matched: {len(symbols)}/73\n"
        f"Analysis: OKX USDT SWAP\n"
        f"Timeframe: 15m\n"
        f"Minimum Score: {cfg('MIN_SIGNAL_SCORE', 70)}\n"
        f"Strategy: Breakout + Spike + Pullback + Push Gap\n"
        f"Rejection Reports: ON\n"
        f"Telegram Commands: ON\n"
        f"Auto Trading: OFF"
    )

    return True


# ============================================================
# MAIN
# ============================================================

def main():

    log.info("Launching Telegram receiver...")

    polling_thread = threading.Thread(
        target=telegram_polling_loop,
        daemon=True,
        name="TelegramPolling"
    )

    polling_thread.start()

    if not startup():
        log.error("Startup failed. Scanner will not start.")
        return

    while True:

        try:
            reset_daily_counter()

            scan_market()

            interval = int(
                cfg("SCAN_INTERVAL_SECONDS", 180)
            )

            log.info(
                "Next scan in %s seconds.",
                interval
            )

            requested = SCAN_REQUESTED.wait(interval)

            if requested:
                SCAN_REQUESTED.clear()
                log.info("Manual scan requested.")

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
