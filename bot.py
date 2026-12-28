"""
Crypto Signal Bot V4.6 — OKX FIXED 29

29 fixed USDT linear perpetual swaps.
ONLY 15m timeframe.
Signals only. No automatic trading.

Strategy:
Breakout + Spike + Multi-candle Pullback + Push Gap

Features:
- Detailed breakout rejection diagnostics.
- Closed-candle-only analysis.
- Volume and range spike.
- Multi-candle pullback.
- Push Gap confirmation.
- EMA trend + RSI momentum.
- ATR-based stop validation.
- TP1 / TP2 / Final TP.
- Telegram subscribers and duplicate protection.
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


VERSION = "V4.6-OKX-FIXED-29-15M"

SYMBOLS = list(C.SYMBOLS)

TIMEFRAME = "15m"
TIMEFRAME_SECONDS = 900

# =========================================================
# CONFIGURATION
# =========================================================

def cfg(name, default):
    return getattr(C, name, default)


TOKEN = (
    os.getenv("TELEGRAM_BOT_TOKEN")
    or os.getenv("BOT_TOKEN")
    or os.getenv("TELEGRAM_TOKEN")
    or os.getenv("TOKEN")
    or getattr(C, "TELEGRAM_BOT_TOKEN", "")
).strip()

BASE = getattr(
    C, "OKX_BASE_URL", "https://www.okx.com"
).rstrip("/")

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

TG_BASE = (
    f"https://api.telegram.org/bot{TOKEN}"
    if TOKEN else ""
)

STATE_PATH = Path(
    getattr(C, "STATE_FILE", "bot_state.json")
)

logging.basicConfig(
    level=getattr(
        logging,
        str(getattr(C, "LOG_LEVEL", "INFO")).upper(),
        logging.INFO,
    ),
    format="%(asctime)s | %(levelname)s | %(message)s",
)

log = logging.getLogger("crypto-signal-bot")

HTTP = requests.Session()
HTTP.headers.update({
    "User-Agent": f"CryptoSignalBot/{VERSION}"
})


def validate_config():

    if not TOKEN:
        raise RuntimeError(
            "Telegram token missing. Set TELEGRAM_BOT_TOKEN."
        )

    if len(SYMBOLS) != 29 or len(set(SYMBOLS)) != 29:
        raise RuntimeError(
            "The fixed symbol list must contain 29 unique symbols."
        )

    if "TONUSDT" in SYMBOLS:
        raise RuntimeError("TONUSDT must not be in the symbol list.")

    if list(cfg("TIMEFRAMES", [])) != ["15m"]:
        raise RuntimeError(
            'TIMEFRAMES must be exactly ["15m"].'
        )

    if int(cfg("KLINES_LIMIT", 200)) < (
        int(cfg("BREAKOUT_LOOKBACK", 20)) + 60
    ):
        raise RuntimeError("KLINES_LIMIT is too small.")

    if not 0 <= float(cfg("MIN_SIGNAL_SCORE", 70)) <= 100:
        raise RuntimeError("MIN_SIGNAL_SCORE must be between 0 and 100.")

    if float(cfg("FINAL_TP_R", 25)) <= float(cfg("TP2_R", 2)):
        raise RuntimeError("FINAL_TP_R must exceed TP2_R.")

    if float(cfg("MIN_STOP_ATR", 0.15)) <= 0:
        raise RuntimeError("MIN_STOP_ATR must be positive.")

    if float(cfg("MAX_STOP_ATR", 2.5)) <= float(cfg("MIN_STOP_ATR", 0.15)):
        raise RuntimeError("MAX_STOP_ATR must exceed MIN_STOP_ATR.")

    if not cfg("SIGNALS_ONLY", True):
        raise RuntimeError("SIGNALS_ONLY must remain True.")

    if cfg("AUTO_TRADING", False):
        raise RuntimeError("AUTO_TRADING must remain False.")


# =========================================================
# GENERAL HELPERS
# =========================================================

def utc_day():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def safe_float(value, default=0.0):
    try:
        x = float(value)
        return x if math.isfinite(x) else default
    except (TypeError, ValueError):
        return default


def fmt_price(x):
    if x >= 1000:
        return f"{x:,.4f}".rstrip("0").rstrip(".")
    if x >= 1:
        return f"{x:.6f}".rstrip("0").rstrip(".")
    return f"{x:.10f}".rstrip("0").rstrip(".")


def candle_metrics(c):
    span = max(c["high"] - c["low"], 1e-12)
    body_ratio = abs(c["close"] - c["open"]) / span
    close_position = (c["close"] - c["low"]) / span
    return span, body_ratio, close_position


def symbol_to_inst_id(symbol):
    if not symbol.endswith("USDT"):
        raise ValueError(f"Invalid USDT symbol: {symbol}")
    return f"{symbol[:-4]}-USDT-SWAP"


# =========================================================
# HTTP
# =========================================================

def request_json(url, params=None, timeout=None):

    attempts = max(1, int(cfg("API_RETRY_ATTEMPTS", 3)))
    delay = float(cfg("API_RETRY_DELAY", 2))
    timeout = int(timeout or cfg("REQUEST_TIMEOUT", 20))

    last_error = "unknown error"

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
                    "OKX rate limit HTTP %s; retry in %.1fs",
                    response.status_code,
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

        except (requests.RequestException, ValueError) as exc:
            last_error = str(exc)
            log.warning(
                "HTTP attempt %d/%d failed: %s",
                attempt, attempts, last_error,
            )

            if attempt < attempts:
                time.sleep(delay * attempt)

    raise RuntimeError(f"Request failed: {last_error}")


# =========================================================
# TELEGRAM
# =========================================================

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
                "Telegram %s rejected: %s",
                method,
                data.get("description", data),
            )
            return None

        return data.get("result")

    except (requests.RequestException, ValueError) as exc:
        log.warning("Telegram %s failed: %s", method, exc)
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
        log.exception("State file could not be loaded")

    state["chats"] = list(dict.fromkeys(
        str(x) for x in state.get("chats", [])
    ))

    state["sent"] = list(state.get("sent", []))

    if not isinstance(state.get("daily"), dict):
        state["daily"] = {}

    state["offset"] = int(state.get("offset", 0) or 0)

    return state


STATE = load_state()


def save_state():

    try:
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)

        tmp = STATE_PATH.with_suffix(
            STATE_PATH.suffix + ".tmp"
        )

        tmp.write_text(
            json.dumps(STATE, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        tmp.replace(STATE_PATH)

    except Exception:
        log.exception("Could not save state")


def daily_count():
    return int(STATE["daily"].get(utc_day(), 0))


def increment_daily():
    STATE["daily"] = {
        utc_day(): daily_count() + 1
    }
    save_state()


def sent_key(signal):
    return (
        f"OKX|{signal['symbol']}|15m|"
        f"{signal['side']}|{signal['candle_open_ms']}"
    )


# =========================================================
# OKX MARKET UNIVERSE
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

        if item.get("state") != "live":
            continue

        if item.get("settleCcy") != "USDT":
            continue

        if item.get("ctType") != "linear":
            continue

        if not inst_id.endswith("-USDT-SWAP"):
            continue

        live.add(inst_id)

    available = []

    for symbol in SYMBOLS:
        if symbol_to_inst_id(symbol) in live:
            available.append(symbol)
        else:
            log.warning(
                "Fixed symbol unavailable on OKX: %s",
                symbol,
            )

    log.info(
        "Fixed universe | configured=%d | live=%d",
        len(SYMBOLS), len(available),
    )

    if not available:
        raise RuntimeError("No configured symbols are live.")

    return available


# =========================================================
# 15-MINUTE CANDLES ONLY
# =========================================================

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

    duration_ms = TIMEFRAME_SECONDS * 1000
    now = int(time.time() * 1000)

    candles = []

    # OKX:
    # ts, open, high, low, close,
    # vol, volCcy, volCcyQuote, confirm

    for row in reversed(data.get("data", [])):

        if len(row) < 9:
            continue

        if str(row[8]) != "1":
            continue

        opened = int(row[0])
        closed = opened + duration_ms - 1

        if closed >= now:
            continue

        quote_vol = safe_float(row[7])
        base_vol = safe_float(row[6])

        candles.append({
            "open_time": opened,
            "open": safe_float(row[1]),
            "high": safe_float(row[2]),
            "low": safe_float(row[3]),
            "close": safe_float(row[4]),
            "volume": quote_vol if quote_vol > 0 else base_vol,
            "quote_volume": quote_vol,
            "close_time": closed,
        })

    unique = {
        c["open_time"]: c
        for c in candles
    }

    return [
        unique[key]
        for key in sorted(unique)
    ]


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
            alpha * value + (1 - alpha) * output[-1]
        )

    return output


def rsi(values, period=14):

    if len(values) <= period:
        return None

    changes = [
        values[i] - values[i - 1]
        for i in range(1, len(values))
    ]

    gains = [max(x, 0) for x in changes]
    losses = [max(-x, 0) for x in changes]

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
    return 100.0 - (100.0 / (1.0 + rs))


def atr(candles, period=14):

    if len(candles) <= period:
        return None

    ranges = []

    for i in range(1, len(candles)):

        current = candles[i]
        previous = candles[i - 1]

        tr = max(
            current["high"] - current["low"],
            abs(current["high"] - previous["close"]),
            abs(current["low"] - previous["close"]),
        )

        ranges.append(tr)

    value = sum(ranges[:period]) / period

    for tr in ranges[period:]:
        value = (
            value * (period - 1) + tr
        ) / period

    return value


# =========================================================
# DIAGNOSTICS
# =========================================================

def failure_summary(failures):

    if not failures:
        return "NO_VALID_SETUP"

    return " | ".join(
        f"{name}={count}"
        for name, count in failures.most_common(10)
    )


def log_diagnostics(symbol, failures, attempts):

    log.info(
        "%s 15m diagnostics | breakout_attempts=%d | %s",
        symbol,
        attempts,
        failure_summary(failures),
    )


# =========================================================
# SPIKE DETECTION
# =========================================================

def calculate_spike(breakout, prior):

    avg_volume = sum(
        x["volume"] for x in prior
    ) / len(prior)

    avg_range = sum(
        x["high"] - x["low"] for x in prior
    ) / len(prior)

    volume_ratio = (
        breakout["volume"] / max(avg_volume, 1e-12)
    )

    breakout_range = (
        breakout["high"] - breakout["low"]
    )

    range_ratio = (
        breakout_range / max(avg_range, 1e-12)
    )

    volume_ok = (
        volume_ratio >= float(
            cfg("VOLUME_SPIKE_MULTIPLIER", 1.5)
        )
    )

    range_ok = (
        range_ratio >= float(
            cfg("RANGE_SPIKE_MULTIPLIER", 1.2)
        )
    )

    return (
        volume_ok and range_ok,
        volume_ratio,
        range_ratio,
    )


# =========================================================
# BREAKOUT DIAGNOSTICS
# =========================================================

def check_breakout(breakout, level, side):

    _, body_ratio, close_position = candle_metrics(
        breakout
    )

    min_body = float(cfg("MIN_BODY_RATIO", 0.55))
    min_position = float(cfg("MIN_CLOSE_POSITION", 0.70))

    if side == "LONG":

        if breakout["close"] <= level:
            return False, "BO_NO_CLOSE_ABOVE_LEVEL"

        if breakout["close"] <= breakout["open"]:
            return False, "BO_WRONG_CANDLE_COLOR"

        if body_ratio < min_body:
            return False, "BO_BODY_TOO_SMALL"

        if close_position < min_position:
            return False, "BO_CLOSE_POSITION_FAIL"

    else:

        if breakout["close"] >= level:
            return False, "BO_NO_CLOSE_BELOW_LEVEL"

        if breakout["close"] >= breakout["open"]:
            return False, "BO_WRONG_CANDLE_COLOR"

        if body_ratio < min_body:
            return False, "BO_BODY_TOO_SMALL"

        if (1 - close_position) < min_position:
            return False, "BO_CLOSE_POSITION_FAIL"

    return True, "BREAKOUT_OK"


# =========================================================
# MAIN STRATEGY ENGINE
# =========================================================

def analyze(symbol, candles):

    lookback = int(cfg("BREAKOUT_LOOKBACK", 20))

    max_pullback_bars = max(
        1,
        min(int(cfg("MAX_PULLBACK_BARS", 4)), 8),
    )

    min_bars = max(lookback + 60, 90)

    if len(candles) < min_bars:
        return None, f"INSUFFICIENT_CANDLES {len(candles)}/{min_bars}"

    confirm = candles[-1]
    closes = [c["close"] for c in candles]

    fast_values = ema(
        closes,
        int(cfg("EMA_FAST", 20)),
    )

    slow_values = ema(
        closes,
        int(cfg("EMA_SLOW", 50)),
    )

    slope_n = int(cfg("TREND_SLOPE_LOOKBACK", 5))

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

    if momentum is None:
        return None, "RSI_UNAVAILABLE"

    if not volatility or volatility <= 0:
        return None, "INVALID_ATR"

    min_body = float(cfg("MIN_BODY_RATIO", 0.55))
    min_position = float(cfg("MIN_CLOSE_POSITION", 0.70))
    tolerance = float(cfg("PULLBACK_TOLERANCE", 0.003))
    min_gap_atr = float(cfg("MIN_PUSH_GAP_ATR", 0.03))
    stop_buffer = float(cfg("STOP_BUFFER", 0.005))
    max_depth = float(cfg("MAX_PULLBACK_DEPTH", 1.25))

    failures = Counter()
    candidates = []
    breakout_attempts = 0

    # Four most recent possible breakout candles.
    # Pullback must occur after breakout and before confirmation.
    first_index = max(
        lookback,
        len(candles) - max_pullback_bars - 2,
    )

    last_index = len(candles) - 2

    for breakout_index in range(first_index, last_index):

        breakout = candles[breakout_index]

        pullback = candles[
            breakout_index + 1:-1
        ]

        if not pullback:
            failures["NO_PULLBACK_CANDLES"] += 1
            continue

        if len(pullback) > max_pullback_bars:
            failures["TOO_MANY_PULLBACK_CANDLES"] += 1
            continue

        prior = candles[
            breakout_index - lookback:breakout_index
        ]

        if len(prior) != lookback:
            failures["INVALID_BREAKOUT_BASELINE"] += 1
            continue

        prior_high = max(x["high"] for x in prior)
        prior_low = min(x["low"] for x in prior)

        avg_volume = sum(
            x["volume"] for x in prior
        ) / len(prior)

        avg_range = sum(
            x["high"] - x["low"] for x in prior
        ) / len(prior)

        if avg_volume <= 0 or avg_range <= 0:
            failures["INVALID_BASELINE"] += 1
            continue

        _, breakout_body, breakout_position = candle_metrics(
            breakout
        )

        spike_ok, volume_ratio, range_ratio = calculate_spike(
            breakout, prior
        )

        _, confirm_body, confirm_position = candle_metrics(
            confirm
        )

        previous_pullback = pullback[-1]

        for side in ("LONG", "SHORT"):

            if side == "LONG" and not cfg("ENABLE_LONG", True):
                continue

            if side == "SHORT" and not cfg("ENABLE_SHORT", True):
                continue

            breakout_attempts += 1

            if not cfg("ENABLE_BREAKOUT", True):
                failures["BREAKOUT_DISABLED"] += 1
                continue

            level = (
                prior_high if side == "LONG"
                else prior_low
            )

            breakout_ok, breakout_reason = check_breakout(
                breakout, level, side
            )

            if not breakout_ok:
                failures[breakout_reason] += 1
                continue

            # SPIKE

            if not cfg("ENABLE_SPIKE", True):
                failures["SPIKE_DISABLED"] += 1
                continue

            if not spike_ok:
                if volume_ratio < float(
                    cfg("VOLUME_SPIKE_MULTIPLIER", 1.5)
                ):
                    failures["SPIKE_VOLUME_FAIL"] += 1

                if range_ratio < float(
                    cfg("RANGE_SPIKE_MULTIPLIER", 1.2)
                ):
                    failures["SPIKE_RANGE_FAIL"] += 1

                continue

            # PULLBACK

            if side == "LONG":

                touched = any(
                    candle["low"] <= level * (1 + tolerance)
                    for candle in pullback
                )

                held = all(
                    candle["close"] >= level * (1 - tolerance)
                    for candle in pullback
                )

                close_ok = (
                    pullback[-1]["close"] < breakout["close"]
                )

                pullback_low = min(
                    x["low"] for x in pullback
                )

                extension = max(
                    breakout["close"] - level,
                    1e-12,
                )

                depth = max(
                    0.0,
                    (breakout["close"] - pullback_low) / extension,
                )

                gap = (
                    confirm["low"] - previous_pullback["high"]
                )

                direction_ok = (
                    confirm["close"] > confirm["open"]
                )

                confirmation_ok = (
                    confirm_body >= min_body
                    and confirm_position >= min_position
                )

                trend_ok = (
                    confirm["close"] > fast_now
                    and fast_now > slow_now
                    and fast_now > fast_then
                )

                momentum_ok = (
                    float(cfg("LONG_RSI_MIN", 50))
                    <= momentum
                    <= float(cfg("LONG_RSI_MAX", 75))
                )

                stop = (
                    min(pullback_low, level)
                    * (1 - stop_buffer)
                )

                risk = confirm["close"] - stop
                momentum_mid = 60.0
                directional_position = breakout_position

            else:

                touched = any(
                    candle["high"] >= level * (1 - tolerance)
                    for candle in pullback
                )

                held = all(
                    candle["close"] <= level * (1 + tolerance)
                    for candle in pullback
                )

                close_ok = (
                    pullback[-1]["close"] > breakout["close"]
                )

                pullback_high = max(
                    x["high"] for x in pullback
                )

                extension = max(
                    level - breakout["close"],
                    1e-12,
                )

                depth = max(
                    0.0,
                    (pullback_high - breakout["close"]) / extension,
                )

                gap = (
                    previous_pullback["low"] - confirm["high"]
                )

                direction_ok = (
                    confirm["close"] < confirm["open"]
                )

                confirmation_ok = (
                    confirm_body >= min_body
                    and (1 - confirm_position) >= min_position
                )

                trend_ok = (
                    confirm["close"] < fast_now
                    and fast_now < slow_now
                    and fast_now < fast_then
                )

                momentum_ok = (
                    float(cfg("SHORT_RSI_MIN", 25))
                    <= momentum
                    <= float(cfg("SHORT_RSI_MAX", 50))
                )

                stop = (
                    max(pullback_high, level)
                    * (1 + stop_buffer)
                )

                risk = stop - confirm["close"]
                momentum_mid = 40.0
                directional_position = 1 - breakout_position

            pullback_ok = touched and held and close_ok

            if not cfg("ENABLE_PULLBACK", True):
                failures["PULLBACK_DISABLED"] += 1
                continue

            if not touched:
                failures["PULLBACK_NOT_TOUCHED"] += 1
                continue

            if not held:
                failures["PULLBACK_LEVEL_LOST"] += 1
                continue

            if not close_ok:
                failures["PULLBACK_CLOSE_INVALID"] += 1
                continue

            # PUSH GAP

            gap_atr = gap / volatility

            if not cfg("ENABLE_PUSH_GAP", True):
                failures["PUSH_GAP_DISABLED"] += 1
                continue

            if gap_atr < min_gap_atr:
                failures["PUSH_GAP_NOT_FOUND"] += 1
                continue

            if not direction_ok:
                failures["CONFIRMATION_WRONG_COLOR"] += 1
                continue

            if not confirmation_ok:
                failures["CONFIRMATION_CANDLE_WEAK"] += 1
                continue

            # TREND

            if not trend_ok:
                failures["TREND_FAIL"] += 1
                continue

            # MOMENTUM

            if not momentum_ok:
                failures["MOMENTUM_FAIL"] += 1
                continue

            # STOP / RISK

            if risk <= 0:
                failures["INVALID_RISK"] += 1
                continue

            risk_atr = risk / volatility

            if risk_atr < float(cfg("MIN_STOP_ATR", 0.15)):
                failures["STOP_TOO_TIGHT"] += 1
                continue

            if risk_atr > float(cfg("MAX_STOP_ATR", 2.5)):
                failures["STOP_TOO_WIDE"] += 1
                continue

            if depth > max_depth:
                failures["PULLBACK_TOO_DEEP"] += 1
                continue

            # QUALITY SCORE

            breakout_strength = min(
                1.0,
                max(0.0, (breakout_body - min_body) / 0.30),
            )

            close_strength = min(
                1.0,
                max(
                    0.0,
                    (directional_position - min_position) / 0.20,
                ),
            )

            volume_threshold = max(
                float(cfg("VOLUME_SPIKE_MULTIPLIER", 1.5)),
                1e-9,
            )

            range_threshold = max(
                float(cfg("RANGE_SPIKE_MULTIPLIER", 1.2)),
                1e-9,
            )

            spike_strength = min(
                1.0,
                max(
                    0.0,
                    0.5 * (volume_ratio / volume_threshold - 1)
                    + 0.5 * (range_ratio / range_threshold - 1),
                ),
            )

            pullback_strength = (
                1.0 - min(1.0, depth / max(max_depth, 1e-9))
            )

            gap_strength = min(
                1.0,
                max(0.0, gap_atr / 0.30),
            )

            trend_strength = min(
                1.0,
                abs(fast_now - slow_now) / max(volatility, 1e-12),
            )

            momentum_strength = max(
                0.0,
                1.0 - abs(momentum - momentum_mid) / 20.0,
            )

            score = round(
                20 * (0.5 * breakout_strength + 0.5 * close_strength)
                + 20 * spike_strength
                + 20 * pullback_strength
                + 20 * gap_strength
                + 10 * trend_strength
                + 10 * momentum_strength
            )

            if score < float(cfg("MIN_SIGNAL_SCORE", 70)):
                failures["SCORE_FAIL"] += 1
                continue

            # QUALIFIED SIGNAL

            entry = confirm["close"]
            direction = 1 if side == "LONG" else -1

            candidates.append({

                "symbol": symbol,
                "timeframe": TIMEFRAME,
                "side": side,
                "score": score,

                "entry": entry,
                "stop": stop,
                "risk": risk,

                "tp1": (
                    entry + direction * risk * float(cfg("TP1_R", 1))
                ),

                "tp2": (
                    entry + direction * risk * float(cfg("TP2_R", 2))
                ),

                "final_tp": (
                    entry + direction * risk * float(cfg("FINAL_TP_R", 25))
                ),

                "rsi": momentum,
                "volume_ratio": volume_ratio,
                "range_ratio": range_ratio,
                "gap_atr": gap_atr,
                "risk_atr": risk_atr,
                "pullback_depth": depth,
                "pullback_bars": len(pullback),

                "candle_open_ms": confirm["open_time"],
                "candle_close_ms": confirm["close_time"],
            })

    if not candidates:
        log_diagnostics(symbol, failures, breakout_attempts)
        return None, failure_summary(failures)

    candidates.sort(
        key=lambda x: (
            x["score"],
            x["candle_open_ms"],
        ),
        reverse=True,
    )

    log_diagnostics(symbol, failures, breakout_attempts)

    return candidates[0], "QUALIFIED"


# =========================================================
# SIGNAL MESSAGE
# =========================================================

def build_signal_message(signal):

    emoji = "🟢" if signal["side"] == "LONG" else "🔴"

    close_time = datetime.fromtimestamp(
        signal["candle_close_ms"] / 1000,
        tz=timezone.utc,
    ).strftime("%Y-%m-%d %H:%M UTC")

    final_r = float(cfg("FINAL_TP_R", 25))
    close_pct = int(cfg("TP2_CLOSE_PERCENT", 50))

    if cfg("MOVE_STOP_TO_BREAKEVEN", True):
        be_text = (
            "پس از TP2، استاپ باقی‌مانده را "
            "به نقطه ورود منتقل کن."
        )
    else:
        be_text = "استاپ باقی‌مانده را طبق برنامه مدیریت کن."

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
        f"Gap: {signal['gap_atr']:.2f} ATR\n"
        f"Risk: {signal['risk_atr']:.2f} ATR\n"
        f"Pullback: {signal['pullback_bars']} کندل\n\n"
        f"🕒 کندل تأیید: {close_time}\n"
        f"⚠️ سیگنال تحلیلی است؛ قبل از تصمیم نمودار را بررسی کن."
    )


# =========================================================
# SIGNAL DELIVERY
# =========================================================

def send_to_subscribers(message):

    chats = list(STATE["chats"])

    if not chats:
        log.info(
            "Qualified signal found, but no subscribers. Use /start."
        )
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


# =========================================================
# TELEGRAM COMMANDS
# =========================================================

def handle_update(update):

    message = (
        update.get("message")
        or update.get("edited_message")
    )

    if not message:
        return

    chat_id = str(message.get("chat", {}).get("id", ""))
    text = (message.get("text") or "").strip()

    if not chat_id or not text:
        return

    command = text.split()[0].split("@")[0].lower()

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
                    "برای دریافت سیگنال‌ها عضو شدید."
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
                "text": (
                    "اشتراک سیگنال‌ها متوقف شد؛ "
                    "موتور تحلیل بازار همچنان فعال می‌ماند."
                ),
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
                    f"نمادهای ثابت: {len(SYMBOLS)}\n"
                    "تایم‌فریم: فقط 15m\n"
                    f"حداقل امتیاز: {cfg('MIN_SIGNAL_SCORE', 70)}\n"
                    f"سیگنال امروز UTC: {daily_count()}/"
                    f"{cfg('MAX_SIGNALS_PER_DAY', 10)}\n"
                    f"مشترکان: {len(STATE['chats'])}\n"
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

    long_poll = int(cfg("TELEGRAM_LONG_POLL_SECONDS", 20))

    result = telegram_call(
        "getUpdates",
        {
            "offset": STATE["offset"] + 1,
            "timeout": long_poll,
            "allowed_updates": ["message", "edited_message"],
        },
        timeout=long_poll + 10,
    )

    if not isinstance(result, list):
        return

    for update in result:

        try:
            handle_update(update)

        except Exception:
            log.exception("Telegram update handler failed")

        STATE["offset"] = max(
            STATE["offset"],
            int(update.get("update_id", 0)),
        )

    save_state()


# =========================================================
# MARKET SCANNER — 15M ONLY
# =========================================================

def scan_market(available):

    log.info(
        "15m market scan started | symbols=%d | subscribers=%d",
        len(available),
        len(STATE["chats"]),
    )

    if not available:
        log.warning("Market scan skipped: no available symbols")
        return

    found = 0
    checked = 0

    for index, symbol in enumerate(available, 1):

        try:

            log.info(
                "[%d/%d] Fetching 15m candles for %s",
                index,
                len(available),
                symbol,
            )

            candles = fetch_klines(
                symbol,
                int(cfg("KLINES_LIMIT", 200)),
            )

            log.info(
                "%s 15m candle count=%d",
                symbol,
                len(candles),
            )

            checked += 1

            signal, reason = analyze(symbol, candles)

            if signal is None:
                log.info(
                    "%s 15m rejected | %s",
                    symbol,
                    reason,
                )
                continue

            found += 1

            log.info(
                "QUALIFIED %s 15m %s score=%d entry=%s "
                "gap=%.2fATR risk=%.2fATR",
                symbol,
                signal["side"],
                signal["score"],
                fmt_price(signal["entry"]),
                signal["gap_atr"],
                signal["risk_atr"],
            )

            key = sent_key(signal)

            if key in STATE["sent"]:
                log.info("Duplicate signal skipped: %s", key)
                continue

            if daily_count() >= int(cfg("MAX_SIGNALS_PER_DAY", 10)):
                log.info(
                    "Daily delivery cap reached; analysis continues."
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

                STATE["sent"] = STATE["sent"][-max_saved:]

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
                    "Qualified signal not delivered: %s",
                    key,
                )

            time.sleep(
                float(cfg("SCAN_SYMBOL_DELAY", 0.15))
            )

        except Exception:
            log.exception(
                "Scan failed for %s; continuing",
                symbol,
            )

    log.info(
        "15m scan complete | symbols=%d | checked=%d | "
        "qualified=%d | delivered_today=%d",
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

    log.info("%s starting", VERSION)

    log.info(
        "Universe=29 FIXED USDT linear swaps | TF=15m | "
        "min_score=%s | daily_cap=%s | auto_trading=OFF",
        cfg("MIN_SIGNAL_SCORE", 70),
        cfg("MAX_SIGNALS_PER_DAY", 10),
    )

    log.info(
        "Strategy: Breakout + Spike + Multi-candle Pullback + Push Gap"
    )

    log.info(
        "Max pullback candles=%d",
        int(cfg("MAX_PULLBACK_BARS", 4)),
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

                    available = get_exchange_symbols()

                    log.info(
                        "Fixed OKX universe available: %d/%d",
                        len(available),
                        len(SYMBOLS),
                    )

                    next_universe = (
                        time.time()
                        + int(cfg("UNIVERSE_CACHE_SECONDS", 1800))
                    )

                except Exception:

                    log.exception(
                        "Could not refresh fixed OKX universe"
                    )

                    next_universe = (
                        time.time()
                        + int(cfg("UNIVERSE_RETRY_SECONDS", 60))
                    )

            poll_telegram()

            if time.time() >= next_scan:

                scan_market(available)

                next_scan = time.time() + scan_interval

            time.sleep(1)

        except KeyboardInterrupt:

            log.info("Stopping bot")
            save_state()
            break

        except Exception:

            log.exception("Main loop error; retrying in 5 seconds")
            time.sleep(5)


if __name__ == "__main__":
    main()
