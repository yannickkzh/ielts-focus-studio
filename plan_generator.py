# -*- coding: utf-8 -*-
"""
IELTS Focus Studio — Offline Rule-Based Study Plan Generator (v2.3.0)

Zero AI, zero network, zero hardcoded personal data.
Automatically builds daily checklists based on:
  - Starting baseline (L/R/W/S) & target overall / optional single-skill floor
  - Exam type: Academic (A) vs General Training (G)
  - Stage progression: S1 (foundation 30%) -> S2 (attack 45%) -> S3 (sprint 25% + weekly mock)
  - Available minutes today (including 60m ADHD low-energy rescue mode)
  - Rolling Cambridge test cursor (`plan_cursor`) so tasks advance every day
  - Most frequent `top_error_tag` from recent 7 days in tracker.csv
"""

from __future__ import annotations

import collections
import csv
import datetime as dt
import json
import os
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_START_BOOK = 15
MAX_BOOK = 19
MIN_BOOK = 10


def apply_catalog_cache(cache_path: str) -> bool:
    """Optionally merge a cached static `catalog.json` into in-memory topic lists (offline-safe)."""
    global MAX_BOOK, SPEAKING_TOPICS_P1, SPEAKING_TOPICS_P2, WRITING_T2_TOPICS, WRITING_T1_ACADEMIC, WRITING_T1_GENERAL
    if not cache_path or not os.path.exists(cache_path):
        return False
    try:
        with open(cache_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return False
        mb = int(data.get("cambridge_max_book") or 0)
        if 15 <= mb <= 30:
            MAX_BOOK = mb
        for key, gname in (
            ("speaking_p1_topics", "SPEAKING_TOPICS_P1"),
            ("speaking_p2_topics", "SPEAKING_TOPICS_P2"),
            ("writing_t2_topics", "WRITING_T2_TOPICS"),
            ("writing_t1_academic", "WRITING_T1_ACADEMIC"),
            ("writing_t1_general", "WRITING_T1_GENERAL"),
        ):
            vals = data.get(key)
            if isinstance(vals, list) and len(vals) >= 3:
                globals()[gname] = [str(x).strip() for x in vals if str(x).strip()]
        return True
    except Exception:
        return False

TIER_LABEL = {
    "foundation": "筑基档（稳基础提底线）",
    "breakthrough": "突破档（限时+替换+输出）",
    "high_score": "冲高档（控错+论证+思辨）",
    "stabilize": "稳分档（全真节奏+清错题）",
}

STAGE_LABEL = {
    "S1": "S1 基础筑基",
    "S2": "S2 题型强攻",
    "S3": "S3 考前冲刺",
}

ERROR_SUBJECT_HINT = {
    "拼写单复数": ("L", "R"),
    "同义替换漏听": ("L",),
    "定位慢": ("R",),
    "词汇硬伤": ("L", "R", "V"),
    "走神": ("L", "R"),
}

SPEAKING_TOPICS_P1 = [
    "家乡与居住环境",
    "学习/工作日常",
    "休闲娱乐与运动",
    "科技设备与互联网",
    "饮食习惯与烹饪",
    "出行交通与旅行",
    "音乐电影与阅读",
    "季节天气与周末安排",
]

SPEAKING_TOPICS_P2 = [
    "一位对你产生影响的人",
    "一次印象深刻的旅行或外出",
    "一件学到的新技能",
    "一个你喜欢的安静场所",
    "一次解决问题的经历",
    "一本书/电影/节目推荐",
    "一件对你很重要的物品",
    "一次帮助他人或团队合作的经历",
]

WRITING_T2_TOPICS = [
    "教育与在线学习",
    "科技对日常生活的影响",
    "环境与公共交通",
    "健康与生活方式",
    "工作与远程办公",
    "城市化与住房",
    "文化传统与全球化",
    "媒体信息与广告",
]

WRITING_T1_ACADEMIC = [
    "动态折线/柱状图",
    "静态对比柱状/饼图",
    "表格数据归纳",
    "流程图",
    "地图变迁图",
]

WRITING_T1_GENERAL = [
    "正式书信（投诉/申请）",
    "半正式书信（咨询/建议）",
    "非正式书信（邀请/感谢）",
    "正式书信（道歉/说明）",
]


def default_cursor(start_book: int = DEFAULT_START_BOOK) -> Dict[str, int]:
    bk = max(MIN_BOOK, min(MAX_BOOK, int(start_book or DEFAULT_START_BOOK)))
    return {
        "start_book": bk,
        "L_book": bk,
        "L_test": 1,
        "L_half": 0,   # 0 -> P1+P2, 1 -> P3+P4
        "R_book": bk,
        "R_test": 1,
        "R_pass": 1,   # 1..3
        "W_idx": 0,
        "S_idx": 0,
    }


def normalize_cursor(cur: Optional[Dict[str, Any]], start_book: int = DEFAULT_START_BOOK) -> Dict[str, int]:
    base = default_cursor(start_book)
    if isinstance(cur, dict):
        for k in base:
            if k in cur:
                try:
                    base[k] = int(cur[k])
                except (TypeError, ValueError):
                    pass
    base["start_book"] = max(MIN_BOOK, min(MAX_BOOK, base["start_book"]))
    base["L_book"] = max(MIN_BOOK, min(MAX_BOOK, base["L_book"]))
    base["R_book"] = max(MIN_BOOK, min(MAX_BOOK, base["R_book"]))
    base["L_test"] = max(1, min(4, base["L_test"]))
    base["R_test"] = max(1, min(4, base["R_test"]))
    base["L_half"] = 0 if base["L_half"] % 2 == 0 else 1
    base["R_pass"] = ((base["R_pass"] - 1) % 3) + 1
    base["W_idx"] = max(0, base["W_idx"])
    base["S_idx"] = max(0, base["S_idx"])
    return base


def _advance_cambridge_book(book: int, start_book: int) -> int:
    nxt = book + 1
    if nxt > MAX_BOOK:
        return start_book if MIN_BOOK <= start_book <= MAX_BOOK else DEFAULT_START_BOOK
    return nxt


def _next_listening_ref(cur: Dict[str, int]) -> str:
    parts = "P1+P2" if cur["L_half"] == 0 else "P3+P4"
    ref = f"C{cur['L_book']} T{cur['L_test']} {parts}"
    cur["L_half"] += 1
    if cur["L_half"] >= 2:
        cur["L_half"] = 0
        cur["L_test"] += 1
        if cur["L_test"] > 4:
            cur["L_test"] = 1
            cur["L_book"] = _advance_cambridge_book(cur["L_book"], cur["start_book"])
    return ref


def _next_reading_ref(cur: Dict[str, int]) -> str:
    ref = f"C{cur['R_book']} T{cur['R_test']} P{cur['R_pass']}"
    cur["R_pass"] += 1
    if cur["R_pass"] > 3:
        cur["R_pass"] = 1
        cur["R_test"] += 1
        if cur["R_test"] > 4:
            cur["R_test"] = 1
            cur["R_book"] = _advance_cambridge_book(cur["R_book"], cur["start_book"])
    return ref


def determine_tier(baseline: Dict[str, float], target_overall: float, stage: str) -> str:
    vals = [float(baseline.get(k, 5.5)) for k in ("L", "R", "W", "S")]
    avg = sum(vals) / 4.0
    gap = float(target_overall) - avg
    if stage == "S3" and gap <= 0.75:
        return "stabilize"
    if gap <= 0.45 and avg >= 5.5:
        return "stabilize"
    if avg <= 4.75 or min(vals) <= 4.5:
        return "foundation"
    if avg >= 6.0 or target_overall >= 7.0:
        return "high_score"
    return "breakthrough"


def determine_stage(target_date: dt.date, exam_date_str: str, total_days_hint: int = 60) -> Tuple[str, int]:
    """Return (stage_code S1|S2|S3, days_remaining)."""
    if not exam_date_str:
        return "S2", max(1, total_days_hint)
    try:
        ex_d = dt.date.fromisoformat(exam_date_str)
    except ValueError:
        return "S2", max(1, total_days_hint)
    rem = max(0, (ex_d - target_date).days)
    span = max(14, max(total_days_hint, rem))
    elapsed_frac = 1.0 - min(1.0, rem / float(span))
    if elapsed_frac < 0.30:
        return "S1", rem
    if elapsed_frac < 0.75:
        return "S2", rem
    return "S3", rem


def extract_top_error_tag(tracker_path: str, lookback_days: int = 7) -> str:
    """Read tracker.csv and return the most common error tag among recent logged rows."""
    if not tracker_path or not os.path.exists(tracker_path):
        return ""
    tags: List[str] = []
    try:
        with open(tracker_path, "r", encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                tg = (r.get("top_error_tag") or "").strip()
                if tg:
                    tags.append(tg)
    except Exception:
        return ""
    if not tags:
        return ""
    return collections.Counter(tags[-lookback_days:]).most_common(1)[0][0]


def suggest_skill_weights(baseline: Dict[str, float], target_overall: float, min_band: float = 0.0) -> Dict[str, float]:
    """Match probability_model.suggest_weights() without requiring numpy import."""
    goal_each = max(float(target_overall), float(min_band or 0.0))
    gaps = {}
    for k in ("L", "R", "W", "S"):
        gap = max(0.35, goal_each - float(baseline.get(k, 5.0)))
        mult = 1.15 if k in ("W", "S") and float(baseline.get(k, 5.0)) < goal_each else 1.0
        gaps[k] = gap * mult
    s = sum(gaps.values()) or 1.0
    return {k: v / s for k, v in gaps.items()}


def _round_min(x: float, lo: int = 15, hi: int = 75) -> int:
    return max(lo, min(hi, int(round(x / 5.0) * 5)))


def _apply_err_hint(subject: str, criteria: str, top_err: str) -> str:
    if not top_err:
        return criteria
    allowed = ERROR_SUBJECT_HINT.get(top_err, ("L", "R"))
    if subject in allowed and top_err not in criteria:
        return f"{criteria}（重点检查：{top_err}）"
    return criteria


def _build_task_content(
    subject: str,
    tier: str,
    stage: str,
    exam_type: str,
    cur: Dict[str, int],
    is_mock_day: bool,
    top_err: str,
    extra: bool = False,
) -> Tuple[str, str]:
    is_gt = str(exam_type or "academic").lower().startswith("g")
    if subject == "L":
        ref = _next_listening_ref(cur)
        if is_mock_day and not extra:
            return (
                f"听力全套 40 题限时模考（C{cur['L_book']} T{cur['L_test']}）",
                _apply_err_hint("L", "严格不暂停，完成后录入全套模考成绩与错因", top_err),
            )
        if tier == "foundation":
            return (
                f"听力精听练习：{ref}（慢速+原速听写关键词）",
                _apply_err_hint("L", "核对拼写单复数，错句跟读2遍", top_err),
            )
        if tier == "high_score":
            return (
                f"听力进阶控错：{ref}（重点复盘 P3/P4 干扰项）",
                _apply_err_hint("L", "标出同义替换与逻辑转折词", top_err),
            )
        return (
            f"听力限时训练：{ref} + 错句精听",
            _apply_err_hint("L", "做完标出错因标签，错句最多重听3遍", top_err),
        )

    if subject == "R":
        ref = _next_reading_ref(cur)
        cls_tag = "G类" if is_gt else "A类"
        if is_mock_day and not extra:
            return (
                f"阅读{cls_tag}全套 40 题限时 60m（C{cur['R_book']} T{cur['R_test']}）",
                _apply_err_hint("R", "不超时留空，完成后录入全套模考基线", top_err),
            )
        if tier == "foundation":
            return (
                f"阅读{cls_tag}定位训练：{ref}（先圈关键词再回原文）",
                _apply_err_hint("R", "每道错题抄写原文定位句", top_err),
            )
        if tier == "high_score":
            return (
                f"阅读{cls_tag}限时 18m：{ref} + 长难句拆解",
                _apply_err_hint("R", "控错在≤2题，复盘判断/匹配干扰项", top_err),
            )
        return (
            f"阅读{cls_tag}限时 20m：{ref} + 同义替换摘录",
            _apply_err_hint("R", "20m内完成并摘录8–10组同义替换", top_err),
        )

    if subject == "W":
        w_i = cur["W_idx"]
        cur["W_idx"] += 1
        t2_topic = WRITING_T2_TOPICS[w_i % len(WRITING_T2_TOPICS)]
        t1_pool = WRITING_T1_GENERAL if is_gt else WRITING_T1_ACADEMIC
        t1_topic = t1_pool[w_i % len(t1_pool)]
        if extra or (w_i % 2 == 1):
            return (
                f"写作 Task 1 限时 20m：{t1_topic}",
                "≥155词，覆盖核心对比/语气并自查5m语法",
            )
        if stage == "S1" or tier == "foundation":
            return (
                f"写作结构搭建：T2（{t2_topic}）列提纲 + 写2段主体",
                "立场清晰，检查主谓一致与单复数时态",
            )
        if tier == "high_score":
            return (
                f"写作 Task 2 精练：{t2_topic}（40m成文 + 论证升级）",
                "≥265词，优化段间衔接与精准搭配",
            )
        return (
            f"写作 Task 2 限时 40m：{t2_topic} + 5m语法自查",
            "≥250词，重写2个自查出的高频错句",
        )

    if subject == "S":
        s_i = cur["S_idx"]
        cur["S_idx"] += 1
        p1 = SPEAKING_TOPICS_P1[s_i % len(SPEAKING_TOPICS_P1)]
        p2 = SPEAKING_TOPICS_P2[s_i % len(SPEAKING_TOPICS_P2)]
        if stage == "S1" or tier == "foundation":
            return (
                f"口语 Part 1 开口录音：{p1}（4题连答）",
                "每题开口说满30–40秒，减少≥2s冷场",
            )
        if tier == "high_score":
            return (
                f"口语 P2+P3 思辨录音：{p2}",
                "P2说满110秒，P3练习给出理由+反例延伸",
            )
        return (
            f"口语 P2 录音复盘：{p2}",
            "脱稿录满90–110秒，重听标记卡顿句重说1遍",
        )

    # Vocab / review
    if extra:
        return (
            "错题回炉 + 听力高频拼写听写 15 词",
            "拼错单词盲打 3 遍并记入复盘备注",
        )
    return (
        "核心词汇新学 + 间隔复习（完成今日配额）",
        _apply_err_hint("V", "记录今日新学/复习词数，熟词直接跳过", top_err),
    )


def generate_day_plan(
    date_str: str,
    baseline: Dict[str, float],
    target_overall: float = 6.5,
    min_band: float = 0.0,
    exam_type: str = "academic",
    exam_date_str: str = "",
    available_minutes: int = 240,
    mode: str = "auto",   # "auto" | "low_energy" | "normal" | "sprint"
    cursor: Optional[Dict[str, Any]] = None,
    start_book: int = DEFAULT_START_BOOK,
    top_err: str = "",
    day_index: int = 0,
    total_days_hint: int = 60,
) -> Tuple[List[Dict[str, Any]], Dict[str, int], Dict[str, Any]]:
    """
    Generate one day's structured task list and return `(tasks, next_cursor, meta)`.
    """
    cur = normalize_cursor(cursor, start_book=start_book)
    target_d = dt.date.fromisoformat(date_str)
    stage, rem_days = determine_stage(target_d, exam_date_str, total_days_hint=total_days_hint)
    tier = determine_tier(baseline, target_overall, stage)
    weights = suggest_skill_weights(baseline, target_overall, min_band)

    if mode == "low_energy":
        avail = max(45, min(90, int(available_minutes or 60)))
    else:
        avail = max(45, min(600, int(available_minutes or 240)))

    # Decide effective layout mode
    eff_mode = "low_energy" if (mode == "low_energy" or avail <= 90) else ("sprint" if avail >= 300 else "normal")

    # Reserve ~10% buffer so ADHD users don't burn out on overstuffed schedules
    usable = int(round(avail * 0.90))
    is_mock_day = (stage == "S3" and eff_mode != "low_energy" and rem_days > 2 and (day_index % 7 == 6 or (target_d.weekday() == 5 and day_index >= 5)))

    tasks: List[Dict[str, Any]] = []
    def add_task(slot: str, prio: str, subj: str, mins: int, extra: bool = False) -> None:
        title, criteria = _build_task_content(subj, tier, stage, exam_type, cur, is_mock_day, top_err, extra=extra)
        idx = len(tasks) + 1
        tasks.append({
            "id": f"auto-{date_str.replace('-', '')}-{idx}",
            "slot": slot,
            "priority": prio,
            "title": title,
            "criteria": criteria,
            "subject": subj,
            "minutes": _round_min(mins, lo=15, hi=70),
            "done": False,
        })

    # Rank skills by weakness weight (highest first)
    ranked = sorted(["L", "R", "W", "S"], key=lambda k: weights[k], reverse=True)

    if eff_mode == "low_energy":
        # 2-3 low-friction core tasks (e.g. 60m -> 25+20+15)
        add_task("下午", "must", ranked[0], max(20, usable * 0.45))
        add_task("晚间", "must", ranked[1], max(15, usable * 0.35))
        if usable >= 50:
            add_task("晚间", "must", "V", max(15, usable * 0.20))
    elif eff_mode == "normal":
        # 4-5 tasks: 3-4 must + 1 boost (alternating input/output)
        v_min = 20 if usable < 180 else 25
        core = max(90, usable - v_min)
        if is_mock_day:
            add_task("上午", "must", "L", 45)
            add_task("上午", "must", "R", 60)
            add_task("下午", "must", "W", 45)
            add_task("晚间", "boost", "V", 25, extra=True)
        else:
            add_task("上午", "must", "V", v_min)
            add_task("上午", "must", "L", core * max(0.24, min(0.38, weights["L"])))
            add_task("下午", "must", "R", core * max(0.24, min(0.38, weights["R"])))
            out_primary = "W" if weights["W"] >= weights["S"] else "S"
            out_secondary = "S" if out_primary == "W" else "W"
            add_task("下午", "must", out_primary, core * max(0.18, min(0.28, weights[out_primary])))
            add_task("晚间", "boost", out_secondary, core * max(0.15, min(0.24, weights[out_secondary])))
    else:
        # Full sprint day: 6-8 tasks across 上午 / 下午 / 晚间 (~65-70% must, ~30-35% boost)
        v_min = 25
        review_min = 25
        core = max(180, usable - v_min - review_min)
        if is_mock_day:
            add_task("上午", "must", "L", 45)
            add_task("上午", "must", "R", 60)
            add_task("下午", "must", "W", 60)
            add_task("下午", "must", "S", 30)
            add_task("晚间", "boost", "V", 25, extra=True)
            add_task("晚间", "boost", ranked[0], 35, extra=True)
        else:
            add_task("上午", "must", "V", v_min)
            add_task("上午", "must", "L", core * max(0.22, min(0.34, weights["L"])))
            add_task("上午", "must", "R", core * max(0.22, min(0.34, weights["R"])))
            add_task("下午", "must", "W", core * max(0.16, min(0.26, weights["W"])))
            add_task("下午", "must", "S", core * max(0.16, min(0.26, weights["S"])))
            add_task("晚间", "boost", ranked[0], max(25, core * 0.14), extra=True)
            if avail >= 390:
                add_task("晚间", "boost", ranked[1], max(25, core * 0.12), extra=True)
            add_task("晚间", "boost", "V", review_min, extra=True)

    meta = {
        "date": date_str,
        "mode": eff_mode,
        "tier": tier,
        "tier_label": TIER_LABEL[tier],
        "stage": stage,
        "stage_label": STAGE_LABEL[stage],
        "is_mock_day": is_mock_day,
        "top_error_tag": top_err,
        "target_minutes": sum(t["minutes"] for t in tasks),
        "weights": {k: round(v, 3) for k, v in weights.items()},
    }
    return tasks, cur, meta


def generate_week_plan(
    start_date_str: str,
    days: int,
    baseline: Dict[str, float],
    target_overall: float = 6.5,
    min_band: float = 0.0,
    exam_type: str = "academic",
    exam_date_str: str = "",
    daily_minutes: int = 240,
    cursor: Optional[Dict[str, Any]] = None,
    start_book: int = DEFAULT_START_BOOK,
    top_err: str = "",
    total_days_hint: int = 60,
) -> Tuple[Dict[str, List[Dict[str, Any]]], Dict[str, int], List[Dict[str, Any]]]:
    cur = normalize_cursor(cursor, start_book=start_book)
    start_d = dt.date.fromisoformat(start_date_str)
    out_plans: Dict[str, List[Dict[str, Any]]] = {}
    metas: List[Dict[str, Any]] = []
    for i in range(max(1, min(14, int(days)))):
        d = start_d + dt.timedelta(days=i)
        ds = d.isoformat()
        day_tasks, cur, meta = generate_day_plan(
            date_str=ds,
            baseline=baseline,
            target_overall=target_overall,
            min_band=min_band,
            exam_type=exam_type,
            exam_date_str=exam_date_str,
            available_minutes=daily_minutes,
            mode="auto",
            cursor=cur,
            start_book=start_book,
            top_err=top_err,
            day_index=i,
            total_days_hint=total_days_hint,
        )
        out_plans[ds] = day_tasks
        metas.append(meta)
    return out_plans, cur, metas


if __name__ == "__main__":
    tasks, nxt, meta = generate_day_plan(
        date_str="2027-01-10",
        baseline={"L": 5.0, "R": 5.5, "W": 5.0, "S": 4.5},
        target_overall=6.5,
        min_band=6.0,
        exam_type="academic",
        exam_date_str="2027-03-10",
        available_minutes=240,
        top_err="拼写单复数",
    )
    print(meta)
    for t in tasks:
        print(f"  [{t['slot']}|{t['priority']}|{t['subject']}|{t['minutes']}m] {t['title']} :: {t['criteria']}")
