"""
Crypto Signal Bot V4.3 — OKX Market Scanner
15 fixed OKX USDT linear perpetual swaps.
Signals only; no automatic trading.

Strategy:
Breakout + Spike + Multi-candle Pullback + Push Gap

Timeframes:
5m, synthesized 10m, 15m.

V4.3 improvements:
- Multi-candle pullback detection (1 to 4 candles by default).
- Push Gap uses the candle immediately before confirmation.
- Detailed rejection diagnostics.
- Closed-candle-only analysis.
- Strict trend, momentum, spike and risk filters.
- Telegram subscriber state and duplicate protection.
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


VERSION = "V4.3-OKX"

EXPECTED_SYMBOLS = [
    "BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT",
    "DOGEUSDT", "LINKUSDT", "AVAXUSDT", "ADAUSDT", "SUIUSDT",
    "LTCUSDT", "NEARUSDT", "ENAUSDT", "ONDOUSDT", "AAVEUSDT",
]

TF_SECONDS = {
    "5m": 300,
    "10m": 600,
    "15m": 900,
}

OKX_BAR = {
    "5m": "5m",
    "15m": "15m",
}

INST_IDS = {
    symbol: f"{symbol[:-4]}-USDT-SWAP"
    for symbol in EXPECTED_SYMBOLS
}


TOKEN = (
    os.getenv("TELEGRAM_BOT_TOKEN")
    or os.getenv("BOT_TOKEN")
    or os.getenv("TELEGRAM_TOKEN")
    or os.getenv("TOKEN")
    or getattr(C, "TELEGRAM_BOT_TOKEN", "")
).strip()

BASE = getattr(
    C,
    "OKX_BASE_URL",
    "https://www.okx.com",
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


# =========================================================
# CONFIGURATION HELPERS
# =========================================================

def cfg(name, default):
    return getattr(C, name, default)


def validate_config():

    if not TOKEN:
        raise RuntimeError(
            "Telegram token missing. "
            "Set TELEGRAM_BOT_TOKEN in host environment."
        )

    if list(cfg("FIXED_SYMBOLS", [])) != EXPECTED_SYMBOLS:
        raise RuntimeError(
            "FIXED_SYMBOLS in config.py must exactly match "
            "the 15 symbols in bot.py."
        )

    if list(cfg("TIMEFRAMES", [])) != [
        "5m", "10m", "15m"
    ]:
        raise RuntimeError(
            'TIMEFRAMES must be ["5m", "10m", "15m"].'
        )

    if int(cfg("KLINES_LIMIT", 200)) < (
        int(cfg("BREAKOUT_LOOKBACK", 20)) + 60
    ):
        raise RuntimeError("KLINES_LIMIT is too small.")

    if not 0 <= float(
        cfg("MIN_SIGNAL_SCORE", 70)
    ) <= 100:
        raise RuntimeError(
            "MIN_SIGNAL_SCORE must be between 0 and 100."
        )

    if float(cfg("FINAL_TP_R", 25)) <= float(
        cfg("TP2_R", 2)
    ):
        raise RuntimeError(
            "FINAL_TP_R must be greater than TP2_R."
        )

    if float(cfg("MIN_STOP_ATR", 0.15)) <= 0:
        raise RuntimeError("MIN_STOP_ATR must be positive.")

    if float(cfg("MAX_STOP_ATR", 2.5)) <= float(
        cfg("MIN_STOP_ATR", 0.15)
    ):
        raise RuntimeError(
            "MAX_STOP_ATR must exceed MIN_STOP_ATR."
        )


# =========================================================
# GENERAL HELPERS
# =========================================================

def utc_day():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def safe_float(value, default=0.0):

    try:
        x = float(value)

        if math.isfinite(x):
            return x

        return default

    except (TypeError, ValueError):
        return default


def fmt_price(x):

    if x >= 1000:
        return f"{x:,.4f}".rstrip("0").rstrip(".")

    if x >= 1:
        return f"{x:.6f}".rstrip("0").rstrip(".")

    return f"{x:.10f}".rstrip("0").rstrip(".")


def candle_metrics(c):

    span = max(
        c["high"] - c["low"],
        1e-12,
    )

    body_ratio = (
        abs(c["close"] - c["open"]) / span
    )

    close_position = (
        (c["close"] - c["low"]) / span
    )

    return span, body_ratio, close_position


# =========================================================
# HTTP REQUESTS
# =========================================================

def request_json(url, params=None, timeout=None):

    attempts = max(
        1,
        int(cfg("API_RETRY_ATTEMPTS", 3)),
    )

    delay = float(cfg("API_RETRY_DELAY", 2))

    timeout = int(
        timeout or cfg("REQUEST_TIMEOUT", 20)
    )

    last_error = "unknown error"

    for attempt in range(1, attempts + 1):

        try:

            response = HTTP.get(
                url,
                params=params,
                timeout=timeout,
            )

            if response.status_code in (418, 429):

                wait = min(
                    30,
                    delay * attempt * 2,
                )

                log.warning(
                    "OKX rate limit HTTP %s; retry in %.1fs",
                    response.status_code,
                    wait,
                )

                time.sleep(wait)

                last_error = (
                    f"HTTP {response.status_code} rate limit"
                )

                continue

            response.raise_for_status()

            data = response.json()

            if not isinstance(data, dict):
                raise ValueError(
                    "API response is not a JSON object"
                )

            return data

        except (
            requests.RequestException,
            ValueError,
        ) as exc:

            last_error = str(exc)

            log.warning(
                "HTTP request attempt %d/%d failed: %s",
                attempt,
                attempts,
                last_error,
            )

            if attempt < attempts:
                time.sleep(delay * attempt)

    raise RuntimeError(
        f"Request failed: {url}; {last_error}"
    )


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
# STATE MANAGEMENT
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
                STATE_PATH.read_text(
                    encoding="utf-8"
                )
            )

            if isinstance(loaded, dict):
                state.update(loaded)

    except Exception:

        log.exception(
            "State file could not be loaded; "
            "using fresh state"
        )

    state["chats"] = list(
        dict.fromkeys(
            str(x)
            for x in state.get("chats", [])
        )
    )

    state["sent"] = list(
        state.get("sent", [])
    )

    state["daily"] = (
        state.get("daily", {})
        if isinstance(state.get("daily"), dict)
        else {}
    )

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

        tmp = STATE_PATH.with_suffix(
            STATE_PATH.suffix + ".tmp"
        )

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

        log.exception(
            "Could not save bot state"
        )


def daily_count():

    return int(
        STATE["daily"].get(utc_day(), 0)
    )


def increment_daily():

    STATE["daily"] = {
        utc_day(): daily_count() + 1
    }

    save_state()


def sent_key(signal):

    return (
        f"OKX|{signal['symbol']}|"
        f"{signal['timeframe']}|"
        f"{signal['side']}|"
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
            f"OKX instruments error "
            f"{data.get('code')}: {data.get('msg')}"
        )

    available = set()

    expected_ids = set(INST_IDS.values())

    for item in data.get("data", []):

        iid = item.get("instId", "")

        if (
            iid in expected_ids
            and item.get("state") == "live"
            and item.get("settleCcy") == "USDT"
            and item.get("ctType") == "linear"
        ):

            for symbol, expected in INST_IDS.items():

                if iid == expected:
                    available.add(symbol)
                    break

    missing = [
        s for s in EXPECTED_SYMBOLS
        if s not in available
    ]

    if missing:

        log.warning(
            "Unavailable OKX instruments (%d): %s",
            len(missing),
            ", ".join(missing),
        )

    return available


def fetch_klines(symbol, timeframe, limit):

    if timeframe not in OKX_BAR:

        raise ValueError(
            f"Unsupported native OKX timeframe: {timeframe}"
        )

    inst_id = INST_IDS[symbol]

    data = request_json(
        CANDLES_URL,
        {
            "instId": inst_id,
            "bar": OKX_BAR[timeframe],
            "limit": str(
                min(300, int(limit))
            ),
        },
    )

    if str(data.get("code", "0")) != "0":

        raise RuntimeError(
            f"OKX candles error "
            f"{data.get('code')}: {data.get('msg')}"
        )

    duration_ms = TF_SECONDS[timeframe] * 1000

    now = int(time.time() * 1000)

    candles = []

    # OKX row:
    # ts, open, high, low, close,
    # vol, volCcy, volCcyQuote, confirm

    for row in reversed(data.get("data", [])):

        if len(row) < 9:
            continue

        # Only fully confirmed candles.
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
            "volume": (
                quote_vol
                if quote_vol > 0
                else base_vol
            ),
            "quote_volume": quote_vol,
            "close_time": closed,
        })

    # Ensure chronological order and unique timestamps.
    unique = {}

    for candle in candles:
        unique[candle["open_time"]] = candle

    return [
        unique[key]
        for key in sorted(unique)
    ]


# =========================================================
# 10-MINUTE CANDLE SYNTHESIS
# =========================================================

def aggregate_5m_to_10m(source):

    groups = {}

    for candle in source:

        bucket = (
            candle["open_time"] // 600_000
        ) * 600_000

        groups.setdefault(
            bucket,
            [],
        ).append(candle)

    result = []

    for bucket in sorted(groups):

        pair = sorted(
            groups[bucket],
            key=lambda x: x["open_time"],
        )

        if len(pair) != 2:
            continue

        first, second = pair

        # Both exact 5-minute slots must exist.
        if first["open_time"] != bucket:
            continue

        if second["open_time"] != bucket + 300_000:
            continue

        # Ensure the full 10-minute interval exists.
        if (
            second["close_time"]
            - first["open_time"]
            < 599_000
        ):
            continue

        result.append({
            "open_time": bucket,
            "open": first["open"],
            "high": max(
                first["high"],
                second["high"],
            ),
            "low": min(
                first["low"],
                second["low"],
            ),
            "close": second["close"],
            "volume": (
                first["volume"]
                + second["volume"]
            ),
            "quote_volume": (
                first["quote_volume"]
                + second["quote_volume"]
            ),
            "close_time": second["close_time"],
        })

    return result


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
        max(x, 0)
        for x in changes
    ]

    losses = [
        max(-x, 0)
        for x in changes
    ]

    avg_gain = (
        sum(gains[:period]) / period
    )

    avg_loss = (
        sum(losses[:period]) / period
    )

    for i in range(period, len(changes)):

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

    return 100.0 - (
        100.0 / (1.0 + rs)
    )


def atr(candles, period=14):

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
            ),
        )

        true_ranges.append(tr)

    value = (
        sum(true_ranges[:period]) / period
    )

    for tr in true_ranges[period:]:

        value = (
            value * (period - 1) + tr
        ) / period

    return value


# =========================================================
# STRATEGY HELPERS
# =========================================================

def failure_summary(failures):

    if not failures:
        return "NO_VALID_SETUP"

    ordered = failures.most_common(4)

    return " | ".join(
        f"{name}={count}"
        for name, count in ordered
    )


def calculate_spike(
    breakout,
    prior,
    avg_volume,
    avg_range,
):
    """
    Spike is measured against candles preceding
    the breakout candle, never against future candles.
    """

    volume_ratio = (
        breakout["volume"]
        / max(avg_volume, 1e-12)
    )

    range_value = (
        breakout["high"]
        - breakout["low"]
    )

    range_ratio = (
        range_value
        / max(avg_range, 1e-12)
    )

    volume_ok = (
        volume_ratio
        >= float(
            cfg("VOLUME_SPIKE_MULTIPLIER", 1.5)
        )
    )

    range_ok = (
        range_ratio
        >= float(
            cfg("RANGE_SPIKE_MULTIPLIER", 1.2)
        )
    )

    return (
        volume_ok and range_ok,
        volume_ratio,
        range_ratio,
    )


# =========================================================
# MAIN STRATEGY ENGINE V4.3
# =========================================================

def analyze(symbol, timeframe, candles):

    lookback = int(
        cfg("BREAKOUT_LOOKBACK", 20)
    )

    max_pullback_bars = int(
        cfg("MAX_PULLBACK_BARS", 4)
    )

    max_pullback_bars = max(
        1,
        min(max_pullback_bars, 8),
    )

    min_bars = max(
        lookback + 60,
        90,
    )

    if len(candles) < min_bars:

        return (
            None,
            f"INSUFFICIENT_CANDLES "
            f"{len(candles)}/{min_bars}",
        )

    # All candles received here are already closed.
    confirm = candles[-1]

    closes = [
        c["close"]
        for c in candles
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

    fast_then = fast_values[
        -1 - slope_n
    ]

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

    min_body = float(
        cfg("MIN_BODY_RATIO", 0.55)
    )

    min_position = float(
        cfg("MIN_CLOSE_POSITION", 0.70)
    )

    tolerance = float(
        cfg("PULLBACK_TOLERANCE", 0.003)
    )

    min_gap_atr = float(
        cfg("MIN_PUSH_GAP_ATR", 0.03)
    )

    stop_buffer = float(
        cfg("STOP_BUFFER", 0.005)
    )

    max_depth = float(
        cfg("MAX_PULLBACK_DEPTH", 1.25)
    )

    failures = Counter()
    candidates = []

    # -----------------------------------------------------
    # Search recent breakout candles.
    # A breakout may be followed by 1..N pullback candles.
    # The latest candle is always the confirmation candle.
    # -----------------------------------------------------

    first_breakout_index = max(
        lookback,
        len(candles) - max_pullback_bars - 2,
    )

    last_breakout_index = len(candles) - 2

    for breakout_index in range(
        first_breakout_index,
        last_breakout_index,
    ):

        breakout = candles[breakout_index]

        pullback_candles = candles[
            breakout_index + 1:-1
        ]

        if not pullback_candles:
            continue

        if len(pullback_candles) > max_pullback_bars:
            continue

        prior = candles[
            breakout_index - lookback:
            breakout_index
        ]

        if len(prior) != lookback:
            continue

        prior_high = max(
            x["high"]
            for x in prior
        )

        prior_low = min(
            x["low"]
            for x in prior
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
            failures["INVALID_BASELINE"] += 1
            continue

        _, breakout_body, breakout_position = (
            candle_metrics(breakout)
        )

        (
            spike_ok,
            volume_ratio,
            range_ratio,
        ) = calculate_spike(
            breakout,
            prior,
            avg_volume,
            avg_range,
        )

        _, confirm_body, confirm_position = (
            candle_metrics(confirm)
        )

        previous_pullback = pullback_candles[-1]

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

            # =============================================
            # LONG SETUP
            # =============================================

            if side == "LONG":

                level = prior_high

                breakout_ok = (
                    breakout["close"] > level
                    and breakout["close"] > breakout["open"]
                    and breakout_body >= min_body
                    and breakout_position >= min_position
                )

                if not cfg("ENABLE_BREAKOUT", True):
                    failures["BREAKOUT_DISABLED"] += 1
                    continue

                if not breakout_ok:
                    failures["BREAKOUT_FAIL"] += 1
                    continue

                if (
                    not cfg("ENABLE_SPIKE", True)
                    or not spike_ok
                ):
                    failures["SPIKE_FAIL"] += 1
                    continue

                # At least one pullback candle must touch
                # the broken resistance area.
                touched = any(
                    candle["low"]
                    <= level * (1 + tolerance)
                    for candle in pullback_candles
                )

                # No pullback candle may close materially
                # below the old breakout level.
                held = all(
                    candle["close"]
                    >= level * (1 - tolerance)
                    for candle in pullback_candles
                )

                pullback_close_ok = (
                    pullback_candles[-1]["close"]
                    < breakout["close"]
                )

                pullback_ok = (
                    touched
                    and held
                    and pullback_close_ok
                )

                if (
                    not cfg("ENABLE_PULLBACK", True)
                    or not pullback_ok
                ):
                    failures["PULLBACK_FAIL"] += 1
                    continue

                pullback_low = min(
                    x["low"]
                    for x in pullback_candles
                )

                breakout_extension = max(
                    breakout["close"] - level,
                    1e-12,
                )

                depth = max(
                    0.0,
                    (
                        breakout["close"]
                        - pullback_low
                    ) / breakout_extension,
                )

                # Bullish three-candle gap:
                # confirmation low above the final
                # pullback candle high.
                gap = (
                    confirm["low"]
                    - previous_pullback["high"]
                )

                direction_ok = (
                    confirm["close"]
                    > confirm["open"]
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

                directional_position = (
                    breakout_position
                )

            # =============================================
            # SHORT SETUP
            # =============================================

            else:

                level = prior_low

                breakout_ok = (
                    breakout["close"] < level
                    and breakout["close"] < breakout["open"]
                    and breakout_body >= min_body
                    and (1 - breakout_position) >= min_position
                )

                if not cfg("ENABLE_BREAKOUT", True):
                    failures["BREAKOUT_DISABLED"] += 1
                    continue

                if not breakout_ok:
                    failures["BREAKOUT_FAIL"] += 1
                    continue

                if (
                    not cfg("ENABLE_SPIKE", True)
                    or not spike_ok
                ):
                    failures["SPIKE_FAIL"] += 1
                    continue

                touched = any(
                    candle["high"]
                    >= level * (1 - tolerance)
                    for candle in pullback_candles
                )

                held = all(
                    candle["close"]
                    <= level * (1 + tolerance)
                    for candle in pullback_candles
                )

                pullback_close_ok = (
                    pullback_candles[-1]["close"]
                    > breakout["close"]
                )

                pullback_ok = (
                    touched
                    and held
                    and pullback_close_ok
                )

                if (
                    not cfg("ENABLE_PULLBACK", True)
                    or not pullback_ok
                ):
                    failures["PULLBACK_FAIL"] += 1
                    continue

                pullback_high = max(
                    x["high"]
                    for x in pullback_candles
                )

                breakout_extension = max(
                    level - breakout["close"],
                    1e-12,
                )

                depth = max(
                    0.0,
                    (
                        pullback_high
                        - breakout["close"]
                    ) / breakout_extension,
                )

                # Bearish three-candle gap:
                # confirmation high below the final
                # pullback candle low.
                gap = (
                    previous_pullback["low"]
                    - confirm["high"]
                )

                direction_ok = (
                    confirm["close"]
                    < confirm["open"]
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

                directional_position = (
                    1 - breakout_position
                )

            # =============================================
            # PUSH GAP CONFIRMATION
            # =============================================

            gap_atr = gap / volatility

            push_gap_ok = (
                gap_atr >= min_gap_atr
                and direction_ok
                and confirmation_ok
            )

            if (
                not cfg("ENABLE_PUSH_GAP", True)
                or not push_gap_ok
            ):
                failures["PUSH_GAP_FAIL"] += 1
                continue

            # =============================================
            # TREND AND MOMENTUM
            # =============================================

            if not trend_ok:
                failures["TREND_FAIL"] += 1
                continue

            if not momentum_ok:
                failures["MOMENTUM_FAIL"] += 1
                continue

            # =============================================
            # STOP AND RISK FILTERS
            # =============================================

            if risk <= 0:
                failures["INVALID_RISK"] += 1
                continue

            risk_atr = risk / volatility

            if (
                risk_atr
                < float(cfg("MIN_STOP_ATR", 0.15))
            ):
                failures["STOP_TOO_TIGHT"] += 1
                continue

            if (
                risk_atr
                > float(cfg("MAX_STOP_ATR", 2.5))
            ):
                failures["STOP_TOO_WIDE"] += 1
                continue

            if depth > max_depth:
                failures["PULLBACK_TOO_DEEP"] += 1
                continue

            # =============================================
            # QUALITY SCORE
            # =============================================

            breakout_strength = min(
                1.0,
                max(
                    0.0,
                    (breakout_body - min_body) / 0.30,
                ),
            )

            close_strength = min(
                1.0,
                max(
                    0.0,
                    (
                        directional_position
                        - min_position
                    ) / 0.20,
                ),
            )

            volume_threshold = max(
                float(
                    cfg("VOLUME_SPIKE_MULTIPLIER", 1.5)
                ),
                1e-9,
            )

            range_threshold = max(
                float(
                    cfg("RANGE_SPIKE_MULTIPLIER", 1.2)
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

            pullback_strength = (
                1.0
                - min(
                    1.0,
                    depth / max(max_depth, 1e-9),
                )
            )

            gap_strength = min(
                1.0,
                max(
                    0.0,
                    gap_atr / 0.30,
                ),
            )

            trend_strength = min(
                1.0,
                abs(
                    fast_now - slow_now
                ) / max(volatility, 1e-12),
            )

            momentum_strength = max(
                0.0,
                1.0
                - abs(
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

            if score < float(
                cfg("MIN_SIGNAL_SCORE", 70)
            ):
                failures["SCORE_FAIL"] += 1
                continue

            # =============================================
            # QUALIFIED SIGNAL
            # =============================================

            entry = confirm["close"]

            direction = (
                1 if side == "LONG" else -1
            )

            candidates.append({

                "symbol": symbol,
                "timeframe": timeframe,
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

                "gap_atr": gap_atr,
                "risk_atr": risk_atr,
                "pullback_depth": depth,

                "pullback_bars": len(
                    pullback_candles
                ),

                "candle_open_ms": (
                    confirm["open_time"]
                ),

                "candle_close_ms": (
                    confirm["close_time"]
                ),

            })

    if not candidates:

        return (
            None,
            failure_summary(failures),
        )

    # Prefer the highest score. If scores tie,
    # prefer the most recent breakout structure.
    candidates.sort(
        key=lambda x: (
            x["score"],
            x["candle_open_ms"],
        ),
        reverse=True,
    )

    return candidates[0], "QUALIFIED"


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

    if cfg("MOVE_STOP_TO_BREAKEVEN", True):

        be_text = (
            "پس از TP2، استاپ ۵۰٪ باقی‌مانده "
            "را به نقطه ورود منتقل کن."
        )

    else:

        be_text = (
            "استاپ باقی‌مانده را طبق برنامه مدیریت کن."
        )

    return (

        f"{emoji} <b>سیگنال {signal['side']}</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"

        f"📌 نماد: "
        f"<b>{html.escape(signal['symbol'])}</b>\n"

        f"⏱ تایم‌فریم: "
        f"<b>{signal['timeframe']}</b>\n"

        f"⭐ امتیاز: "
        f"<b>{signal['score']}/100</b>\n\n"

        f"🎯 ورود: "
        f"<code>{fmt_price(signal['entry'])}</code>\n"

        f"🛑 حد ضرر: "
        f"<code>{fmt_price(signal['stop'])}</code>\n"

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

        f"Spike حجم: "
        f"{signal['volume_ratio']:.2f}x\n"

        f"Spike دامنه: "
        f"{signal['range_ratio']:.2f}x\n"

        f"Gap: "
        f"{signal['gap_atr']:.2f} ATR\n"

        f"Risk: "
        f"{signal['risk_atr']:.2f} ATR\n"

        f"Pullback: "
        f"{signal['pullback_bars']} کندل\n\n"

        f"🕒 کندل تأیید: {close_time}\n"

        f"⚠️ سیگنال تحلیلی است؛ "
        f"قبل از تصمیم نمودار را بررسی کن."
    )


# =========================================================
# SIGNAL DELIVERY
# =========================================================

def send_to_subscribers(message):

    chats = list(STATE["chats"])

    if not chats:

        log.info(
            "Qualified signal found, but no Telegram "
            "subscribers; use /start in the bot chat."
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

        delivered = (
            bool(result) or delivered
        )

    return delivered


# =========================================================
# TELEGRAM COMMAND HANDLER
# =========================================================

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

                    f"نمادها: {len(EXPECTED_SYMBOLS)}\n"

                    f"تایم‌فریم‌ها: "
                    f"5m / 10m / 15m\n"

                    f"حداقل امتیاز: "
                    f"{cfg('MIN_SIGNAL_SCORE', 70)}\n"

                    f"سیگنال امروز UTC: "
                    f"{daily_count()}/"
                    f"{cfg('MAX_SIGNALS_PER_DAY', 10)}\n"

                    f"مشترکان: "
                    f"{len(STATE['chats'])}\n"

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

    result = telegram_call(
        "getUpdates",
        {
            "offset": STATE["offset"] + 1,
            "timeout": int(
                cfg("TELEGRAM_LONG_POLL_SECONDS", 20)
            ),
            "allowed_updates": [
                "message",
                "edited_message",
            ],
        },
        timeout=(
            int(
                cfg("TELEGRAM_LONG_POLL_SECONDS", 20)
            ) + 10
        ),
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
        "Market scan started | available=%d/%d | subscribers=%d",
        len(available),
        len(EXPECTED_SYMBOLS),
        len(STATE["chats"]),
    )

    if not available:

        log.warning(
            "Market scan skipped: "
            "OKX returned zero eligible instruments"
        )

        return

    found = 0
    checked = 0

    for index, symbol in enumerate(
        EXPECTED_SYMBOLS,
        1,
    ):

        if symbol not in available:

            log.warning(
                "[%d/%d] %s skipped: instrument unavailable",
                index,
                len(EXPECTED_SYMBOLS),
                symbol,
            )

            continue

        try:

            log.info(
                "[%d/%d] Fetching candles for %s",
                index,
                len(EXPECTED_SYMBOLS),
                symbol,
            )

            candles5 = fetch_klines(
                symbol,
                "5m",
                int(cfg("KLINES_LIMIT", 200)),
            )

            candles10 = aggregate_5m_to_10m(
                candles5
            )

            candles15 = fetch_klines(
                symbol,
                "15m",
                int(cfg("KLINES_LIMIT", 200)),
            )

            by_tf = {
                "5m": candles5,
                "10m": candles10,
                "15m": candles15,
            }

            log.info(
                "%s candle counts | 5m=%d | 10m=%d | 15m=%d",
                symbol,
                len(candles5),
                len(candles10),
                len(candles15),
            )

            for timeframe in cfg(
                "TIMEFRAMES",
                ["5m", "10m", "15m"],
            ):

                checked += 1

                candles = by_tf.get(
                    timeframe,
                    [],
                )

                signal, reason = analyze(
                    symbol,
                    timeframe,
                    candles,
                )

                if signal is None:

                    log.info(
                        "%s %s rejected | %s",
                        symbol,
                        timeframe,
                        reason,
                    )

                    continue

                found += 1

                log.info(
                    "QUALIFIED %s %s %s score=%d "
                    "entry=%s gap=%.2fATR risk=%.2fATR",
                    symbol,
                    timeframe,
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

                    continue

                if daily_count() >= int(
                    cfg("MAX_SIGNALS_PER_DAY", 10)
                ):

                    log.info(
                        "Daily delivery cap reached; "
                        "analysis continues."
                    )

                    continue

                delivered = send_to_subscribers(
                    build_signal_message(signal)
                )

                if delivered:

                    STATE["sent"].append(key)

                    STATE["sent"] = STATE["sent"][
                        -int(
                            cfg(
                                "MAX_SAVED_SIGNAL_IDS",
                                500,
                            )
                        ):
                    ]

                    increment_daily()

                    save_state()

                    log.info(
                        "Signal delivered: %s %s %s score=%d",
                        symbol,
                        timeframe,
                        signal["side"],
                        signal["score"],
                    )

                else:

                    log.warning(
                        "Qualified signal not delivered: %s "
                        "(no subscribers or Telegram error)",
                        key,
                    )

            time.sleep(
                float(
                    cfg("SCAN_SYMBOL_DELAY", 0.15)
                )
            )

        except Exception:

            log.exception(
                "Scan failed for %s; continuing with next symbol",
                symbol,
            )

    log.info(
        "Market scan complete | symbols=%d | "
        "timeframe_checks=%d | qualified=%d | delivered_today=%d",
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
        "Universe=%d | TF=%s | min_score=%s | "
        "daily_cap=%s | auto_trading=OFF",
        len(EXPECTED_SYMBOLS),
        ",".join(
            cfg("TIMEFRAMES", [])
        ),
        cfg("MIN_SIGNAL_SCORE", 70),
        cfg("MAX_SIGNALS_PER_DAY", 10),
    )

    log.info(
        "Strategy: Breakout + Spike + "
        "Multi-candle Pullback + Push Gap"
    )

    log.info(
        "Max pullback candles=%d",
        int(cfg("MAX_PULLBACK_BARS", 4)),
    )

    available = set()

    next_universe = 0.0
    next_scan = 0.0

    scan_interval = max(
        30,
        int(
            cfg("SCAN_INTERVAL_SECONDS", 180)
        ),
    )

    while True:

        try:

            now = time.time()

            if now >= next_universe:

                try:

                    available = get_exchange_symbols()

                    log.info(
                        "OKX USDT linear swaps available: %d/%d",
                        len(available),
                        len(EXPECTED_SYMBOLS),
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
                        "Could not refresh OKX instrument universe"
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

            # Telegram polling.
            poll_telegram()

            # Independent market scanner.
            if time.time() >= next_scan:

                scan_market(available)

                next_scan = (
                    time.time()
                    + scan_interval
                )

            time.sleep(1)

        except KeyboardInterrupt:

            log.info("Stopping bot")

            save_state()

            break

        except Exception:

            log.exception(
                "Main loop error; retrying in 5 seconds"
            )

            time.sleep(5)


if __name__ == "__main__":
    main()
