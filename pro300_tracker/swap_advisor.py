"""Swap-cycle flush calibration and bundle optimization for Canon PRO-300."""

from __future__ import annotations

from typing import Any

from .config import CHANNELS, DEFAULT_INK_PRICE

DEFAULT_FLUSH_DROP_PCT = 5.0
SWAP_JUMP_THRESHOLD_PCT = 25
SWAP_NOW_LEVEL_PCT = 2
MAX_BUNDLE_CANDIDATE_PCT = 30
STRANDED_HORIZON_AFTER_PCT = 25


def _wave_count(sorted_levels: list[float], window: float) -> int:
    """Group sorted ink levels into flush waves (tanks within `window`% share one wave)."""
    if not sorted_levels:
        return 0
    waves = 0
    wave_start: float | None = None
    for lvl in sorted_levels:
        if wave_start is None or (lvl - wave_start) > window:
            waves += 1
            wave_start = lvl
    return waves


def extract_swap_sessions(
    snapshots: list[dict[str, Any]],
    cartridges: list[dict[str, Any]],
    swap_event_prices: dict[tuple[int, str], float] | None = None,
) -> list[dict[str, Any]]:
    """Extract chronological cartridge-swap sessions and flush metrics from snapshots."""
    ordered_channels = [str(c["channel"]) for c in CHANNELS]
    current_prices = {
        str(c["channel"]): float(c.get("unit_price", DEFAULT_INK_PRICE))
        for c in cartridges
    }
    event_prices = swap_event_prices or {}

    def price_for(snapshot_id: int, ch: str) -> float:
        if (snapshot_id, ch) in event_prices:
            return float(event_prices[(snapshot_id, ch)])
        return current_prices.get(ch, DEFAULT_INK_PRICE)

    sessions: list[dict[str, Any]] = []
    prev_swap_page_count: int | None = None

    for idx in range(1, len(snapshots)):
        prev_snap = snapshots[idx - 1]
        curr_snap = snapshots[idx]
        prev_levels: dict[str, int] = prev_snap.get("levels") or {}
        curr_levels: dict[str, int] = curr_snap.get("levels") or {}

        swapped: list[str] = []
        unchanged: list[str] = []
        for ch in ordered_channels:
            if ch not in prev_levels or ch not in curr_levels:
                continue
            if int(curr_levels[ch]) - int(prev_levels[ch]) >= SWAP_JUMP_THRESHOLD_PCT:
                swapped.append(ch)
            else:
                unchanged.append(ch)

        if not swapped:
            continue

        snap_id = int(curr_snap["id"])
        pages_delta = max(0, int(curr_snap["page_count"]) - int(prev_snap["page_count"]))
        is_clean = pages_delta == 0

        unchanged_drops = {
            ch: max(0, int(prev_levels[ch]) - int(curr_levels[ch]))
            for ch in unchanged
        }
        unchanged_drop_pct = sum(unchanged_drops.values())
        unchanged_avg_pct = (
            round(unchanged_drop_pct / len(unchanged), 2) if unchanged else 0.0
        )

        new_prime_drops = {
            ch: max(0, 100 - int(curr_levels[ch]))
            for ch in swapped
        }
        new_prime_drop_pct = sum(new_prime_drops.values())
        new_prime_avg_pct = round(new_prime_drop_pct / len(swapped), 2)

        total_channels = len(unchanged) + len(swapped)
        total_flush_pct = unchanged_drop_pct + new_prime_drop_pct
        avg_channel_drop_pct = (
            round(total_flush_pct / total_channels, 2) if total_channels else 0.0
        )

        abandoned_by_ch = {ch: max(0, int(prev_levels[ch])) for ch in swapped}
        abandoned_pct = sum(abandoned_by_ch.values())

        unchanged_cost = sum(
            (drop / 100.0) * price_for(snap_id, ch)
            for ch, drop in unchanged_drops.items()
        )
        new_prime_cost = sum(
            (drop / 100.0) * price_for(snap_id, ch)
            for ch, drop in new_prime_drops.items()
        )
        total_flush_cost = round(unchanged_cost + new_prime_cost, 2)
        abandoned_cost = round(
            sum(
                (pct / 100.0) * price_for(snap_id, ch)
                for ch, pct in abandoned_by_ch.items()
            ),
            2,
        )

        prev_abs = prev_snap.get("absorber_level")
        curr_abs = curr_snap.get("absorber_level")
        absorber_delta = (
            int(prev_abs) - int(curr_abs)
            if prev_abs is not None and curr_abs is not None
            else None
        )

        is_cascade = (
            prev_swap_page_count is not None
            and (int(curr_snap["page_count"]) - prev_swap_page_count) <= 1
        )
        prev_swap_page_count = int(curr_snap["page_count"])

        # Estimate net savings from voluntary bundled tanks (old_level > 0)
        voluntary_levels = sorted(pct for pct in abandoned_by_ch.values() if pct > 0)
        est_saved: float | None = None
        if is_clean and total_flush_cost > 0 and len(swapped) > 1 and voluntary_levels:
            window = max(8.0, avg_channel_drop_pct * 1.6)
            avoided_waves = _wave_count([float(v) for v in voluntary_levels], window)
            est_saved = round(avoided_waves * total_flush_cost - abandoned_cost, 2)

        sessions.append(
            {
                "snapshot_id": snap_id,
                "timestamp": curr_snap["timestamp"],
                "pages_delta": pages_delta,
                "is_clean": is_clean,
                "is_cascade": is_cascade,
                "tanks_swapped": swapped,
                "tanks_swapped_count": len(swapped),
                "unchanged_count": len(unchanged),
                "unchanged_drops_pct": unchanged_drops,
                "unchanged_drop_pct": unchanged_drop_pct,
                "unchanged_avg_pct": unchanged_avg_pct,
                "new_prime_drops_pct": new_prime_drops,
                "new_prime_drop_pct": new_prime_drop_pct,
                "new_prime_avg_pct": new_prime_avg_pct,
                "total_flush_pct": total_flush_pct,
                "avg_channel_drop_pct": avg_channel_drop_pct,
                "total_flush_cost": total_flush_cost,
                "abandoned_by_channel_pct": abandoned_by_ch,
                "abandoned_pct": abandoned_pct,
                "abandoned_cost": abandoned_cost,
                "absorber_delta": absorber_delta,
                "est_saved": est_saved,
            }
        )

    return sessions


def calibrate_flush(
    sessions: list[dict[str, Any]],
    cartridges: list[dict[str, Any]],
) -> dict[str, Any]:
    """Calibrate per-channel and per-session swap flush costs from measured sessions."""
    clean = [s for s in sessions if s["is_clean"] and s["total_flush_pct"] > 0]
    sample_count = len(clean)
    n_channels = len(cartridges) or len(CHANNELS)
    prices = [float(c.get("unit_price", DEFAULT_INK_PRICE)) for c in cartridges]
    avg_tank_price = (sum(prices) / len(prices)) if prices else DEFAULT_INK_PRICE

    if sample_count == 0:
        flush_drop_pct = DEFAULT_FLUSH_DROP_PCT
        fixed_flush_pct = round(flush_drop_pct * n_channels, 1)
        per_tank_prime_pct = 0.0
        source = "default_estimate"
        has_single_tank_sample = False
    else:
        flush_drop_pct = round(
            sum(float(s["avg_channel_drop_pct"]) for s in clean) / sample_count,
            1,
        )
        has_single_tank_sample = any(s["tanks_swapped_count"] == 1 for s in clean)
        mean_total_pct = sum(float(s["total_flush_pct"]) for s in clean) / sample_count
        ks = [float(s["tanks_swapped_count"]) for s in clean]
        ys = [float(s["total_flush_pct"]) for s in clean]

        if len(set(ks)) >= 2:
            mean_k = sum(ks) / sample_count
            denom = sum((k - mean_k) ** 2 for k in ks)
            slope = (
                sum((k - mean_k) * (y - mean_total_pct) for k, y in zip(ks, ys)) / denom
                if denom > 0
                else 0.0
            )
            per_tank_prime_pct = round(max(0.0, slope), 2)
            intercept = mean_total_pct - per_tank_prime_pct * mean_k
            fixed_flush_pct = round(max(0.0, min(mean_total_pct, intercept)), 1)
        else:
            fixed_flush_pct = round(mean_total_pct, 1)
            per_tank_prime_pct = 0.0
        source = "measured"

    full_flush_cost = round(
        sum((flush_drop_pct / 100.0) * p for p in prices)
        if prices
        else (flush_drop_pct * n_channels / 100.0) * DEFAULT_INK_PRICE,
        2,
    )
    fixed_flush_cost = (
        full_flush_cost
        if per_tank_prime_pct == 0.0
        else round((fixed_flush_pct / 100.0) * avg_tank_price, 2)
    )

    return {
        "source": source,
        "sample_count": sample_count,
        "has_single_tank_sample": has_single_tank_sample,
        "flush_drop_pct_per_channel": flush_drop_pct,
        "total_flush_pct": round(flush_drop_pct * n_channels, 1),
        "fixed_flush_pct": fixed_flush_pct,
        "per_tank_prime_pct": per_tank_prime_pct,
        "full_flush_cost": full_flush_cost,
        "fixed_flush_cost": fixed_flush_cost,
    }


def _evaluate_subset(
    selected_set: set[str],
    ordered_channels: list[str],
    projected: dict[str, int],
    prices: dict[str, float],
    flush_drop_pct: float,
    fixed_flush_cost: float,
) -> dict[str, Any]:
    forced = [ch for ch in ordered_channels if projected[ch] <= 0]
    missing_forced = [ch for ch in forced if ch not in selected_set]

    post_flush: dict[str, int] = {}
    cascades: list[dict[str, Any]] = []
    unselected_items: list[dict[str, Any]] = []

    for ch in ordered_channels:
        if ch in selected_set:
            post_flush[ch] = max(0, int(round(100.0 - flush_drop_pct)))
        else:
            after = max(0, int(round(projected[ch] - flush_drop_pct)))
            post_flush[ch] = after
            if projected[ch] <= flush_drop_pct + 1.0:
                cascades.append({"channel": ch, "before": projected[ch], "after": after})
            unselected_items.append({"channel": ch, "before": projected[ch], "after": after})

    unselected_items.sort(key=lambda item: item["after"])
    lowest_remaining = unselected_items[0] if unselected_items else None

    wave_window = max(8.0, flush_drop_pct * 1.6)
    low_unselected_after = [
        float(item["after"])
        for item in unselected_items
        if item["after"] < STRANDED_HORIZON_AFTER_PCT
    ]
    extra_flushes = _wave_count(low_unselected_after, wave_window)

    switch_cost = round(sum(prices[ch] for ch in selected_set), 2)
    forfeited_pct = sum(projected[ch] for ch in selected_set)
    forfeited_cost = round(
        sum((projected[ch] / 100.0) * prices[ch] for ch in selected_set), 2
    )
    total_waste = round(
        fixed_flush_cost + forfeited_cost + extra_flushes * fixed_flush_cost, 2
    )

    return {
        "selected": [ch for ch in ordered_channels if ch in selected_set],
        "count": len(selected_set),
        "forced": forced,
        "missing_forced": missing_forced,
        "cascades": cascades,
        "post_flush": post_flush,
        "lowest_remaining": lowest_remaining,
        "extra_flushes": extra_flushes,
        "switch_cost": switch_cost,
        "forfeited_pct": forfeited_pct,
        "forfeited_cost": forfeited_cost,
        "total_waste": total_waste,
    }


def build_swap_advisor(
    snapshots: list[dict[str, Any]],
    cartridges: list[dict[str, Any]],
    swap_event_prices: dict[tuple[int, str], float] | None = None,
) -> dict[str, Any]:
    """Compute calibration data, next-swap bundle recommendation, and savings breakdown."""
    sessions = extract_swap_sessions(
        snapshots=snapshots,
        cartridges=cartridges,
        swap_event_prices=swap_event_prices,
    )
    calibration = calibrate_flush(sessions=sessions, cartridges=cartridges)

    levels: dict[str, int] = {}
    prices: dict[str, float] = {}
    ordered_channels: list[str] = []
    for c in cartridges:
        ch = str(c["channel"])
        ordered_channels.append(ch)
        prices[ch] = float(c.get("unit_price", DEFAULT_INK_PRICE))
        if c.get("level") is not None:
            levels[ch] = max(0, min(100, int(c["level"])))

    if not ordered_channels or len(levels) != len(ordered_channels):
        return {
            "available": False,
            "calibration": calibration,
            "history": list(reversed(sessions)),
        }

    min_level = min(levels.values())
    mode = "swap_now" if min_level <= SWAP_NOW_LEVEL_PCT else "planning_ahead"
    all_healthy = min_level >= 50
    drain_until_trigger = 0 if mode == "swap_now" else min_level
    projected = {
        ch: max(0, levels[ch] - drain_until_trigger) for ch in ordered_channels
    }

    flush_drop = float(calibration["flush_drop_pct_per_channel"])
    fixed_flush_cost = float(calibration["fixed_flush_cost"])

    # Sort channels by projected level ascending (preserve rack order on ties)
    order_index = {ch: i for i, ch in enumerate(ordered_channels)}
    sorted_by_proj = sorted(
        ordered_channels, key=lambda ch: (projected[ch], order_index[ch])
    )
    forced_channels = [ch for ch in sorted_by_proj if projected[ch] <= 0]
    trigger_channels = [
        ch
        for ch in sorted_by_proj
        if projected[ch] <= (SWAP_NOW_LEVEL_PCT if mode == "swap_now" else 0)
    ]

    # Evaluate nested candidate bundles up to MAX_BUNDLE_CANDIDATE_PCT
    min_k = max(1, len(forced_channels))
    candidates: list[dict[str, Any]] = []
    for k in range(min_k, len(sorted_by_proj) + 1):
        prefix = sorted_by_proj[:k]
        # Never recommend discarding a tank with > MAX_BUNDLE_CANDIDATE_PCT remaining
        if k > min_k and projected[prefix[-1]] > MAX_BUNDLE_CANDIDATE_PCT:
            break
        eval_res = _evaluate_subset(
            selected_set=set(prefix),
            ordered_channels=ordered_channels,
            projected=projected,
            prices=prices,
            flush_drop_pct=flush_drop,
            fixed_flush_cost=fixed_flush_cost,
        )
        candidates.append(eval_res)

    cascade_free = [c for c in candidates if not c["cascades"]]
    pool = cascade_free if cascade_free else candidates
    best = min(pool, key=lambda c: (c["total_waste"], c["count"]))

    # Choose the best realistic smaller alternative so net savings are never overstated
    best_set = set(best["selected"])
    cascade_only_set = set(
        ch for ch in sorted_by_proj if projected[ch] <= flush_drop + 1.0
    )
    forced_only_set = set(forced_channels) or {sorted_by_proj[0]}

    baseline_label = "No optional tanks need bundling"
    baseline_waste = best["total_waste"]
    baseline_flushes_saved = 0

    smaller_cascade_free = [c for c in cascade_free if c["count"] < best["count"]]
    if smaller_cascade_free:
        runner_up = min(smaller_cascade_free, key=lambda c: (c["total_waste"], c["count"]))
        runner_set = set(runner_up["selected"])
        skipped = [ch for ch in sorted_by_proj if ch in best_set and ch not in runner_set]
        baseline_waste = runner_up["total_waste"]
        baseline_flushes_saved = max(0, runner_up["extra_flushes"] - best["extra_flushes"])
        skipped_str = ", ".join(skipped)
        flush_word = "flush" if baseline_flushes_saved == 1 else "flushes"
        action_phrase = (
            f"leaving {skipped_str} stranded"
            if len(skipped) == 1
            else f"leaving {skipped_str} for a separate swap"
        )
        baseline_label = (
            f"vs. {action_phrase} "
            f"(+{baseline_flushes_saved} absorber {flush_word} saved)"
        )
    elif len(best_set) > len(forced_only_set):
        # Optimal bundle protected cascade tank(s)
        casc_added = [ch for ch in sorted_by_proj if ch in best_set and ch not in forced_only_set]
        base_eval = _evaluate_subset(
            selected_set=forced_only_set,
            ordered_channels=ordered_channels,
            projected=projected,
            prices=prices,
            flush_drop_pct=flush_drop,
            fixed_flush_cost=fixed_flush_cost,
        )
        baseline_waste = base_eval["total_waste"]
        baseline_flushes_saved = max(1, base_eval["extra_flushes"] - best["extra_flushes"])
        added_str = ", ".join(casc_added)
        flush_word = "flush" if baseline_flushes_saved == 1 else "flushes"
        baseline_label = (
            f"vs. letting {added_str} cascade "
            f"(+{baseline_flushes_saved} absorber {flush_word} saved)"
        )

    net_savings = round(max(0.0, baseline_waste - best["total_waste"]), 2)

    return {
        "available": True,
        "mode": mode,
        "all_healthy": all_healthy,
        "min_level": min_level,
        "drain_until_trigger": drain_until_trigger,
        "trigger_channels": trigger_channels,
        "forced_channels": forced_channels,
        "cascade_only_channels": [ch for ch in sorted_by_proj if ch in cascade_only_set],
        "projected_levels": projected,
        "current_levels": levels,
        "calibration": calibration,
        "recommended": {
            **best,
            "net_savings": net_savings,
            "baseline_waste": baseline_waste,
            "baseline_label": baseline_label,
            "absorber_flushes_saved": baseline_flushes_saved,
        },
        "history": list(reversed(sessions)),
    }
