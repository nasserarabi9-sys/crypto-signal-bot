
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
# CRYPTO SIGNAL BOT V5.3
# BINANCE TOP 130 -> OKX USDT SWAP ANALYSIS
# SIGNALS ONLY - AUTO TRADING OFF
# ============================================================

VERSION = "V5.3"

BINANCE_BASE_URL = getattr(
    C, "BINANCE_BASE_URL", "https://fapi.binance.com"
).rstrip("/")

OKX_BASE_URL = getattr(
    C, "OKX_BASE_URL", "https://www.okx.com"
).rstrip("/")

BINANCE_EXCHANGE_INFO = BINANCE_BASE_URL + "/fapi/v1/exchangeInfo"
BINANCE_TICKERS = BINANCE_BASE_URL + "/fapi/v1/ticker/24hr"
BINANCE_PING = BINANCE_BASE_URL + "/fapi/v1/ping"

OKX_INSTRUMENTS = OKX_BASE_URL + "/api/v5/public/instruments"
OKX_TICKERS = OKX_BASE_URL + "/api/v5/market/tickers"
OKX_CANDLES = OKX_BASE_URL + "/api/v5/market/candles"

TIMEFRAME = "15m"
TOP_N = 130

SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "Mozilla/5.0 CryptoSignalBot/5.3",
    "Accept": "application/json"
})

CURRENT_SYMBOLS = []
OKX_SYMBOL_MAP = {}

LAST_UNIVERSE_REFRESH = 0
LAST_SIGNAL_IDS = set()

DAILY_SIGNAL_COUNT = 0
CURRENT_DAY = datetime.now(timezone.utc).date()

TELEGRAM_OFFSET = None
SCAN_REQUESTED = threading.Event()
STATE_LOCK = threading.Lock()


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
    raise RuntimeError("TIMEFRAME in config.py must be 15m.")

if C.TOP_N != 130:
    raise RuntimeError("TOP_N in config.py must be 130.")

if C.FINAL_TP_R != 25.0:
    raise RuntimeError("Final TP must be 25R.")

if C.TP2_CLOSE_PERCENT != 50:
    raise RuntimeError("TP2 close must be 50%.")

if not C.TELEGRAM_TOKEN or not C.TELEGRAM_CHAT_ID:
    raise RuntimeError("Telegram credentials missing.")


# ============================================================
# HTTP
# ============================================================

def http_get(url, params=None):

    attempts = max(1, int(C.RETRY_ATTEMPTS))

    for attempt in range(attempts):

        try:
            response = SESSION.get(
                url,
                params=params,
                timeout=C.REQUEST_TIMEOUT
            )

            if response.status_code in (403, 451):
                log.error(
                    "HTTP %s | %s | %s",
                    response.status_code,
                    response.url,
                    response.text[:500]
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
            time.sleep(C.RETRY_DELAY_SECONDS)

    return None


def binance_get(url, params=None):

    result = http_get(url, params)

    if isinstance(result, dict) and "code" in result:
        log.error(
            "Binance API error %s: %s",
            result.get("code"),
            result.get("msg")
        )
        return None

    return result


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
# CONNECTION TESTS
# ============================================================

def test_connections():

    log.info("Testing Binance ranking API...")

    binance = binance_get(BINANCE_PING)

    if binance is None:
        log.error("Binance connection FAILED.")
        return False

    log.info("Binance connection PASSED.")

    log.info("Testing OKX market API...")

    okx = okx_get(
        OKX_INSTRUMENTS,
        {"instType": "SWAP"}
    )

    if not isinstance(okx, list) or not okx:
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
        + C.TELEGRAM_TOKEN
        + "/"
        + method
    )

    response = SESSION.post(
        url,
        json=payload or {},
        timeout=timeout or C.REQUEST_TIMEOUT
    )

    response.raise_for_status()

    result = response.json()

    if not result.get("ok"):
        raise RuntimeError(result.get("description", "Telegram error"))

    return result


def telegram_send(message):

    try:
        telegram_api(
            "sendMessage",
            {
                "chat_id": C.TELEGRAM_CHAT_ID,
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
        "<b>Ranking:</b> Binance Futures TOP 130\n"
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
        f"<b>Status:</b> RUNNING\n"
        f"<b>Ranking:</b> Binance TOP 130\n"
        f"<b>Analysis:</b> OKX USDT SWAP\n"
        f"<b>Matched Symbols:</b> {symbols}/130\n"
        f"<b>Timeframe:</b> 15m\n"
        f"<b>Daily Signals:</b> {daily}\n"
        f"<b>Minimum Score:</b> {C.MIN_SIGNAL_SCORE}\n"
        f"<b>Long:</b> ON\n"
        f"<b>Short:</b> ON\n"
        f"<b>Auto Trading:</b> OFF"
    )


def handle_telegram_command(message):

    chat_id = str(message.get("chat", {}).get("id", ""))
    command_text = message.get("text", "").strip()

    if not command_text:
        return

    if chat_id != str(C.TELEGRAM_CHAT_ID):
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

        username = me.get("result", {}).get("username", "unknown")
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
            params = {
                "timeout": C.TELEGRAM_POLL_TIMEOUT,
                "allowed_updates": json.dumps(["message"])
            }

            if TELEGRAM_OFFSET is not None:
                params["offset"] = TELEGRAM_OFFSET

            response = SESSION.get(
                "https://api.telegram.org/bot"
                + C.TELEGRAM_TOKEN
                + "/getUpdates",
                params=params,
                timeout=C.TELEGRAM_POLL_TIMEOUT + 10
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
                -C.MAX_SAVED_SIGNAL_IDS:
            ],
            "daily_signal_count": DAILY_SIGNAL_COUNT,
            "current_day": CURRENT_DAY.isoformat()
        }

    try:
        temp = C.STATE_FILE + ".tmp"

        with open(temp, "w", encoding="utf-8") as file:
            json.dump(data, file)

        os.replace(temp, C.STATE_FILE)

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

        LAST_SIGNAL_IDS = set(
            list(LAST_SIGNAL_IDS)[-C.MAX_SAVED_SIGNAL_IDS:]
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
# BINANCE TOP 130
# ============================================================

def get_binance_top_130():

    log.info("Getting Binance TOP 130...")

    info = binance_get(BINANCE_EXCHANGE_INFO)

    if not isinstance(info, dict):
        log.error("Binance exchangeInfo unavailable.")
        return None

    eligible = set()

    for item in info.get("symbols", []):

        try:
            if (
                item.get("status") == "TRADING"
                and item.get("contractType") == "PERPETUAL"
                and item.get("quoteAsset") == "USDT"
                and item.get("marginAsset") == "USDT"
            ):
                eligible.add(item["symbol"])

        except Exception:
            continue

    if not eligible:
        log.error("No eligible Binance contracts.")
        return None

    tickers = binance_get(BINANCE_TICKERS)

    if not isinstance(tickers, list):
        log.error("Binance ticker data unavailable.")
        return None

    ranked = []

    for item in tickers:

        try:
            symbol = item.get("symbol")

            if symbol not in eligible:
                continue

            volume = float(item.get("quoteVolume", 0))

            if volume > 0:
                ranked.append((volume, symbol))

        except (ValueError, TypeError):
            continue

    ranked.sort(key=lambda x: (-x[0], x[1]))

    selected = [
        symbol for volume, symbol in ranked[:TOP_N]
    ]

    if not selected:
        log.error("Binance TOP 130 empty.")
        return None

    log.info("Binance TOP %s selected.", len(selected))
    log.info("Top 10: %s", ", ".join(selected[:10]))

    return selected


# ============================================================
# OKX CONTRACT MAPPING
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

    mapping = {}

    for item in instruments:

        try:
            if item.get("state") != "live":
                continue

            if item.get("settleCcy") != "USDT":
                continue

            if item.get("ctType") != "linear":
                continue

            base = item.get("baseCcy")
            inst_id = item.get("instId")

            if not base or not inst_id:
                continue

            # Exact base-asset matching only.
            # No synthetic or guessed contract mappings.
            binance_symbol = base + "USDT"

            if binance_symbol in mapping:
                continue

            mapping[binance_symbol] = inst_id

        except Exception:
            continue

    log.info("OKX matching contracts: %s", len(mapping))

    return mapping


# ============================================================
# DYNAMIC UNIVERSE
# ============================================================

def get_universe(force_refresh=False):

    global CURRENT_SYMBOLS
    global OKX_SYMBOL_MAP
    global LAST_UNIVERSE_REFRESH

    now = time.time()

    if (
        CURRENT_SYMBOLS
        and not force_refresh
        and now - LAST_UNIVERSE_REFRESH
        < C.UNIVERSE_REFRESH_SECONDS
    ):
        return CURRENT_SYMBOLS

    binance_symbols = get_binance_top_130()

    if not binance_symbols:
        log.error("Binance ranking failed; previous list preserved.")
        return CURRENT_SYMBOLS

    okx_map = get_okx_symbol_map()

    if not okx_map:
        log.error("OKX mapping failed; previous list preserved.")
        return CURRENT_SYMBOLS

    matched = []

    for symbol in binance_symbols:

        inst_id = okx_map.get(symbol)

        if inst_id:
            matched.append(symbol)

    if not matched:
        log.error("No matching Binance/OKX contracts.")
        return CURRENT_SYMBOLS

    CURRENT_SYMBOLS = matched
    OKX_SYMBOL_MAP = okx_map
    LAST_UNIVERSE_REFRESH = now

    log.info(
        "Universe ready: %s matched contracts from Binance TOP 130.",
        len(CURRENT_SYMBOLS)
    )

    log.info(
        "First matched symbols: %s",
        ", ".join(CURRENT_SYMBOLS[:10])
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
        "bar": "15m",
        "limit": str(C.KLINES_LIMIT)
    }

    data = okx_get(OKX_CANDLES, params)

    if not isinstance(data, list):
        return None

    candles = []
    now_ms = int(time.time() * 1000)

    for row in data:

        try:
            if len(row) < 9:
                continue

            open_time = int(row[0])
            close_time = open_time + 15 * 60 * 1000

            # OKX confirm=1 means completed candle.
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
# BREAKOUT
# ============================================================

def detect_breakout(candles):

    if not C.ENABLE_BREAKOUT:
        return None

    latest_index = len(candles) - 1

    if latest_index < C.BREAKOUT_LOOKBACK + 10:
        return None

    if C.ENABLE_PULLBACK:

        earliest = (
            latest_index - C.PULLBACK_MAX_CANDLES - 1
        )

        latest = (
            latest_index - C.PULLBACK_MIN_CANDLES - 1
        )

    else:
        earliest = latest_index
        latest = latest_index

    earliest = max(earliest, C.BREAKOUT_LOOKBACK)

    for index in range(latest, earliest - 1, -1):

        current = candles[index]

        previous = candles[
            index - C.BREAKOUT_LOOKBACK:index
        ]

        resistance = max(x["high"] for x in previous)
        support = min(x["low"] for x in previous)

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
# SPIKE
# ============================================================

def detect_spike(candles, index):

    if not C.ENABLE_SPIKE:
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
# PULLBACK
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

    if side == "LONG":

        if current["low"] > min(x["low"] for x in previous):
            score += 5

    else:

        if current["high"] < max(x["high"] for x in previous):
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

        stop_structure = min(x["low"] for x in structure)

        stop = stop_structure * (1 - C.STOP_BUFFER)

        risk = entry - stop

    else:

        stop_structure = max(x["high"] for x in structure)

        stop = stop_structure * (1 + C.STOP_BUFFER)

        risk = stop - entry

    if risk <= 0:
        return None

    if risk / entry > 0.10:
        return None

    if side == "LONG":

        tp1 = entry + risk * C.TP1_R
        tp2 = entry + risk * C.TP2_R
        final_tp = entry + risk * 25.0

    else:

        tp1 = entry - risk * C.TP1_R
        tp2 = entry - risk * C.TP2_R
        final_tp = entry - risk * 25.0

    risk_amount = C.CAPITAL * C.RISK_PERCENT / 100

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

def format_signal(symbol, inst_id, side, score, targets, rsi):

    direction = "🟢 LONG" if side == "LONG" else "🔴 SHORT"

    message = f"""
<b>🚀 CRYPTO SIGNAL BOT {VERSION}</b>

<b>Ranking Source:</b> Binance Futures TOP 130
<b>Analysis Exchange:</b> OKX
<b>OKX Contract:</b> {html.escape(inst_id)}
<b>Binance Symbol:</b> {html.escape(symbol)}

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

<b>Ranking:</b> Binance Dynamic TOP 130
<b>Market Analysis:</b> OKX USDT SWAP

⚠️ Signals only. No automatic trading.
"""

    return message.strip()


# ============================================================
# ANALYSIS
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

    spike_ok = detect_spike(candles, index)

    pullback_ok = detect_pullback(
        candles, breakout
    )

    push_gap_ok = detect_push_gap(
        candles, side, index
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

    targets = calculate_targets(candles, side)

    if not targets:
        return None

    signal_id = make_signal_id(
        symbol,
        side,
        candles[-1]["time"]
    )

    with STATE_LOCK:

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
# PROCESS SIGNAL
# ============================================================

def process_signal(signal):

    global DAILY_SIGNAL_COUNT

    if not signal:
        return False

    reset_daily_counter()

    with STATE_LOCK:

        if DAILY_SIGNAL_COUNT >= C.MAX_SIGNALS_PER_DAY:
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

        while len(LAST_SIGNAL_IDS) > C.MAX_SAVED_SIGNAL_IDS:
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

    found = 0

    for index, symbol in enumerate(symbols, start=1):

        try:

            reset_daily_counter()

            with STATE_LOCK:

                if DAILY_SIGNAL_COUNT >= C.MAX_SIGNALS_PER_DAY:
                    break

            signal = analyze_symbol(symbol)

            if signal and process_signal(signal):
                found += 1

        except Exception as exc:

            log.exception(
                "Symbol scan error %s: %s",
                symbol,
                exc
            )

        if index % 20 == 0:

            log.info(
                "Scan progress: %s/%s",
                index,
                len(symbols)
            )

        if C.SCAN_DELAY_SECONDS > 0:
            time.sleep(C.SCAN_DELAY_SECONDS)

    log.info("Scan completed. Signals sent: %s", found)


# ============================================================
# STARTUP
# ============================================================

def startup():

    log.info("Starting Crypto Signal Bot %s", VERSION)

    log.info("Ranking source: Binance USD-M Futures")
    log.info("Ranking universe: TOP 130")
    log.info("Analysis exchange: OKX")
    log.info("Analysis market: USDT Linear SWAP")
    log.info("Timeframe: 15m")

    log.info(
        "Strategy: Breakout + Spike + Pullback + Push Gap"
    )

    log.info("Minimum Score: %s", C.MIN_SIGNAL_SCORE)
    log.info("Long: %s", C.ENABLE_LONG)
    log.info("Short: %s", C.ENABLE_SHORT)
    log.info("Automatic Trading: OFF")

    load_state()

    if not test_connections():

        telegram_send(
            "⚠️ <b>Exchange API connection failed</b>\n\n"
            "اتصال بایننس یا OKX برقرار نشد.\n"
            "جزئیات خطا در Console ثبت شده است."
        )

        return False

    symbols = get_universe(force_refresh=True)

    if not symbols:

        telegram_send(
            "⚠️ <b>Universe unavailable</b>\n"
            "دریافت TOP 130 یا تطبیق نمادهای OKX ناموفق بود."
        )

        return False

    telegram_send(
        f"<b>🤖 Crypto Signal Bot {VERSION} Started</b>\n\n"
        f"Ranking: Binance TOP 130\n"
        f"Analysis: OKX USDT SWAP\n"
        f"Matched Symbols: {len(symbols)}\n"
        f"Timeframe: 15m\n"
        f"Minimum Score: {C.MIN_SIGNAL_SCORE}\n"
        f"Strategy: Breakout + Spike + Pullback + Push Gap\n"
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

    startup()

    while True:

        try:

            reset_daily_counter()

            scan_market()

            log.info(
                "Next scan in %s seconds.",
                C.SCAN_INTERVAL_SECONDS
            )

            requested = SCAN_REQUESTED.wait(
                C.SCAN_INTERVAL_SECONDS
            )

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
