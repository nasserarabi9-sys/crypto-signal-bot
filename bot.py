# ============================================================
# CRYPTO SIGNAL BOT V5.7
# OKX | DYNAMIC TOP 100 | 15m
# Breakout + Flexible Spike + Pullback + Push Gap / FVG
# Telegram Auto Chat ID Discovery
# Telegram Resilient Connection
# Signals Only | AUTO TRADING DISABLED
# ============================================================

import os
import time
import json
import logging
import traceback
import requests
import statistics

from datetime import datetime, timezone

import config as C


# ============================================================
# CONFIGURATION
# ============================================================

def cfg(name, default):
    return getattr(C, name, default)


BASE_URL = cfg(
    "OKX_BASE_URL", "https://www.okx.com"
).rstrip("/")

TIMEFRAME = "15m"

SCAN_INTERVAL = int(cfg("SCAN_INTERVAL_SECONDS", 180))
KLINES_LIMIT = int(cfg("KLINES_LIMIT", 200))
TOP_COUNT = int(cfg("TOP_SYMBOL_COUNT", 100))
MIN_SCORE = float(cfg("MIN_SIGNAL_SCORE", 70))
MAX_DAILY = int(cfg("MAX_SIGNALS_PER_DAY", 10))

STATE_FILE = cfg("STATE_FILE", "bot_state.json")

AUTO_TRADING = False
SIGNALS_ONLY = True

TG_CONNECT_TIMEOUT = 15
TG_READ_TIMEOUT = 35
TG_RETRY_ATTEMPTS = 3
TG_RETRY_DELAY = 3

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
# HTTP SESSION
# ============================================================

SESSION = requests.Session()

SESSION.headers.update({
    "User-Agent": "CryptoSignalBot/5.7",
    "Accept": "application/json"
})


# ============================================================
# STATE
# ============================================================

def load_state():

    default = {
        "sent_ids": [],
        "daily": {},
        "last_universe": [],
        "last_scan": None,
        "stats": {},
        "telegram_chat_ids": []
    }

    try:

        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)

        if isinstance(data, dict):

            for key, value in default.items():
                data.setdefault(key, value)

            return data

    except Exception as e:
        log.warning("State load: %s", e)

    return default


STATE = load_state()


def save_state():

    try:

        temp = STATE_FILE + ".tmp"

        with open(temp, "w", encoding="utf-8") as f:

            json.dump(
                STATE,
                f,
                ensure_ascii=False,
                indent=2
            )

        os.replace(temp, STATE_FILE)

    except Exception as e:

        log.error("State save error: %s", e)


def utc_day():

    return datetime.now(
        timezone.utc
    ).strftime("%Y-%m-%d")


def today_count():

    return int(
        STATE.get("daily", {}).get(utc_day(), 0)
    )


def record_signal(signal_id):

    sent = STATE.setdefault("sent_ids", [])

    if signal_id in sent:
        return False

    sent.append(signal_id)

    limit = int(
        cfg("MAX_SAVED_SIGNAL_IDS", 500)
    )

    STATE["sent_ids"] = sent[-limit:]

    daily = STATE.setdefault("daily", {})

    day = utc_day()

    daily[day] = int(
        daily.get(day, 0)
    ) + 1

    for key in list(daily.keys()):

        try:

            old_date = datetime.strptime(
                key, "%Y-%m-%d"
            ).replace(tzinfo=timezone.utc)

            if (
                datetime.now(timezone.utc) - old_date
            ).days > 10:

                del daily[key]

        except Exception:
            pass

    save_state()

    return True


# ============================================================
# OKX HTTP
# ============================================================

def http_get(path, params=None):

    attempts = int(
        cfg("API_RETRY_ATTEMPTS", 3)
    )

    delay = float(
        cfg("API_RETRY_DELAY", 2)
    )

    timeout = int(
        cfg("REQUEST_TIMEOUT", 20)
    )

    url = BASE_URL + path

    last_error = None

    for attempt in range(attempts):

        try:

            response = SESSION.get(
                url,
                params=params,
                timeout=timeout
            )

            response.raise_for_status()

            data = response.json()

            if str(data.get("code", "0")) != "0":

                raise RuntimeError(
                    f"OKX API error: {data.get('code')} "
                    f"{data.get('msg')}"
                )

            return data.get("data", [])

        except Exception as e:

            last_error = e

            log.warning(
                "OKX attempt %s/%s failed: %s",
                attempt + 1,
                attempts,
                e
            )

            if attempt + 1 < attempts:
                time.sleep(
                    delay * (attempt + 1)
                )

    raise RuntimeError(
        f"OKX request failed: {last_error}"
    )


# ============================================================
# TELEGRAM CONFIGURATION
# ============================================================

TOKEN = str(
    cfg("TELEGRAM_BOT_TOKEN", "")
    or os.getenv("TELEGRAM_BOT_TOKEN", "")
    or os.getenv("BOT_TOKEN", "")
    or os.getenv("TELEGRAM_TOKEN", "")
    or os.getenv("TOKEN", "")
).strip()

TG_BASE = (
    f"https://api.telegram.org/bot{TOKEN}"
    if TOKEN else ""
)

TG_OFFSET = 0


def get_configured_chat_ids():

    raw = (
        cfg("TELEGRAM_CHAT_ID", "")
        or os.getenv("TELEGRAM_CHAT_ID", "")
        or os.getenv("CHAT_ID", "")
    )

    if not raw:
        return []

    if isinstance(raw, (int, float)):
        return [str(int(raw))]

    if isinstance(raw, (list, tuple, set)):

        return [
            str(x).strip()
            for x in raw
            if str(x).strip()
        ]

    # Support multiple IDs separated by comma.
    return [
        x.strip()
        for x in str(raw).replace(";", ",").split(",")
        if x.strip()
    ]


def get_all_chat_ids():

    chats = []

    for chat_id in get_configured_chat_ids():

        if chat_id not in chats:
            chats.append(chat_id)

    saved = STATE.get(
        "telegram_chat_ids", []
    )

    if isinstance(saved, (str, int)):
        saved = [saved]

    for chat_id in saved:

        chat_id = str(chat_id).strip()

        if chat_id and chat_id not in chats:
            chats.append(chat_id)

    return chats


def save_chat_id(chat_id):

    chat_id = str(chat_id).strip()

    if not chat_id:
        return

    chats = STATE.setdefault(
        "telegram_chat_ids", []
    )

    chats = [
        str(x).strip()
        for x in chats
    ]

    if chat_id not in chats:

        chats.append(chat_id)

        STATE["telegram_chat_ids"] = chats

        save_state()

        log.info(
            "Telegram Chat ID discovered and saved."
        )


# ============================================================
# TELEGRAM REQUEST ENGINE
# ============================================================

def telegram_call(method, payload=None):

    if not TOKEN:

        log.error(
            "Telegram BOT TOKEN is empty."
        )

        return None

    payload = payload or {}

    safe_retry = method in (
        "getMe",
        "getUpdates"
    )

    attempts = (
        TG_RETRY_ATTEMPTS
        if safe_retry else 1
    )

    last_error = None

    for attempt in range(attempts):

        try:

            response = SESSION.post(
                TG_BASE + "/" + method,
                json=payload,
                timeout=(
                    TG_CONNECT_TIMEOUT,
                    TG_READ_TIMEOUT
                )
            )

            if response.status_code == 429:

                try:

                    error_data = response.json()

                    retry_after = int(
                        error_data.get(
                            "parameters", {}
                        ).get("retry_after", 5)
                    )

                except Exception:
                    retry_after = 5

                log.warning(
                    "Telegram rate limit: %s seconds",
                    retry_after
                )

                if safe_retry and attempt + 1 < attempts:

                    time.sleep(
                        min(retry_after, 30)
                    )

                    continue

                return None

            if response.status_code >= 500:

                raise RuntimeError(
                    f"Telegram server HTTP "
                    f"{response.status_code}"
                )

            response.raise_for_status()

            result = response.json()

            if not result.get("ok"):

                error_code = result.get(
                    "error_code", "unknown"
                )

                description = result.get(
                    "description", "Unknown error"
                )

                log.error(
                    "Telegram API error %s: %s",
                    error_code,
                    description
                )

                return None

            return result.get("result")

        except requests.exceptions.ReadTimeout as e:

            last_error = e

            log.warning(
                "Telegram READ TIMEOUT: %s",
                method
            )

            # Do not retry sendMessage after ambiguous
            # timeout, to avoid duplicate messages.
            if not safe_retry:
                return None

        except requests.exceptions.ConnectTimeout as e:

            last_error = e

            log.warning(
                "Telegram CONNECT TIMEOUT: %s",
                e
            )

        except requests.exceptions.ConnectionError as e:

            last_error = e

            log.warning(
                "Telegram CONNECTION ERROR: %s",
                e
            )

            if not safe_retry:
                return None

        except Exception as e:

            last_error = e

            log.error(
                "Telegram request error: %s",
                e
            )

            if not safe_retry:
                return None

        if attempt + 1 < attempts:

            wait = TG_RETRY_DELAY * (attempt + 1)

            log.info(
                "Telegram retry in %s seconds.",
                wait
            )

            time.sleep(wait)

    log.error(
        "Telegram request permanently failed: %s | %s",
        method,
        last_error
    )

    return None


# ============================================================
# TELEGRAM SEND MESSAGE
# ============================================================

def send_telegram(message):

    if not TOKEN:

        log.error(
            "Cannot send Telegram message: token missing."
        )

        return False

    chats = get_all_chat_ids()

    if not chats:

        log.error(
            "TELEGRAM CHAT ID NOT FOUND. "
            "Open your bot and send /start."
        )

        return False

    success = False

    for chat_id in chats:

        result = telegram_call(
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": message,
                "parse_mode": "HTML",
                "disable_web_page_preview": True
            }
        )

        if result:

            success = True

            log.info(
                "Telegram message successfully sent."
            )

    return success


# ============================================================
# TELEGRAM UPDATE HANDLER
# ============================================================

def telegram_updates():

    global TG_OFFSET

    if not TOKEN:
        return

    long_poll = int(
        cfg("TELEGRAM_LONG_POLL_SECONDS", 20)
    )

    result = telegram_call(
        "getUpdates",
        {
            "offset": TG_OFFSET,
            "timeout": long_poll,
            "allowed_updates": ["message"]
        }
    )

    if result is None:
        return

    for update in result:

        try:

            update_id = int(
                update.get("update_id", 0)
            )

            TG_OFFSET = max(
                TG_OFFSET,
                update_id + 1
            )

            message = update.get(
                "message", {}
            )

            text = str(
                message.get("text", "")
            ).strip().lower()

            chat = message.get("chat", {})

            chat_id = chat.get("id")

            if not chat_id:
                continue

            # AUTOMATIC CHAT ID DISCOVERY
            if text == "/start":

                save_chat_id(chat_id)

                telegram_call(
                    "sendMessage",
                    {
                        "chat_id": chat_id,
                        "text": (
                            "🤖 Crypto Signal Bot V5.7\n\n"
                            "✅ اتصال تلگرام برقرار شد.\n"
                            "✅ Chat ID شناسایی شد.\n"
                            "✅ شناسه ذخیره شد.\n\n"
                            "/status - وضعیت ربات\n"
                            "/scan - درخواست اسکن\n\n"
                            "ربات فقط سیگنال ارسال می‌کند.\n"
                            "معاملات خودکار خاموش است."
                        )
                    }
                )

            elif text in ("/help",):

                telegram_call(
                    "sendMessage",
                    {
                        "chat_id": chat_id,
                        "text": (
                            "دستورات ربات:\n"
                            "/start\n"
                            "/status\n"
                            "/scan"
                        )
                    }
                )

            elif text == "/status":

                stats = STATE.get(
                    "stats", {}
                )

                telegram_call(
                    "sendMessage",
                    {
                        "chat_id": chat_id,
                        "text": (
                            "📊 وضعیت ربات V5.7\n"
                            "Exchange: OKX\n"
                            "Timeframe: 15m\n"
                            f"Universe: TOP {TOP_COUNT}\n"
                            f"Signals today: "
                            f"{today_count()}/{MAX_DAILY}\n"
                            f"Last scan: "
                            f"{STATE.get('last_scan', 'N/A')}\n"
                            f"Last scanned: "
                            f"{stats.get('scanned', 0)}\n"
                            f"Last signals: "
                            f"{stats.get('signals', 0)}\n"
                            f"Errors: "
                            f"{stats.get('errors', 0)}\n"
                            "Auto trading: OFF"
                        )
                    }
                )

            elif text == "/scan":

                telegram_call(
                    "sendMessage",
                    {
                        "chat_id": chat_id,
                        "text": (
                            "درخواست اسکن ثبت شد. "
                            "اسکن بعدی طبق چرخه اصلی انجام می‌شود."
                        )
                    }
                )

        except Exception as e:

            log.error(
                "Telegram update processing error: %s",
                e
            )


# ============================================================
# MARKET UNIVERSE
# ============================================================

def get_top_symbols():

    instruments = http_get(
        "/api/v5/public/instruments",
        {"instType": "SWAP"}
    )

    tickers = http_get(
        "/api/v5/market/tickers",
        {"instType": "SWAP"}
    )

    ticker_map = {
        x.get("instId"): x
        for x in tickers
        if x.get("instId")
    }

    eligible = []

    for item in instruments:

        inst_id = item.get("instId", "")

        if not inst_id.endswith("-USDT-SWAP"):
            continue

        if item.get("state") != "live":
            continue

        ticker = ticker_map.get(inst_id)

        if not ticker:
            continue

        try:

            last = float(
                ticker.get("last", 0)
            )

            base_volume = float(
                ticker.get("volCcy24h", 0)
            )

            quote_volume = last * base_volume

            if last <= 0 or quote_volume <= 0:
                continue

            eligible.append(
                (inst_id, quote_volume)
            )

        except (ValueError, TypeError):
            continue

    eligible.sort(
        key=lambda x: x[1],
        reverse=True
    )

    symbols = [
        x[0]
        for x in eligible[:TOP_COUNT]
    ]

    if not symbols:

        raise RuntimeError(
            "No eligible USDT swap symbols found."
        )

    STATE["last_universe"] = symbols

    save_state()

    log.info(
        "Universe loaded: %s eligible, selected %s",
        len(eligible),
        len(symbols)
    )

    return symbols


# ============================================================
# CANDLES
# ============================================================

def get_candles(symbol):

    rows = http_get(
        "/api/v5/market/candles",
        {
            "instId": symbol,
            "bar": TIMEFRAME,
            "limit": str(KLINES_LIMIT)
        }
    )

    candles = []

    for row in rows:

        try:

            if str(row[8]) != "1":
                continue

            candles.append({
                "ts": int(row[0]),
                "open": float(row[1]),
                "high": float(row[2]),
                "low": float(row[3]),
                "close": float(row[4]),
                "volume": float(row[5]),
                "quote_volume": float(row[7])
            })

        except (ValueError, TypeError, IndexError):
            continue

    candles.sort(
        key=lambda x: x["ts"]
    )

    unique = {}

    for candle in candles:
        unique[candle["ts"]] = candle

    return list(unique.values())


# ============================================================
# INDICATORS
# ============================================================

def ema(values, period):

    if len(values) < period:
        return None

    alpha = 2.0 / (period + 1.0)

    value = sum(
        values[:period]
    ) / period

    for x in values[period:]:

        value = (
            alpha * x +
            (1 - alpha) * value
        )

    return value


def calculate_rsi(values, period=14):

    if len(values) <= period:
        return None

    gains = []
    losses = []

    for i in range(1, len(values)):

        change = (
            values[i] - values[i - 1]
        )

        gains.append(
            max(change, 0)
        )

        losses.append(
            max(-change, 0)
        )

    avg_gain = (
        sum(gains[:period]) / period
    )

    avg_loss = (
        sum(losses[:period]) / period
    )

    for i in range(period, len(gains)):

        avg_gain = (
            avg_gain * (period - 1) +
            gains[i]
        ) / period

        avg_loss = (
            avg_loss * (period - 1) +
            losses[i]
        ) / period

    if avg_loss == 0:
        return 100.0

    rs = avg_gain / avg_loss

    return 100 - (
        100 / (1 + rs)
    )


def calculate_atr(candles, period=14):

    if len(candles) <= period:
        return None

    trs = []

    for i in range(1, len(candles)):

        current = candles[i]
        previous = candles[i - 1]

        tr = max(
            current["high"] - current["low"],
            abs(
                current["high"] -
                previous["close"]
            ),
            abs(
                current["low"] -
                previous["close"]
            )
        )

        trs.append(tr)

    if len(trs) < period:
        return None

    return sum(
        trs[-period:]
    ) / period


def body_ratio(candle):

    total = (
        candle["high"] - candle["low"]
    )

    if total <= 0:
        return 0

    return abs(
        candle["close"] - candle["open"]
    ) / total


def close_position(candle, direction):

    total = (
        candle["high"] - candle["low"]
    )

    if total <= 0:
        return 0.5

    if direction == "LONG":

        return (
            candle["close"] - candle["low"]
        ) / total

    return (
        candle["high"] - candle["close"]
    ) / total


# ============================================================
# BREAKOUT
# ============================================================

def find_latest_breakout(candles, lookback):

    n = len(candles)

    if n < lookback + 12:
        return None

    candidates = []

    start = max(
        lookback,
        n - 18
    )

    end = n - 6

    for i in range(start, end):

        candle = candles[i]

        previous = candles[
            i - lookback:i
        ]

        resistance = max(
            x["high"] for x in previous
        )

        support = min(
            x["low"] for x in previous
        )

        if candle["close"] > resistance:

            candidates.append({
                "index": i,
                "direction": "LONG",
                "level": resistance,
                "breakout_candle": candle
            })

        elif candle["close"] < support:

            candidates.append({
                "index": i,
                "direction": "SHORT",
                "level": support,
                "breakout_candle": candle
            })

    if not candidates:
        return None

    return max(
        candidates,
        key=lambda x: x["index"]
    )


# ============================================================
# SPIKE
# ============================================================

def detect_spike(candles, index):

    candle = candles[index]

    history = candles[
        max(0, index - 20):index
    ]

    if len(history) < 8:

        return {
            "valid": False,
            "volume_ratio": 0,
            "range_ratio": 0
        }

    avg_volume = statistics.mean(
        x["volume"] for x in history
    )

    avg_range = statistics.mean(
        x["high"] - x["low"]
        for x in history
    )

    volume_ratio = (
        candle["volume"] / avg_volume
        if avg_volume > 0 else 0
    )

    candle_range = (
        candle["high"] - candle["low"]
    )

    range_ratio = (
        candle_range / avg_range
        if avg_range > 0 else 0
    )

    volume_threshold = float(
        cfg("VOLUME_SPIKE_MULTIPLIER", 1.40)
    )

    range_threshold = float(
        cfg("RANGE_SPIKE_MULTIPLIER", 1.15)
    )

    valid = (
        volume_ratio >= volume_threshold
        or range_ratio >= range_threshold
    )

    return {
        "valid": valid,
        "volume_ratio": volume_ratio,
        "range_ratio": range_ratio
    }


# ============================================================
# PULLBACK
# ============================================================

def find_pullback(candles, breakout):

    index = breakout["index"]
    direction = breakout["direction"]
    level = breakout["level"]

    max_bars = min(
        int(cfg("MAX_PULLBACK_BARS", 4)),
        4
    )

    tolerance = float(
        cfg("PULLBACK_TOLERANCE", 0.003)
    )

    max_depth = float(
        cfg("MAX_PULLBACK_DEPTH", 1.40)
    )

    atr = calculate_atr(
        candles[:index + 1],
        int(cfg("ATR_PERIOD", 14))
    )

    if not atr or atr <= 0:
        return None

    for count in range(1, max_bars + 1):

        end = index + count

        if end >= len(candles):
            break

        segment = candles[
            index + 1:end + 1
        ]

        if direction == "LONG":

            extreme = min(
                x["low"] for x in segment
            )

            depth = max(
                0, level - extreme
            )

            allowed = max(
                atr * max_depth,
                level * tolerance
            )

            invalid = any(
                x["close"] <
                level - max(
                    atr * 0.25,
                    level * tolerance
                )
                for x in segment
            )

        else:

            extreme = max(
                x["high"] for x in segment
            )

            depth = max(
                0, extreme - level
            )

            allowed = max(
                atr * max_depth,
                level * tolerance
            )

            invalid = any(
                x["close"] >
                level + max(
                    atr * 0.25,
                    level * tolerance
                )
                for x in segment
            )

        if invalid or depth > allowed:
            continue

        last = segment[-1]

        if direction == "LONG":

            near_level = (
                last["low"] <= level + max(
                    atr * 0.60,
                    level * tolerance
                )
            )

            recovered = (
                last["close"] >= level - max(
                    atr * 0.20,
                    level * tolerance
                )
            )

        else:

            near_level = (
                last["high"] >= level - max(
                    atr * 0.60,
                    level * tolerance
                )
            )

            recovered = (
                last["close"] <= level + max(
                    atr * 0.20,
                    level * tolerance
                )
            )

        if near_level and recovered:

            depth_atr = depth / atr

            if depth_atr <= 0.35:
                quality = 15

            elif depth_atr <= 0.70:
                quality = 13

            elif depth_atr <= 1.00:
                quality = 10

            elif depth_atr <= 1.20:
                quality = 7

            else:
                quality = 4

            return {
                "count": count,
                "depth": depth,
                "depth_atr": depth_atr,
                "quality": quality,
                "last_index": end
            }

    return None


# ============================================================
# PUSH GAP / FVG
# ============================================================

def find_push_gap(candles, pullback, direction):

    start = pullback["last_index"] + 1

    end = len(candles) - 1

    if end - start < 2:
        return None

    atr = calculate_atr(
        candles[:end + 1],
        int(cfg("ATR_PERIOD", 14))
    )

    if not atr or atr <= 0:
        return None

    min_gap = (
        float(cfg("MIN_PUSH_GAP_ATR", 0.03))
        * atr
    )

    push_body_min = float(
        cfg("PUSH_MIN_BODY_RATIO", 0.35)
    )

    push_close_min = float(
        cfg("PUSH_MIN_CLOSE_POSITION", 0.60)
    )

    confirm_body_min = float(
        cfg("FVG_CONFIRM_MIN_BODY_RATIO", 0.25)
    )

    confirm_close_min = float(
        cfg("FVG_CONFIRM_MIN_CLOSE_POSITION", 0.55)
    )

    first_c = max(
        start + 2,
        end - 7
    )

    for c_index in range(
        end, first_c - 1, -1
    ):

        a = candles[c_index - 2]
        b = candles[c_index - 1]
        c = candles[c_index]

        b_body = body_ratio(b)
        b_close = close_position(b, direction)

        c_body = body_ratio(c)
        c_close = close_position(c, direction)

        if b_body < push_body_min:
            continue

        if b_close < push_close_min:
            continue

        if c_body < confirm_body_min:
            continue

        if c_close < confirm_close_min:
            continue

        if direction == "LONG":

            if b["close"] <= b["open"]:
                continue

            if c["close"] <= c["open"]:
                continue

            gap = c["low"] - a["high"]

        else:

            if b["close"] >= b["open"]:
                continue

            if c["close"] >= c["open"]:
                continue

            gap = a["low"] - c["high"]

        if gap < min_gap:
            continue

        return {
            "index": c_index,
            "gap": gap,
            "gap_atr": gap / atr,
            "push_body": b_body,
            "confirm_body": c_body,
            "candle": c
        }

    return None


# ============================================================
# TREND
# ============================================================

def trend_analysis(candles, direction):

    closes = [
        x["close"] for x in candles
    ]

    fast_period = int(
        cfg("EMA_FAST", 20)
    )

    slow_period = int(
        cfg("EMA_SLOW", 50)
    )

    slope_period = int(
        cfg("TREND_SLOPE_LOOKBACK", 5)
    )

    fast = ema(closes, fast_period)
    slow = ema(closes, slow_period)

    if fast is None or slow is None:
        return False, 0

    old_fast = ema(
        closes[:-slope_period],
        fast_period
    )

    if old_fast is None:
        return False, 0

    if direction == "LONG":

        aligned = fast > slow
        slope = fast > old_fast

    else:

        aligned = fast < slow
        slope = fast < old_fast

    score = 0

    if aligned:
        score += 7

    if slope:
        score += 3

    return aligned, score


# ============================================================
# MOMENTUM
# ============================================================

def momentum_analysis(candles, direction):

    closes = [
        x["close"] for x in candles
    ]

    rsi = calculate_rsi(
        closes,
        int(cfg("RSI_PERIOD", 14))
    )

    if rsi is None:
        return False, 0, None

    if direction == "LONG":

        lower = float(
            cfg("LONG_RSI_MIN", 50)
        )

        upper = float(
            cfg("LONG_RSI_MAX", 75)
        )

    else:

        lower = float(
            cfg("SHORT_RSI_MIN", 25)
        )

        upper = float(
            cfg("SHORT_RSI_MAX", 50)
        )

    valid = lower <= rsi <= upper

    return (
        valid,
        10 if valid else 0,
        rsi
    )


# ============================================================
# SIGNAL ANALYSIS
# ============================================================

def analyze_symbol(symbol, candles):

    if len(candles) < 80:
        return None, "insufficient_candles"

    breakout = find_latest_breakout(
        candles,
        int(cfg("BREAKOUT_LOOKBACK", 20))
    )

    if not breakout:
        return None, "no_breakout"

    direction = breakout["direction"]

    if direction == "LONG" and not cfg(
        "ENABLE_LONG", True
    ):
        return None, "long_disabled"

    if direction == "SHORT" and not cfg(
        "ENABLE_SHORT", True
    ):
        return None, "short_disabled"

    breakout_index = breakout["index"]

    breakout_candle = breakout[
        "breakout_candle"
    ]

    spike = detect_spike(
        candles,
        breakout_index
    )

    pullback = find_pullback(
        candles,
        breakout
    )

    if not pullback:
        return None, "no_valid_pullback"

    push = find_push_gap(
        candles,
        pullback,
        direction
    )

    if not push:
        return None, "no_push_gap"

    if push["index"] <= pullback["last_index"]:
        return None, "invalid_push_sequence"

    atr = calculate_atr(
        candles[:push["index"] + 1],
        int(cfg("ATR_PERIOD", 14))
    )

    if not atr or atr <= 0:
        return None, "invalid_atr"

    trend_ok, trend_score = trend_analysis(
        candles[:push["index"] + 1],
        direction
    )

    momentum_ok, momentum_score, rsi = (
        momentum_analysis(
            candles[:push["index"] + 1],
            direction
        )
    )

    score = 0
    reasons = []

    breakout_body = body_ratio(
        breakout_candle
    )

    breakout_close = close_position(
        breakout_candle,
        direction
    )

    if breakout_body >= 0.65:

        score += 15

        reasons.append(
            "Strong breakout candle"
        )

    elif breakout_body >= 0.45:

        score += 11

        reasons.append(
            "Valid breakout candle"
        )

    else:

        score += 7

        reasons.append(
            "Moderate breakout candle"
        )

    if breakout_close >= 0.75:

        score += 10

    elif breakout_close >= 0.60:

        score += 7

    else:

        score += 3

    if spike["valid"]:

        score += 20

        reasons.append(
            "Volume/range spike"
        )

    else:

        if spike["volume_ratio"] >= 1.15:

            score += 10

        elif spike["range_ratio"] >= 1.05:

            score += 8

        else:

            score += 3

    score += pullback["quality"]

    reasons.append(
        f"Pullback {pullback['count']} candle(s)"
    )

    if push["gap_atr"] >= 0.20:

        score += 20

    elif push["gap_atr"] >= 0.10:

        score += 17

    elif push["gap_atr"] >= 0.05:

        score += 14

    else:

        score += 11

    score += trend_score
    score += momentum_score

    score = min(
        100,
        int(round(score))
    )

    if score < MIN_SCORE:
        return None, "score_below_minimum"

    if not trend_ok and not momentum_ok:
        return None, "trend_and_momentum_disagree"

    entry = push["candle"]["close"]

    if direction == "LONG":

        stop_reference = min(
            x["low"]
            for x in candles[
                pullback["last_index"]:
                push["index"] + 1
            ]
        )

        stop = stop_reference * (
            1 - float(
                cfg("STOP_BUFFER", 0.005)
            )
        )

        risk = entry - stop

    else:

        stop_reference = max(
            x["high"]
            for x in candles[
                pullback["last_index"]:
                push["index"] + 1
            ]
        )

        stop = stop_reference * (
            1 + float(
                cfg("STOP_BUFFER", 0.005)
            )
        )

        risk = stop - entry

    if entry <= 0 or risk <= 0:
        return None, "invalid_risk"

    stop_atr = risk / atr

    min_stop = float(
        cfg("MIN_STOP_ATR", 0.15)
    )

    max_stop = float(
        cfg("MAX_STOP_ATR", 2.5)
    )

    if stop_atr < min_stop or stop_atr > max_stop:
        return None, "stop_atr_out_of_range"

    tp1_r = float(
        cfg("TP1_R", 1)
    )

    tp2_r = float(
        cfg("TP2_R", 2)
    )

    final_r = float(
        cfg("FINAL_TP_R", 25)
    )

    if direction == "LONG":

        tp1 = entry + risk * tp1_r
        tp2 = entry + risk * tp2_r
        final_tp = entry + risk * final_r

    else:

        tp1 = entry - risk * tp1_r
        tp2 = entry - risk * tp2_r
        final_tp = entry - risk * final_r

    signal_id = (
        f"{symbol}|{direction}|"
        f"{push['candle']['ts']}"
    )

    return {
        "id": signal_id,
        "symbol": symbol,
        "direction": direction,
        "score": score,
        "entry": entry,
        "stop": stop,
        "risk": risk,
        "tp1": tp1,
        "tp2": tp2,
        "final_tp": final_tp,
        "rsi": rsi,
        "atr": atr,
        "stop_atr": stop_atr,
        "spike": spike,
        "pullback": pullback,
        "push": push,
        "trend_ok": trend_ok,
        "momentum_ok": momentum_ok,
        "reasons": reasons,
        "timestamp": push["candle"]["ts"]
    }, "signal"


# ============================================================
# FORMAT SIGNAL
# ============================================================

def fmt_price(value):

    if value >= 1000:
        return f"{value:,.2f}"

    if value >= 1:
        return f"{value:.5f}"

    if value >= 0.01:
        return f"{value:.6f}"

    return f"{value:.8f}"


def format_signal(s):

    direction_icon = (
        "🟢" if s["direction"] == "LONG"
        else "🔴"
    )

    close_percent = int(
        cfg("TP2_CLOSE_PERCENT", 50)
    )

    final_r = float(
        cfg("FINAL_TP_R", 25)
    )

    utc_time = datetime.fromtimestamp(
        s["timestamp"] / 1000,
        tz=timezone.utc
    ).strftime("%Y-%m-%d %H:%M UTC")

    reasons = "\n".join(
        "• " + x
        for x in s["reasons"]
    )

    return (
        f"🚨 <b>CRYPTO SIGNAL BOT V5.7</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"{direction_icon} <b>{s['direction']}</b>\n"
        f"📌 <b>{s['symbol']}</b>\n"
        f"⏱ Timeframe: <b>15m</b>\n"
        f"⭐ Score: <b>{s['score']}/100</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🎯 Entry: <code>{fmt_price(s['entry'])}</code>\n"
        f"🛑 Stop Loss: <code>{fmt_price(s['stop'])}</code>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🥇 TP1 ({cfg('TP1_R', 1)}R): "
        f"<code>{fmt_price(s['tp1'])}</code>\n"
        f"🥈 TP2 ({cfg('TP2_R', 2)}R): "
        f"<code>{fmt_price(s['tp2'])}</code>\n"
        f"🏆 Final TP ({final_r}R): "
        f"<code>{fmt_price(s['final_tp'])}</code>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"📊 RSI: {s['rsi']:.1f}\n"
        f"📏 Stop/ATR: {s['stop_atr']:.2f}\n"
        f"📈 FVG: {s['push']['gap_atr']:.3f} ATR\n"
        f"🔄 Pullback: {s['pullback']['count']} candle(s)\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"<b>کیفیت ساختار:</b>\n{reasons}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"📌 مدیریت پیشنهادی:\n"
        f"• در TP2، {close_percent}% موقعیت بسته شود.\n"
        f"• حد ضرر باقی‌مانده به نقطه ورود منتقل شود.\n"
        f"• هدف نهایی: {final_r}R\n\n"
        f"🕒 {utc_time}\n"
        f"⚠️ فقط سیگنال؛ اجرای معامله خودکار خاموش است."
    )


# ============================================================
# DIAGNOSTICS
# ============================================================

def new_diagnostics():

    return {
        "scanned": 0,
        "signals": 0,
        "errors": 0,
        "stages": {},
        "rejections": {}
    }


def count_reason(diag, reason):

    diag["rejections"][reason] = (
        diag["rejections"].get(reason, 0) + 1
    )


def print_diagnostics(diag):

    log.info(
        "SCAN SUMMARY | scanned=%s signals=%s errors=%s",
        diag["scanned"],
        diag["signals"],
        diag["errors"]
    )

    if cfg("DIAGNOSTICS_REJECTION_DETAILS", True):

        for reason, count in sorted(
            diag["rejections"].items(),
            key=lambda x: x[1],
            reverse=True
        ):

            log.info(
                "REJECT | %-32s | %s",
                reason,
                count
            )


# ============================================================
# MARKET SCANNER
# ============================================================

def scan_market():

    diag = new_diagnostics()

    if today_count() >= MAX_DAILY:

        log.info(
            "Daily signal limit reached: %s/%s",
            today_count(),
            MAX_DAILY
        )

        return

    try:

        symbols = get_top_symbols()

    except Exception as e:

        log.error(
            "Universe error: %s",
            e
        )

        return

    delay = float(
        cfg("SCAN_SYMBOL_DELAY", 0.15)
    )

    for index, symbol in enumerate(
        symbols, 1
    ):

        if today_count() >= MAX_DAILY:

            log.info(
                "Daily limit reached during scan."
            )

            break

        diag["scanned"] += 1

        try:

            candles = get_candles(symbol)

            if len(candles) < 80:

                count_reason(
                    diag,
                    "insufficient_candles"
                )

                continue

            signal, reason = analyze_symbol(
                symbol,
                candles
            )

            if not signal:

                count_reason(
                    diag,
                    reason
                )

                continue

            if signal["id"] in STATE.get(
                "sent_ids", []
            ):

                count_reason(
                    diag,
                    "duplicate_signal"
                )

                continue

            message = format_signal(signal)

            if send_telegram(message):

                record_signal(
                    signal["id"]
                )

                diag["signals"] += 1

                log.info(
                    "SIGNAL SENT | %s | %s | score=%s",
                    symbol,
                    signal["direction"],
                    signal["score"]
                )

            else:

                log.warning(
                    "Signal found but Telegram send failed: %s",
                    symbol
                )

        except Exception as e:

            diag["errors"] += 1

            log.error(
                "Symbol error %s: %s",
                symbol,
                e
            )

        if index < len(symbols):
            time.sleep(delay)

    STATE["last_scan"] = datetime.now(
        timezone.utc
    ).strftime("%Y-%m-%d %H:%M:%S UTC")

    STATE["stats"] = {
        "scanned": diag["scanned"],
        "signals": diag["signals"],
        "errors": diag["errors"],
        "rejections": diag["rejections"]
    }

    save_state()

    print_diagnostics(diag)


# ============================================================
# CONFIG VALIDATION
# ============================================================

def validate_config():

    problems = []

    if not TOKEN:

        problems.append(
            "Telegram BOT TOKEN is empty."
        )

    if not cfg("SIGNALS_ONLY", True):

        problems.append(
            "SIGNALS_ONLY must be True."
        )

    if cfg("AUTO_TRADING", False):

        problems.append(
            "AUTO_TRADING must remain False."
        )

    if str(
        cfg("EXCHANGE", "OKX")
    ).upper() != "OKX":

        problems.append(
            "EXCHANGE must be OKX."
        )

    if TIMEFRAME != "15m":

        problems.append(
            "Only 15m timeframe is supported."
        )

    if TOP_COUNT < 1:

        problems.append(
            "TOP_SYMBOL_COUNT must be positive."
        )

    if MIN_SCORE < 0 or MIN_SCORE > 100:

        problems.append(
            "MIN_SIGNAL_SCORE must be between 0 and 100."
        )

    return problems


# ============================================================
# STARTUP
# ============================================================

def startup():

    log.info("=" * 60)

    log.info(
        "CRYPTO SIGNAL BOT V5.7 STARTING"
    )

    log.info("Exchange: OKX")

    log.info(
        "Universe: Dynamic TOP %s",
        TOP_COUNT
    )

    log.info(
        "Timeframe: %s",
        TIMEFRAME
    )

    log.info(
        "Minimum score: %s",
        MIN_SCORE
    )

    log.info("Signals only: True")
    log.info("Automatic trading: False")

    log.info(
        "Telegram token: %s",
        "CONFIGURED" if TOKEN else "MISSING"
    )

    log.info(
        "Configured Telegram Chat IDs: %s",
        len(get_configured_chat_ids())
    )

    log.info(
        "Saved Telegram Chat IDs: %s",
        len(STATE.get("telegram_chat_ids", []))
    )

    log.info("=" * 60)

    problems = validate_config()

    if problems:

        for problem in problems:

            log.error(
                "CONFIG: %s",
                problem
            )

        raise RuntimeError(
            "Configuration validation failed."
        )

    # OKX connectivity test
    instruments = http_get(
        "/api/v5/public/instruments",
        {"instType": "SWAP"}
    )

    if not instruments:

        raise RuntimeError(
            "OKX connectivity test failed."
        )

    log.info("OKX connection: OK")

    # Telegram connectivity test
    me = telegram_call("getMe")

    if me:

        log.info(
            "Telegram connection: OK | @%s",
            me.get("username", "unknown")
        )

    else:

        log.warning(
            "Telegram unavailable at startup. "
            "Scanner will continue."
        )

    # Market universe test
    symbols = get_top_symbols()

    log.info(
        "Universe test: %s symbols",
        len(symbols)
    )

    # Startup notification
    if me:

        if get_all_chat_ids():

            sent = send_telegram(
                "🤖 <b>Crypto Signal Bot V5.7 فعال شد</b>\n"
                "Exchange: OKX\n"
                f"Universe: TOP {TOP_COUNT}\n"
                "Timeframe: 15m\n"
                f"Minimum score: {MIN_SCORE}\n"
                "Automatic trading: OFF"
            )

            if not sent:

                log.warning(
                    "Startup notification failed."
                )

        else:

            log.warning(
                "No Telegram Chat ID yet. "
                "Send /start to the bot."
            )


# ============================================================
# MAIN LOOP
# ============================================================

def main():

    startup()

    log.info(
        "Scanner started."
    )

    while True:

        started = time.time()

        try:

            # Telegram polling
            try:

                telegram_updates()

            except Exception as e:

                log.warning(
                    "Telegram polling error: %s",
                    e
                )

            # Market scanner
            scan_market()

        except KeyboardInterrupt:

            log.info(
                "Bot stopped by user."
            )

            break

        except Exception as e:

            log.error(
                "Main loop error: %s",
                e
            )

            log.error(
                traceback.format_exc()
            )

        elapsed = time.time() - started

        sleep_for = max(
            5,
            SCAN_INTERVAL - elapsed
        )

        log.info(
            "Next scan in %.1f seconds.",
            sleep_for
        )

        deadline = time.time() + sleep_for

        while time.time() < deadline:

            try:

                telegram_updates()

            except Exception as e:

                log.warning(
                    "Telegram polling error: %s",
                    e
                )

            remaining = deadline - time.time()

            if remaining > 0:

                time.sleep(
                    min(5, remaining)
                )


# ============================================================
# RUN
# ============================================================

if __name__ == "__main__":

    try:

        main()

    except KeyboardInterrupt:

        log.info(
            "Bot stopped."
        )

    except Exception as e:

        log.critical(
            "FATAL ERROR: %s",
            e
        )

        log.critical(
            traceback.format_exc()
        )
