
def analyze(symbol):

    result = {
        "symbol": symbol,
        "passed": False,
        "reason": "Not analyzed",
        "stages": {
            "breakout": False,
            "spike": False,
            "pullback": False,
            "push_gap": False
        }
    }

    data = candles(symbol)

    if not data:
        result["reason"] = "Insufficient candle data"
        return result

    closes = [c["close"] for c in data]
    n = len(data)

    # Flexible sequence settings
    BREAKOUT_WINDOW = 8
    MAX_PULLBACK_WAIT = 5
    MAX_PUSH_GAP_WAIT = 3

    # Only recent confirmations are eligible.
    # This prevents delayed/old signals.
    latest_confirm_start = max(0, n - 3)

    first_breakout = max(
        C.BREAKOUT_LOOKBACK,
        n - BREAKOUT_WINDOW
    )

    breakout_candidates = []
    spike_candidates = []
    pullback_candidates = []
    valid_setups = []

    # -----------------------------------------------------
    # SEARCH BREAKOUTS IN THE LAST 8 CLOSED CANDLES
    # -----------------------------------------------------

    for b_idx in range(n - 1, first_breakout - 1, -1):

        breakout = data[b_idx]

        lookback = data[
            b_idx - C.BREAKOUT_LOOKBACK:b_idx
        ]

        if len(lookback) < C.BREAKOUT_LOOKBACK:
            continue

        previous_high = max(
            c["high"] for c in lookback
        )

        previous_low = min(
            c["low"] for c in lookback
        )

        avg_volume = sum(
            c["volume"] for c in lookback
        ) / len(lookback)

        avg_range = sum(
            c["high"] - c["low"] for c in lookback
        ) / len(lookback)

        breakout_range = (
            breakout["high"] - breakout["low"]
        )

        if avg_volume <= 0 or avg_range <= 0:
            continue

        long_breakout = (
            breakout["close"] > previous_high
            and C.ENABLE_LONG
        )

        short_breakout = (
            breakout["close"] < previous_low
            and C.ENABLE_SHORT
        )

        if long_breakout:
            direction = "LONG"
            level = previous_high

        elif short_breakout:
            direction = "SHORT"
            level = previous_low

        else:
            continue

        breakout_candidates.append({
            "b_idx": b_idx,
            "breakout": breakout,
            "direction": direction,
            "level": level,
            "previous_high": previous_high,
            "previous_low": previous_low,
            "avg_volume": avg_volume,
            "avg_range": avg_range,
            "breakout_range": breakout_range
        })

    if not breakout_candidates:
        result["reason"] = "No valid breakout"
        return result

    result["stages"]["breakout"] = True

    # -----------------------------------------------------
    # SPIKE + PULLBACK + PUSH GAP SEARCH
    # -----------------------------------------------------

    spike_rejected = True
    pullback_rejected = True
    push_gap_rejected = True

    best_spike_message = None

    for candidate in breakout_candidates:

        b_idx = candidate["b_idx"]
        breakout = candidate["breakout"]
        direction = candidate["direction"]
        level = candidate["level"]

        avg_volume = candidate["avg_volume"]
        avg_range = candidate["avg_range"]

        breakout_range = candidate["breakout_range"]

        volume_ratio = (
            breakout["volume"] / avg_volume
        )

        range_ratio = (
            breakout_range / avg_range
        )

        spike_ok = (
            volume_ratio >= C.VOLUME_SPIKE_MULTIPLIER
            and range_ratio >= C.RANGE_SPIKE_MULTIPLIER
        )

        if not spike_ok:

            if best_spike_message is None:
                best_spike_message = (
                    f"Spike rejected: "
                    f"volume={volume_ratio:.2f}x, "
                    f"range={range_ratio:.2f}x"
                )

            continue

        spike_rejected = False

        spike_quality = (
            clamp(
                volume_ratio /
                (C.VOLUME_SPIKE_MULTIPLIER * 2)
            )
            +
            clamp(
                range_ratio /
                (C.RANGE_SPIKE_MULTIPLIER * 2)
            )
        ) / 2

        # ---------------------------------------------
        # PULLBACK: 1 TO 5 CANDLES AFTER BREAKOUT
        # ---------------------------------------------

        tolerance = max(
            level * C.PULLBACK_TOLERANCE,
            avg_range * 0.15
        )

        for p_idx in range(
            b_idx + 1,
            min(b_idx + MAX_PULLBACK_WAIT + 1, n)
        ):

            pullback = data[p_idx]

            if direction == "LONG":

                distance = abs(
                    pullback["low"] - level
                )

                pullback_ok = (
                    distance <= tolerance
                    and pullback["close"] >= level
                )

            else:

                distance = abs(
                    pullback["high"] - level
                )

                pullback_ok = (
                    distance <= tolerance
                    and pullback["close"] <= level
                )

            if not pullback_ok:
                continue

            pullback_rejected = False

            pullback_quality = clamp(
                1 - distance / max(tolerance, 1e-12)
            )

            # -----------------------------------------
            # PUSH GAP: 1 TO 3 CANDLES AFTER PULLBACK
            # -----------------------------------------

            for c_idx in range(
                p_idx + 1,
                min(p_idx + MAX_PUSH_GAP_WAIT + 1, n)
            ):

                # Do not send stale confirmations.
                if c_idx < latest_confirm_start:
                    continue

                confirm = data[c_idx]

                if direction == "LONG":

                    push_gap_ok = (
                        confirm["low"] > breakout["high"]
                        and confirm["close"] > confirm["open"]
                        and confirm["close"] > pullback["high"]
                    )

                    gap_size = (
                        confirm["low"] - breakout["high"]
                    )

                else:

                    push_gap_ok = (
                        confirm["high"] < breakout["low"]
                        and confirm["close"] < confirm["open"]
                        and confirm["close"] < pullback["low"]
                    )

                    gap_size = (
                        breakout["low"] - confirm["high"]
                    )

                if not push_gap_ok:
                    continue

                push_gap_rejected = False

                gap_quality = clamp(
                    gap_size /
                    max(avg_range * 0.5, 1e-12)
                )

                valid_setups.append({
                    "b_idx": b_idx,
                    "p_idx": p_idx,
                    "c_idx": c_idx,
                    "breakout": breakout,
                    "pullback": pullback,
                    "confirm": confirm,
                    "direction": direction,
                    "level": level,
                    "breakout_quality": clamp(
                        abs(breakout["close"] - level)
                        / max(avg_range, 1e-12)
                    ),
                    "spike_quality": spike_quality,
                    "pullback_quality": pullback_quality,
                    "gap_quality": gap_quality
                })

    # -----------------------------------------------------
    # DIAGNOSTIC REJECTION REASONS
    # -----------------------------------------------------

    if spike_rejected:

        result["reason"] = (
            best_spike_message or "Spike rejected"
        )
        return result

    result["stages"]["spike"] = True

    if pullback_rejected:

        result["reason"] = "Pullback rejected"
        return result

    result["stages"]["pullback"] = True

    if push_gap_rejected:

        result["reason"] = (
            "Push Gap confirmation rejected"
        )
        return result

    result["stages"]["push_gap"] = True

    # -----------------------------------------------------
    # SELECT THE MOST RECENT VALID SETUP
    # -----------------------------------------------------

    valid_setups.sort(
        key=lambda x: (
            x["c_idx"],
            x["b_idx"],
            x["p_idx"]
        ),
        reverse=True
    )

    setup = valid_setups[0]

    breakout = setup["breakout"]
    pullback = setup["pullback"]
    confirm = setup["confirm"]

    direction = setup["direction"]
    level = setup["level"]

    # -----------------------------------------------------
    # TREND AND MOMENTUM
    # -----------------------------------------------------

    ema_fast = ema(
        closes,
        C.EMA_FAST
    )

    ema_slow = ema(
        closes,
        C.EMA_SLOW
    )

    current_rsi = rsi(
        closes,
        C.RSI_PERIOD
    )

    if (
        ema_fast is None
        or ema_slow is None
        or current_rsi is None
    ):

        result["reason"] = (
            "Indicator calculation failed"
        )
        return result

    if direction == "LONG":

        trend_quality = (
            1 if ema_fast > ema_slow else 0.3
        )

        if 50 <= current_rsi <= 75:
            momentum_quality = 1

        elif current_rsi > 75:
            momentum_quality = 0.3

        else:
            momentum_quality = 0.5

    else:

        trend_quality = (
            1 if ema_fast < ema_slow else 0.3
        )

        if 25 <= current_rsi <= 50:
            momentum_quality = 1

        elif current_rsi < 25:
            momentum_quality = 0.3

        else:
            momentum_quality = 0.5

    # -----------------------------------------------------
    # FINAL SCORE
    # -----------------------------------------------------

    score = calculate_score(
        setup["breakout_quality"],
        setup["spike_quality"],
        setup["pullback_quality"],
        setup["gap_quality"],
        trend_quality,
        momentum_quality
    )

    result["score"] = score

    if score < C.MIN_SIGNAL_SCORE:

        result["reason"] = (
            f"Score below minimum: {score}"
        )
        return result

    # -----------------------------------------------------
    # STOP LOSS AND TARGETS
    # -----------------------------------------------------

    if direction == "LONG":

        stop_anchor = min(
            pullback["low"],
            level
        )

        stop_loss = (
            stop_anchor * (1 - C.STOP_BUFFER)
        )

        entry = confirm["close"]

        risk = entry - stop_loss

        if risk <= 0:

            result["reason"] = "Invalid LONG risk"
            return result

        tp1 = entry + risk * C.TP1_R
        tp2 = entry + risk * C.TP2_R
        final_tp = entry + risk * FINAL_TP_R

    else:

        stop_anchor = max(
            pullback["high"],
            level
        )

        stop_loss = (
            stop_anchor * (1 + C.STOP_BUFFER)
        )

        entry = confirm["close"]

        risk = stop_loss - entry

        if risk <= 0:

            result["reason"] = "Invalid SHORT risk"
            return result

        tp1 = entry - risk * C.TP1_R
        tp2 = entry - risk * C.TP2_R
        final_tp = entry - risk * FINAL_TP_R

    result.update({
        "passed": True,
        "reason": "Signal approved",
        "direction": direction,
        "entry": entry,
        "stop": stop_loss,
        "tp1": tp1,
        "tp2": tp2,
        "final_tp": final_tp,
        "risk": risk,
        "rsi": current_rsi,
        "ema_fast": ema_fast,
        "ema_slow": ema_slow,
        "candle_time": confirm["time"]
    })

    return result
