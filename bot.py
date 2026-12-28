
"""
Crypto Signal Bot V4.1 — OKX Strict Quality Engine
OKX USDT-margined perpetual swaps | Telegram signals only | No auto-trading

Strategy:
Breakout + Spike + Pullback + Push Gap

Supported timeframes:
5m native, 10m synthesized from closed 5m candles, 15m native.

All strategy stages, trend and momentum are mandatory filters.
"""

import html
import json
import logging
import math
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Tuple

import requests
import config as C


VERSION = "V4.1-OKX"

EXPECTED_SYMBOLS = [
    "BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT",
    "DOGEUSDT", "LINKUSDT", "AVAXUSDT", "ADAUSDT", "SUIUSDT",
    "LTCUSDT", "NEARUSDT", "ENAUSDT", "ONDOUSDT", "AAVEUSDT",
]

SUPPORTED_TIMEFRAMES = {"5m": 300, "10m": 600, "15m": 900}
OKX_INTERVALS = {"5m": "5m", "15m": "15m"}

STATE_PATH = Path(getattr(C, "STATE_FILE", "bot_state.json"))

BASE_URL = getattr(
    C, "OKX_BASE_URL", "https://www.okx.com"
).rstrip("/")

EXCHANGE_INFO_URL = getattr(
    C, "OKX_INSTRUMENTS_URL",
    BASE_URL + "/api/v5/public/instruments"
)

KLINES_URL = getattr(
    C, "OKX_CANDLES_URL",
    BASE_URL + "/api/v5/market/candles"
)

OKX_INST_IDS = {
    symbol: f"{symbol[:-4]}-USDT-SWAP"
    for symbol in EXPECTED_SYMBOLS
}

# FIX: Read token from FadeHost environment OR config.py.
TELEGRAM_TOKEN = (
    os.getenv("TELEGRAM_BOT_TOKEN")
    or os.getenv("BOT_TOKEN")
    or os.getenv("TELEGRAM_TOKEN")
    or os.getenv("TOKEN")
    or getattr(C, "TELEGRAM_BOT_TOKEN", "")
).strip()

TELEGRAM_BASE = (
    f"https://api.telegram.org/bot{TELEGRAM_TOKEN}"
    if TELEGRAM_TOKEN else ""
)

logging.basicConfig(
    level=getattr(
        logging,
        str(getattr(C, "LOG_LEVEL", "INFO")).upper(),
        logging.INFO
    ),
    format="%(asctime)s | %(levelname)s | %(message)s",
)

log = logging.getLogger("crypto-signal-bot")

HTTP = requests.Session()
HTTP.headers.update({"User-Agent": f"CryptoSignalBot/{VERSION}"})


def cfg(name, default):
    return getattr(C, name, default)


def validate_config():
    if not TELEGRAM_TOKEN:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN is empty. Set it in FadeHost "
            "Environment Variables or config.py."
        )

    if list(cfg("FIXED_SYMBOLS", [])) != EXPECTED_SYMBOLS:
        raise RuntimeError(
            "FIXED_SYMBOLS must contain the exact 15 configured symbols."
        )

    if list(cfg("TIMEFRAMES", [])) != ["5m", "10m", "15m"]:
        raise RuntimeError(
            'TIMEFRAMES must be exactly ["5m", "10m", "15m"].'
        )

    if not (0 <= float(cfg("MIN_SIGNAL_SCORE", 70)) <= 100):
        raise RuntimeError("MIN_SIGNAL_SCORE must be between 0 and 100.")

    if int(cfg("KLINES_LIMIT", 200)) < int(
        cfg("BREAKOUT_LOOKBACK", 20)
    ) + 60:
        raise RuntimeError("KLINES_LIMIT is too small.")

    if float(cfg("TP1_R", 1)) <= 0:
        raise RuntimeError("TP1_R must be positive.")

    if float(cfg("TP2_R", 2)) <= 0:
        raise RuntimeError("TP2_R must be positive.")

    if float(cfg("FINAL_TP_R", 25)) <= float(cfg("TP2_R", 2)):
        raise RuntimeError("FINAL_TP_R must be greater than TP2_R.")

    if not 0 < float(cfg("PULLBACK_TOLERANCE", 0.003)) < 0.05:
        raise RuntimeError("PULLBACK_TOLERANCE is outside a sensible range.")

    if not 0 < float(cfg("STOP_BUFFER", 0.005)) < 0.05:
        raise RuntimeError("STOP_BUFFER is outside a sensible range.")

    if int(cfg("API_RETRY_ATTEMPTS", 3)) < 1:
        raise RuntimeError("API_RETRY_ATTEMPTS must be at least 1.")

    if int(cfg("MAX_SIGNALS_PER_DAY", 10)) < 1:
        raise RuntimeError("MAX_SIGNALS_PER_DAY must be at least 1.")


def now_ms():
    return int(time.time() * 1000)


def utc_day():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def fmt_price(value):
    if value >= 1000:
        return f"{value:,.4f}".rstrip("0").rstrip(".")
    if value >= 1:
        return f"{value:.6f}".rstrip("0").rstrip(".")
    return f"{value:.10f}".rstrip("0").rstrip(".")


def safe_float(value, default=0.0):
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (TypeError, ValueError):
        return default


def request_json(url, params=None, timeout=None):
    attempts = int(cfg("API_RETRY_ATTEMPTS", 3))
    delay = float(cfg("API_RETRY_DELAY", 2))
    timeout = int(timeout or cfg("REQUEST_TIMEOUT", 20))

    last_error = None

    for attempt in range(attempts):
        try:
            response = HTTP.get(
                url,
                params=params,
                timeout=timeout
            )

            if response.status_code in (418, 429):
                wait = min(30, delay * (attempt + 1) * 2)
                log.warning("OKX rate limit; waiting %.1fs", wait)
                time.sleep(wait)
                continue

            response.raise_for_status()
            return response.json()

        except (requests.RequestException, ValueError) as exc:
            last_error = exc

            if attempt + 1 < attempts:
                time.sleep(delay * (attempt + 1))

    raise RuntimeError(f"Request failed: {url} ({last_error})")


def telegram_call(method, payload=None, timeout=15):
    if not TELEGRAM_BASE:
        log.error("Telegram token is missing.")
        return None

    url = f"{TELEGRAM_BASE}/{method}"

    try:
        response = HTTP.post(
            url,
            json=payload or {},
            timeout=timeout
        )

        response.raise_for_status()
        data = response.json()

        if not data.get("ok"):
            log.warning("Telegram %s returned: %s", method, data)
            return None

        return data.get("result")

    except (requests.RequestException, ValueError) as exc:
        log.warning("Telegram %s failed: %s", method, exc)
        return None


def load_state():
    default = {
        "chats": [],
        "offset": 0,
        "sent": [],
        "daily": {}
    }

    try:
        if STATE_PATH.exists():
            raw = json.loads(
                STATE_PATH.read_text(encoding="utf-8")
            )

            if isinstance(raw, dict):
                default.update(raw)

    except Exception as exc:
        log.exception("Could not load state: %s", exc)

    default["chats"] = list(
        dict.fromkeys(
            str(x) for x in default.get("chats", [])
        )
    )

    default["sent"] = list(default.get("sent", []))

    if not isinstance(default.get("daily"), dict):
        default["daily"] = {}

    default["offset"] = int(default.get("offset", 0) or 0)

    return default


STATE = load_state()


def save_state():
    try:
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
                ensure_ascii=False,
                indent=2
            ),
            encoding="utf-8"
        )

        temp_path.replace(STATE_PATH)

    except Exception as exc:
        log.exception("Could not save state: %s", exc)


def sent_key(symbol, timeframe, side, candle_open_ms):
    return (
        f"OKX|{symbol}|{timeframe}|{side}|"
        f"{int(candle_open_ms)}"
    )


def was_sent(key):
    return key in set(STATE["sent"])


def mark_sent(key):
    STATE["sent"].append(key)

    max_ids = int(cfg("MAX_SAVED_SIGNAL_IDS", 500))
    STATE["sent"] = STATE["sent"][-max_ids:]

    save_state()


def daily_count():
    return int(STATE["daily"].get(utc_day(), 0))


def increment_daily():
    today = utc_day()

    STATE["daily"] = {
        today: int(STATE["daily"].get(today, 0)) + 1
    }

    save_state()


def get_exchange_symbols():
    payload = request_json(
        EXCHANGE_INFO_URL,
        params={"instType": "SWAP"}
    )

    if str(payload.get("code", "0")) != "0":
        raise RuntimeError(
            f"OKX instruments API error: "
            f"{payload.get('code')} {payload.get('msg')}"
        )

    available = set()

    for item in payload.get("data", []):
        inst_id = item.get("instId", "")

        if (
            inst_id in OKX_INST_IDS.values()
            and item.get("state") == "live"
            and item.get("settleCcy") == "USDT"
            and item.get("ctType") == "linear"
        ):
            for symbol, expected_id in OKX_INST_IDS.items():
                if inst_id == expected_id:
                    available.add(symbol)
                    break

    missing = [
        symbol
        for symbol in EXPECTED_SYMBOLS
        if symbol not in available
    ]

    if missing:
        log.warning(
            "Unavailable OKX symbols: %s",
            ", ".join(missing)
        )

    return available


def fetch_klines(symbol, interval, limit):
    if interval not in OKX_INTERVALS:
        raise ValueError(f"Unsupported interval: {interval}")

    inst_id = OKX_INST_IDS.get(symbol)

    if not inst_id:
        raise ValueError(f"Unknown symbol: {symbol}")

    payload = request_json(
        KLINES_URL,
        params={
            "instId": inst_id,
            "bar": OKX_INTERVALS[interval],
            "limit": str(min(300, int(limit)))
        }
    )

    if str(payload.get("code", "0")) != "0":
        raise RuntimeError(
            f"OKX candles API error: "
            f"{payload.get('code')} {payload.get('msg')}"
        )

    duration_ms = SUPPORTED_TIMEFRAMES[interval] * 1000
    current = now_ms()

    candles = []

    for row in reversed(payload.get("data", [])):
        if len(row) < 9 or str(row[8]) != "1":
            continue

        open_time = int(row[0])
        close_time = open_time + duration_ms - 1

        if close_time >= current:
            continue

        quote_volume = safe_float(row[7])
        base_volume = safe_float(row[6])

        candles.append({
            "open_time": open_time,
            "open": safe_float(row[1]),
            "high": safe_float(row[2]),
            "low": safe_float(row[3]),
            "close": safe_float(row[4]),
            "volume": (
                quote_volume if quote_volume > 0
                else base_volume
            ),
            "close_time": close_time,
            "quote_volume": quote_volume,
            "trades": 0,
            "taker_buy_base": 0.0,
            "taker_buy_quote": 0.0
        })

    return candles


def aggregate_5m_to_10m(candles_5m):
    groups = {}

    for candle in candles_5m:
        bucket = (
            candle["open_time"] // 600_000
        ) * 600_000

        groups.setdefault(bucket, []).append(candle)

    result = []

    for bucket in sorted(groups):
        pair = sorted(
            groups[bucket],
            key=lambda x: x["open_time"]
        )

        if len(pair) != 2:
            continue

        first, second = pair

        if first["open_time"] != bucket:
            continue

        if second["open_time"] != bucket + 300_000:
            continue

        if (
            second["close_time"] - first["open_time"]
            < 599_000
        ):
            continue

        result.append({
            "open_time": bucket,
            "open": first["open"],
            "high": max(first["high"], second["high"]),
            "low": min(first["low"], second["low"]),
            "close": second["close"],
            "volume": first["volume"] + second["volume"],
            "close_time": second["close_time"],
            "quote_volume": (
                first["quote_volume"]
                + second["quote_volume"]
            ),
            "trades": 0,
            "taker_buy_base": 0.0,
            "taker_buy_quote": 0.0
        })

    return result


def ema(values, period):
    if not values:
        return []

    alpha = 2.0 / (period + 1.0)
    out = [values[0]]

    for value in values[1:]:
        out.append(
            alpha * value + (1 - alpha) * out[-1]
        )

    return out


def rsi(values, period=14):
    if len(values) <= period:
        return None

    gains = []
    losses = []

    for i in range(1, len(values)):
        change = values[i] - values[i - 1]
        gains.append(max(change, 0.0))
        losses.append(max(-change, 0.0))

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

    return 100.0 - (100.0 / (1.0 + rs))


def atr(candles, period=14):
    if len(candles) <= period:
        return None

    trs = []

    for i in range(1, len(candles)):
        cur = candles[i]
        prev = candles[i - 1]

        trs.append(max(
            cur["high"] - cur["low"],
            abs(cur["high"] - prev["close"]),
            abs(cur["low"] - prev["close"])
        ))

    if len(trs) < period:
        return None

    value = sum(trs[:period]) / period

    for tr in trs[period:]:
        value = (
            value * (period - 1) + tr
        ) / period

    return value


def candle_metrics(candle):
    span = max(
        candle["high"] - candle["low"],
        1e-12
    )

    body_ratio = (
        abs(candle["close"] - candle["open"]) / span
    )

    close_position = (
        candle["close"] - candle["low"]
    ) / span

    return span, body_ratio, close_position


def analyze(symbol, timeframe, candles):
    lookback = int(cfg("BREAKOUT_LOOKBACK", 20))
    min_bars = max(lookback + 60, 90)

    if len(candles) < min_bars:
        return None

    breakout = candles[-3]
    pullback = candles[-2]
    confirm = candles[-1]

    prior = candles[-(lookback + 3):-3]

    if len(prior) != lookback:
        return None

    prior_high = max(x["high"] for x in prior)
    prior_low = min(x["low"] for x in prior)

    avg_volume = (
        sum(x["volume"] for x in prior) / len(prior)
    )

    avg_range = (
        sum(x["high"] - x["low"] for x in prior)
        / len(prior)
    )

    atr_value = atr(
        candles[:-1],
        int(cfg("ATR_PERIOD", 14))
    )

    if (
        not atr_value
        or atr_value <= 0
        or avg_volume <= 0
        or avg_range <= 0
    ):
        return None

    closes = [x["close"] for x in candles]

    fast_period = int(cfg("EMA_FAST", 20))
    slow_period = int(cfg("EMA_SLOW", 50))

    fast_values = ema(closes, fast_period)
    slow_values = ema(closes, slow_period)

    fast_now = fast_values[-1]
    slow_now = slow_values[-1]

    slope_lookback = int(
        cfg("TREND_SLOPE_LOOKBACK", 5)
    )

    fast_then = (
        fast_values[-1 - slope_lookback]
        if len(fast_values) > slope_lookback
        else fast_values[0]
    )

    momentum = rsi(
        closes,
        int(cfg("RSI_PERIOD", 14))
    )

    if momentum is None:
        return None

    b_range, b_body_ratio, b_close_pos = (
        candle_metrics(breakout)
    )

    _, _, _ = candle_metrics(pullback)

    _, c_body_ratio, c_close_pos = (
        candle_metrics(confirm)
    )

    volume_ratio = breakout["volume"] / avg_volume
    range_ratio = b_range / avg_range

    spike_ok = (
        volume_ratio >= float(
            cfg("VOLUME_SPIKE_MULTIPLIER", 1.5)
        )
        and range_ratio >= float(
            cfg("RANGE_SPIKE_MULTIPLIER", 1.2)
        )
    )

    min_body = float(cfg("MIN_BODY_RATIO", 0.55))
    min_close_pos = float(
        cfg("MIN_CLOSE_POSITION", 0.70)
    )

    tolerance = float(
        cfg("PULLBACK_TOLERANCE", 0.003)
    )

    min_gap_atr = float(
        cfg("MIN_PUSH_GAP_ATR", 0.03)
    )

    max_stop_atr = float(
        cfg("MAX_STOP_ATR", 2.5)
    )

    min_stop_atr = float(
        cfg("MIN_STOP_ATR", 0.15)
    )

    stop_buffer = float(
        cfg("STOP_BUFFER", 0.005)
    )

    candidates = []

    for side in ("LONG", "SHORT"):

        if side == "LONG" and not bool(
            cfg("ENABLE_LONG", True)
        ):
            continue

        if side == "SHORT" and not bool(
            cfg("ENABLE_SHORT", True)
        ):
            continue

        if side == "LONG":

            breakout_ok = (
                breakout["close"] > prior_high
                and breakout["close"] > breakout["open"]
                and b_body_ratio >= min_body
                and b_close_pos >= min_close_pos
            )

            level = prior_high

            trend_ok = (
                confirm["close"] > fast_now > slow_now
                and fast_now > fast_then
            )

            momentum_ok = (
                float(cfg("LONG_RSI_MIN", 50))
                <= momentum
                <= float(cfg("LONG_RSI_MAX", 75))
            )

            pullback_touch = (
                pullback["low"] <= level * (1 + tolerance)
            )

            pullback_holds = (
                pullback["close"] >= level
                and pullback["close"] < breakout["close"]
            )

            pullback_depth = max(
                0.0,
                (
                    breakout["close"] - pullback["low"]
                ) / max(
                    breakout["close"] - level,
                    1e-12
                )
            )

            push_gap = confirm["low"] - breakout["high"]

            confirm_direction = (
                confirm["close"] > confirm["open"]
            )

            confirm_quality = (
                c_body_ratio >= min_body
                and c_close_pos >= min_close_pos
            )

            stop_base = min(pullback["low"], level)
            stop = stop_base * (1 - stop_buffer)

            risk = confirm["close"] - stop

        else:

            breakout_ok = (
                breakout["close"] < prior_low
                and breakout["close"] < breakout["open"]
                and b_body_ratio >= min_body
                and (1 - b_close_pos) >= min_close_pos
            )

            level = prior_low

            trend_ok = (
                confirm["close"] < fast_now < slow_now
                and fast_now < fast_then
            )

            momentum_ok = (
                float(cfg("SHORT_RSI_MIN", 25))
                <= momentum
                <= float(cfg("SHORT_RSI_MAX", 50))
            )

            pullback_touch = (
                pullback["high"] >= level * (1 - tolerance)
            )

            pullback_holds = (
                pullback["close"] <= level
                and pullback["close"] > breakout["close"]
            )

            pullback_depth = max(
                0.0,
                (
                    pullback["high"] - breakout["close"]
                ) / max(
                    level - breakout["close"],
                    1e-12
                )
            )

            push_gap = breakout["low"] - confirm["high"]

            confirm_direction = (
                confirm["close"] < confirm["open"]
            )

            confirm_quality = (
                c_body_ratio >= min_body
                and (1 - c_close_pos) >= min_close_pos
            )

            stop_base = max(pullback["high"], level)
            stop = stop_base * (1 + stop_buffer)

            risk = stop - confirm["close"]

        gap_ok = (
            push_gap >= min_gap_atr * atr_value
        )

        if not bool(cfg("ENABLE_BREAKOUT", True)):
            continue

        if not breakout_ok:
            continue

        if not bool(cfg("ENABLE_SPIKE", True)):
            continue

        if not spike_ok:
            continue

        if not bool(cfg("ENABLE_PULLBACK", True)):
            continue

        if not (pullback_touch and pullback_holds):
            continue

        if not bool(cfg("ENABLE_PUSH_GAP", True)):
            continue

        if not (
            gap_ok
            and confirm_direction
            and confirm_quality
        ):
            continue

        if not trend_ok or not momentum_ok:
            continue

        if risk <= 0:
            continue

        risk_atr = risk / atr_value

        if (
            risk_atr < min_stop_atr
            or risk_atr > max_stop_atr
        ):
            continue

        if pullback_depth > float(
            cfg("MAX_PULLBACK_DEPTH", 1.25)
        ):
            continue

        breakout_strength = min(
            1.0,
            max(
                0.0,
                (b_body_ratio - min_body) / 0.30
            )
        )

        close_strength = min(
            1.0,
            max(
                0.0,
                (b_close_pos - min_close_pos) / 0.20
            )
        )

        if side == "SHORT":
            close_strength = min(
                1.0,
                max(
                    0.0,
                    (
                        (1 - b_close_pos)
                        - min_close_pos
                    ) / 0.20
                )
            )

        spike_strength = min(
            1.0,
            0.5 * (
                volume_ratio
                / max(
                    float(
                        cfg("VOLUME_SPIKE_MULTIPLIER", 1.5)
                    ),
                    1e-9
                ) - 1
            )
            + 0.5 * (
                range_ratio
                / max(
                    float(
                        cfg("RANGE_SPIKE_MULTIPLIER", 1.2)
                    ),
                    1e-9
                ) - 1
            )
        )

        pullback_strength = 1.0 - min(
            1.0,
            pullback_depth / max(
                float(cfg("MAX_PULLBACK_DEPTH", 1.25)),
                1e-9
            )
        )

        gap_strength = min(
            1.0,
            max(
                0.0,
                push_gap / max(atr_value * 0.30, 1e-12)
            )
        )

        trend_strength = min(
            1.0,
            abs(fast_now - slow_now)
            / max(atr_value, 1e-12)
        )

        momentum_mid = 60.0 if side == "LONG" else 40.0

        momentum_strength = max(
            0.0,
            1.0 - abs(momentum - momentum_mid) / 20.0
        )

        score = round(
            20 * (
                0.5 * breakout_strength
                + 0.5 * close_strength
            )
            + 20 * min(1.0, max(0.0, spike_strength))
            + 20 * pullback_strength
            + 20 * gap_strength
            + 10 * min(1.0, trend_strength)
            + 10 * momentum_strength
        )

        if score < float(cfg("MIN_SIGNAL_SCORE", 70)):
            continue

        entry = confirm["close"]
        direction = 1 if side == "LONG" else -1

        tp1 = entry + direction * risk * float(
            cfg("TP1_R", 1)
        )

        tp2 = entry + direction * risk * float(
            cfg("TP2_R", 2)
        )

        final_tp = entry + direction * risk * float(
            cfg("FINAL_TP_R", 25)
        )

        candidates.append({
            "symbol": symbol,
            "timeframe": timeframe,
            "side": side,
            "score": score,
            "entry": entry,
            "stop": stop,
            "risk": risk,
            "tp1": tp1,
            "tp2": tp2,
            "final_tp": final_tp,
            "rsi": momentum,
            "volume_ratio": volume_ratio,
            "range_ratio": range_ratio,
            "gap_atr": push_gap / atr_value,
            "risk_atr": risk_atr,
            "candle_open_ms": confirm["open_time"],
            "candle_close_ms": confirm["close_time"],
            "level": level
        })

    if not candidates:
        return None

    return max(
        candidates,
        key=lambda x: x["score"]
    )


def build_signal_message(signal):
    side_emoji = (
        "🟢" if signal["side"] == "LONG" else "🔴"
    )

    close_time = datetime.fromtimestamp(
        signal["candle_close_ms"] / 1000,
        tz=timezone.utc
    ).strftime("%Y-%m-%d %H:%M UTC")

    close_percent = int(
        cfg("TP2_CLOSE_PERCENT", 50)
    )

    final_r = float(
        cfg("FINAL_TP_R", 25)
    )

    breakeven_text = (
        "پس از رسیدن به TP2، استاپ باقی‌مانده را "
        "دستی به نقطه ورود منتقل کن."
        if bool(cfg("MOVE_STOP_TO_BREAKEVEN", True))
        else "مدیریت استاپ باقی‌مانده طبق برنامه دستی انجام شود."
    )

    return (
        f"{side_emoji} <b>سیگنال {signal['side']}</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"📌 نماد: <b>{html.escape(signal['symbol'])}</b>\n"
        f"⏱ تایم‌فریم: <b>{html.escape(signal['timeframe'])}</b>\n"
        f"⭐ امتیاز کیفیت: <b>{signal['score']}/100</b>\n\n"
        f"🎯 ورود: <code>{fmt_price(signal['entry'])}</code>\n"
        f"🛑 حد ضرر: <code>{fmt_price(signal['stop'])}</code>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🥉 TP1 ({cfg('TP1_R', 1)}R): "
        f"<code>{fmt_price(signal['tp1'])}</code>\n"
        f"🥈 TP2 ({cfg('TP2_R', 2)}R): "
        f"<code>{fmt_price(signal['tp2'])}</code>\n"
        f"🏆 هدف نهایی ({final_r:g}R): "
        f"<code>{fmt_price(signal['final_tp'])}</code>\n\n"
        f"📋 <b>مدیریت پوزیشن:</b>\n"
        f"• در TP2، دستی {close_percent}٪ پوزیشن را ببند.\n"
        f"• {html.escape(breakeven_text)}\n"
        f"• معاملات خودکار توسط ربات انجام نمی‌شود.\n\n"
        f"🔎 RSI: {signal['rsi']:.1f} | "
        f"حجم اسپایک: {signal['volume_ratio']:.2f}x\n"
        f"📏 گپ: {signal['gap_atr']:.2f} ATR | "
        f"ریسک: {signal['risk_atr']:.2f} ATR\n"
        f"🕒 کندل تأیید: {close_time}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"⚠️ فقط سیگنال تحلیلی؛ قبل از تصمیم، نمودار را بررسی کن."
    )


def send_to_subscribers(message):
    chats = list(STATE.get("chats", []))

    if not chats:
        return False

    delivered = False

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
            delivered = True

    return delivered


def handle_update(update):
    message = (
        update.get("message")
        or update.get("edited_message")
    )

    if not message:
        return

    chat = message.get("chat", {})
    chat_id = str(chat.get("id", ""))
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
                    f"سلام! ربات سیگنال کریپتو {VERSION} فعال شد.\n"
                    "سیگنال‌ها فقط پس از عبور از فیلترهای سخت‌گیرانه ارسال می‌شوند.\n"
                    "معامله خودکار فعال نیست.\n\n"
                    "دستورات: /status ، /help ، /stop"
                )
            }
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
                "text": "اشتراک سیگنال‌ها متوقف شد."
            }
        )

    elif command == "/status":

        telegram_call(
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": (
                    f"ربات: {VERSION}\n"
                    f"نمادها: {len(EXPECTED_SYMBOLS)} نماد ثابت\n"
                    f"تایم‌فریم‌ها: 5m / 10m* / 15m\n"
                    f"حداقل امتیاز: {cfg('MIN_SIGNAL_SCORE', 70)}\n"
                    f"سیگنال امروز (UTC): "
                    f"{daily_count()}/"
                    f"{cfg('MAX_SIGNALS_PER_DAY', 10)}\n"
                    f"مشترکان: {len(STATE['chats'])}\n"
                    "* تایم‌فریم 10 دقیقه از تجمیع دو کندل بسته‌شده 5 دقیقه‌ای ساخته می‌شود.\n"
                    "معامله خودکار: خاموش"
                )
            }
        )

    elif command == "/help":

        telegram_call(
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": (
                    "دستورات ربات:\n"
                    "/start - دریافت سیگنال‌ها\n"
                    "/status - وضعیت ربات\n"
                    "/stop - توقف دریافت سیگنال‌ها\n"
                    "/help - راهنما\n\n"
                    "این ربات فقط تحلیل و سیگنال ارسال می‌کند "
                    "و سفارش معاملاتی ثبت نمی‌کند."
                )
            }
        )


def poll_telegram():
    result = telegram_call(
        "getUpdates",
        {
            "offset": STATE["offset"] + 1,
            "timeout": int(
                cfg("TELEGRAM_LONG_POLL_SECONDS", 20)
            ),
            "allowed_updates": [
                "message",
                "edited_message"
            ]
        },
        timeout=int(
            cfg("TELEGRAM_LONG_POLL_SECONDS", 20)
        ) + 10
    )

    if not isinstance(result, list):
        return

    for update in result:
        try:
            handle_update(update)
        except Exception:
            log.exception("Error handling Telegram update")

        STATE["offset"] = max(
            STATE["offset"],
            int(update.get("update_id", 0))
        )

    save_state()


def scan_market(available_symbols):
    if not STATE["chats"]:
        return

    if daily_count() >= int(
        cfg("MAX_SIGNALS_PER_DAY", 10)
    ):
        return

    total = 0

    for symbol in EXPECTED_SYMBOLS:

        if symbol not in available_symbols:
            continue

        try:
            candles_5m = fetch_klines(
                symbol,
                "5m",
                int(cfg("KLINES_LIMIT", 200))
            )

            candles_10m = aggregate_5m_to_10m(
                candles_5m
            )

            candles_15m = fetch_klines(
                symbol,
                "15m",
                int(cfg("KLINES_LIMIT", 200))
            )

            data_by_tf = {
                "5m": candles_5m,
                "10m": candles_10m,
                "15m": candles_15m
            }

            for timeframe in cfg(
                "TIMEFRAMES",
                ["5m", "10m", "15m"]
            ):

                if daily_count() >= int(
                    cfg("MAX_SIGNALS_PER_DAY", 10)
                ):
                    break

                candles = data_by_tf.get(
                    timeframe,
                    []
                )

                signal = analyze(
                    symbol,
                    timeframe,
                    candles
                )

                if not signal:
                    continue

                key = sent_key(
                    signal["symbol"],
                    signal["timeframe"],
                    signal["side"],
                    signal["candle_open_ms"]
                )

                if was_sent(key):
                    continue

                message = build_signal_message(signal)

                if send_to_subscribers(message):
                    mark_sent(key)
                    increment_daily()
                    total += 1

                    log.info(
                        "Signal sent: %s %s %s score=%s",
                        symbol,
                        timeframe,
                        signal["side"],
                        signal["score"]
                    )

                else:
                    log.warning(
                        "Signal delivery failed: %s",
                        key
                    )

            time.sleep(
                float(cfg("SCAN_SYMBOL_DELAY", 0.15))
            )

        except Exception as exc:
            log.exception(
                "Scan failed for %s: %s",
                symbol,
                exc
            )

    if total:
        log.info(
            "Scan complete: %d signal(s) delivered",
            total
        )
    else:
        log.info("Scan complete: no qualifying signals")


def main():
    validate_config()

    log.info("%s starting", VERSION)

    log.info(
        "Universe=%d | TF=%s | min_score=%s | "
        "daily_cap=%s | auto_trading=OFF",
        len(EXPECTED_SYMBOLS),
        ",".join(cfg("TIMEFRAMES", [])),
        cfg("MIN_SIGNAL_SCORE", 70),
        cfg("MAX_SIGNALS_PER_DAY", 10)
    )

    available_symbols = set()
    next_universe_refresh = 0.0
    next_scan = 0.0

    while True:
        try:
            current = time.time()

            if current >= next_universe_refresh:

                try:
                    available_symbols = get_exchange_symbols()

                    log.info(
                        "OKX USDT perpetual swaps available: %d/%d",
                        len(available_symbols),
                        len(EXPECTED_SYMBOLS)
                    )

                    next_universe_refresh = (
                        current
                        + int(
                            cfg(
                                "UNIVERSE_CACHE_SECONDS",
                                1800
                            )
                        )
                    )

                except Exception:
                    log.exception(
                        "Could not refresh OKX swap universe"
                    )

                    next_universe_refresh = (
                        current
                        + int(
                            cfg(
                                "UNIVERSE_RETRY_SECONDS",
                                60
                            )
                        )
                    )

            poll_telegram()

            current = time.time()

            if current >= next_scan:
                scan_market(available_symbols)

                next_scan = (
                    time.time()
                    + int(
                        cfg("SCAN_INTERVAL_SECONDS", 180)
                    )
                )

        except KeyboardInterrupt:
            log.info("Stopping bot...")
            save_state()
            break

        except Exception:
            log.exception("Main loop error")
            time.sleep(5)


if __name__ == "__main__":
    main()
