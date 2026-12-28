# -*- coding: utf-8 -*-
"""
IELTS Focus Studio — General Dynamic Monte Carlo Simulation Engine (v2.2.0)

Supports:
- Any user starting baseline (L/R/W/S from 3.5 to 8.5)
- Any target overall band (5.5 to 8.5; target_sum = target_overall * 4 - 1.0)
- Optional single-skill minimum band requirement (`min_band`: 0 / 5.5 / 6.0 / 6.5 / 7.0)
- Both Academic (A) and General Training (G) Reading raw-score conversion tables
- Full 3.5 -> 8.5 piecewise exponentially increasing effort curves
- Optional planned holiday/break days (no hardcoded calendar dates)
- Real 7-day rolling calibration from tracker.csv with cold-start smoothing
"""

from __future__ import annotations

import csv as _csv
import os
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import numpy as np

N_SIM = 10_000
SEED = 42

# ==============================================================================
# 1. OFFICIAL IELTS RAW-SCORE CONVERSION TABLES (0–40 -> Band)
# ==============================================================================
def raw_to_listening_band(c: float) -> float:
    c = int(round(c))
    if c >= 39: return 9.0
    if c >= 37: return 8.5
    if c >= 35: return 8.0
    if c >= 32: return 7.5
    if c >= 30: return 7.0
    if c >= 26: return 6.5
    if c >= 23: return 6.0
    if c >= 18: return 5.5
    if c >= 16: return 5.0
    if c >= 13: return 4.5
    if c >= 10: return 4.0
    return 3.5


def raw_to_reading_band(c: float, exam_type: str = "academic") -> float:
    c = int(round(c))
    if str(exam_type).lower().startswith("g"):
        # General Training Reading
        if c >= 40: return 9.0
        if c >= 39: return 8.5
        if c >= 37: return 8.0
        if c >= 36: return 7.5
        if c >= 34: return 7.0
        if c >= 32: return 6.5
        if c >= 30: return 6.0
        if c >= 27: return 5.5
        if c >= 23: return 5.0
        if c >= 19: return 4.5
        if c >= 15: return 4.0
        return 3.5
    # Academic Reading
    if c >= 39: return 9.0
    if c >= 37: return 8.5
    if c >= 35: return 8.0
    if c >= 33: return 7.5
    if c >= 30: return 7.0
    if c >= 27: return 6.5
    if c >= 23: return 6.0
    if c >= 19: return 5.5
    if c >= 15: return 5.0
    if c >= 13: return 4.5
    if c >= 10: return 4.0
    return 3.5


# ==============================================================================
# 2. FULL-RANGE (3.5 -> 8.5) PIECEWISE EXPONENTIALLY STEEPER EFFORT CURVES
#    (from_band, to_band, median_effective_hours)
# ==============================================================================
STEP_HOURS: Dict[str, List[Tuple[float, float, float]]] = {
    "L": [
        (3.5, 4.0, 14.0),
        (4.0, 4.5, 16.0),
        (4.5, 5.0, 18.0),
        (5.0, 5.5, 26.0),
        (5.5, 6.0, 38.0),
        (6.0, 6.5, 55.0),
        (6.5, 7.0, 82.0),
        (7.0, 7.5, 120.0),
        (7.5, 8.0, 175.0),
        (8.0, 8.5, 245.0),
    ],
    "R": [
        (3.5, 4.0, 14.0),
        (4.0, 4.5, 16.0),
        (4.5, 5.0, 18.0),
        (5.0, 5.5, 20.0),
        (5.5, 6.0, 28.0),
        (6.0, 6.5, 44.0),
        (6.5, 7.0, 72.0),
        (7.0, 7.5, 112.0),
        (7.5, 8.0, 168.0),
        (8.0, 8.5, 235.0),
    ],
    "W": [
        (3.5, 4.0, 18.0),
        (4.0, 4.5, 22.0),
        (4.5, 5.0, 28.0),
        (5.0, 5.5, 38.0),
        (5.5, 6.0, 78.0),
        (6.0, 6.5, 130.0),
        (6.5, 7.0, 210.0),
        (7.0, 7.5, 320.0),
        (7.5, 8.0, 460.0),
        (8.0, 8.5, 620.0),
    ],
    "S": [
        (3.5, 4.0, 12.0),
        (4.0, 4.5, 15.0),
        (4.5, 5.0, 22.0),
        (5.0, 5.5, 58.0),
        (5.5, 6.0, 98.0),
        (6.0, 6.5, 155.0),
        (6.5, 7.0, 240.0),
        (7.0, 7.5, 355.0),
        (7.5, 8.0, 495.0),
        (8.0, 8.5, 660.0),
    ],
}

# Generic allocation strategies
STRATEGIES = {
    "listen_read": {
        "name": "听读主攻（适合输入提分空间大）",
        "weights": {"L": 0.34, "R": 0.34, "W": 0.16, "S": 0.16},
    },
    "balanced": {
        "name": "均衡提分（四科稳步推进）",
        "weights": {"L": 0.26, "R": 0.26, "W": 0.24, "S": 0.24},
    },
    "output": {
        "name": "输出突破（写作/口语权重更高）",
        "weights": {"L": 0.20, "R": 0.20, "W": 0.30, "S": 0.30},
    },
}

EXAM_SIGMA = {"L": 0.28, "R": 0.27, "W": 0.25, "S": 0.35}


def round_ielts_half(x: np.ndarray) -> np.ndarray:
    """Round continuous band score to nearest 0.5, clipped to [3.5, 9.0]."""
    return np.clip(np.round(x * 2.0) / 2.0, 3.5, 9.0)


def continuous_gain_from(skill: str, start_band: float, eff_hours: np.ndarray, rate_mult: np.ndarray) -> np.ndarray:
    """Map effective study hours to continuous latent band score starting from any band."""
    rem = np.maximum(0.0, eff_hours * rate_mult)
    score = np.full_like(eff_hours, float(start_band), dtype=float)
    for b_from, b_to, req_h in STEP_HOURS[skill]:
        if b_to <= start_band:
            continue
        span = b_to - b_from
        eff_start = max(float(start_band), b_from)
        needed = req_h * ((b_to - eff_start) / span)
        used = np.minimum(rem, needed)
        score += (used / req_h) * span
        rem = np.maximum(rem - used, 0.0)
    return score


def sleep_efficiency_factor(sleep_h: float) -> float:
    if sleep_h <= 5.0:
        return 0.72
    if sleep_h <= 6.0:
        return 0.72 + (sleep_h - 5.0) * 0.13
    if sleep_h <= 7.0:
        return 0.85 + (sleep_h - 6.0) * 0.12
    if sleep_h <= 7.5:
        return 0.97 + (sleep_h - 7.0) * 0.06
    return 1.00


@dataclass
class DynamicConfig:
    baseline: Dict[str, float]
    target_overall: float = 6.5
    min_band: float = 0.0          # Optional single-skill floor (0 = none)
    remaining_days: int = 60
    nominal_daily_h: float = 4.0
    holiday_days: int = 0          # Optional planned break/holiday days
    holiday_daily_h: float = 1.0   # Daily study hours during holiday days
    sleep_hours: float = 7.0
    class_share: float = 0.0       # Passive lecture share (0..0.6)
    other_crowding: float = 0.08   # Work/coursework crowding-out ratio
    body_doubling: str = "none"    # "none" | "strict" | "chatty"
    extra_time_bonus: bool = False # Optional +25% CBT reading/writing accommodation
    two_exams: bool = False        # Optional mid-way warm-up sitting
    strategy: str = "balanced"     # "listen_read" | "balanced" | "output" | "auto"
    custom_weights: Optional[Dict[str, float]] = None

    @property
    def target_sum(self) -> float:
        return round((self.target_overall * 4.0 - 1.0) * 2.0) / 2.0


def suggest_weights(baseline: Dict[str, float], target_overall: float, min_band: float) -> Dict[str, float]:
    """Auto-suggest normalized time weights biased toward skills furthest from target/floor."""
    goal_each = max(target_overall, min_band)
    gaps = {}
    for k in ("L", "R", "W", "S"):
        gap = max(0.35, goal_each - float(baseline.get(k, 5.0)))
        # Harder output skills get a mild boost when below target
        mult = 1.15 if k in ("W", "S") and float(baseline.get(k, 5.0)) < goal_each else 1.0
        gaps[k] = gap * mult
    s = sum(gaps.values()) or 1.0
    return {k: round(v / s, 3) for k, v in gaps.items()}


def compute_recent_7d_calibration(
    tracker_path: str,
    planned_nom_h: float,
    planned_sleep_h: float,
    max_days: int = 7,
) -> Dict:
    hours_vals: List[float] = []
    sleep_vals: List[float] = []
    if tracker_path and os.path.exists(tracker_path):
        try:
            with open(tracker_path, "r", encoding="utf-8-sig", newline="") as f:
                for row in _csv.DictReader(f):
                    try:
                        nh = float(row.get("actual_net_hours") or "")
                        if nh > 0:
                            hours_vals.append(nh)
                    except ValueError:
                        pass
                    try:
                        sh = float(row.get("sleep_hours") or "")
                        if 2.0 <= sh <= 14.0:
                            sleep_vals.append(sh)
                    except ValueError:
                        pass
        except Exception:
            pass

    recent_h = hours_vals[-max_days:]
    recent_s = sleep_vals[-max_days:]
    n_h, n_s = len(recent_h), len(recent_s)

    def _w(n: int) -> float:
        if n <= 0: return 0.0
        if n == 1: return 0.25
        if n == 2: return 0.50
        return 1.0

    wh, ws = _w(n_h), _w(n_s)
    real_h = float(np.mean(recent_h)) if n_h > 0 else None
    real_s = float(np.mean(recent_s)) if n_s > 0 else None
    cal_h = (wh * real_h + (1.0 - wh) * planned_nom_h) if real_h is not None else planned_nom_h
    cal_s = (ws * real_s + (1.0 - ws) * planned_sleep_h) if real_s is not None else planned_sleep_h

    return {
        "n_hours_days": n_h,
        "n_sleep_days": n_s,
        "weight_hours": wh,
        "weight_sleep": ws,
        "real_avg_hours": round(real_h, 2) if real_h is not None else None,
        "real_avg_sleep": round(real_s, 2) if real_s is not None else None,
        "calibrated_nom_h": round(cal_h, 2),
        "calibrated_sleep_h": round(cal_s, 2),
        "has_real_data": (n_h > 0 or n_s > 0),
    }


def simulate_dynamic(cfg: DynamicConfig, n_sim: int = N_SIM, seed: int = SEED) -> Dict:
    """Run Monte Carlo simulation for any user's baseline, exam timeline, and target."""
    rng = np.random.default_rng(seed)
    rem_days = max(1, int(cfg.remaining_days))
    hol_days = max(0, min(rem_days, int(cfg.holiday_days)))
    reg_days = max(0, rem_days - hol_days)

    # Diminishing marginal efficiency above 6.5h/day nominal
    h_eff_daily = float(cfg.nominal_daily_h)
    if h_eff_daily > 6.5:
        extra = h_eff_daily - 6.5
        h_eff_daily = 6.5 + extra * (0.78 if cfg.sleep_hours < 6.8 else 0.88)

    raw_nominal = reg_days * h_eff_daily + hol_days * float(cfg.holiday_daily_h)
    use_two_exams = bool(cfg.two_exams and rem_days >= 28)
    if use_two_exams:
        raw_nominal = max(0.0, raw_nominal - 1.5 * float(cfg.nominal_daily_h))

    class_conv = np.clip(rng.normal(0.55, 0.06, n_sim), 0.38, 0.72)
    self_conv = np.clip(rng.normal(0.92, 0.04, n_sim), 0.78, 1.00)
    mode_eff = cfg.class_share * class_conv + (1.0 - cfg.class_share) * self_conv

    base_sleep = sleep_efficiency_factor(cfg.sleep_hours)
    sleep_eff = np.clip(rng.normal(base_sleep, 0.035, n_sim), 0.65, 1.02)

    crowd_loss = np.clip(rng.normal(cfg.other_crowding, 0.045, n_sim), 0.0, 0.35)
    avail_eff = 1.0 - crowd_loss

    if cfg.body_doubling == "strict":
        f_base = np.clip(rng.normal(0.99, 0.045, n_sim), 0.80, 1.07)
        c_drag = np.clip(rng.normal(0.018, 0.012, n_sim), 0.0, 0.065)
        focus_var = f_base * (1.0 - c_drag)
        slump = rng.random(n_sim) < 0.025
        focus_var = np.where(slump, focus_var * rng.uniform(0.85, 0.93, n_sim), focus_var)
    elif cfg.body_doubling == "chatty":
        f_base = np.clip(rng.normal(0.97, 0.05, n_sim), 0.78, 1.05)
        c_drag = np.clip(rng.normal(0.11, 0.04, n_sim), 0.03, 0.24)
        focus_var = f_base * (1.0 - c_drag)
        slump = rng.random(n_sim) < 0.04
        focus_var = np.where(slump, focus_var * rng.uniform(0.80, 0.90, n_sim), focus_var)
    else:
        focus_var = np.clip(rng.normal(0.95, 0.06, n_sim), 0.72, 1.06)
        slump = rng.random(n_sim) < 0.08
        focus_var = np.where(slump, focus_var * rng.uniform(0.75, 0.88, n_sim), focus_var)

    net_h_final = raw_nominal * mode_eff * sleep_eff * avail_eff * focus_var

    # Select weights
    if cfg.custom_weights:
        weights = dict(cfg.custom_weights)
    elif cfg.strategy == "auto":
        weights = suggest_weights(cfg.baseline, cfg.target_overall, cfg.min_band)
    else:
        weights = dict(STRATEGIES.get(cfg.strategy, STRATEGIES["balanced"])["weights"])

    g_apt = rng.normal(0.0, 0.08, n_sim)
    rate_mult = {
        k: np.clip(1.0 + g_apt + rng.normal(0.0, 0.09, n_sim), 0.68, 1.32)
        for k in ("L", "R", "W", "S")
    }

    # Skill rust penalty only if user plans >= 3 low-study holiday days (< 1.0h/day)
    if hol_days >= 3 and cfg.holiday_daily_h < 1.0:
        rust_scale = min(1.0, hol_days / 9.0) * max(0.0, 1.0 - cfg.holiday_daily_h / 1.0)
        rust = {"L": 0.18 * rust_scale, "R": 0.13 * rust_scale, "W": 0.10 * rust_scale, "S": 0.22 * rust_scale}
    else:
        rust = {"L": 0.0, "R": 0.0, "W": 0.0, "S": 0.0}

    diag_boost = 0.045 if use_two_exams else 0.0
    sigma_scale = 0.92 if use_two_exams else 1.00
    extra_lift = {"L": 0.05, "R": 0.30, "W": 0.18, "S": 0.0} if cfg.extra_time_bonus else {"L": 0.0, "R": 0.0, "W": 0.0, "S": 0.0}
    common_shock = rng.normal(0.0, 0.12, n_sim)

    final_scores = {}
    for k in ("L", "R", "W", "S"):
        hk = net_h_final * float(weights[k])
        lat = continuous_gain_from(k, cfg.baseline[k], hk, rate_mult[k]) - rust[k] + diag_boost + extra_lift[k]
        obs = lat + common_shock + rng.normal(0.0, EXAM_SIGMA[k] * sigma_scale, n_sim)
        final_scores[k] = round_ielts_half(obs)

    final_sum = final_scores["L"] + final_scores["R"] + final_scores["W"] + final_scores["S"]
    final_min = np.minimum.reduce([final_scores["L"], final_scores["R"], final_scores["W"], final_scores["S"]])
    final_overall = round_ielts_half(final_sum / 4.0)

    target_sum = cfg.target_sum
    min_req = float(cfg.min_band or 0.0)
    pass_final = (final_sum >= target_sum) & (final_min >= min_req)

    pass_mid = np.zeros(n_sim, dtype=bool)
    if use_two_exams:
        mid_net_h = net_h_final * 0.50
        m_common = rng.normal(0.0, 0.12, n_sim)
        m_scores = {}
        for k in ("L", "R", "W", "S"):
            hk = mid_net_h * float(weights[k])
            lat = continuous_gain_from(k, cfg.baseline[k], hk, rate_mult[k]) + extra_lift[k]
            m_scores[k] = round_ielts_half(lat + m_common + rng.normal(0.0, EXAM_SIGMA[k], n_sim))
        m_sum = m_scores["L"] + m_scores["R"] + m_scores["W"] + m_scores["S"]
        m_min = np.minimum.reduce([m_scores["L"], m_scores["R"], m_scores["W"], m_scores["S"]])
        pass_mid = (m_sum >= target_sum) & (m_min >= min_req)

    pass_any = pass_final | pass_mid

    # Dynamic histogram centered cleanly around target_sum (or median)
    center = round(float(target_sum) * 2.0) / 2.0
    hist_min = max(14.0, center - 4.0)
    hist_max = min(36.0, center + 4.0)
    bins = []
    v = hist_min
    while v <= hist_max + 0.01:
        cnt = int(np.sum(np.abs(final_sum - v) < 0.25))
        bins.append({"score": round(v, 1), "count": cnt, "pct": round(cnt / n_sim * 100.0, 2)})
        v += 0.5

    # Per-skill display targets derived from overall goal & floor
    targets = {k: max(float(cfg.target_overall), min_req) for k in ("L", "R", "W", "S")}

    return {
        "n_sim": n_sim,
        "target_overall": float(cfg.target_overall),
        "target_sum": float(target_sum),
        "min_band": min_req,
        "p_pass_cum": round(float(np.mean(pass_any)), 4),
        "p_pass_final": round(float(np.mean(pass_final)), 4),
        "p_floor_fail": round(float(np.mean((final_sum >= target_sum) & (final_min < min_req))), 4) if min_req > 0 else 0.0,
        "p_minus_half": round(float(np.mean(final_sum >= (target_sum - 2.0))), 4),
        "p_plus_half": round(float(np.mean(final_sum >= (target_sum + 2.0))), 4),
        "sum_p10": round(float(np.percentile(final_sum, 10)), 1),
        "sum_p50": round(float(np.percentile(final_sum, 50)), 1),
        "sum_p90": round(float(np.percentile(final_sum, 90)), 1),
        "overall_p50": round(float(np.percentile(final_overall, 50)), 1),
        "net_h_mean": round(float(np.mean(net_h_final)), 1),
        "raw_nominal_mean": round(float(raw_nominal), 1),
        "skill_means": {k: round(float(np.mean(final_scores[k])), 2) for k in ("L", "R", "W", "S")},
        "targets": targets,
        "weights": weights,
        "histogram": bins,
        "two_exams_effective": use_two_exams,
        "source": "probability_model.py 通用动态蒙特卡洛引擎 (N=10,000)",
    }


if __name__ == "__main__":
    demo = simulate_dynamic(
        DynamicConfig(
            baseline={"L": 5.5, "R": 5.5, "W": 5.0, "S": 5.0},
            target_overall=6.5,
            min_band=6.0,
            remaining_days=60,
            nominal_daily_h=4.5,
            sleep_hours=7.0,
            strategy="auto",
        )
    )
    print(f"Demo (5.5/5.5/5.0/5.0 -> 6.5, min 6.0, 60d x 4.5h): "
          f"P(pass)={demo['p_pass_cum']*100:.1f}%, P50={demo['sum_p50']} ({demo['overall_p50']}), "
          f"net_h={demo['net_h_mean']}h")
