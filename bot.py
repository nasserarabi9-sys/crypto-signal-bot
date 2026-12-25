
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
# CRYPTO SIGNAL BOT V5.2
# BINANCE USD-M FUTURES
# DYNAMIC TOP 130
# SIGNALS ONLY - AUTO TRADING OFF
# ============================================================

VERSION = "V5.2"

BASE_URL = getattr(
    C, "BINANCE_BASE_URL", "https://fapi.binance.com"
).rstrip("/")

EXCHANGE_INFO_URL = BASE_URL + "/fapi/v1/exchangeInfo"
TICKERS_URL = BASE_URL + "/fapi/v1/ticker/24hr"
KLINES_URL = BASE_URL + "/fapi/v1/klines"
PING_URL = BASE_URL + "/fapi/v1/ping"

TIMEFRAME = C.TIMEFRAME

SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "Mozilla/5.0 CryptoSignalBot/5.2",
    "Accept": "application/json"
})

CURRENT_SYMBOLS = []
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
    raise RuntimeError("Only 15m timeframe supported.")

if C.TOP_N != 130:
    raise RuntimeError("TOP 130 required.")

if C.FINAL_TP_R != 25.0:
    raise RuntimeError("Final TP must be 25R.")

if C.TP2_CLOSE_PERCENT != 50:
    raise RuntimeError("TP2 close must be 50%.")

if not C.TELEGRAM_TOKEN:
    raise RuntimeError("TELEGRAM_TOKEN missing.")

if not C.TELEGRAM_CHAT_ID:
    raise RuntimeError("TELEGRAM_CHAT_ID missing.")


# ============================================================
# HTTP REQUEST - IMPROVED ERROR DIAGNOSTICS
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

            if response.status_code == 451:
                log.error(
                    "BINANCE HTTP 451: Access restricted by the "
                    "server or network. URL=%s | Response=%s",
                    response.url,
                    response.text[:1000]
                )
                return None

            if response.status_code == 403:
                log.error(
                    "BINANCE HTTP 403: Access forbidden. URL=%s | "
                    "Response=%s",
                    response.url,
                    response.text[:1000]
                )
                return None

            if response.status_code == 429:
                log.warning(
                    "BINANCE HTTP 429: Rate limit reached. "
                    "Response=%s",
                    response.text[:500]
                )

            response.raise_for_status()

            try:
                result = response.json()
            except ValueError:
                log.error(
                    "Invalid JSON response from %s: %s",
                    response.url,
                    response.text[:1000]
                )
                return None

            if isinstance(result, dict) and "code" in result:
                log.error(
                    "Binance API error %s: %s",
                    result.get("code"),
                    result.get("msg")
                )
                return None

            return result

        except requests.exceptions.HTTPError as exc:
            log.error(
                "HTTP error on attempt %s/%s: %s",
                attempt + 1,
                attempts,
                exc
            )

        except requests.exceptions.RequestException as exc:
            log.warning(
                "Network error %s/%s: %s",
                attempt + 1,
                attempts,
                exc
            )

        except Exception as exc:
            log.exception("Unexpected API error: %s", exc)

        if attempt + 1 < attempts:
            time.sleep(C.RETRY_DELAY_SECONDS)

    return None


def test_binance_connection():

    log.info("Testing Binance Futures API connection...")

    result = api_get(PING_URL)

    if result is None:
        log.error("Binance API connection test FAILED.")
        return False

    log.info("Binance API connection test PASSED.")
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
        raise RuntimeError(
            result.get("description", "Telegram API error")
        )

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

        log.info("Telegram message sent successfully.")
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
        "/help - راهنمای دستورات\n"
        "/status - وضعیت ربات\n"
        "/scan - درخواست اسکن فوری\n\n"
        "<b>Exchange:</b> Binance USD-M Futures\n"
        "<b>Market:</b> USDT Perpetual\n"
        "<b>Universe:</b> Dynamic TOP 130\n"
        "<b>Ranking:</b> 24h Quote Volume\n"
        "<b>Timeframe:</b> 15m\n"
        "<b>Strategy:</b> Breakout + Spike + Pullback + Push Gap\n\n"
        "⚠️ Signals only. Automatic Trading OFF."
    )


def telegram_status():

    with STATE_LOCK:
        daily_count = DAILY_SIGNAL_COUNT
        symbol_count = len(CURRENT_SYMBOLS)

    return (
        f"<b>🤖 BOT STATUS</b>\n\n"
        f"<b>Version:</b> {VERSION}\n"
        f"<b>Status:</b> RUNNING\n"
        f"<b>Exchange:</b> Binance USD-M Futures\n"
        f"<b>Symbols:</b> {symbol_count}/130\n"
        f"<b>Timeframe:</b> 15m\n"
        f"<b>Daily Signals:</b> {daily_count}\n"
        f"<b>Minimum Score:</b> {C.MIN_SIGNAL_SCORE}\n"
        f"<b>Long:</b> ON\n"
        f"<b>Short:</b> ON\n"
        f"<b>Auto Trading:</b> OFF"
    )


def handle_telegram_command(message):

    chat = message.get("chat", {})
    chat_id = str(chat.get("id", ""))
    command_text = message.get("text", "").strip()

    if not command_text:
        return

    if chat_id != str(C.TELEGRAM_CHAT_ID):
        log.warning("Unauthorized Telegram message ignored.")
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
            telegram_send(
                "✅ درخواست اسکن فوری ثبت شد.\n"
                "اسکن پس از پایان چرخه فعلی اجرا می‌شود."
            )
            log.info("Manual scan requested via Telegram.")

    else:
        telegram_send(
            "دستور ناشناخته است.\n"
            "برای مشاهده دستورات /help را ارسال کن."
        )


# ============================================================
# TELEGRAM POLLING
# ============================================================

def telegram_polling_loop():

    global TELEGRAM_OFFSET

    log.info("Telegram polling receiver starting...")

    try:
        me = telegram_api("getMe")

        bot_username = me.get("result", {}).get(
            "username", "unknown"
        )

        log.info("Telegram connected: @%s", bot_username)

        telegram_api(
            "deleteWebhook",
            {"drop_pending_updates": False}
        )

        log.info("Telegram webhook cleared.")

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
                log.error("Telegram getUpdates failed.")
                time.sleep(5)
                continue

            for update in result.get("result", []):

                TELEGRAM_OFFSET = update["update_id"] + 1
                message = update.get("message")

                if message:
                    try:
                        handle_telegram_command(message)
                    except Exception as exc:
                        log.exception(
                            "Telegram command error: %s",
                            exc
                        )

        except Exception as exc:
            log.error("Telegram polling error: %s", exc)
            time.sleep(5)


# ============================================================
# STATE MANAGEMENT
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

    with STATE_LOCK:
        if today != CURRENT_DAY:
            CURRENT_DAY = today
            DAILY_SIGNAL_COUNT = 0
            changed = True
        else:
            changed = False

    if changed:
        save_state()
        log.info("Daily signal counter reset.")


# ============================================================
# BINANCE DYNAMIC TOP 130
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

    log.info("Updating Binance Dynamic TOP 130...")

    exchange_info = api_get(EXCHANGE_INFO_URL)

    if not isinstance(exchange_info, dict):
        log.error(
            "Could not obtain Binance exchangeInfo. "
            "TOP 130 refresh aborted."
        )
        return CURRENT_SYMBOLS

    instruments = exchange_info.get("symbols", [])

    if not isinstance(instruments, list):
        log.error("Binance symbols list unavailable.")
        return CURRENT_SYMBOLS

    eligible = set()

    for item in instruments:
        try:
            symbol = str(item.get("symbol", ""))

            if (
                item.get("status") == "TRADING"
                and item.get("contractType") == "PERPETUAL"
                and item.get("quoteAsset") == "USDT"
                and item.get("marginAsset") == "USDT"
                and symbol.endswith("USDT")
            ):
                eligible.add(symbol)

        except Exception:
            continue

    if not eligible:
        log.error("No eligible Binance USDT perpetual contracts.")
        return CURRENT_SYMBOLS

    tickers = api_get(TICKERS_URL)

    if not isinstance(tickers, list):
        log.error("Invalid Binance 24h ticker response.")
        return CURRENT_SYMBOLS

    ranked = []

    for item in tickers:
        try:
            symbol = str(item.get("symbol", ""))

            if symbol not in eligible:
                continue

            quote_volume = float(item.get("quoteVolume", 0))

            if quote_volume <= 0:
                continue

            ranked.append((quote_volume, symbol))

        except (ValueError, TypeError):
            continue

    if not ranked:
        log.error("No valid Binance quote-volume records.")
        return CURRENT_SYMBOLS

    ranked.sort(key=lambda x: (-x[0], x[1]))

    selected = [
        symbol for volume, symbol in ranked[:C.TOP_N]
    ]

    if not selected:
        log.error("TOP 130 list is empty.")
        return CURRENT_SYMBOLS

    CURRENT_SYMBOLS = selected
    LAST_UNIVERSE_REFRESH = now

    log.info(
        "Binance universe updated: %s symbols",
        len(CURRENT_SYMBOLS)
    )

    log.info("Ranking: 24h quoteVolume (USDT)")
    log.info("Top 10: %s", ", ".join(CURRENT_SYMBOLS[:10]))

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

    data = api_get(KLINES_URL, params=params)

    if not isinstance(data, list):
        return None

    candles = []
    now_ms = int(time.time() * 1000)

    for row in data:
        try:
            if len(row) < 8:
                continue

            open_time = int(row[0])
            close_time = int(row[6])

            if close_time >= now_ms:
                continue

            candle = {
                "time": open_time,
                "open": float(row[1]),
                "high": float(row[2]),
                "low": float(row[3]),
                "close": float(row[4]),
                "volume": float(row[5]),
                "quote_volume": float(row[7]),
                "close_time": close_time
            }

            candles.append(candle)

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
# SPIKE DETECTION - QUOTE VOLUME FIX
# ============================================================

def detect_spike(candles, index):

    if not C.ENABLE_SPIKE:
        return True

    if index < 25:
        return False

    current = candles[index]
    previous = candles[index - 20:index]

    # Use quote volume (USDT), not base coin volume.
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

    for i in range(breakout_index + 1, latest_index):

        candle = candles[i]

        if side == "LONG":

            touched = (
                candle["low"] <= level * (1 + tolerance)
            )

            held = (
                candle["close"] >= level * (1 - tolerance)
            )

            if touched and held:
                return True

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
        final_tp = entry + risk * C.FINAL_TP_R
    else:
        tp1 = entry - risk * C.TP1_R
        tp2 = entry - risk * C.TP2_R
        final_tp = entry - risk * C.FINAL_TP_R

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

def format_signal(symbol, side, score, targets, rsi):

    direction = "🟢 LONG" if side == "LONG" else "🔴 SHORT"

    message = f"""
<b>🚀 CRYPTO SIGNAL BOT {VERSION}</b>

<b>Exchange:</b> Binance USD-M Futures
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

<b>Universe:</b> Dynamic TOP 130
<b>Market:</b> Binance USDT-M Perpetual Futures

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
# SIGNAL PROCESSING
# ============================================================

def process_signal(signal):

    global DAILY_SIGNAL_COUNT

    if not signal:
        return False

    reset_daily_counter()

    with STATE_LOCK:

        if DAILY_SIGNAL_COUNT >= C.MAX_SIGNALS_PER_DAY:
            log.info("Daily signal limit reached.")
            return False

        if signal["signal_id"] in LAST_SIGNAL_IDS:
            return False

    message = format_signal(
        signal["symbol"],
        signal["side"],
        signal["score"],
        signal["targets"],
        signal["rsi"]
    )

    sent = telegram_send(message)

    if not sent:
        return False

    with STATE_LOCK:

        LAST_SIGNAL_IDS.add(signal["signal_id"])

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
        "Starting scan: %s symbols | 15m",
        len(symbols)
    )

    found = 0

    for index, symbol in enumerate(symbols, start=1):

        try:
            reset_daily_counter()

            with STATE_LOCK:
                if DAILY_SIGNAL_COUNT >= C.MAX_SIGNALS_PER_DAY:
                    log.info("Daily signal limit reached.")
                    break

            signal = analyze_symbol(symbol)

            if signal and process_signal(signal):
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

    log.info("Scan completed. Signals sent: %s", found)


# ============================================================
# STARTUP
# ============================================================

def startup():

    log.info("Starting Crypto Signal Bot %s", VERSION)
    log.info("Exchange: Binance USD-M Futures")
    log.info("Market: USDT Perpetual")
    log.info("Universe: Dynamic TOP 130")
    log.info("Ranking: 24h quoteVolume")
    log.info("Timeframe: 15m")

    log.info(
        "Strategy: Breakout + Spike + Pullback + Push Gap"
    )

    log.info("Minimum Score: %s", C.MIN_SIGNAL_SCORE)
    log.info("Long: %s", C.ENABLE_LONG)
    log.info("Short: %s", C.ENABLE_SHORT)
    log.info("Automatic Trading: OFF")

    load_state()

    if not test_binance_connection():
        telegram_send(
            "⚠️ <b>Binance API connection failed</b>\n\n"
            "ربات اجرا شده اما فعلاً به API بایننس دسترسی ندارد.\n"
            "جزئیات خطا در Console ثبت شده است."
        )
        return

    get_universe(force_refresh=True)

    if not CURRENT_SYMBOLS:
        telegram_send(
            "⚠️ <b>Binance market list unavailable</b>\n"
            "اتصال آزمایشی برقرار شد اما دریافت فهرست قراردادها "
            "موفق نبود. ربات در چرخه بعدی دوباره تلاش می‌کند."
        )
        return

    telegram_send(
        f"<b>🤖 Crypto Signal Bot {VERSION} Started</b>\n\n"
        f"Exchange: Binance USD-M Futures\n"
        f"Market: USDT Perpetual\n"
        f"Universe: Dynamic TOP 130\n"
        f"Ranking: 24h quoteVolume\n"
        f"Timeframe: 15m\n"
        f"Minimum Score: {C.MIN_SIGNAL_SCORE}\n"
        f"Strategy: Breakout + Spike + Pullback + Push Gap\n"
        f"Telegram Commands: ON\n"
        f"Auto Trading: OFF"
    )


# ============================================================
# MAIN LOOP
# ============================================================

def main():

    log.info("Launching Telegram receiver thread...")

    polling_thread = threading.Thread(
        target=telegram_polling_loop,
        daemon=True,
        name="TelegramPolling"
    )

    polling_thread.start()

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

            requested = SCAN_REQUESTED.wait(
                C.SCAN_INTERVAL_SECONDS
            )

            if requested:
                SCAN_REQUESTED.clear()
                log.info("Manual scan starting now.")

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
