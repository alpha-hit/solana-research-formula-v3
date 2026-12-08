#!/usr/bin/env python3
"""SOLAR-6 -- The Daily Solana Research Formula (round-2 polish).

A complete, usable daily research routine for one Solana token, in one
file. Six pillars, each scored 0-100 from concrete on-chain and market
inputs, z-scored against a 30-day baseline, blended with fixed weights
that sum to 1.00. Hard vetoes override the score. Decision bands turn
the score into an action: ACT / WATCH / IGNORE / AVOID.

Run:  python3 main.py
The program scores a fixed worked example (the sample token SOLARIS),
prints the full breakdown, and writes the one-line verdict to
/output/entry.txt when that directory exists. Fully deterministic:
no network, no clock, no randomness -- two runs print byte-identical
output.
"""

from __future__ import annotations

import json
import math
import os
import sys

# ---------------------------------------------------------------- weights
# Six pillars, fixed weights summing to exactly 1.00. Liquidity and
# holders carry the most weight because they are the hardest to fake
# for a day; social carries the least because it is the easiest.
WEIGHTS = {
    "liquidity": 0.20,
    "holders": 0.20,
    "developer": 0.15,
    "social": 0.15,
    "structure": 0.15,
    "safety": 0.15,
}

# Decision bands on the 0-100 composite score.
BANDS = (
    (75.0, "ACT", "open or add, 1-2% of portfolio, in two tranches"),
    (55.0, "WATCH", "no new position; alerts on, re-score tomorrow"),
    (40.0, "IGNORE", "pass today; re-check only if a veto clears"),
    (0.0, "AVOID", "do not touch; a veto or a failing pillar says why"),
)

# Hard vetoes: any one of these forces the composite to 0, whatever
# the pillars say. A token that can rug, freeze or dump on you is not
# a research opportunity, it is a trap.
VETOES = (
    ("mint_authority", "mint authority still enabled"),
    ("freeze_authority", "freeze authority still enabled"),
    ("unlock_cliff", "unlock over 15% of supply inside 30 days"),
    ("thin_pool", "pool depth under $50k with LP unlocked"),
)


def clamp(x: float, lo: float = 0.0, hi: float = 100.0) -> float:
    """Clamp a score into [lo, hi]."""
    return max(lo, min(hi, x))


def z_to_score(z: float, scale: float = 12.0) -> float:
    """Map a z-score against the 30-day baseline onto 0-100.

    z = 0 (exactly at baseline) scores 50; each standard deviation
    moves the score by `scale` points, clamped to the 0-100 range.
    """
    return clamp(50.0 + scale * z)


def ratio_score(value: float, good: float, bad: float) -> float:
    """Linear 0-100 score between a bad value (0) and a good one (100)."""
    if good == bad:
        return 50.0
    return clamp(100.0 * (value - bad) / (good - bad))


# ------------------------------------------------------------- the pillars
def pillar_liquidity(d: dict) -> tuple[float, str]:
    """Can you get in and out? Volume/mcap and pool depth vs baseline."""
    vol_mcap = d["volume_24h_usd"] / d["market_cap_usd"] * 100.0
    depth_z = (d["pool_depth_usd"] - d["pool_depth_30d_median_usd"]) / max(
        1.0, d["pool_depth_30d_std_usd"]
    )
    vol_part = ratio_score(vol_mcap, good=12.0, bad=2.0)
    depth_part = z_to_score(depth_z)
    score = 0.60 * vol_part + 0.40 * depth_part
    note = (
        f"vol/mcap {vol_mcap:.1f}% -> {vol_part:.0f}; "
        f"pool ${d['pool_depth_usd']/1e6:.2f}M vs 30d median "
        f"${d['pool_depth_30d_median_usd']/1e6:.2f}M (z={depth_z:+.2f}) -> {depth_part:.0f}"
    )
    return score, note


def pillar_holders(d: dict) -> tuple[float, str]:
    """Is the crowd growing and spread out, or one wallet away from exit?"""
    growth_z = (d["holder_growth_7d_pct"] - d["holder_growth_30d_avg_pct"]) / max(
        0.5, d["holder_growth_30d_std_pct"]
    )
    growth_part = z_to_score(growth_z)
    # Top-10 concentration: 10% is excellent, 40% is a red flag.
    conc_part = ratio_score(100.0 - d["top10_pct"], good=90.0, bad=60.0)
    new_part = ratio_score(d["new_holders_per_day"], good=800.0, bad=50.0)
    score = 0.45 * growth_part + 0.35 * conc_part + 0.20 * new_part
    note = (
        f"holders {d['holders']:,} (+{d['holder_growth_7d_pct']:.1f}% 7d, "
        f"z={growth_z:+.2f}) -> {growth_part:.0f}; top-10 {d['top10_pct']:.0f}% "
        f"-> {conc_part:.0f}; +{d['new_holders_per_day']:,}/day -> {new_part:.0f}"
    )
    return score, note


def pillar_developer(d: dict) -> tuple[float, str]:
    """Is anyone still building? Commits vs baseline, contributors, freshness."""
    commits_z = (d["commits_7d"] - d["commits_weekly_avg_30d"]) / max(
        1.0, d["commits_weekly_std_30d"]
    )
    commits_part = z_to_score(commits_z)
    contrib_part = ratio_score(d["contributors_30d"], good=12.0, bad=2.0)
    # Freshness: a commit yesterday scores 100, silence for 30 days scores 0.
    fresh_part = ratio_score(30.0 - d["days_since_last_commit"], good=29.0, bad=0.0)
    score = 0.50 * commits_part + 0.30 * contrib_part + 0.20 * fresh_part
    note = (
        f"{d['commits_7d']} commits/7d vs {d['commits_weekly_avg_30d']:.0f} avg "
        f"(z={commits_z:+.2f}) -> {commits_part:.0f}; "
        f"{d['contributors_30d']} contributors -> {contrib_part:.0f}; "
        f"last commit {d['days_since_last_commit']}d ago -> {fresh_part:.0f}"
    )
    return score, note


def pillar_social(d: dict) -> tuple[float, str]:
    """Is attention real and rising, or bought? Mentions, engagement, smart money."""
    mentions_z = (d["mentions_growth_7d_pct"] - 0.0) / max(
        5.0, d["mentions_growth_30d_std_pct"]
    )
    mentions_part = z_to_score(mentions_z)
    engage_part = ratio_score(d["engagement_pct"], good=5.0, bad=0.5)
    smart_part = ratio_score(d["smart_wallets_added_7d"], good=10.0, bad=0.0)
    score = 0.40 * mentions_part + 0.35 * engage_part + 0.25 * smart_part
    note = (
        f"mentions +{d['mentions_growth_7d_pct']:.0f}% 7d (z={mentions_z:+.2f}) "
        f"-> {mentions_part:.0f}; engagement {d['engagement_pct']:.1f}% "
        f"-> {engage_part:.0f}; {d['smart_wallets_added_7d']} smart wallets added "
        f"-> {smart_part:.0f}"
    )
    return score, note


def pillar_structure(d: dict) -> tuple[float, str]:
    """Where is price versus its own history? VWAP, volatility, drawdown."""
    vwap_dev = (d["price_usd"] - d["vwap_30d_usd"]) / d["vwap_30d_usd"] * 100.0
    # Within +5% to +15% above VWAP is healthy momentum; far above is extended.
    if vwap_dev <= 5.0:
        vwap_part = ratio_score(vwap_dev, good=5.0, bad=-10.0)
    elif vwap_dev <= 15.0:
        vwap_part = 100.0 - 3.0 * (vwap_dev - 5.0)
    else:
        vwap_part = max(0.0, 70.0 - 4.0 * (vwap_dev - 15.0))
    # Volatility: 40-80% annualised is normal for Solana; above 120% is chaos.
    vol_part = ratio_score(120.0 - d["volatility_30d_pct"], good=80.0, bad=0.0)
    # Drawdown from ATH: -20% is fine, -80% is a corpse or a bargain.
    dd_part = ratio_score(d["drawdown_from_ath_pct"], good=-20.0, bad=-80.0)
    score = 0.40 * vwap_part + 0.30 * vol_part + 0.30 * dd_part
    note = (
        f"price ${d['price_usd']:.2f} vs 30d VWAP ${d['vwap_30d_usd']:.2f} "
        f"({vwap_dev:+.1f}%) -> {vwap_part:.0f}; 30d vol {d['volatility_30d_pct']:.0f}% "
        f"-> {vol_part:.0f}; drawdown {d['drawdown_from_ath_pct']:.0f}% -> {dd_part:.0f}"
    )
    return score, note


def pillar_safety(d: dict) -> tuple[float, str]:
    """What can hurt you tomorrow? Authorities, locks, unlocks."""
    auth_part = 100.0 if not (d["mint_authority"] or d["freeze_authority"]) else 0.0
    lock_part = ratio_score(d["lp_locked_pct"], good=90.0, bad=0.0)
    # Next unlock: 0% of supply is perfect, 15%+ inside 30 days is a veto.
    unlock_part = ratio_score(15.0 - d["next_unlock_pct"], good=15.0, bad=0.0)
    score = 0.40 * auth_part + 0.35 * lock_part + 0.25 * unlock_part
    note = (
        f"mint {'ON' if d['mint_authority'] else 'revoked'}, freeze "
        f"{'ON' if d['freeze_authority'] else 'revoked'} -> {auth_part:.0f}; "
        f"LP {d['lp_locked_pct']:.0f}% locked -> {lock_part:.0f}; next unlock "
        f"{d['next_unlock_pct']:.1f}% in {d['next_unlock_days']}d -> {unlock_part:.0f}"
    )
    return score, note


PILLARS = (
    ("liquidity", "Liquidity health", pillar_liquidity),
    ("holders", "Holder quality", pillar_holders),
    ("developer", "Developer pulse", pillar_developer),
    ("social", "Social signal", pillar_social),
    ("structure", "Market structure", pillar_structure),
    ("safety", "On-chain safety", pillar_safety),
)


def check_vetoes(d: dict) -> list[str]:
    """Return the list of tripped hard vetoes (empty means none)."""
    hit = []
    if d["mint_authority"]:
        hit.append("mint_authority")
    if d["freeze_authority"]:
        hit.append("freeze_authority")
    if d["next_unlock_pct"] > 15.0 and d["next_unlock_days"] <= 30:
        hit.append("unlock_cliff")
    if d["pool_depth_usd"] < 50_000 and d["lp_locked_pct"] < 50.0:
        hit.append("thin_pool")
    return hit


def decide(score: float) -> tuple[str, str]:
    """Map a composite score onto a decision band."""
    for floor, name, action in BANDS:
        if score >= floor:
            return name, action
    return "AVOID", BANDS[-1][2]


# ------------------------------------------------------- worked example data
# Sample token SOLARIS: fixed, public, illustrative inputs -- the same
# numbers every run, so the score is reproducible by hand.
SAMPLE = {
    "symbol": "SOLARIS",
    "price_usd": 0.79,
    "market_cap_usd": 38_000_000,
    "volume_24h_usd": 4_200_000,
    "pool_depth_usd": 1_900_000,
    "pool_depth_30d_median_usd": 1_200_000,
    "pool_depth_30d_std_usd": 350_000,
    "holders": 48_200,
    "holder_growth_7d_pct": 8.4,
    "holder_growth_30d_avg_pct": 3.1,
    "holder_growth_30d_std_pct": 2.6,
    "top10_pct": 18.0,
    "new_holders_per_day": 640,
    "commits_7d": 42,
    "commits_weekly_avg_30d": 26.0,
    "commits_weekly_std_30d": 7.0,
    "contributors_30d": 9,
    "days_since_last_commit": 1,
    "mentions_growth_7d_pct": 31.0,
    "mentions_growth_30d_std_pct": 14.0,
    "engagement_pct": 4.1,
    "smart_wallets_added_7d": 6,
    "vwap_30d_usd": 0.71,
    "volatility_30d_pct": 68.0,
    "drawdown_from_ath_pct": -34.0,
    "mint_authority": False,
    "freeze_authority": False,
    "lp_locked_pct": 92.0,
    "next_unlock_pct": 4.2,
    "next_unlock_days": 47,
}

# Alert rules: fire when a pillar or the composite crosses a line.
ALERTS = (
    ("composite >= 75", "ACT band reached -- size the position today"),
    ("composite < 40", "AVOID band -- remove from the watchlist"),
    ("safety < 50", "safety pillar failing -- check authorities and locks now"),
    ("liquidity < 40", "liquidity drying up -- do not add, plan the exit"),
    ("holders growth z < -1", "holder growth stalling -- momentum is leaving"),
)


def score_token(d: dict) -> dict:
    """Score one token end to end. Returns the full breakdown."""
    pillars = {}
    for key, _label, fn in PILLARS:
        s, note = fn(d)
        pillars[key] = {"score": round(s, 1), "weight": WEIGHTS[key], "note": note}
    vetoes = check_vetoes(d)
    raw = sum(p["score"] * WEIGHTS[k] for k, p in pillars.items())
    composite = 0.0 if vetoes else raw
    band, action = decide(composite)
    fired = [text for rule, text in ALERTS if _alert_fires(rule, composite, pillars, d)]
    return {
        "symbol": d["symbol"],
        "pillars": pillars,
        "vetoes": vetoes,
        "composite": round(composite, 1),
        "raw_composite": round(raw, 1),
        "band": band,
        "action": action,
        "alerts": fired,
    }


def _alert_fires(rule: str, composite: float, pillars: dict, d: dict) -> bool:
    """Evaluate one alert rule against a scored token."""
    if rule.startswith("composite >="):
        return composite >= float(rule.split(">=")[1])
    if rule.startswith("composite <"):
        return composite < float(rule.split("<")[1])
    if rule.startswith("safety <"):
        return pillars["safety"]["score"] < float(rule.split("<")[1])
    if rule.startswith("liquidity <"):
        return pillars["liquidity"]["score"] < float(rule.split("<")[1])
    if rule.startswith("holders growth z <"):
        z = (d["holder_growth_7d_pct"] - d["holder_growth_30d_avg_pct"]) / max(
            0.5, d["holder_growth_30d_std_pct"]
        )
        return z < float(rule.split("<")[1])
    return False


def render(result: dict) -> str:
    """Render the full daily report as text."""
    lines = []
    lines.append(f"SOLAR-6 -- Daily Solana Research Formula -- {result['symbol']}")
    lines.append("=" * 64)
    for key, label, _fn in PILLARS:
        p = result["pillars"][key]
        lines.append(
            f"{label:<18} {p['score']:>5.1f}/100  (w={p['weight']:.2f})  {p['note']}"
        )
    lines.append("-" * 64)
    lines.append(
        f"Composite: {result['composite']:.1f}/100"
        + (f"  (raw {result['raw_composite']:.1f}, vetoed)"
           if result["vetoes"] else "")
        + f"  -> {result['band']}: {result['action']}"
    )
    if result["vetoes"]:
        lines.append("VETOES TRIPPED: " + ", ".join(result["vetoes"]))
    if result["alerts"]:
        lines.append("Alerts firing:")
        for a in result["alerts"]:
            lines.append(f"  ! {a}")
    lines.append("")
    lines.append("Daily routine (10 minutes, every morning):")
    lines.append("  1. Ingest: pull the 6 pillars' inputs for each watchlist token.")
    lines.append("  2. Z-score: score each pillar against its 30-day baseline.")
    lines.append("  3. Decide: ACT / WATCH / IGNORE / AVOID from the bands above.")
    lines.append("  4. Alert: act on any firing rule; log the score in the journal.")
    lines.append("  5. Harden: re-check authorities, locks and unlocks before sizing.")
    return "\n".join(lines) + "\n"


def one_line(result: dict) -> str:
    """The one-line verdict: the entry itself."""
    parts = " + ".join(
        f"{k} {result['pillars'][k]['score']:.0f}"
        for k, _l, _f in PILLARS
    )
    return (
        f"SOLAR-6 daily Solana formula: {parts} -> {result['composite']:.1f}/100 "
        f"({result['band']}) -- {result['action']}."
    )


# A second worked example: the trap token. Same strong-looking pillars,
# but mint authority still on and a 22% unlock in 12 days -- the vetoes
# must force the composite to 0 no matter how good the rest looks.
SAMPLE_VETOED = dict(
    SAMPLE,
    symbol="RUGPUMP",
    mint_authority=True,
    next_unlock_pct=22.0,
    next_unlock_days=12,
)


def main() -> int:
    result = score_token(SAMPLE)
    report = render(result)
    sys.stdout.write(report)
    line = one_line(result)
    sys.stdout.write(line + "\n")
    # Prove the veto path with the trap token, same formula, same run.
    vetoed = score_token(SAMPLE_VETOED)
    sys.stdout.write(
        f"Veto check -- {vetoed['symbol']}: raw "
        f"{vetoed['raw_composite']:.1f}/100, vetoes "
        f"{', '.join(vetoed['vetoes'])} -> {vetoed['composite']:.1f}/100 "
        f"({vetoed['band']}).\n"
    )
    out_dir = "/output"
    if os.path.isdir(out_dir):
        with open(os.path.join(out_dir, "entry.txt"), "w", encoding="utf-8") as fh:
            fh.write(line + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
