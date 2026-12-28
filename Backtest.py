
"""
Crypto Signal Bot V4.5 - Historical Backtester
Uses the exact analyze() strategy engine from bot.py and config.py.
Signals only; never places orders.

Run:
    pip install requests
    python backtest.py --days 14
    python backtest.py --days 30 --symbols BTCUSDT,ETHUSDT
"""

import argparse
import csv
import json
import math
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
import config as C
import bot as B

BASE = getattr(C, "OKX_BASE_URL", "https://www.okx.com").rstrip("/")
HISTORY_URL = BASE + "/api/v5/market/history-candles"
CACHE_DIR = Path("backtest_data")
OUT_DIR = Path("backtest_results")
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "CryptoSignalBacktester/1.0"})


def parse_args():
    p = argparse.ArgumentParser(description="Backtest Crypto Signal Bot V4.5")
    p.add_argument("--days", type=int, default=14,
                   help="Historical lookback days (default: 14)")
    p.add_argument("--symbols", type=str, default="all",
                   help="all or comma-separated symbols, e.g. BTCUSDT,ETHUSDT")
    p.add_argument("--timeframes", type=str, default="all",
                   help="all or comma-separated 5m,10m,15m")
    p.add_argument("--fee", type=float, default=0.0005,
                   help="Fee per side as fraction; 0.0005 = 0.05%%")
    p.add_argument("--slippage-bps", type=float, default=2.0,
                   help="Adverse slippage per fill in basis points")
    p.add_argument("--risk-usdt", type=float, default=100.0,
                   help="Fixed initial risk budget per trade, in USDT")
    p.add_argument("--refresh", action="store_true",
                   help="Ignore candle cache and download again")
    return p.parse_args()


def inst_id(symbol):
    return B.symbol_to_inst_id(symbol)


def download_history(symbol, bar, days, refresh=False):
    """Download closed candles using OKX history-candles pagination."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_day = datetime.now(timezone.utc).strftime("%Y%m%d")
    cache = CACHE_DIR / f"{symbol}_{bar}_{days}d_{cache_day}.json"

    if cache.exists() and not refresh:
        try:
            rows = json.loads(cache.read_text(encoding="utf-8"))
            if rows:
                return rows
        except Exception:
            pass

    duration_ms = {"5m": 300_000, "15m": 900_000}[bar]
    cutoff = int(time.time() * 1000) - days * 86_400_000
    params = {"instId": inst_id(symbol), "bar": bar, "limit": "100"}
    collected = {}
    page = 0
    last_oldest = None

    while True:
        response = SESSION.get(HISTORY_URL, params=params, timeout=25)
        response.raise_for_status()
        payload = response.json()
        if str(payload.get("code", "0")) != "0":
            raise RuntimeError(
                f"OKX history error {payload.get('code')}: {payload.get('msg')}"
            )

        batch = payload.get("data", [])
        if not batch:
            break

        oldest = None
        for row in batch:
            if len(row) < 9 or str(row[8]) != "1":
                continue
            ts = int(row[0])
            oldest = ts if oldest is None else min(oldest, ts)
            if ts < cutoff:
                continue
            quote_vol = B.safe_float(row[7])
            base_vol = B.safe_float(row[6])
            collected[ts] = {
                "open_time": ts,
                "open": B.safe_float(row[1]),
                "high": B.safe_float(row[2]),
                "low": B.safe_float(row[3]),
                "close": B.safe_float(row[4]),
                "volume": quote_vol if quote_vol > 0 else base_vol,
                "quote_volume": quote_vol,
                "close_time": ts + duration_ms - 1,
            }

        page += 1
        if oldest is None or oldest <= cutoff or oldest == last_oldest:
            break
        last_oldest = oldest
        # OKX 'after' returns records older than the supplied timestamp.
        params["after"] = str(oldest)
        time.sleep(0.12)

        if page > 2000:
            raise RuntimeError("Pagination safety limit reached.")

    candles = [collected[k] for k in sorted(collected)]
    if not candles:
        raise RuntimeError("No closed historical candles returned.")
    cache.write_text(json.dumps(candles), encoding="utf-8")
    return candles


def adverse_fill(price, side, is_entry, slippage):
    # side: +1 long, -1 short
    sign = side if is_entry else -side
    return price * (1.0 + sign * slippage)


def simulate_trade(signal, candles, entry_index, fee_rate, slippage, risk_usdt):
    side = 1 if signal["side"] == "LONG" else -1
    raw_entry = candles[entry_index]["open"]
    stop = signal["stop"]

    entry = adverse_fill(raw_entry, side, True, slippage)
    if (side == 1 and entry <= stop) or (side == -1 and entry >= stop):
        return None

    initial_risk = abs(entry - stop)
    if initial_risk <= 0:
        return None

    tp1 = entry + side * initial_risk * float(B.cfg("TP1_R", 1))
    tp2 = entry + side * initial_risk * float(B.cfg("TP2_R", 2))
    final_tp = entry + side * initial_risk * float(B.cfg("FINAL_TP_R", 25))

    # One unit of position; 50% is closed at TP2, the rest at BE/final/stop.
    remaining = 1.0
    gross_pnl = 0.0
    fees = entry * fee_rate
    tp1_hit = False
    tp2_hit = False
    final_hit = False
    exit_reason = "DATA_END"
    exit_time = candles[-1]["close_time"]
    last_exit = candles[-1]["close"]

    for j in range(entry_index, len(candles)):
        c = candles[j]
        high, low = c["high"], c["low"]

        if not tp2_hit:
            stop_hit = low <= stop if side == 1 else high >= stop
            tp2_hit_now = high >= tp2 if side == 1 else low <= tp2

            # If stop and TP2 occur in the same OHLC candle, assume stop first.
            if stop_hit:
                fill = adverse_fill(stop, side, False, slippage)
                gross_pnl += remaining * side * (fill - entry)
                fees += remaining * fill * fee_rate
                remaining = 0.0
                exit_reason = "SL"
                exit_time = c["close_time"]
                last_exit = fill
                break

            tp1_hit_now = high >= tp1 if side == 1 else low <= tp1
            if tp1_hit_now:
                tp1_hit = True

            if tp2_hit_now:
                fill = adverse_fill(tp2, side, False, slippage)
                closed = 0.5
                gross_pnl += closed * side * (fill - entry)
                fees += closed * fill * fee_rate
                remaining -= closed
                tp2_hit = True
                exit_reason = "TP2_PARTIAL"
                exit_time = c["close_time"]
                last_exit = fill

                # After TP2, the remaining half has its stop at break-even.
                be_hit_same_bar = low <= entry if side == 1 else high >= entry
                final_hit_same_bar = high >= final_tp if side == 1 else low <= final_tp

                # Ambiguous order after TP2: conservatively take BE if also touched.
                if be_hit_same_bar:
                    be_fill = adverse_fill(entry, side, False, slippage)
                    gross_pnl += remaining * side * (be_fill - entry)
                    fees += remaining * be_fill * fee_rate
                    remaining = 0.0
                    exit_reason = "TP2_THEN_BE_SAME_BAR"
                    exit_time = c["close_time"]
                    last_exit = be_fill
                    break
                if final_hit_same_bar:
                    final_fill = adverse_fill(final_tp, side, False, slippage)
                    gross_pnl += remaining * side * (final_fill - entry)
                    fees += remaining * final_fill * fee_rate
                    remaining = 0.0
                    final_hit = True
                    exit_reason = "FINAL_TP"
                    exit_time = c["close_time"]
                    last_exit = final_fill
                    break
                continue

        else:
            be_hit = low <= entry if side == 1 else high >= entry
            final_hit_now = high >= final_tp if side == 1 else low <= final_tp

            # Conservative handling when both BE and final target are touched.
            if be_hit:
                fill = adverse_fill(entry, side, False, slippage)
                gross_pnl += remaining * side * (fill - entry)
                fees += remaining * fill * fee_rate
                remaining = 0.0
                exit_reason = "BREAKEVEN"
                exit_time = c["close_time"]
                last_exit = fill
                break
            if final_hit_now:
                fill = adverse_fill(final_tp, side, False, slippage)
                gross_pnl += remaining * side * (fill - entry)
                fees += remaining * fill * fee_rate
                remaining = 0.0
                final_hit = True
                exit_reason = "FINAL_TP"
                exit_time = c["close_time"]
                last_exit = fill
                break

    if remaining > 0:
        mark = candles[-1]["close"]
        fill = adverse_fill(mark, side, False, slippage)
        gross_pnl += remaining * side * (fill - entry)
        fees += remaining * fill * fee_rate
        last_exit = fill

    net_pnl = gross_pnl - fees
    net_r = net_pnl / initial_risk
    return {
        "symbol": signal["symbol"],
        "timeframe": signal["timeframe"],
        "side": signal["side"],
        "score": signal["score"],
        "signal_time_utc": datetime.fromtimestamp(
            signal["candle_close_ms"] / 1000, tz=timezone.utc
        ).isoformat(),
        "entry_time_utc": datetime.fromtimestamp(
            candles[entry_index]["open_time"] / 1000, tz=timezone.utc
        ).isoformat(),
        "exit_time_utc": datetime.fromtimestamp(
            exit_time / 1000, tz=timezone.utc
        ).isoformat(),
        "entry": entry,
        "stop": stop,
        "tp1": tp1,
        "tp2": tp2,
        "final_tp": final_tp,
        "tp1_hit": tp1_hit,
        "tp2_hit": tp2_hit,
        "final_tp_hit": final_hit,
        "exit_reason": exit_reason,
        "gross_pnl_usdt": gross_pnl * risk_usdt / initial_risk,
        "fees_usdt": fees * risk_usdt / initial_risk,
        "net_pnl_usdt": net_pnl * risk_usdt / initial_risk,
        "net_r": net_r,
        "bars_held": None,
    }


def backtest_series(symbol, timeframe, candles, fee, slippage, risk_usdt):
    min_bars = max(int(B.cfg("BREAKOUT_LOOKBACK", 20)) + 60, 90)
    trades = []
    next_available_index = min_bars

    for i in range(min_bars - 1, len(candles) - 1):
        if i < next_available_index:
            continue
        signal, _reason = B.analyze(symbol, timeframe, candles[:i + 1])
        if not signal:
            continue

        # The signal is known only after candle i closes; entry is next candle open.
        entry_i = i + 1
        trade = simulate_trade(
            signal, candles, entry_i, fee, slippage, risk_usdt
        )
        if trade is None:
            continue

        exit_ms = int(datetime.fromisoformat(
            trade["exit_time_utc"].replace("Z", "+00:00")
        ).timestamp() * 1000)
        trade["bars_held"] = max(
            1, sum(1 for c in candles[entry_i:] if c["close_time"] <= exit_ms)
        )
        trades.append(trade)

        # One open position at a time per symbol/timeframe.
        next_available_index = entry_i + trade["bars_held"]

    return trades


def summarize(trades, starting_equity):
    if not trades:
        return {
            "trades": 0, "wins": 0, "losses": 0, "win_rate_pct": 0.0,
            "net_pnl_usdt": 0.0, "net_r": 0.0, "profit_factor": 0.0,
            "max_drawdown_pct": 0.0, "avg_r": 0.0,
        }

    wins = [t for t in trades if t["net_pnl_usdt"] > 0]
    losses = [t for t in trades if t["net_pnl_usdt"] <= 0]
    gross_win = sum(t["net_pnl_usdt"] for t in wins)
    gross_loss = abs(sum(t["net_pnl_usdt"] for t in losses))
    pf = gross_win / gross_loss if gross_loss > 0 else float("inf")

    equity = starting_equity
    peak = equity
    max_dd = 0.0
    for t in sorted(trades, key=lambda x: x["exit_time_utc"]):
        equity += t["net_pnl_usdt"]
        peak = max(peak, equity)
        if peak > 0:
            max_dd = max(max_dd, (peak - equity) / peak * 100)

    return {
        "trades": len(trades),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": 100 * len(wins) / len(trades),
        "net_pnl_usdt": sum(t["net_pnl_usdt"] for t in trades),
        "net_r": sum(t["net_r"] for t in trades),
        "profit_factor": pf,
        "max_drawdown_pct": max_dd,
        "avg_r": sum(t["net_r"] for t in trades) / len(trades),
    }


def write_csv(path, rows):
    if not rows:
        return
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def main():
    args = parse_args()
    if args.days < 2:
        raise SystemExit("--days must be at least 2")

    symbols = list(B.SYMBOLS) if args.symbols.lower() == "all" else [
        x.strip().upper() for x in args.symbols.split(",") if x.strip()
    ]
    timeframes = ["5m", "10m", "15m"] if args.timeframes.lower() == "all" else [
        x.strip() for x in args.timeframes.split(",") if x.strip()
    ]

    invalid = [x for x in timeframes if x not in ("5m", "10m", "15m")]
    if invalid:
        raise SystemExit(f"Unsupported timeframe(s): {invalid}")

    fee = max(0.0, args.fee)
    slippage = max(0.0, args.slippage_bps) / 10_000.0
    all_trades = []
    errors = []

    print(f"V4.5 backtest | days={args.days} | symbols={len(symbols)} "
          f"| timeframes={','.join(timeframes)}")
    print(f"Fee/side={fee:.5%} | slippage/side={args.slippage_bps:g} bps "
          f"| fixed risk/trade={args.risk_usdt:g} USDT")
    print("Downloading historical candles from OKX...")

    for n, symbol in enumerate(symbols, 1):
        try:
            print(f"[{n}/{len(symbols)}] {symbol}")
            data5 = download_history(symbol, "5m", args.days, args.refresh)
            data15 = download_history(symbol, "15m", args.days, args.refresh)
            data_by_tf = {
                "5m": data5,
                "10m": B.aggregate_5m_to_10m(data5),
                "15m": data15,
            }

            for tf in timeframes:
                candles = data_by_tf[tf]
                if len(candles) < 100:
                    print(f"  {tf}: skipped, only {len(candles)} candles")
                    continue
                trades = backtest_series(
                    symbol, tf, candles, fee, slippage, args.risk_usdt
                )
                all_trades.extend(trades)
                print(f"  {tf}: candles={len(candles)} trades={len(trades)}")
        except Exception as exc:
            errors.append({"symbol": symbol, "error": str(exc)})
            print(f"  ERROR: {exc}")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    trades_path = OUT_DIR / f"trades_{stamp}.csv"
    summary_path = OUT_DIR / f"summary_{stamp}.csv"
    errors_path = OUT_DIR / f"errors_{stamp}.csv"

    # Per-timeframe and per-symbol breakdown.
    summaries = []
    for tf in timeframes:
        subset = [t for t in all_trades if t["timeframe"] == tf]
        s = summarize(subset, 10_000)
        summaries.append({"group": f"TIMEFRAME {tf}", **s})
    for symbol in symbols:
        subset = [t for t in all_trades if t["symbol"] == symbol]
        if subset:
            summaries.append({"group": f"SYMBOL {symbol}",
                              **summarize(subset, 10_000)})
    summaries.append({"group": "TOTAL", **summarize(all_trades, 10_000)})

    write_csv(trades_path, all_trades)
    write_csv(summary_path, summaries)
    write_csv(errors_path, errors)

    print("\n========== BACKTEST SUMMARY ==========")
    for row in summaries:
        print(
            f"{row['group']:<20} trades={row['trades']:>5} "
            f"win={row['win_rate_pct']:>6.2f}% "
            f"net={row['net_pnl_usdt']:>10.2f} USDT "
            f"PF={row['profit_factor']:.3f} "
            f"MaxDD={row['max_drawdown_pct']:.2f}% "
            f"netR={row['net_r']:.2f}"
        )
    print("\nFiles saved:")
    print(f"  Trades : {trades_path}")
    print(f"  Summary: {summary_path}")
    if errors:
        print(f"  Errors : {errors_path}")
        print(f"Warning: {len(errors)} symbol(s) failed; see errors CSV.")
    print("\nNote: This is a candle-based simulation, not an exchange execution record.")


if __name__ == "__main__":
    main()
