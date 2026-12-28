"""
Crypto Signal Bot V4.2 — OKX Market Scanner
15 fixed OKX USDT linear perpetual swaps.
Signals only; no automatic trading.
Strategy: Breakout + Spike + Pullback + Push Gap.
Timeframes: 5m, synthesized 10m, 15m.
"""

import html
import json
import logging
import math
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
import config as C

VERSION = "V4.2-OKX"
EXPECTED_SYMBOLS = [
    "BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT",
    "DOGEUSDT", "LINKUSDT", "AVAXUSDT", "ADAUSDT", "SUIUSDT",
    "LTCUSDT", "NEARUSDT", "ENAUSDT", "ONDOUSDT", "AAVEUSDT",
]
TF_SECONDS = {"5m": 300, "10m": 600, "15m": 900}
OKX_BAR = {"5m": "5m", "15m": "15m"}
INST_IDS = {s: f"{s[:-4]}-USDT-SWAP" for s in EXPECTED_SYMBOLS}

TOKEN = (
    os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("BOT_TOKEN")
    or os.getenv("TELEGRAM_TOKEN") or os.getenv("TOKEN")
    or getattr(C, "TELEGRAM_BOT_TOKEN", "")
).strip()

BASE = getattr(C, "OKX_BASE_URL", "https://www.okx.com").rstrip("/")
INSTRUMENTS_URL = getattr(C, "OKX_INSTRUMENTS_URL", BASE + "/api/v5/public/instruments")
CANDLES_URL = getattr(C, "OKX_CANDLES_URL", BASE + "/api/v5/market/candles")
TG_BASE = f"https://api.telegram.org/bot{TOKEN}" if TOKEN else ""
STATE_PATH = Path(getattr(C, "STATE_FILE", "bot_state.json"))

logging.basicConfig(
    level=getattr(logging, str(getattr(C, "LOG_LEVEL", "INFO")).upper(), logging.INFO),
    format="%(asctime)s | %(levelname)s | %(message)s",
)
log = logging.getLogger("crypto-signal-bot")
HTTP = requests.Session()
HTTP.headers.update({"User-Agent": f"CryptoSignalBot/{VERSION}"})


def cfg(name, default):
    return getattr(C, name, default)


def validate_config():
    if not TOKEN:
        raise RuntimeError("Telegram token missing. Set TELEGRAM_BOT_TOKEN in host environment.")
    if list(cfg("FIXED_SYMBOLS", [])) != EXPECTED_SYMBOLS:
        raise RuntimeError("FIXED_SYMBOLS in config.py must exactly match the 15 symbols in bot.py.")
    if list(cfg("TIMEFRAMES", [])) != ["5m", "10m", "15m"]:
        raise RuntimeError('TIMEFRAMES must be ["5m", "10m", "15m"].')
    if int(cfg("KLINES_LIMIT", 200)) < int(cfg("BREAKOUT_LOOKBACK", 20)) + 60:
        raise RuntimeError("KLINES_LIMIT is too small.")
    if not 0 <= float(cfg("MIN_SIGNAL_SCORE", 70)) <= 100:
        raise RuntimeError("MIN_SIGNAL_SCORE must be between 0 and 100.")
    if float(cfg("FINAL_TP_R", 25)) <= float(cfg("TP2_R", 2)):
        raise RuntimeError("FINAL_TP_R must be greater than TP2_R.")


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


def request_json(url, params=None, timeout=None):
    attempts = max(1, int(cfg("API_RETRY_ATTEMPTS", 3)))
    delay = float(cfg("API_RETRY_DELAY", 2))
    timeout = int(timeout or cfg("REQUEST_TIMEOUT", 20))
    last_error = "unknown error"

    for attempt in range(1, attempts + 1):
        try:
            response = HTTP.get(url, params=params, timeout=timeout)
            if response.status_code in (418, 429):
                wait = min(30, delay * attempt * 2)
                log.warning("OKX rate limit HTTP %s; retry in %.1fs", response.status_code, wait)
                time.sleep(wait)
                last_error = f"HTTP {response.status_code} rate limit"
                continue
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict):
                raise ValueError("API response is not a JSON object")
            return data
        except (requests.RequestException, ValueError) as exc:
            last_error = str(exc)
            log.warning("HTTP request attempt %d/%d failed: %s", attempt, attempts, last_error)
            if attempt < attempts:
                time.sleep(delay * attempt)
    raise RuntimeError(f"Request failed: {url}; {last_error}")


def telegram_call(method, payload=None, timeout=15):
    if not TG_BASE:
        return None
    try:
        r = HTTP.post(f"{TG_BASE}/{method}", json=payload or {}, timeout=timeout)
        r.raise_for_status()
        data = r.json()
        if not data.get("ok"):
            log.warning("Telegram %s rejected: %s", method, data.get("description", data))
            return None
        return data.get("result")
    except (requests.RequestException, ValueError) as exc:
        log.warning("Telegram %s failed: %s", method, exc)
        return None


def load_state():
    state = {"chats": [], "offset": 0, "sent": [], "daily": {}}
    try:
        if STATE_PATH.exists():
            loaded = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                state.update(loaded)
    except Exception:
        log.exception("State file could not be loaded; using fresh state")
    state["chats"] = list(dict.fromkeys(str(x) for x in state.get("chats", [])))
    state["sent"] = list(state.get("sent", []))
    state["daily"] = state.get("daily", {}) if isinstance(state.get("daily"), dict) else {}
    state["offset"] = int(state.get("offset", 0) or 0)
    return state


STATE = load_state()


def save_state():
    try:
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE_PATH.with_suffix(STATE_PATH.suffix + ".tmp")
        tmp.write_text(json.dumps(STATE, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(STATE_PATH)
    except Exception:
        log.exception("Could not save bot state")


def daily_count():
    return int(STATE["daily"].get(utc_day(), 0))


def increment_daily():
    STATE["daily"] = {utc_day(): daily_count() + 1}
    save_state()


def sent_key(s):
    return f"OKX|{s['symbol']}|{s['timeframe']}|{s['side']}|{s['candle_open_ms']}"


def get_exchange_symbols():
    data = request_json(INSTRUMENTS_URL, {"instType": "SWAP"})
    if str(data.get("code", "0")) != "0":
        raise RuntimeError(f"OKX instruments error {data.get('code')}: {data.get('msg')}")
    available = set()
    for item in data.get("data", []):
        iid = item.get("instId", "")
        if (
            iid in INST_IDS.values()
            and item.get("state") == "live"
            and item.get("settleCcy") == "USDT"
            and item.get("ctType") == "linear"
        ):
            for symbol, expected in INST_IDS.items():
                if iid == expected:
                    available.add(symbol)
                    break
    missing = [s for s in EXPECTED_SYMBOLS if s not in available]
    if missing:
        log.warning("Unavailable OKX instruments (%d): %s", len(missing), ", ".join(missing))
    return available


def fetch_klines(symbol, timeframe, limit):
    if timeframe not in OKX_BAR:
        raise ValueError(f"Unsupported native OKX timeframe: {timeframe}")
    inst_id = INST_IDS[symbol]
    data = request_json(
        CANDLES_URL,
        {"instId": inst_id, "bar": OKX_BAR[timeframe], "limit": str(min(300, int(limit)))},
    )
    if str(data.get("code", "0")) != "0":
        raise RuntimeError(f"OKX candles error {data.get('code')}: {data.get('msg')}")
    duration_ms = TF_SECONDS[timeframe] * 1000
    now = int(time.time() * 1000)
    candles = []
    # OKX row: ts,o,h,l,c,vol,volCcy,volCcyQuote,confirm
    for row in reversed(data.get("data", [])):
        if len(row) < 9 or str(row[8]) != "1":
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
    return candles


def aggregate_5m_to_10m(source):
    groups = {}
    for c in source:
        bucket = (c["open_time"] // 600_000) * 600_000
        groups.setdefault(bucket, []).append(c)
    result = []
    for bucket in sorted(groups):
        pair = sorted(groups[bucket], key=lambda x: x["open_time"])
        if len(pair) != 2:
            continue
        a, b = pair
        if a["open_time"] != bucket or b["open_time"] != bucket + 300_000:
            continue
        if b["close_time"] - a["open_time"] < 599_000:
            continue
        result.append({
            "open_time": bucket, "open": a["open"],
            "high": max(a["high"], b["high"]),
            "low": min(a["low"], b["low"]), "close": b["close"],
            "volume": a["volume"] + b["volume"],
            "quote_volume": a["quote_volume"] + b["quote_volume"],
            "close_time": b["close_time"],
        })
    return result


def ema(values, period):
    if not values:
        return []
    alpha = 2.0 / (period + 1.0)
    out = [values[0]]
    for value in values[1:]:
        out.append(alpha * value + (1 - alpha) * out[-1])
    return out


def rsi(values, period=14):
    if len(values) <= period:
        return None
    changes = [values[i] - values[i - 1] for i in range(1, len(values))]
    gains = [max(x, 0) for x in changes]
    losses = [max(-x, 0) for x in changes]
    ag, al = sum(gains[:period]) / period, sum(losses[:period]) / period
    for i in range(period, len(changes)):
        ag = (ag * (period - 1) + gains[i]) / period
        al = (al * (period - 1) + losses[i]) / period
    if al == 0:
        return 100.0
    return 100.0 - 100.0 / (1.0 + ag / al)


def atr(candles, period=14):
    if len(candles) <= period:
        return None
    trs = []
    for i in range(1, len(candles)):
        c, p = candles[i], candles[i - 1]
        trs.append(max(c["high"] - c["low"], abs(c["high"] - p["close"]), abs(c["low"] - p["close"])))
    value = sum(trs[:period]) / period
    for tr in trs[period:]:
        value = (value * (period - 1) + tr) / period
    return value


def candle_metrics(c):
    span = max(c["high"] - c["low"], 1e-12)
    return span, abs(c["close"] - c["open"]) / span, (c["close"] - c["low"]) / span


def analyze(symbol, timeframe, candles):
    lookback = int(cfg("BREAKOUT_LOOKBACK", 20))
    min_bars = max(lookback + 60, 90)
    if len(candles) < min_bars:
        return None, f"insufficient candles {len(candles)}/{min_bars}"

    breakout, pullback, confirm = candles[-3], candles[-2], candles[-1]
    prior = candles[-(lookback + 3):-3]
    if len(prior) != lookback:
        return None, "invalid breakout lookback"

    prior_high = max(x["high"] for x in prior)
    prior_low = min(x["low"] for x in prior)
    avg_volume = sum(x["volume"] for x in prior) / len(prior)
    avg_range = sum(x["high"] - x["low"] for x in prior) / len(prior)
    av = atr(candles[:-1], int(cfg("ATR_PERIOD", 14)))
    if not av or av <= 0 or avg_volume <= 0 or avg_range <= 0:
        return None, "invalid ATR/volume/range"

    closes = [x["close"] for x in candles]
    ef = ema(closes, int(cfg("EMA_FAST", 20)))
    es = ema(closes, int(cfg("EMA_SLOW", 50)))
    slope_n = int(cfg("TREND_SLOPE_LOOKBACK", 5))
    fast_now, slow_now = ef[-1], es[-1]
    fast_then = ef[-1 - slope_n] if len(ef) > slope_n else ef[0]
    mom = rsi(closes, int(cfg("RSI_PERIOD", 14)))
    if mom is None:
        return None, "RSI unavailable"

    br, body, close_pos = candle_metrics(breakout)
    _, confirm_body, confirm_pos = candle_metrics(confirm)
    vol_ratio = breakout["volume"] / avg_volume
    range_ratio = br / avg_range
    spike = (
        vol_ratio >= float(cfg("VOLUME_SPIKE_MULTIPLIER", 1.5))
        and range_ratio >= float(cfg("RANGE_SPIKE_MULTIPLIER", 1.2))
    )
    min_body = float(cfg("MIN_BODY_RATIO", 0.55))
    min_pos = float(cfg("MIN_CLOSE_POSITION", 0.70))
    tol = float(cfg("PULLBACK_TOLERANCE", 0.003))
    min_gap = float(cfg("MIN_PUSH_GAP_ATR", 0.03))
    stop_buffer = float(cfg("STOP_BUFFER", 0.005))
    candidates = []

    for side in ("LONG", "SHORT"):
        if side == "LONG" and not cfg("ENABLE_LONG", True):
            continue
        if side == "SHORT" and not cfg("ENABLE_SHORT", True):
            continue

        if side == "LONG":
            level = prior_high
            breakout_ok = breakout["close"] > level and breakout["close"] > breakout["open"] and body >= min_body and close_pos >= min_pos
            trend_ok = confirm["close"] > fast_now > slow_now and fast_now > fast_then
            momentum_ok = float(cfg("LONG_RSI_MIN", 50)) <= mom <= float(cfg("LONG_RSI_MAX", 75))
            touch = pullback["low"] <= level * (1 + tol)
            holds = pullback["close"] >= level and pullback["close"] < breakout["close"]
            depth = max(0.0, (breakout["close"] - pullback["low"]) / max(breakout["close"] - level, 1e-12))
            gap = confirm["low"] - breakout["high"]
            direction_ok = confirm["close"] > confirm["open"]
            confirm_ok = confirm_body >= min_body and confirm_pos >= min_pos
            stop = min(pullback["low"], level) * (1 - stop_buffer)
            risk = confirm["close"] - stop
            momentum_mid = 60.0
        else:
            level = prior_low
            breakout_ok = breakout["close"] < level and breakout["close"] < breakout["open"] and body >= min_body and (1 - close_pos) >= min_pos
            trend_ok = confirm["close"] < fast_now < slow_now and fast_now < fast_then
            momentum_ok = float(cfg("SHORT_RSI_MIN", 25)) <= mom <= float(cfg("SHORT_RSI_MAX", 50))
            touch = pullback["high"] >= level * (1 - tol)
            holds = pullback["close"] <= level and pullback["close"] > breakout["close"]
            depth = max(0.0, (pullback["high"] - breakout["close"]) / max(level - breakout["close"], 1e-12))
            gap = breakout["low"] - confirm["high"]
            direction_ok = confirm["close"] < confirm["open"]
            confirm_ok = confirm_body >= min_body and (1 - confirm_pos) >= min_pos
            stop = max(pullback["high"], level) * (1 + stop_buffer)
            risk = stop - confirm["close"]
            momentum_mid = 40.0

        if not cfg("ENABLE_BREAKOUT", True) or not breakout_ok:
            continue
        if not cfg("ENABLE_SPIKE", True) or not spike:
            continue
        if not cfg("ENABLE_PULLBACK", True) or not (touch and holds):
            continue
        if not cfg("ENABLE_PUSH_GAP", True) or not (gap >= min_gap * av and direction_ok and confirm_ok):
            continue
        if not trend_ok or not momentum_ok or risk <= 0:
            continue

        risk_atr = risk / av
        if risk_atr < float(cfg("MIN_STOP_ATR", 0.15)) or risk_atr > float(cfg("MAX_STOP_ATR", 2.5)):
            continue
        if depth > float(cfg("MAX_PULLBACK_DEPTH", 1.25)):
            continue

        breakout_strength = min(1.0, max(0.0, (body - min_body) / 0.30))
        directional_pos = close_pos if side == "LONG" else 1 - close_pos
        close_strength = min(1.0, max(0.0, (directional_pos - min_pos) / 0.20))
        spike_strength = min(1.0, max(0.0, 0.5 * (vol_ratio / max(float(cfg("VOLUME_SPIKE_MULTIPLIER", 1.5)), 1e-9) - 1) + 0.5 * (range_ratio / max(float(cfg("RANGE_SPIKE_MULTIPLIER", 1.2)), 1e-9) - 1)))
        pull_strength = 1.0 - min(1.0, depth / max(float(cfg("MAX_PULLBACK_DEPTH", 1.25)), 1e-9))
        gap_strength = min(1.0, max(0.0, gap / max(av * 0.30, 1e-12)))
        trend_strength = min(1.0, abs(fast_now - slow_now) / max(av, 1e-12))
        mom_strength = max(0.0, 1.0 - abs(mom - momentum_mid) / 20.0)
        score = round(
            20 * (0.5 * breakout_strength + 0.5 * close_strength)
            + 20 * spike_strength + 20 * pull_strength
            + 20 * gap_strength + 10 * trend_strength + 10 * mom_strength
        )
        if score < float(cfg("MIN_SIGNAL_SCORE", 70)):
            continue

        entry = confirm["close"]
        direction = 1 if side == "LONG" else -1
        candidates.append({
            "symbol": symbol, "timeframe": timeframe, "side": side,
            "score": score, "entry": entry, "stop": stop, "risk": risk,
            "tp1": entry + direction * risk * float(cfg("TP1_R", 1)),
            "tp2": entry + direction * risk * float(cfg("TP2_R", 2)),
            "final_tp": entry + direction * risk * float(cfg("FINAL_TP_R", 25)),
            "rsi": mom, "volume_ratio": vol_ratio, "range_ratio": range_ratio,
            "gap_atr": gap / av, "risk_atr": risk_atr,
            "candle_open_ms": confirm["open_time"], "candle_close_ms": confirm["close_time"],
        })
    if not candidates:
        return None, "filters not satisfied"
    return max(candidates, key=lambda x: x["score"]), "signal"


def build_signal_message(s):
    emoji = "🟢" if s["side"] == "LONG" else "🔴"
    close_time = datetime.fromtimestamp(s["candle_close_ms"] / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    final_r = float(cfg("FINAL_TP_R", 25))
    close_pct = int(cfg("TP2_CLOSE_PERCENT", 50))
    be_text = "پس از TP2، استاپ ۵۰٪ باقی‌مانده را به نقطه ورود منتقل کن." if cfg("MOVE_STOP_TO_BREAKEVEN", True) else "استاپ باقی‌مانده را طبق برنامه مدیریت کن."
    return (
        f"{emoji} <b>سیگنال {s['side']}</b>\n━━━━━━━━━━━━━━━━━━\n"
        f"📌 نماد: <b>{html.escape(s['symbol'])}</b>\n"
        f"⏱ تایم‌فریم: <b>{s['timeframe']}</b>\n⭐ امتیاز: <b>{s['score']}/100</b>\n\n"
        f"🎯 ورود: <code>{fmt_price(s['entry'])}</code>\n"
        f"🛑 حد ضرر: <code>{fmt_price(s['stop'])}</code>\n"
        f"🥉 TP1 ({cfg('TP1_R', 1)}R): <code>{fmt_price(s['tp1'])}</code>\n"
        f"🥈 TP2 ({cfg('TP2_R', 2)}R): <code>{fmt_price(s['tp2'])}</code>\n"
        f"🏆 هدف نهایی ({final_r:g}R): <code>{fmt_price(s['final_tp'])}</code>\n\n"
        f"📋 مدیریت پوزیشن:\n• در TP2، {close_pct}٪ پوزیشن را دستی ببند.\n• {html.escape(be_text)}\n"
        f"• معامله خودکار خاموش است.\n\n"
        f"RSI: {s['rsi']:.1f} | Spike حجم: {s['volume_ratio']:.2f}x\n"
        f"Gap: {s['gap_atr']:.2f} ATR | Risk: {s['risk_atr']:.2f} ATR\n"
        f"🕒 کندل تأیید: {close_time}\n⚠️ سیگنال تحلیلی؛ قبل از تصمیم نمودار را بررسی کن."
    )


def send_to_subscribers(message):
    chats = list(STATE["chats"])
    if not chats:
        log.info("Qualified signal found, but no Telegram subscribers; use /start in the bot chat.")
        return False
    delivered = False
    for chat_id in chats:
        result = telegram_call("sendMessage", {
            "chat_id": chat_id, "text": message, "parse_mode": "HTML",
            "disable_web_page_preview": True,
        })
        delivered = bool(result) or delivered
    return delivered


def handle_update(update):
    msg = update.get("message") or update.get("edited_message")
    if not msg:
        return
    chat_id = str(msg.get("chat", {}).get("id", ""))
    text = (msg.get("text") or "").strip()
    if not chat_id or not text:
        return
    command = text.split()[0].split("@")[0].lower()

    if command in ("/start", "/subscribe"):
        if chat_id not in STATE["chats"]:
            STATE["chats"].append(chat_id)
            save_state()
        telegram_call("sendMessage", {"chat_id": chat_id, "text": f"سلام! {VERSION} فعال است. تحلیل بازار مستقل از اشتراک اجرا می‌شود؛ برای دریافت سیگنال /start کافی است."})
    elif command == "/stop":
        STATE["chats"] = [x for x in STATE["chats"] if x != chat_id]
        save_state()
        telegram_call("sendMessage", {"chat_id": chat_id, "text": "اشتراک سیگنال‌ها متوقف شد؛ موتور تحلیل بازار همچنان فعال می‌ماند."})
    elif command == "/status":
        telegram_call("sendMessage", {"chat_id": chat_id, "text": (
            f"{VERSION}\nنمادها: {len(EXPECTED_SYMBOLS)}\nتایم‌فریم‌ها: 5m / 10m / 15m\n"
            f"حداقل امتیاز: {cfg('MIN_SIGNAL_SCORE', 70)}\nسیگنال امروز UTC: {daily_count()}/{cfg('MAX_SIGNALS_PER_DAY', 10)}\n"
            f"مشترکان: {len(STATE['chats'])}\nمعاملات خودکار: خاموش"
        )})
    elif command == "/help":
        telegram_call("sendMessage", {"chat_id": chat_id, "text": "/start دریافت سیگنال\n/status وضعیت\n/stop توقف دریافت سیگنال\n/help راهنما"})


def poll_telegram():
    if not TOKEN:
        return
    result = telegram_call("getUpdates", {
        "offset": STATE["offset"] + 1,
        "timeout": int(cfg("TELEGRAM_LONG_POLL_SECONDS", 20)),
        "allowed_updates": ["message", "edited_message"],
    }, timeout=int(cfg("TELEGRAM_LONG_POLL_SECONDS", 20)) + 10)
    if not isinstance(result, list):
        return
    for update in result:
        try:
            handle_update(update)
        except Exception:
            log.exception("Telegram update handler failed")
        STATE["offset"] = max(STATE["offset"], int(update.get("update_id", 0)))
    save_state()


def scan_market(available):
    # IMPORTANT: market analysis must NOT depend on Telegram subscribers.
    log.info("Market scan started | available=%d/%d | subscribers=%d", len(available), len(EXPECTED_SYMBOLS), len(STATE["chats"]))
    if not available:
        log.warning("Market scan skipped: OKX returned zero eligible instruments")
        return

    found = 0
    checked = 0
    for index, symbol in enumerate(EXPECTED_SYMBOLS, 1):
        if symbol not in available:
            log.warning("[%d/%d] %s skipped: instrument unavailable on OKX", index, len(EXPECTED_SYMBOLS), symbol)
            continue
        try:
            log.info("[%d/%d] Fetching candles for %s", index, len(EXPECTED_SYMBOLS), symbol)
            candles5 = fetch_klines(symbol, "5m", int(cfg("KLINES_LIMIT", 200)))
            candles10 = aggregate_5m_to_10m(candles5)
            candles15 = fetch_klines(symbol, "15m", int(cfg("KLINES_LIMIT", 200)))
            by_tf = {"5m": candles5, "10m": candles10, "15m": candles15}
            log.info("%s candle counts | 5m=%d | 10m=%d | 15m=%d", symbol, len(candles5), len(candles10), len(candles15))

            for tf in cfg("TIMEFRAMES", ["5m", "10m", "15m"]):
                checked += 1
                candles = by_tf.get(tf, [])
                signal, reason = analyze(symbol, tf, candles)
                if signal is None:
                    log.info("%s %s checked: no signal (%s)", symbol, tf, reason)
                    continue

                found += 1
                log.info("QUALIFIED %s %s %s score=%d entry=%s", symbol, tf, signal["side"], signal["score"], fmt_price(signal["entry"]))
                key = sent_key(signal)
                if key in STATE["sent"]:
                    log.info("Duplicate signal skipped: %s", key)
                    continue
                if daily_count() >= int(cfg("MAX_SIGNALS_PER_DAY", 10)):
                    log.info("Daily delivery cap reached; analysis continues, no more signals sent today.")
                    continue
                delivered = send_to_subscribers(build_signal_message(signal))
                if delivered:
                    STATE["sent"].append(key)
                    STATE["sent"] = STATE["sent"][-int(cfg("MAX_SAVED_SIGNAL_IDS", 500)):]
                    increment_daily()
                    save_state()
                    log.info("Signal delivered: %s %s %s score=%d", symbol, tf, signal["side"], signal["score"])
                else:
                    log.warning("Qualified signal not delivered: %s (no subscribers or Telegram error)", key)

            time.sleep(float(cfg("SCAN_SYMBOL_DELAY", 0.15)))
        except Exception:
            log.exception("Scan failed for %s; continuing with next symbol", symbol)

    log.info("Market scan complete | symbols=%d | timeframe_checks=%d | qualified=%d | delivered_today=%d",
             len(available), checked, found, daily_count())


def main():
    validate_config()
    log.info("%s starting", VERSION)
    log.info("Universe=%d | TF=%s | min_score=%s | daily_cap=%s | auto_trading=OFF",
             len(EXPECTED_SYMBOLS), ",".join(cfg("TIMEFRAMES", [])),
             cfg("MIN_SIGNAL_SCORE", 70), cfg("MAX_SIGNALS_PER_DAY", 10))

    available = set()
    next_universe = 0.0
    next_scan = 0.0
    scan_interval = max(30, int(cfg("SCAN_INTERVAL_SECONDS", 180)))

    while True:
        try:
            now = time.time()
            if now >= next_universe:
                try:
                    available = get_exchange_symbols()
                    log.info("OKX USDT linear swaps available: %d/%d", len(available), len(EXPECTED_SYMBOLS))
                    next_universe = time.time() + int(cfg("UNIVERSE_CACHE_SECONDS", 1800))
                except Exception:
                    log.exception("Could not refresh OKX instrument universe")
                    next_universe = time.time() + int(cfg("UNIVERSE_RETRY_SECONDS", 60))

            # Long polling is capped so it cannot starve the market scanner.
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
