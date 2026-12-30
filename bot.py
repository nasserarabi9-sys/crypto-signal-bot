
"""
CRYPTO SIGNAL BOT V5.2
OKX - 68 FIXED CANDIDATE SYMBOLS
ONLY 15m - SIGNALS ONLY

Strategy:
Breakout + Volume/Range Spike
+ Flexible Multi-candle Pullback (1..4)
+ A/B/C Three-candle FVG

Chronology:
Breakout -> Pullback -> A -> B(Push) -> C(Confirmation)

V5.2 CHANGES:
- More flexible breakout candle thresholds.
- Flexible pullback level tolerance.
- Limited pullback penetration allowance.
- Maximum one deeper penetration candle.
- Final pullback level recovery check.
- Detailed pullback diagnostics.

AUTO TRADING: OFF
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


VERSION = "V5.2-OKX-FLEX-PULLBACK-15M"

SYMBOLS = list(C.SYMBOLS)
TIMEFRAME = "15m"
TIMEFRAME_SECONDS = 900
DURATION_MS = TIMEFRAME_SECONDS * 1000

# V5.2 BREAKOUT THRESHOLDS
V52_BREAKOUT_MIN_BODY_RATIO = 0.45
V52_BREAKOUT_MIN_CLOSE_POSITION = 0.60

# V5.2 PULLBACK FLEXIBILITY
PULLBACK_BREACH_MULTIPLIER = 2.0
PULLBACK_MAX_DEEP_BREACH_CANDLES = 1
PULLBACK_RECLAIM_ALLOWANCE_ATR = 0.10


def cfg(name, default):
    return getattr(C, name, default)


TOKEN = (
    os.getenv("TELEGRAM_BOT_TOKEN")
    or os.getenv("BOT_TOKEN")
    or os.getenv("TELEGRAM_TOKEN")
    or os.getenv("TOKEN")
    or getattr(C, "TELEGRAM_BOT_TOKEN", "")
).strip()

BASE = getattr(C, "OKX_BASE_URL", "https://www.okx.com").rstrip("/")

INSTRUMENTS_URL = getattr(
    C,
    "OKX_INSTRUMENTS_URL",
    BASE + "/api/v5/public/instruments",
)

CANDLES_URL = getattr(
    C,
    "OKX_CANDLES_URL",
    BASE + "/api/v5/market/candles",
)

TG_BASE = f"https://api.telegram.org/bot{TOKEN}" if TOKEN else ""

STATE_PATH = Path(
    getattr(C, "STATE_FILE", "bot_state.json")
)

logging.basicConfig(
    level=getattr(
        logging,
        str(cfg("LOG_LEVEL", "INFO")).upper(),
        logging.INFO,
    ),
    format="%(asctime)s | %(levelname)s | %(message)s",
)

log = logging.getLogger("crypto-signal-bot")

HTTP = requests.Session()

HTTP.headers.update({
    "User-Agent": f"CryptoSignalBot/{VERSION}"
})


# =========================================================
# VALIDATION
# =========================================================

def validate_config():

    expected = int(cfg("EXPECTED_SYMBOL_COUNT", 68))

    if not TOKEN:
        raise RuntimeError("Telegram token missing.")

    if len(SYMBOLS) != expected:
        raise RuntimeError(
            f"Symbol count mismatch: {len(SYMBOLS)}/{expected}"
        )

    if not SYMBOLS or len(set(SYMBOLS)) != len(SYMBOLS):
        raise RuntimeError("Empty or duplicate symbols.")

    for symbol in SYMBOLS:

        if not isinstance(symbol, str) or not symbol.endswith("USDT"):
            raise RuntimeError(f"Invalid symbol: {symbol}")

    if list(cfg("TIMEFRAMES", ["15m"])) != ["15m"]:
        raise RuntimeError('TIMEFRAMES must be ["15m"].')

    if int(cfg("KLINES_LIMIT", 200)) < int(
        cfg("BREAKOUT_LOOKBACK", 20)
    ) + 60:
        raise RuntimeError("KLINES_LIMIT too small.")

    if not 0 <= float(cfg("MIN_SIGNAL_SCORE", 70)) <= 100:
        raise RuntimeError("Invalid MIN_SIGNAL_SCORE.")

    if float(cfg("FINAL_TP_R", 25)) <= float(
        cfg("TP2_R", 2)
    ):
        raise RuntimeError("FINAL_TP_R must exceed TP2_R.")

    if float(cfg("MIN_STOP_ATR", 0.15)) <= 0:
        raise RuntimeError("MIN_STOP_ATR must be positive.")

    if float(cfg("MAX_STOP_ATR", 2.5)) <= float(
        cfg("MIN_STOP_ATR", 0.15)
    ):
        raise RuntimeError("Invalid stop ATR range.")

    if not cfg("SIGNALS_ONLY", True) or cfg("AUTO_TRADING", False):
        raise RuntimeError("Safety configuration invalid.")

    for key in (
        "ENABLE_BREAKOUT",
        "ENABLE_SPIKE",
        "ENABLE_PULLBACK",
        "ENABLE_PUSH_GAP",
    ):

        if not cfg(key, True):
            raise RuntimeError(f"{key} must remain enabled.")


# =========================================================
# HELPERS
# =========================================================

def utc_day():

    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def safe_float(value, default=0.0):

    try:

        value = float(value)

        return value if math.isfinite(value) else default

    except (TypeError, ValueError):

        return default


def fmt_price(value):

    value = float(value)

    if value >= 1000:
        return f"{value:,.4f}".rstrip("0").rstrip(".")

    if value >= 1:
        return f"{value:.6f}".rstrip("0").rstrip(".")

    return f"{value:.10f}".rstrip("0").rstrip(".")


def symbol_to_inst_id(symbol):

    if not symbol.endswith("USDT"):
        raise ValueError(f"Invalid symbol: {symbol}")

    return f"{symbol[:-4]}-USDT-SWAP"


def request_json(url, params=None, timeout=None):

    attempts = max(
        1,
        int(cfg("API_RETRY_ATTEMPTS", 3)),
    )

    delay = float(cfg("API_RETRY_DELAY", 2))

    timeout = int(
        timeout or cfg("REQUEST_TIMEOUT", 20)
    )

    last_error = "unknown"

    for attempt in range(1, attempts + 1):

        try:

            response = HTTP.get(
                url,
                params=params,
                timeout=timeout,
            )

            if response.status_code in (418, 429):

                wait = min(30, delay * attempt * 2)

                log.warning(
                    "Rate limit. Waiting %.1fs",
                    wait,
                )

                time.sleep(wait)

                last_error = f"HTTP {response.status_code}"

                continue

            response.raise_for_status()

            data = response.json()

            if not isinstance(data, dict):
                raise ValueError("Invalid API response")

            return data

        except (
            requests.RequestException,
            ValueError,
        ) as exc:

            last_error = str(exc)

            log.warning(
                "Request %d/%d failed: %s",
                attempt,
                attempts,
                last_error,
            )

            if attempt < attempts:
                time.sleep(delay * attempt)

    raise RuntimeError(
        f"Request failed: {last_error}"
    )


def telegram_call(method, payload=None, timeout=15):

    if not TG_BASE:
        return None

    try:

        response = HTTP.post(
            f"{TG_BASE}/{method}",
            json=payload or {},
            timeout=timeout,
        )

        response.raise_for_status()

        data = response.json()

        if not data.get("ok"):

            log.warning(
                "Telegram error: %s",
                data.get("description"),
            )

            return None

        return data.get("result")

    except (
        requests.RequestException,
        ValueError,
    ) as exc:

        log.warning(
            "Telegram %s failed: %s",
            method,
            exc,
        )

        return None


# =========================================================
# STATE
# =========================================================

def load_state():

    state = {
        "chats": [],
        "offset": 0,
        "sent": [],
        "daily": {},
    }

    try:

        if STATE_PATH.exists():

            loaded = json.loads(
                STATE_PATH.read_text(encoding="utf-8")
            )

            if isinstance(loaded, dict):
                state.update(loaded)

    except Exception:

        log.exception("State loading failed")

    state["chats"] = list(dict.fromkeys(
        str(x) for x in state.get("chats", [])
    ))

    state["sent"] = list(
        state.get("sent", [])
    )

    if not isinstance(state.get("daily"), dict):
        state["daily"] = {}

    state["offset"] = int(
        state.get("offset", 0) or 0
    )

    return state


STATE = load_state()


def save_state():

    try:

        STATE_PATH.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        tmp = STATE_PATH.with_suffix(".tmp")

        tmp.write_text(
            json.dumps(
                STATE,
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

        tmp.replace(STATE_PATH)

    except Exception:

        log.exception("State save failed")


def daily_count():

    return int(
        STATE["daily"].get(utc_day(), 0)
    )


def increment_daily():

    today = utc_day()

    STATE["daily"][today] = (
        int(STATE["daily"].get(today, 0)) + 1
    )

    for old in sorted(STATE["daily"])[:-14]:
        STATE["daily"].pop(old, None)

    save_state()


def sent_key(signal):

    return (
        f"OKX|{signal['symbol']}|15m|{signal['side']}|"
        f"{signal['candle_open_ms']}"
    )


# =========================================================
# OKX MARKET DATA
# =========================================================

def get_exchange_symbols():

    data = request_json(
        INSTRUMENTS_URL,
        {"instType": "SWAP"},
    )

    if str(data.get("code", "0")) != "0":

        raise RuntimeError(
            f"OKX instruments error: {data.get('msg')}"
        )

    live = set()

    for item in data.get("data", []):

        inst_id = item.get("instId", "")

        if (
            item.get("state") == "live"
            and item.get("settleCcy") == "USDT"
            and item.get("ctType") == "linear"
            and inst_id.endswith("-USDT-SWAP")
        ):

            live.add(inst_id)

    available = [
        s for s in SYMBOLS
        if symbol_to_inst_id(s) in live
    ]

    unavailable = [
        s for s in SYMBOLS
        if s not in available
    ]

    log.info(
        "OKX universe | configured=%d | live=%d | unavailable=%d",
        len(SYMBOLS),
        len(available),
        len(unavailable),
    )

    for symbol in unavailable:

        log.warning(
            "Unavailable on OKX: %s",
            symbol,
        )

    if not available:
        raise RuntimeError(
            "No configured symbols available on OKX."
        )

    return available


def fetch_klines(symbol, limit):

    data = request_json(
        CANDLES_URL,
        {
            "instId": symbol_to_inst_id(symbol),
            "bar": "15m",
            "limit": str(min(300, int(limit))),
        },
    )

    if str(data.get("code", "0")) != "0":

        raise RuntimeError(
            f"OKX candles error: {data.get('msg')}"
        )

    now_ms = int(time.time() * 1000)

    by_open = {}

    for row in data.get("data", []):

        if len(row) < 9 or str(row[8]) != "1":
            continue

        opened = int(row[0])

        closed = opened + DURATION_MS - 1

        if closed >= now_ms:
            continue

        base_vol = safe_float(row[6])
        quote_vol = safe_float(row[7])

        by_open[opened] = {
            "open_time": opened,
            "open": safe_float(row[1]),
            "high": safe_float(row[2]),
            "low": safe_float(row[3]),
            "close": safe_float(row[4]),
            "volume": (
                quote_vol if quote_vol > 0 else base_vol
            ),
            "quote_volume": quote_vol,
            "close_time": closed,
        }

    return [
        by_open[k] for k in sorted(by_open)
    ]


def candles_are_contiguous(candles):

    if len(candles) < 2:
        return False

    return all(
        current["open_time"] - previous["open_time"]
        == DURATION_MS
        for previous, current in zip(
            candles,
            candles[1:],
        )
    )


# =========================================================
# INDICATORS
# =========================================================

def ema(values, period):

    if not values:
        return []

    alpha = 2.0 / (period + 1.0)

    output = [values[0]]

    for value in values[1:]:

        output.append(
            alpha * value
            + (1 - alpha) * output[-1]
        )

    return output


def rsi(values, period=14):

    if len(values) <= period:
        return None

    changes = [
        values[i] - values[i - 1]
        for i in range(1, len(values))
    ]

    gains = [
        max(x, 0) for x in changes
    ]

    losses = [
        max(-x, 0) for x in changes
    ]

    avg_gain = sum(gains[:period]) / period

    avg_loss = sum(losses[:period]) / period

    for i in range(period, len(changes)):

        avg_gain = (
            avg_gain * (period - 1) + gains[i]
        ) / period

        avg_loss = (
            avg_loss * (period - 1) + losses[i]
        ) / period

    if avg_loss == 0:
        return 100.0

    rs = avg_gain / avg_loss

    return 100.0 - 100.0 / (1.0 + rs)


def atr(candles, period=14):

    if len(candles) <= period:
        return None

    ranges = []

    for i in range(1, len(candles)):

        cur = candles[i]
        prev = candles[i - 1]

        ranges.append(max(
            cur["high"] - cur["low"],
            abs(cur["high"] - prev["close"]),
            abs(cur["low"] - prev["close"]),
        ))

    value = sum(ranges[:period]) / period

    for tr in ranges[period:]:

        value = (
            value * (period - 1) + tr
        ) / period

    return value


def candle_metrics(candle):

    span = max(
        candle["high"] - candle["low"],
        1e-12,
    )

    body = (
        abs(candle["close"] - candle["open"])
        / span
    )

    position = (
        candle["close"] - candle["low"]
    ) / span

    return span, body, position


# =========================================================
# DIAGNOSTICS
# =========================================================

DIAGNOSTIC_STAGES = (
    "BREAKOUT",
    "SPIKE",
    "PULLBACK",
    "PUSH_GAP",
    "CONFIRMATION",
    "TREND",
    "MOMENTUM",
    "STOP",
    "PULLBACK_DEPTH",
    "SCORE",
)


def new_diagnostics():

    return {
        "attempts": 0,
        "qualified": 0,
        "stages": {
            name: {
                "tested": 0,
                "passed": 0,
                "failed": 0,
            }
            for name in DIAGNOSTIC_STAGES
        },
        "failures": Counter(),
    }


def record_stage(stats, stage, passed, reason):

    item = stats["stages"][stage]

    item["tested"] += 1

    if passed:

        item["passed"] += 1

    else:

        item["failed"] += 1

        stats["failures"][reason] += 1


def diagnostic_line(stats):

    return " | ".join(
        f"{name}="
        f"{stats['stages'][name]['passed']}/"
        f"{stats['stages'][name]['tested']}"
        for name in DIAGNOSTIC_STAGES
    )


def log_diagnostics(symbol, stats):

    if not cfg("DIAGNOSTICS_ENABLED", True):
        return

    if cfg("DIAGNOSTICS_PER_SYMBOL", True):

        log.info(
            "%s 15m FUNNEL | attempts=%d | qualified=%d | %s",
            symbol,
            stats["attempts"],
            stats["qualified"],
            diagnostic_line(stats),
        )

        if (
            cfg("DIAGNOSTICS_REJECTION_DETAILS", True)
            and stats["failures"]
        ):

            log.info(
                "%s FIRST REJECTIONS | %s",
                symbol,
                " | ".join(
                    f"{name}={count}"
                    for name, count
                    in stats["failures"].most_common(20)
                ),
            )


def merge_diagnostics(target, source):

    target["attempts"] += source["attempts"]

    target["qualified"] += source["qualified"]

    target["failures"].update(
        source["failures"]
    )

    for stage in DIAGNOSTIC_STAGES:

        for key in (
            "tested",
            "passed",
            "failed",
        ):

            target["stages"][stage][key] += (
                source["stages"][stage][key]
            )


def log_market_diagnostics(stats, symbols_checked):

    if not cfg("DIAGNOSTICS_ENABLED", True):
        return

    if not cfg("DIAGNOSTICS_MARKET_SUMMARY", True):
        return

    log.info(
        "========== V5.2 MARKET FUNNEL =========="
    )

    log.info(
        "Symbols=%d | attempts=%d | qualified=%d",
        symbols_checked,
        stats["attempts"],
        stats["qualified"],
    )

    for stage in DIAGNOSTIC_STAGES:

        item = stats["stages"][stage]

        log.info(
            "FUNNEL | %s | tested=%d | passed=%d | failed=%d",
            stage,
            item["tested"],
            item["passed"],
            item["failed"],
        )

    if stats["failures"]:

        log.info(
            "FIRST REJECTIONS | %s",
            " | ".join(
                f"{name}={count}"
                for name, count
                in stats["failures"].most_common(30)
            ),
        )

    log.info(
        "========== END MARKET FUNNEL =========="
    )


# =========================================================
# STRATEGY HELPERS
# =========================================================

def calculate_spike(breakout, prior):

    avg_volume = (
        sum(x["volume"] for x in prior)
        / len(prior)
    )

    avg_range = (
        sum(
            x["high"] - x["low"]
            for x in prior
        )
        / len(prior)
    )

    volume_ratio = (
        breakout["volume"]
        / max(avg_volume, 1e-12)
    )

    range_ratio = (
        breakout["high"] - breakout["low"]
    ) / max(avg_range, 1e-12)

    volume_ok = (
        volume_ratio
        >= float(cfg("VOLUME_SPIKE_MULTIPLIER", 1.40))
    )

    range_ok = (
        range_ratio
        >= float(cfg("RANGE_SPIKE_MULTIPLIER", 1.15))
    )

    return (
        volume_ok and range_ok,
        volume_ratio,
        range_ratio,
    )


def check_breakout(breakout, level, side):

    _, body, position = candle_metrics(breakout)

    # V5.2: These values intentionally do not use
    # the older config.py breakout thresholds.

    min_body = V52_BREAKOUT_MIN_BODY_RATIO

    min_position = V52_BREAKOUT_MIN_CLOSE_POSITION

    if side == "LONG":

        if breakout["close"] <= level:
            return False, "BO_NO_CLOSE_ABOVE_LEVEL"

        if breakout["close"] <= breakout["open"]:
            return False, "BO_WRONG_CANDLE_COLOR"

        if body < min_body:
            return False, "BO_BODY_TOO_SMALL"

        if position < min_position:
            return False, "BO_CLOSE_POSITION_FAIL"

    else:

        if breakout["close"] >= level:
            return False, "BO_NO_CLOSE_BELOW_LEVEL"

        if breakout["close"] >= breakout["open"]:
            return False, "BO_WRONG_CANDLE_COLOR"

        if body < min_body:
            return False, "BO_BODY_TOO_SMALL"

        if 1 - position < min_position:
            return False, "BO_CLOSE_POSITION_FAIL"

    return True, "BREAKOUT_OK"


# =========================================================
# V5.2 FLEXIBLE PULLBACK ENGINE
# =========================================================

def check_flexible_pullback(
    pullback,
    breakout,
    level,
    side,
    volatility,
):

    tolerance = float(
        cfg("PULLBACK_TOLERANCE", 0.003)
    )

    reclaim_allowance = (
        volatility * PULLBACK_RECLAIM_ALLOWANCE_ATR
    )

    breach_allowance = max(
        level * tolerance * PULLBACK_BREACH_MULTIPLIER,
        reclaim_allowance,
    )

    last_pullback = pullback[-1]

    if side == "LONG":

        pullback_low = min(
            x["low"] for x in pullback
        )

        touched = any(
            x["low"] <= level * (1 + tolerance)
            for x in pullback
        )

        deep_breaches = sum(
            1
            for x in pullback
            if x["close"] < level - breach_allowance
        )

        # A limited wick penetration is accepted.
        # A final close too far below the broken level
        # is still rejected.

        final_reclaim_ok = (
            last_pullback["close"]
            >= level - reclaim_allowance
        )

        close_ok = (
            last_pullback["close"]
            < breakout["close"]
        )

        depth = max(
            0.0,
            (breakout["close"] - pullback_low)
            / volatility,
        )

        stop = min(
            pullback_low,
            level,
        ) * (
            1 - float(cfg("STOP_BUFFER", 0.005))
        )

    else:

        pullback_high = max(
            x["high"] for x in pullback
        )

        touched = any(
            x["high"] >= level * (1 - tolerance)
            for x in pullback
        )

        deep_breaches = sum(
            1
            for x in pullback
            if x["close"] > level + breach_allowance
        )

        final_reclaim_ok = (
            last_pullback["close"]
            <= level + reclaim_allowance
        )

        close_ok = (
            last_pullback["close"]
            > breakout["close"]
        )

        depth = max(
            0.0,
            (pullback_high - breakout["close"])
            / volatility,
        )

        stop = max(
            pullback_high,
            level,
        ) * (
            1 + float(cfg("STOP_BUFFER", 0.005))
        )

    if not touched:

        return {
            "ok": False,
            "reason": "PULLBACK_NOT_TOUCHED",
            "depth": depth,
            "stop": stop,
            "deep_breaches": deep_breaches,
        }

    if deep_breaches > PULLBACK_MAX_DEEP_BREACH_CANDLES:

        return {
            "ok": False,
            "reason": "PULLBACK_TOO_MANY_DEEP_BREACHES",
            "depth": depth,
            "stop": stop,
            "deep_breaches": deep_breaches,
        }

    if not final_reclaim_ok:

        return {
            "ok": False,
            "reason": "PULLBACK_FINAL_RECLAIM_FAIL",
            "depth": depth,
            "stop": stop,
            "deep_breaches": deep_breaches,
        }

    if not close_ok:

        return {
            "ok": False,
            "reason": "PULLBACK_CLOSE_INVALID",
            "depth": depth,
            "stop": stop,
            "deep_breaches": deep_breaches,
        }

    return {
        "ok": True,
        "reason": "PULLBACK_OK",
        "depth": depth,
        "stop": stop,
        "deep_breaches": deep_breaches,
    }


# =========================================================
# THREE-CANDLE FVG ENGINE
# A = First candle
# B = Displacement / Push candle
# C = Confirmation candle
# =========================================================

def check_push_fvg(
    candle_a,
    push,
    confirm,
    side,
    volatility,
):

    _, push_body, push_pos = candle_metrics(push)

    _, confirm_body, confirm_pos = candle_metrics(confirm)

    base_body = V52_BREAKOUT_MIN_BODY_RATIO

    base_pos = V52_BREAKOUT_MIN_CLOSE_POSITION

    push_min_body = float(
        cfg(
            "PUSH_MIN_BODY_RATIO",
            max(0.35, base_body * 0.75),
        )
    )

    push_min_pos = float(
        cfg(
            "PUSH_MIN_CLOSE_POSITION",
            max(0.60, base_pos - 0.07),
        )
    )

    confirm_min_body = float(
        cfg("FVG_CONFIRM_MIN_BODY_RATIO", 0.25)
    )

    confirm_min_pos = float(
        cfg("FVG_CONFIRM_MIN_CLOSE_POSITION", 0.55)
    )

    min_gap_atr = float(
        cfg("MIN_PUSH_GAP_ATR", 0.03)
    )

    if side == "LONG":

        gap = (
            confirm["low"] - candle_a["high"]
        )

        push_direction = (
            push["close"] > push["open"]
        )

        push_breaks_a = (
            push["high"] > candle_a["high"]
        )

        push_close_ok = (
            push_pos >= push_min_pos
        )

        confirm_direction = (
            confirm["close"] > confirm["open"]
        )

        confirm_close_ok = (
            confirm_pos >= confirm_min_pos
        )

    else:

        gap = (
            candle_a["low"] - confirm["high"]
        )

        push_direction = (
            push["close"] < push["open"]
        )

        push_breaks_a = (
            push["low"] < candle_a["low"]
        )

        push_close_ok = (
            (1 - push_pos) >= push_min_pos
        )

        confirm_direction = (
            confirm["close"] < confirm["open"]
        )

        confirm_close_ok = (
            (1 - confirm_pos) >= confirm_min_pos
        )

    gap_atr = gap / max(volatility, 1e-12)

    push_ok = (
        push_direction
        and push_breaks_a
        and push_body >= push_min_body
        and push_close_ok
    )

    fvg_ok = (
        gap > 0
        and gap_atr >= min_gap_atr
    )

    confirmation_ok = (
        confirm_direction
        and confirm_body >= confirm_min_body
        and confirm_close_ok
    )

    reasons = []

    if not push_direction:
        reasons.append("PUSH_WRONG_DIRECTION")

    if not push_breaks_a:
        reasons.append("PUSH_DID_NOT_BREAK_A")

    if push_body < push_min_body:
        reasons.append("PUSH_BODY_TOO_SMALL")

    if not push_close_ok:
        reasons.append("PUSH_CLOSE_POSITION_FAIL")

    if not fvg_ok:
        reasons.append("FVG_NOT_FOUND")

    if not confirmation_ok:
        reasons.append("FVG_CONFIRMATION_WEAK")

    return {
        "push_ok": push_ok,
        "fvg_ok": fvg_ok,
        "confirmation_ok": confirmation_ok,
        "gap": gap,
        "gap_atr": gap_atr,
        "push_body": push_body,
        "confirm_body": confirm_body,
        "reason": (
            "PUSH_FVG_OK"
            if not reasons
            else "+".join(reasons)
        ),
    }


# =========================================================
# MAIN STRATEGY ENGINE
# =========================================================

def analyze(symbol, candles):

    stats = new_diagnostics()

    lookback = int(
        cfg("BREAKOUT_LOOKBACK", 20)
    )

    max_pullback_bars = max(
        1,
        min(
            int(cfg("MAX_PULLBACK_BARS", 4)),
            8,
        ),
    )

    min_bars = max(
        lookback + 60,
        90,
    )

    if len(candles) < min_bars:

        reason = (
            f"INSUFFICIENT_CANDLES "
            f"{len(candles)}/{min_bars}"
        )

        stats["failures"][reason] += 1

        log_diagnostics(symbol, stats)

        return None, reason, stats

    if not candles_are_contiguous(candles):

        reason = "CANDLE_GAP_OR_DUPLICATE"

        stats["failures"][reason] += 1

        log_diagnostics(symbol, stats)

        return None, reason, stats

    candle_a = candles[-3]

    push = candles[-2]

    confirm = candles[-1]

    closes = [
        x["close"] for x in candles
    ]

    fast_values = ema(
        closes,
        int(cfg("EMA_FAST", 20)),
    )

    slow_values = ema(
        closes,
        int(cfg("EMA_SLOW", 50)),
    )

    slope_n = int(
        cfg("TREND_SLOPE_LOOKBACK", 5)
    )

    fast_now = fast_values[-1]

    slow_now = slow_values[-1]

    fast_then = fast_values[-1 - slope_n]

    momentum = rsi(
        closes,
        int(cfg("RSI_PERIOD", 14)),
    )

    volatility = atr(
        candles[:-1],
        int(cfg("ATR_PERIOD", 14)),
    )

    if (
        momentum is None
        or volatility is None
        or volatility <= 0
    ):

        reason = "INDICATOR_UNAVAILABLE"

        stats["failures"][reason] += 1

        log_diagnostics(symbol, stats)

        return None, reason, stats

    tolerance = float(
        cfg("PULLBACK_TOLERANCE", 0.003)
    )

    max_depth = float(
        cfg("MAX_PULLBACK_DEPTH", 1.40)
    )

    candidates = []

    a_index = len(candles) - 3

    first_index = max(
        lookback,
        a_index - max_pullback_bars - 1,
    )

    last_index = a_index - 2

    for breakout_index in range(
        first_index,
        last_index + 1,
    ):

        breakout = candles[breakout_index]

        pullback = candles[
            breakout_index + 1:a_index
        ]

        if not (
            1 <= len(pullback) <= max_pullback_bars
        ):
            continue

        sequence = (
            [breakout]
            + pullback
            + [candle_a, push, confirm]
        )

        if not candles_are_contiguous(sequence):
            continue

        prior = candles[
            breakout_index - lookback:
            breakout_index
        ]

        if len(prior) != lookback:
            continue

        prior_high = max(
            x["high"] for x in prior
        )

        prior_low = min(
            x["low"] for x in prior
        )

        avg_volume = (
            sum(x["volume"] for x in prior)
            / len(prior)
        )

        avg_range = (
            sum(
                x["high"] - x["low"]
                for x in prior
            )
            / len(prior)
        )

        if avg_volume <= 0 or avg_range <= 0:
            continue

        _, breakout_body, breakout_position = (
            candle_metrics(breakout)
        )

        spike_ok, volume_ratio, range_ratio = (
            calculate_spike(
                breakout,
                prior,
            )
        )

        _, pullback_body, pullback_position = (
            candle_metrics(pullback[-1])
        )

        for side in ("LONG", "SHORT"):

            if (
                side == "LONG"
                and not cfg("ENABLE_LONG", True)
            ):
                continue

            if (
                side == "SHORT"
                and not cfg("ENABLE_SHORT", True)
            ):
                continue

            stats["attempts"] += 1

            level = (
                prior_high
                if side == "LONG"
                else prior_low
            )

            # 1. BREAKOUT

            ok, reason = check_breakout(
                breakout,
                level,
                side,
            )

            record_stage(
                stats,
                "BREAKOUT",
                ok,
                reason,
            )

            if not ok:
                continue

            # 2. SPIKE

            if not spike_ok:

                reasons = []

                if volume_ratio < float(
                    cfg("VOLUME_SPIKE_MULTIPLIER", 1.40)
                ):
                    reasons.append(
                        "SPIKE_VOLUME_FAIL"
                    )

                if range_ratio < float(
                    cfg("RANGE_SPIKE_MULTIPLIER", 1.15)
                ):
                    reasons.append(
                        "SPIKE_RANGE_FAIL"
                    )

                record_stage(
                    stats,
                    "SPIKE",
                    False,
                    "+".join(reasons) or "SPIKE_FAIL",
                )

                continue

            record_stage(
                stats,
                "SPIKE",
                True,
                "SPIKE_OK",
            )

            # 3. FLEXIBLE PULLBACK

            pullback_result = check_flexible_pullback(
                pullback=pullback,
                breakout=breakout,
                level=level,
                side=side,
                volatility=volatility,
            )

            pullback_ok = pullback_result["ok"]

            record_stage(
                stats,
                "PULLBACK",
                pullback_ok,
                pullback_result["reason"],
            )

            if not pullback_ok:
                continue

            depth = pullback_result["depth"]

            stop = pullback_result["stop"]

            # 4. PUSH + THREE-CANDLE FVG

            push_fvg = check_push_fvg(
                candle_a,
                push,
                confirm,
                side,
                volatility,
            )

            gap_ok = (
                push_fvg["push_ok"]
                and push_fvg["fvg_ok"]
            )

            record_stage(
                stats,
                "PUSH_GAP",
                gap_ok,
                push_fvg["reason"],
            )

            if not gap_ok:
                continue

            # 5. CONFIRMATION

            confirmation_ok = (
                push_fvg["confirmation_ok"]
            )

            record_stage(
                stats,
                "CONFIRMATION",
                confirmation_ok,
                (
                    "CONFIRMATION_OK"
                    if confirmation_ok
                    else "CONFIRMATION_WEAK"
                ),
            )

            if not confirmation_ok:
                continue

            # 6. TREND

            if side == "LONG":

                trend_ok = (
                    confirm["close"] > fast_now
                    and fast_now > slow_now
                    and fast_now > fast_then
                )

            else:

                trend_ok = (
                    confirm["close"] < fast_now
                    and fast_now < slow_now
                    and fast_now < fast_then
                )

            record_stage(
                stats,
                "TREND",
                trend_ok,
                (
                    "TREND_OK"
                    if trend_ok
                    else "TREND_FAIL"
                ),
            )

            if not trend_ok:
                continue

            # 7. MOMENTUM

            if side == "LONG":

                momentum_ok = (
                    float(cfg("LONG_RSI_MIN", 50))
                    <= momentum
                    <= float(cfg("LONG_RSI_MAX", 75))
                )

                momentum_mid = 60.0

                directional_position = (
                    breakout_position
                )

            else:

                momentum_ok = (
                    float(cfg("SHORT_RSI_MIN", 25))
                    <= momentum
                    <= float(cfg("SHORT_RSI_MAX", 50))
                )

                momentum_mid = 40.0

                directional_position = (
                    1 - breakout_position
                )

            record_stage(
                stats,
                "MOMENTUM",
                momentum_ok,
                (
                    "MOMENTUM_OK"
                    if momentum_ok
                    else "MOMENTUM_FAIL"
                ),
            )

            if not momentum_ok:
                continue

            # 8. STOP / RISK

            entry = confirm["close"]

            if side == "LONG":

                risk = entry - stop

            else:

                risk = stop - entry

            if risk <= 0:

                stop_ok = False

                risk_atr = 0.0

                reason = "INVALID_RISK"

            else:

                risk_atr = risk / volatility

                if risk_atr < float(
                    cfg("MIN_STOP_ATR", 0.15)
                ):

                    stop_ok = False

                    reason = "STOP_TOO_TIGHT"

                elif risk_atr > float(
                    cfg("MAX_STOP_ATR", 2.5)
                ):

                    stop_ok = False

                    reason = "STOP_TOO_WIDE"

                else:

                    stop_ok = True

                    reason = "STOP_OK"

            record_stage(
                stats,
                "STOP",
                stop_ok,
                reason,
            )

            if not stop_ok:
                continue

            # 9. PULLBACK DEPTH

            depth_ok = depth <= max_depth

            record_stage(
                stats,
                "PULLBACK_DEPTH",
                depth_ok,
                (
                    "PULLBACK_DEPTH_OK"
                    if depth_ok
                    else "PULLBACK_TOO_DEEP"
                ),
            )

            if not depth_ok:
                continue

            # 10. SCORE

            breakout_strength = min(
                1.0,
                max(
                    0.0,
                    (
                        breakout_body
                        - V52_BREAKOUT_MIN_BODY_RATIO
                    ) / 0.3,
                ),
            )

            close_strength = min(
                1.0,
                max(
                    0.0,
                    (
                        directional_position
                        - V52_BREAKOUT_MIN_CLOSE_POSITION
                    ) / 0.2,
                ),
            )

            volume_threshold = max(
                float(
                    cfg("VOLUME_SPIKE_MULTIPLIER", 1.40)
                ),
                1e-9,
            )

            range_threshold = max(
                float(
                    cfg("RANGE_SPIKE_MULTIPLIER", 1.15)
                ),
                1e-9,
            )

            spike_strength = min(
                1.0,
                max(
                    0.0,
                    0.5 * (
                        volume_ratio / volume_threshold - 1
                    )
                    + 0.5 * (
                        range_ratio / range_threshold - 1
                    ),
                ),
            )

            pullback_strength = 1.0 - min(
                1.0,
                depth / max(max_depth, 1e-9),
            )

            gap_strength = min(
                1.0,
                max(
                    0.0,
                    push_fvg["gap_atr"] / 0.3,
                ),
            )

            trend_strength = min(
                1.0,
                abs(fast_now - slow_now)
                / max(volatility, 1e-12),
            )

            momentum_strength = max(
                0.0,
                1.0 - abs(
                    momentum - momentum_mid
                ) / 20.0,
            )

            score = round(
                20 * (
                    0.5 * breakout_strength
                    + 0.5 * close_strength
                )
                + 20 * spike_strength
                + 20 * pullback_strength
                + 20 * gap_strength
                + 10 * trend_strength
                + 10 * momentum_strength
            )

            score_ok = (
                score
                >= float(cfg("MIN_SIGNAL_SCORE", 70))
            )

            record_stage(
                stats,
                "SCORE",
                score_ok,
                (
                    "SCORE_OK"
                    if score_ok
                    else "SCORE_FAIL"
                ),
            )

            if not score_ok:
                continue

            direction = (
                1 if side == "LONG" else -1
            )

            candidates.append({

                "symbol": symbol,

                "timeframe": TIMEFRAME,

                "side": side,

                "score": score,

                "entry": entry,

                "stop": stop,

                "risk": risk,

                "tp1": (
                    entry
                    + direction
                    * risk
                    * float(cfg("TP1_R", 1))
                ),

                "tp2": (
                    entry
                    + direction
                    * risk
                    * float(cfg("TP2_R", 2))
                ),

                "final_tp": (
                    entry
                    + direction
                    * risk
                    * float(cfg("FINAL_TP_R", 25))
                ),

                "rsi": momentum,

                "volume_ratio": volume_ratio,

                "range_ratio": range_ratio,

                "gap_atr": push_fvg["gap_atr"],

                "risk_atr": risk_atr,

                "pullback_depth": depth,

                "pullback_bars": len(pullback),

                "pullback_deep_breaches": (
                    pullback_result["deep_breaches"]
                ),

                "candle_open_ms": confirm["open_time"],

                "candle_close_ms": confirm["close_time"],

            })

            stats["qualified"] += 1

    log_diagnostics(symbol, stats)

    if not candidates:

        return (
            None,
            "NO_VALID_SETUP | " + diagnostic_line(stats),
            stats,
        )

    candidates.sort(
        key=lambda x: (
            x["score"],
            x["candle_open_ms"],
        ),
        reverse=True,
    )

    return candidates[0], "QUALIFIED", stats


# =========================================================
# SIGNAL MESSAGE
# =========================================================

def build_signal_message(signal):

    emoji = (
        "🟢"
        if signal["side"] == "LONG"
        else "🔴"
    )

    close_time = datetime.fromtimestamp(
        signal["candle_close_ms"] / 1000,
        tz=timezone.utc,
    ).strftime("%Y-%m-%d %H:%M UTC")

    final_r = float(
        cfg("FINAL_TP_R", 25)
    )

    close_pct = int(
        cfg("TP2_CLOSE_PERCENT", 50)
    )

    be_text = (
        "پس از TP2، استاپ باقی‌مانده را به نقطه ورود منتقل کن."
        if cfg("MOVE_STOP_TO_BREAKEVEN", True)
        else "استاپ باقی‌مانده را طبق برنامه مدیریت کن."
    )

    return (
        f"{emoji} <b>سیگنال {signal['side']}</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"📌 نماد: <b>{html.escape(signal['symbol'])}</b>\n"
        f"⏱ تایم‌فریم: <b>15m</b>\n"
        f"⭐ امتیاز: <b>{signal['score']}/100</b>\n\n"
        f"🎯 ورود: <code>{fmt_price(signal['entry'])}</code>\n"
        f"🛑 حد ضرر: <code>{fmt_price(signal['stop'])}</code>\n"
        f"🥉 TP1 ({cfg('TP1_R', 1)}R): "
        f"<code>{fmt_price(signal['tp1'])}</code>\n"
        f"🥈 TP2 ({cfg('TP2_R', 2)}R): "
        f"<code>{fmt_price(signal['tp2'])}</code>\n"
        f"🏆 هدف نهایی ({final_r:g}R): "
        f"<code>{fmt_price(signal['final_tp'])}</code>\n\n"
        f"📋 مدیریت پوزیشن:\n"
        f"• در TP2، {close_pct}٪ پوزیشن را دستی ببند.\n"
        f"• {html.escape(be_text)}\n"
        f"• معاملات خودکار خاموش است.\n\n"
        f"RSI: {signal['rsi']:.1f}\n"
        f"Spike حجم: {signal['volume_ratio']:.2f}x\n"
        f"Spike دامنه: {signal['range_ratio']:.2f}x\n"
        f"FVG: {signal['gap_atr']:.2f} ATR\n"
        f"Risk: {signal['risk_atr']:.2f} ATR\n"
        f"Pullback: {signal['pullback_bars']} کندل\n"
        f"نفوذ عمیق پولبک: "
        f"{signal['pullback_deep_breaches']} کندل\n\n"
        f"🕒 کندل تأیید: {close_time}\n"
        f"⚠️ سیگنال تحلیلی است؛ قبل از تصمیم نمودار را بررسی کن."
    )


# =========================================================
# TELEGRAM COMMANDS
# =========================================================

def send_to_subscribers(message):

    chats = list(STATE["chats"])

    if not chats:

        log.info("No subscribers. Use /start.")

        return False

    delivered = False

    for chat_id in chats:

        result = telegram_call(
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": message,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
        )

        delivered = bool(result) or delivered

    return delivered


def handle_update(update):

    message = (
        update.get("message")
        or update.get("edited_message")
    )

    if not message:
        return

    chat_id = str(
        message.get("chat", {}).get("id", "")
    )

    text = (
        message.get("text") or ""
    ).strip()

    if not chat_id or not text:
        return

    command = (
        text.split()[0]
        .split("@")[0]
        .lower()
    )

    if command in ("/start", "/subscribe"):

        if chat_id not in STATE["chats"]:

            STATE["chats"].append(chat_id)

            save_state()

        telegram_call(
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": (
                    f"سلام! {VERSION} فعال است.\n"
                    "برای دریافت سیگنال عضو شدید."
                ),
            },
        )

    elif command == "/stop":

        STATE["chats"] = [
            x for x in STATE["chats"]
            if x != chat_id
        ]

        save_state()

        telegram_call(
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": "اشتراک سیگنال‌ها متوقف شد.",
            },
        )

    elif command == "/status":

        telegram_call(
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": (
                    f"{VERSION}\n"
                    "بازار: OKX USDT Perpetual\n"
                    f"نمادهای کاندید: {len(SYMBOLS)}\n"
                    "تایم‌فریم: فقط 15m\n"
                    f"حداقل امتیاز: "
                    f"{cfg('MIN_SIGNAL_SCORE', 70)}\n"
                    f"سیگنال امروز UTC: "
                    f"{daily_count()}/"
                    f"{cfg('MAX_SIGNALS_PER_DAY', 10)}\n"
                    f"مشترکان: {len(STATE['chats'])}\n"
                    "استراتژی: Breakout + Spike + "
                    "Flexible Pullback + Push + FVG\n"
                    "معاملات خودکار: خاموش"
                ),
            },
        )

    elif command == "/help":

        telegram_call(
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": (
                    "/start دریافت سیگنال\n"
                    "/status وضعیت ربات\n"
                    "/stop توقف دریافت سیگنال\n"
                    "/help راهنما"
                ),
            },
        )


def poll_telegram():

    if not TOKEN:
        return

    long_poll = int(
        cfg("TELEGRAM_LONG_POLL_SECONDS", 20)
    )

    result = telegram_call(
        "getUpdates",
        {
            "offset": STATE["offset"] + 1,
            "timeout": long_poll,
            "allowed_updates": [
                "message",
                "edited_message",
            ],
        },
        timeout=long_poll + 10,
    )

    if not isinstance(result, list):
        return

    for update in result:

        try:

            handle_update(update)

        except Exception:

            log.exception(
                "Telegram update handler failed"
            )

        STATE["offset"] = max(
            STATE["offset"],
            int(update.get("update_id", 0)),
        )

    save_state()


# =========================================================
# MARKET SCANNER
# =========================================================

def scan_market(available):

    log.info(
        "15m scan started | live=%d | candidates=%d | subscribers=%d",
        len(available),
        len(SYMBOLS),
        len(STATE["chats"]),
    )

    if not available:

        log.warning("No available symbols.")

        return

    found = 0

    checked = 0

    market_stats = new_diagnostics()

    for index, symbol in enumerate(
        available,
        1,
    ):

        try:

            log.info(
                "[%d/%d] Fetching 15m candles: %s",
                index,
                len(available),
                symbol,
            )

            candles = fetch_klines(
                symbol,
                int(cfg("KLINES_LIMIT", 200)),
            )

            log.info(
                "%s completed candles=%d",
                symbol,
                len(candles),
            )

            checked += 1

            signal, reason, stats = analyze(
                symbol,
                candles,
            )

            merge_diagnostics(
                market_stats,
                stats,
            )

            if signal is None:

                log.info(
                    "%s rejected | %s",
                    symbol,
                    reason,
                )

                time.sleep(
                    float(cfg("SCAN_SYMBOL_DELAY", 0.15))
                )

                continue

            found += 1

            log.info(
                "QUALIFIED %s %s score=%d entry=%s "
                "FVG=%.2fATR risk=%.2fATR",
                symbol,
                signal["side"],
                signal["score"],
                fmt_price(signal["entry"]),
                signal["gap_atr"],
                signal["risk_atr"],
            )

            key = sent_key(signal)

            if key in STATE["sent"]:

                log.info(
                    "Duplicate signal skipped: %s",
                    key,
                )

                time.sleep(
                    float(cfg("SCAN_SYMBOL_DELAY", 0.15))
                )

                continue

            if daily_count() >= int(
                cfg("MAX_SIGNALS_PER_DAY", 10)
            ):

                log.info(
                    "Daily delivery limit reached."
                )

                time.sleep(
                    float(cfg("SCAN_SYMBOL_DELAY", 0.15))
                )

                continue

            delivered = send_to_subscribers(
                build_signal_message(signal)
            )

            if delivered:

                STATE["sent"].append(key)

                max_saved = max(
                    1,
                    int(cfg("MAX_SAVED_SIGNAL_IDS", 500)),
                )

                STATE["sent"] = (
                    STATE["sent"][-max_saved:]
                )

                increment_daily()

                save_state()

                log.info(
                    "Signal delivered: %s %s score=%d",
                    symbol,
                    signal["side"],
                    signal["score"],
                )

            else:

                log.warning(
                    "Signal not delivered: %s",
                    key,
                )

            time.sleep(
                float(cfg("SCAN_SYMBOL_DELAY", 0.15))
            )

        except Exception:

            log.exception(
                "Scan failed for %s",
                symbol,
            )

    log_market_diagnostics(
        market_stats,
        checked,
    )

    log.info(
        "15m scan complete | candidates=%d | live=%d | "
        "checked=%d | qualified=%d | delivered_today=%d",
        len(SYMBOLS),
        len(available),
        checked,
        found,
        daily_count(),
    )


# =========================================================
# MAIN LOOP
# =========================================================

def main():

    validate_config()

    log.info(
        "%s starting",
        VERSION,
    )

    log.info(
        "Universe=%d | TF=15m | min_score=%s | "
        "daily_cap=%s | auto_trading=OFF",
        len(SYMBOLS),
        cfg("MIN_SIGNAL_SCORE", 70),
        cfg("MAX_SIGNALS_PER_DAY", 10),
    )

    log.info(
        "Strategy: Breakout + Spike + "
        "Flexible Pullback + Three-candle Push FVG"
    )

    log.info(
        "Breakout body=%.2f | close position=%.2f",
        V52_BREAKOUT_MIN_BODY_RATIO,
        V52_BREAKOUT_MIN_CLOSE_POSITION,
    )

    log.info(
        "Pullback max bars=%d | max depth=%.2f ATR | "
        "breach multiplier=%.1f | max deep breaches=%d | "
        "reclaim allowance=%.2f ATR",
        int(cfg("MAX_PULLBACK_BARS", 4)),
        float(cfg("MAX_PULLBACK_DEPTH", 1.40)),
        PULLBACK_BREACH_MULTIPLIER,
        PULLBACK_MAX_DEEP_BREACH_CANDLES,
        PULLBACK_RECLAIM_ALLOWANCE_ATR,
    )

    available = []

    next_universe = 0.0

    next_scan = 0.0

    scan_interval = max(
        30,
        int(cfg("SCAN_INTERVAL_SECONDS", 180)),
    )

    while True:

        try:

            now = time.time()

            if now >= next_universe:

                try:

                    refreshed = get_exchange_symbols()

                    available = refreshed

                    log.info(
                        "OKX universe refreshed: %d/%d",
                        len(available),
                        len(SYMBOLS),
                    )

                    next_universe = (
                        time.time()
                        + int(
                            cfg(
                                "UNIVERSE_CACHE_SECONDS",
                                1800,
                            )
                        )
                    )

                except Exception:

                    log.exception(
                        "Universe refresh failed; "
                        "retaining last known list."
                    )

                    next_universe = (
                        time.time()
                        + int(
                            cfg(
                                "UNIVERSE_RETRY_SECONDS",
                                60,
                            )
                        )
                    )

            poll_telegram()

            if time.time() >= next_scan:

                scan_market(available)

                next_scan = (
                    time.time() + scan_interval
                )

            time.sleep(1)

        except KeyboardInterrupt:

            log.info("Stopping bot.")

            save_state()

            break

        except Exception:

            log.exception(
                "Main loop error; retrying in 5 seconds."
            )

            time.sleep(5)


if __name__ == "__main__":

    main()
