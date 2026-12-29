# -*- coding: utf-8 -*-
"""
Backend JS-API bridge for IELTS Focus Studio (Public Edition v2.2.0).

Features:
- Auto dual-mode storage:
  * Standard Mode (default): `%LOCALAPPDATA%\\IELTSFocusStudio\\`
  * Portable Mode: `.\\data\\` whenever `portable.mode` or `data\\` exists beside exe/script.
- Zero hardcoded personal baselines, dates, or targets.
- Dynamic `tracker.csv` generation from user's start date -> exam date.
- Configurable study-day cutoff hour (`00:00` / `02:00` / `04:00`, default `04:00`).
- Academic (A) & General Training (G) Reading conversion tables.
- Universal dynamic Monte Carlo engine with optional single-skill floor (`min_band`).
"""

from __future__ import annotations

import csv
import datetime as dt
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import threading
import traceback
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_CUTOFF_HOUR = 4
WEEKDAY_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

TRACKER_FIELDS = [
    "date",
    "day_no",
    "weekday",
    "phase",
    "day_type",
    "planned_net_hours",
    "actual_net_hours",
    "class_hours",
    "vocab_new",
    "vocab_review",
    "listening_correct_40",
    "reading_correct_40",
    "speaking_recordings",
    "writing_tasks_done",
    "sleep_hours",
    "other_hours",
    "adhd_focus_1_to_5",
    "top_error_tag",
    "notes",
]


def _get_base_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def detect_data_mode() -> Tuple[str, str]:
    """
    Auto dual-mode storage:
    - If `portable.mode` file or `data/` folder exists beside exe/script -> portable `./data/`
    - Otherwise -> standard `%LOCALAPPDATA%/IELTSFocusStudio/`
    """
    base = _get_base_dir()
    portable_flag = os.path.join(base, "portable.mode")
    portable_dir = os.path.join(base, "data")
    if os.path.exists(portable_flag) or os.path.isdir(portable_dir):
        os.makedirs(portable_dir, exist_ok=True)
        return portable_dir, "portable"

    local_app = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or os.path.expanduser("~")
    std_dir = os.path.join(local_app, "IELTSFocusStudio")
    os.makedirs(std_dir, exist_ok=True)
    return std_dir, "standard"


def resolve_app_dir() -> str:
    return detect_data_mode()[0]


def resolve_resource_path(app_dir: str, filename: str) -> str:
    """Resolve assets with external hot-override priority: exe dir -> data dir -> PyInstaller _MEIPASS."""
    base = _get_base_dir()
    for d in (base, app_dir, getattr(sys, "_MEIPASS", None)):
        if d:
            cand = os.path.join(d, filename)
            if os.path.exists(cand):
                return cand
    return os.path.join(base, filename)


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


def round_ielts_half_scalar(val: float) -> float:
    return min(9.0, max(3.5, round(val * 2.0) / 2.0))


def current_study_date(now: Optional[dt.datetime] = None, cutoff_hour: int = DEFAULT_CUTOFF_HOUR) -> dt.date:
    now = now or dt.datetime.now()
    ch = max(0, min(6, int(cutoff_hour)))
    return (now - dt.timedelta(hours=ch)).date()


def _clamp_date_str(date_str: Optional[str] = None, cutoff_hour: int = DEFAULT_CUTOFF_HOUR) -> str:
    if date_str:
        try:
            dt.date.fromisoformat(date_str)
            return date_str
        except ValueError:
            pass
    return current_study_date(cutoff_hour=cutoff_hour).isoformat()


def _safe_float(val: Any, default: Optional[float] = None) -> Optional[float]:
    if val is None or val == "":
        return default
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _safe_int(val: Any, default: Optional[int] = None) -> Optional[int]:
    f = _safe_float(val, None)
    if f is None:
        return default
    return int(round(f))


class DesktopAPI:
    """Exposed to JavaScript via `window.pywebview.api`."""

    def __init__(self, app_dir: Optional[str] = None):
        detected_dir, detected_mode = detect_data_mode()
        self.app_dir = os.path.abspath(app_dir or detected_dir)
        self.data_mode = detected_mode if app_dir is None else "custom"
        self.memory_path = os.path.join(self.app_dir, "ielts_memory.json")
        self.tracker_path = os.path.join(self.app_dir, "tracker.csv")
        self.daily_plan_path = os.path.join(self.app_dir, "daily_plan.json")
        self.backups_dir = os.path.join(self.app_dir, "backups")
        self.prob_model_path = resolve_resource_path(self.app_dir, "probability_model.py")
        self.plan_gen_path = resolve_resource_path(self.app_dir, "plan_generator.py")
        self.cloud_sync_path = resolve_resource_path(self.app_dir, "cloud_sync.py")
        self.score_importer_path = resolve_resource_path(self.app_dir, "score_importer.py")
        self.import_token_path = os.path.join(self.app_dir, "import_token.local")
        self.bundled_catalog_path = resolve_resource_path(self.app_dir, "catalog.json")
        self.cloud_cfg_path = os.path.join(self.app_dir, "cloud_config.local.json")
        self.catalog_cache_path = os.path.join(self.app_dir, "catalog_cache.json")
        self.html_path = resolve_resource_path(self.app_dir, "ielts_focus_studio.html")
        self.icon_path = resolve_resource_path(self.app_dir, "app_icon.ico")
        self.vbs_path = os.path.join(_get_base_dir(), "launch_app.vbs")
        self.desktop_dir = self._get_desktop_dir()
        self.shortcut_path = os.path.join(self.desktop_dir, "IELTS Focus Studio.lnk")

        os.makedirs(self.app_dir, exist_ok=True)
        os.makedirs(self.backups_dir, exist_ok=True)
        if not os.path.exists(self.tracker_path):
            self._write_tracker_header_only()
        if not os.path.exists(self.daily_plan_path):
            self._seed_default_daily_plan()
        self._lock = threading.RLock()
        self._window = None
        self._on_top = False
        self._mini_mode = False
        self._timer_running = False
        self._dpi_scale: Optional[float] = None
        self._saved_geometry: Optional[Dict[str, Any]] = None
        self._last_undo: Optional[Dict[str, Any]] = None
        self._prob_module = None
        self._plan_module = None
        self._cloud_module = None
        self._import_module = None
        self._import_server = None
        self._pending_imports: List[Dict[str, Any]] = []
        self._last_sent_must_clear = ""
        self._ensure_memory_initialized()

    def _write_tracker_header_only(self) -> None:
        with open(self.tracker_path, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=TRACKER_FIELDS, lineterminator="\r\n")
            writer.writeheader()

    def _seed_default_daily_plan(self) -> None:
        today_str = current_study_date().isoformat()
        doc = {
            "updated_at": dt.datetime.now().isoformat(timespec="seconds"),
            "source": "public_default",
            "plans": {
                today_str: [
                    {"id": "demo-1", "slot": "上午", "priority": "must", "title": "听力限时练习 + 错句精听", "criteria": "完成后标出错因标签", "subject": "L", "minutes": 40, "done": False},
                    {"id": "demo-2", "slot": "下午", "priority": "must", "title": "阅读限时 1 篇 + 同义替换摘录", "criteria": "严格计时并核对答案", "subject": "R", "minutes": 25, "done": False},
                    {"id": "demo-3", "slot": "下午", "priority": "must", "title": "口语开口录音练习", "criteria": "连贯表达，减少长停顿", "subject": "S", "minutes": 20, "done": False},
                    {"id": "demo-4", "slot": "晚间", "priority": "boost", "title": "核心词汇复习与错题复盘", "criteria": "记录今日新学/复习词数", "subject": "V", "minutes": 20, "done": False},
                ]
            },
        }
        self._write_daily_plan_doc_unlocked(doc)

    def _generate_tracker_for_range(self, start_date: dt.date, exam_date: dt.date, planned_h: float = 4.0) -> None:
        """Create/extend tracker.csv rows cleanly from start_date through exam_date without erasing logged rows."""
        existing = {r["date"]: r for r in self._read_tracker_unlocked() if r.get("date")}
        total_days = max(1, min(365, (exam_date - start_date).days + 1))
        rows: List[Dict[str, str]] = []
        for i in range(total_days):
            d = start_date + dt.timedelta(days=i)
            ds = d.isoformat()
            if ds in existing:
                row = dict(existing[ds])
                row["day_no"] = f"D{i+1:02d}"
                rows.append(row)
            else:
                frac = i / float(max(1, total_days - 1))
                phase = "S1_基础筑基" if frac < 0.3 else "S2_题型强攻" if frac < 0.75 else "S3_考前冲刺"
                is_exam = (d == exam_date)
                rows.append({
                    "date": ds,
                    "day_no": f"D{i+1:02d}",
                    "weekday": WEEKDAY_CN[d.weekday()],
                    "phase": phase,
                    "day_type": "考试日" if is_exam else "常规学习日",
                    "planned_net_hours": "0.0" if is_exam else f"{planned_h:.1f}",
                    "actual_net_hours": "",
                    "class_hours": "",
                    "vocab_new": "",
                    "vocab_review": "",
                    "listening_correct_40": "",
                    "reading_correct_40": "",
                    "speaking_recordings": "",
                    "writing_tasks_done": "",
                    "sleep_hours": "",
                    "other_hours": "",
                    "adhd_focus_1_to_5": "",
                    "top_error_tag": "",
                    "notes": "【目标考试日】" if is_exam else "",
                })
        self._write_tracker_unlocked(rows)

    def attach_window(self, window) -> None:
        self._window = window

    @staticmethod
    def _get_desktop_dir() -> str:
        try:
            out = subprocess.check_output(
                ["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
                text=True,
                timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).strip()
            if out and os.path.isdir(out):
                return out
        except Exception:
            pass
        fallback = os.path.join(os.path.expanduser("~"), "Desktop")
        return fallback if os.path.isdir(fallback) else _get_base_dir()

    # ------------------------------------------------------------------
    # Memory JSON + daily backups (ZERO hardcoded personal baseline!)
    # ------------------------------------------------------------------
    def _default_state(self) -> Dict[str, Any]:
        return {
            "schema_version": 2,
            "onboarded": False,
            "created_at": dt.datetime.now().isoformat(timespec="seconds"),
            "updated_at": dt.datetime.now().isoformat(timespec="seconds"),
            "exam_date": "",
            "exam_type": "academic",
            "target_overall": 6.5,
            "target_sum": 25.0,
            "min_band": 0.0,
            "settings": {
                "theme": "light",
                "always_on_top": False,
                "day_cutoff_hour": DEFAULT_CUTOFF_HOUR,
                "nominal_daily_h": 4.0,
                "holiday_days": 0,
                "holiday_daily_h": 1.0,
                "sleep_hours": 7.0,
                "strategy": "auto",
                "two_exams": False,
                "body_doubling": "none",
                "class_share": 0.0,
                "other_crowding": 0.08,
                "extra_time_bonus": False,
                "default_timer_minutes": 40,
                "sound_enabled": True,
                "brown_noise_volume": 0.35,
                "cambridge_start_book": 15,
            },
            "plan_cursor": None,
            "focus_sessions": [],
            "practice_logs": [],
            "daily_tasks": {},
            "active_timer": None,
            "mock_scores": [],
            "daily_logs": {},
            "custom_local_storage": {},
            "last_probability": None,
            "migrated_from_local_storage": False,
        }

    def _get_cutoff_hour(self, state: Optional[Dict[str, Any]] = None) -> int:
        if state is None:
            state = self._read_state_unlocked()
        val = _safe_int(state.get("settings", {}).get("day_cutoff_hour"), DEFAULT_CUTOFF_HOUR)
        return val if val in (0, 2, 4) else DEFAULT_CUTOFF_HOUR

    def complete_onboarding(self, cfg: Dict[str, Any]) -> Dict[str, Any]:
        """Save first-run wizard configuration and generate user's custom tracker.csv."""
        with self._lock:
            state = self._read_state_unlocked()
            cutoff = _safe_int(cfg.get("day_cutoff_hour"), self._get_cutoff_hour(state))
            if cutoff not in (0, 2, 4):
                cutoff = DEFAULT_CUTOFF_HOUR
            today = current_study_date(cutoff_hour=cutoff)

            exam_type = "general" if str(cfg.get("exam_type") or "academic").lower().startswith("g") else "academic"
            target_overall = round_ielts_half_scalar(float(cfg.get("target_overall") or 6.5))
            target_sum = round((target_overall * 4.0 - 1.0) * 2.0) / 2.0
            min_band = float(cfg.get("min_band") or 0.0)
            if min_band > 0:
                min_band = round_ielts_half_scalar(min_band)

            exam_date_str = str(cfg.get("exam_date") or "").strip()
            if exam_date_str:
                try:
                    ex_d = dt.date.fromisoformat(exam_date_str)
                    if ex_d < today:
                        ex_d = today + dt.timedelta(days=30)
                        exam_date_str = ex_d.isoformat()
                except ValueError:
                    ex_d = today + dt.timedelta(days=60)
                    exam_date_str = ex_d.isoformat()
            else:
                ex_d = today + dt.timedelta(days=60)
                exam_date_str = ex_d.isoformat()

            daily_h = float(cfg.get("nominal_daily_h") or 4.0)
            start_book = max(10, min(19, _safe_int(cfg.get("cambridge_start_book"), 15) or 15))
            state["onboarded"] = True
            state["exam_date"] = exam_date_str
            state["exam_type"] = exam_type
            state["target_overall"] = target_overall
            state["target_sum"] = target_sum
            state["min_band"] = min_band
            state.setdefault("settings", {})["nominal_daily_h"] = daily_h
            state["settings"]["day_cutoff_hour"] = cutoff
            state["settings"]["cambridge_start_book"] = start_book
            state["plan_cursor"] = None

            # Optional starting baseline supplied by user (never hardcoded!)
            if not cfg.get("skip_baseline"):
                lb = round_ielts_half_scalar(float(cfg.get("baseline_L") or 5.5))
                rb = round_ielts_half_scalar(float(cfg.get("baseline_R") or 5.5))
                wb = round_ielts_half_scalar(float(cfg.get("baseline_W") or 5.0))
                sb = round_ielts_half_scalar(float(cfg.get("baseline_S") or 5.0))
                bsum = round(lb + rb + wb + sb, 1)
                bov = round_ielts_half_scalar(bsum / 4.0)
                state["mock_scores"] = [{
                    "id": f"init-{int(dt.datetime.now().timestamp() * 1000)}",
                    "date": today.isoformat(),
                    "timestamp": dt.datetime.now().isoformat(timespec="seconds"),
                    "label": "初始水平基线",
                    "listening_correct": None,
                    "listening_band": lb,
                    "reading_correct": None,
                    "reading_band": rb,
                    "writing_band": wb,
                    "speaking_band": sb,
                    "sum_score": bsum,
                    "overall": bov,
                    "notes": "首次设置引导填写",
                    "is_baseline": True,
                }]

            self._generate_tracker_for_range(today, ex_d, planned_h=daily_h)
            self._write_state_unlocked(state, force_backup=True)

            # Generate first 7 days of personalized offline plan immediately
            plan_meta = None
            try:
                pg = self._load_plan_module()
                baseline = self._get_latest_baseline_and_stats(state, self._read_tracker_unlocked())["baseline"]
                total_days = max(14, (ex_d - today).days + 1)
                week_plans, next_cur, metas = pg.generate_week_plan(
                    start_date_str=today.isoformat(),
                    days=min(7, max(1, (ex_d - today).days + 1)),
                    baseline=baseline,
                    target_overall=target_overall,
                    min_band=min_band,
                    exam_type=exam_type,
                    exam_date_str=exam_date_str,
                    daily_minutes=int(round(daily_h * 60)),
                    cursor=None,
                    start_book=start_book,
                    top_err=pg.extract_top_error_tag(self.tracker_path),
                    total_days_hint=total_days,
                )
                doc = self._read_daily_plan_doc_unlocked()
                plans_map = doc.setdefault("plans", {})
                day_sources = doc.setdefault("day_sources", {})
                for ds, tlist in week_plans.items():
                    plans_map[ds] = tlist
                    day_sources[ds] = "offline_auto"
                doc["source"] = "offline_auto"
                self._write_daily_plan_doc_unlocked(doc)
                state["plan_cursor"] = next_cur
                self._write_state_unlocked(state, force_backup=False)
                plan_meta = metas[0] if metas else None
            except Exception:
                pass

            return {
                "ok": True,
                "state": state,
                "tracker_rows": self._read_tracker_unlocked(),
                "daily_plan": self._read_daily_plan_unlocked(today.isoformat()),
                "daily_plan_mtime": self._get_daily_plan_mtime(),
                "plan_meta": plan_meta,
                "study_date": today.isoformat(),
            }

    def _ensure_memory_initialized(self) -> None:
        with self._lock:
            if not os.path.exists(self.memory_path):
                state = self._default_state()
                self._atomic_write_json(state)
                self._ensure_daily_backup(force=True)
            else:
                self._ensure_daily_backup(force=False)

    def _atomic_write_json(self, data: Dict[str, Any]) -> None:
        tmp_path = self.memory_path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, self.memory_path)

    def _ensure_daily_backup(self, force: bool = False) -> Optional[str]:
        if not os.path.exists(self.memory_path):
            return None
        os.makedirs(self.backups_dir, exist_ok=True)
        today_str = dt.date.today().isoformat()
        backup_path = os.path.join(self.backups_dir, f"ielts_memory_{today_str}.json")
        if force or not os.path.exists(backup_path):
            shutil.copy2(self.memory_path, backup_path)
            self._prune_old_backups(keep=60)
        return backup_path

    def _prune_old_backups(self, keep: int = 60) -> None:
        try:
            files = sorted(
                f for f in os.listdir(self.backups_dir)
                if f.startswith("ielts_memory_") and f.endswith(".json")
            )
            if len(files) > keep:
                for old in files[: len(files) - keep]:
                    os.remove(os.path.join(self.backups_dir, old))
        except Exception:
            pass

    def _read_state_unlocked(self) -> Dict[str, Any]:
        if not os.path.exists(self.memory_path):
            state = self._default_state()
            self._atomic_write_json(state)
            return state
        with open(self.memory_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        # Ensure required keys exist after upgrades
        defaults = self._default_state()
        for k, v in defaults.items():
            if k not in data:
                data[k] = v
        for k, v in defaults["settings"].items():
            if k not in data["settings"]:
                data["settings"][k] = v
        return data

    def _write_state_unlocked(self, state: Dict[str, Any], force_backup: bool = False) -> None:
        state["updated_at"] = dt.datetime.now().isoformat(timespec="seconds")
        self._atomic_write_json(state)
        self._last_internal_mtime = self._get_memory_mtime()
        self._ensure_daily_backup(force=force_backup)

    # ------------------------------------------------------------------
    # CSV Reader & Writer (tracker.csv)
    # ------------------------------------------------------------------
    def _read_tracker_unlocked(self) -> List[Dict[str, str]]:
        if not os.path.exists(self.tracker_path):
            return []
        rows: List[Dict[str, str]] = []
        with open(self.tracker_path, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                clean = {col: (row.get(col, "") or "") for col in TRACKER_FIELDS}
                rows.append(clean)
        return rows

    def _write_tracker_unlocked(self, rows: List[Dict[str, str]]) -> None:
        tmp_path = self.tracker_path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=TRACKER_FIELDS, lineterminator="\r\n")
            writer.writeheader()
            for r in rows:
                writer.writerow({col: r.get(col, "") for col in TRACKER_FIELDS})
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, self.tracker_path)

    def _upsert_tracker_row_unlocked(self, date_str: str, patch: Dict[str, Any]) -> bool:
        """Update matching date row in tracker.csv without clobbering untouched fields."""
        rows = self._read_tracker_unlocked()
        if not rows:
            return False
        updated = False
        for row in rows:
            if row.get("date") == date_str:
                for key, val in patch.items():
                    if key in TRACKER_FIELDS and key != "date":
                        row[key] = "" if val is None else str(val)
                updated = True
                break
        if updated:
            self._write_tracker_unlocked(rows)
        return updated

    # ------------------------------------------------------------------
    # Public JS-API methods
    # ------------------------------------------------------------------
    def _get_memory_mtime(self) -> float:
        try:
            return os.path.getmtime(self.memory_path)
        except OSError:
            return 0.0

    def load_state(self) -> Dict[str, Any]:
        with self._lock:
            state = self._read_state_unlocked()
            tracker_rows = self._read_tracker_unlocked()
            cutoff = self._get_cutoff_hour(state)
            study_date = current_study_date(cutoff_hour=cutoff).isoformat()
            # Offline auto-fill: ONLY when onboarded & today has no tasks yet (never overwrites AI/manual plans!)
            if state.get("onboarded") and not self._read_daily_plan_unlocked(study_date):
                try:
                    self._generate_single_day_unlocked(state, study_date, mode="auto", available_minutes=None)
                except Exception:
                    pass
            plan = self._read_daily_plan_unlocked(study_date)
            return {
                "ok": True,
                "state": state,
                "memory_mtime": self._get_memory_mtime(),
                "study_date": study_date,
                "daily_plan": plan,
                "daily_plan_mtime": self._get_daily_plan_mtime(),
                "tracker_rows": tracker_rows,
                "on_top": self._on_top,
                "app_info": self.get_app_info(),
            }

    def check_memory_update(self, last_mtime: float = 0.0, date_str: Optional[str] = None) -> Dict[str, Any]:
        """Lightweight mtime poll so external sync_from_tutor.py writes hot-reload safely without clobbering."""
        cur_mtime = self._get_memory_mtime()
        if cur_mtime > float(last_mtime or 0.0) + 1e-6:
            last_int = float(getattr(self, "_last_internal_mtime", 0.0) or 0.0)
            is_external = abs(cur_mtime - last_int) > 1e-4
            with self._lock:
                state = self._read_state_unlocked()
                tracker_rows = self._read_tracker_unlocked()
                cutoff = self._get_cutoff_hour(state)
                ds = _clamp_date_str(date_str, cutoff_hour=cutoff)
                return {
                    "ok": True,
                    "changed": True,
                    "external": is_external,
                    "memory_mtime": cur_mtime,
                    "state": state,
                    "tracker_rows": tracker_rows,
                    "daily_plan": self._read_daily_plan_unlocked(ds),
                    "daily_plan_mtime": self._get_daily_plan_mtime(),
                }
        return {"ok": True, "changed": False, "memory_mtime": cur_mtime}

    def save_state(self, new_state: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(new_state, dict):
            return {"ok": False, "error": "Invalid state payload"}
        with self._lock:
            cur = self._read_state_unlocked()
            # Merge safe top-level keys
            for k in (
                "settings",
                "focus_sessions",
                "practice_logs",
                "daily_tasks",
                "active_timer",
                "mock_scores",
                "daily_logs",
                "custom_local_storage",
                "last_probability",
                "migrated_from_local_storage",
            ):
                if k in new_state:
                    cur[k] = new_state[k]
            self._write_state_unlocked(cur, force_backup=True)
            return {"ok": True, "updated_at": cur["updated_at"]}

    def migrate_local_storage(self, ls_dump: Dict[str, Any]) -> Dict[str, Any]:
        """Smooth one-time migration from browser localStorage into ielts_memory.json."""
        if not isinstance(ls_dump, dict) or not ls_dump:
            return {"ok": True, "migrated": False}
        with self._lock:
            state = self._read_state_unlocked()
            if state.get("migrated_from_local_storage") and state.get("custom_local_storage"):
                return {"ok": True, "migrated": False, "reason": "already_migrated"}
            existing = state.get("custom_local_storage", {})
            changed = False
            for k, v in ls_dump.items():
                if k not in existing and v is not None:
                    existing[str(k)] = str(v)
                    changed = True
            state["custom_local_storage"] = existing
            state["migrated_from_local_storage"] = True
            if changed:
                self._write_state_unlocked(state, force_backup=True)
            return {"ok": True, "migrated": changed, "keys": list(ls_dump.keys())}

    def kv_set(self, key: str, value: str) -> Dict[str, Any]:
        """Persist raw localStorage key/value pairs for swap-in HTML compatibility."""
        with self._lock:
            state = self._read_state_unlocked()
            store = state.setdefault("custom_local_storage", {})
            store[str(key)] = str(value)
            self._write_state_unlocked(state, force_backup=False)
            return {"ok": True}

    def kv_remove(self, key: str) -> Dict[str, Any]:
        with self._lock:
            state = self._read_state_unlocked()
            store = state.setdefault("custom_local_storage", {})
            store.pop(str(key), None)
            self._write_state_unlocked(state, force_backup=False)
            return {"ok": True}

    def kv_get_all(self) -> Dict[str, str]:
        with self._lock:
            state = self._read_state_unlocked()
            return dict(state.get("custom_local_storage", {}))

    def record_focus_session(self, session: Dict[str, Any]) -> Dict[str, Any]:
        """Append a focus session, sum daily net hours, and sync tracker.csv automatically."""
        with self._lock:
            state = self._read_state_unlocked()
            cutoff = self._get_cutoff_hour(state)
            date_str = _clamp_date_str(session.get("date"), cutoff_hour=cutoff)
            duration_min = max(1.0, float(session.get("duration_min") or 0))
            skill = str(session.get("skill") or "L").upper()
            note = str(session.get("note") or "").strip()
            mode = str(session.get("mode") or "countdown")
            now_iso = dt.datetime.now().isoformat(timespec="seconds")

            rec = {
                "id": session.get("id") or f"fs-{int(dt.datetime.now().timestamp() * 1000)}",
                "date": date_str,
                "duration_min": round(duration_min, 1),
                "duration_hours": round(duration_min / 60.0, 3),
                "skill": skill,
                "mode": mode,
                "note": note,
                "created_at": now_iso,
            }
            state.setdefault("focus_sessions", []).append(rec)

            # Calculate total focus hours logged on that date
            day_min = sum(
                float(s.get("duration_min", 0))
                for s in state["focus_sessions"]
                if s.get("date") == date_str
            )
            day_hours = round(day_min / 60.0, 2)

            # Also merge into daily_logs and respect any larger manual override
            day_log = state.setdefault("daily_logs", {}).setdefault(date_str, {})
            day_log["actual_net_hours"] = day_hours
            day_log["focus_minutes"] = round(day_min, 1)
            day_log["updated_at"] = now_iso

            csv_patch: Dict[str, Any] = {"actual_net_hours": f"{day_hours:.2f}"}
            # Increment speaking/writing/vocab quick counters when tagged
            if skill == "S" and session.get("count_speaking"):
                cur_s = _safe_int(day_log.get("speaking_recordings"), 0) or 0
                day_log["speaking_recordings"] = cur_s + 1
                csv_patch["speaking_recordings"] = str(cur_s + 1)
            if skill == "W" and session.get("count_writing"):
                cur_w = _safe_int(day_log.get("writing_tasks_done"), 0) or 0
                day_log["writing_tasks_done"] = cur_w + 1
                csv_patch["writing_tasks_done"] = str(cur_w + 1)

            csv_synced = self._upsert_tracker_row_unlocked(date_str, csv_patch)
            self._write_state_unlocked(state, force_backup=True)

            return {
                "ok": True,
                "session": rec,
                "day_hours": day_hours,
                "csv_synced": csv_synced,
                "state": state,
                "tracker_rows": self._read_tracker_unlocked(),
            }

    def delete_focus_session(self, session_id: str) -> Dict[str, Any]:
        with self._lock:
            state = self._read_state_unlocked()
            sessions = state.get("focus_sessions", [])
            removed = None
            keep = []
            for s in sessions:
                if s.get("id") == session_id and removed is None:
                    removed = s
                else:
                    keep.append(s)
            if not removed:
                return {"ok": False, "error": "Session not found"}
            state["focus_sessions"] = keep
            date_str = removed.get("date")
            day_min = sum(float(s.get("duration_min", 0)) for s in keep if s.get("date") == date_str)
            day_hours = round(day_min / 60.0, 2)
            day_log = state.setdefault("daily_logs", {}).setdefault(date_str, {})
            day_log["actual_net_hours"] = day_hours if day_hours > 0 else ""
            day_log["focus_minutes"] = round(day_min, 1)
            self._upsert_tracker_row_unlocked(
                date_str,
                {"actual_net_hours": f"{day_hours:.2f}" if day_hours > 0 else ""},
            )
            self._write_state_unlocked(state, force_backup=True)
            return {
                "ok": True,
                "removed": removed,
                "state": state,
                "tracker_rows": self._read_tracker_unlocked(),
            }

    def update_day_checkin(self, date_str: str, patch: Dict[str, Any]) -> Dict[str, Any]:
        """Update daily check-in metrics and sync matching row in tracker.csv."""
        with self._lock:
            state = self._read_state_unlocked()
            cutoff = self._get_cutoff_hour(state)
            date_str = _clamp_date_str(date_str, cutoff_hour=cutoff)
            day_log = state.setdefault("daily_logs", {}).setdefault(date_str, {})

            allowed = [
                "actual_net_hours",
                "class_hours",
                "vocab_new",
                "vocab_review",
                "listening_correct_40",
                "reading_correct_40",
                "speaking_recordings",
                "writing_tasks_done",
                "sleep_hours",
                "other_hours",
                "adhd_focus_1_to_5",
                "top_error_tag",
                "notes",
            ]
            csv_patch: Dict[str, Any] = {}
            for k in allowed:
                if k in patch:
                    val = patch[k]
                    day_log[k] = val
                    csv_patch[k] = "" if val is None else str(val)
            day_log["updated_at"] = dt.datetime.now().isoformat(timespec="seconds")

            csv_synced = self._upsert_tracker_row_unlocked(date_str, csv_patch)
            self._write_state_unlocked(state, force_backup=True)

            return {
                "ok": True,
                "date": date_str,
                "csv_synced": csv_synced,
                "state": state,
                "tracker_rows": self._read_tracker_unlocked(),
            }

    def record_mock_score(self, mock: Dict[str, Any]) -> Dict[str, Any]:
        """Save mock exam result, compute bands & sum, sync tracker.csv."""
        with self._lock:
            state = self._read_state_unlocked()
            cutoff = self._get_cutoff_hour(state)
            date_str = _clamp_date_str(mock.get("date"), cutoff_hour=cutoff)
            label = str(mock.get("label") or f"模考 {date_str}").strip()
            lc = _safe_int(mock.get("listening_correct"), None)
            rc = _safe_int(mock.get("reading_correct"), None)

            lb = _safe_float(mock.get("listening_band"), None)
            if lb is None and lc is not None:
                lb = raw_to_listening_band(lc)
            if lb is None:
                lb = 5.5

            exam_type = str(state.get("exam_type") or "academic")
            rb = _safe_float(mock.get("reading_band"), None)
            if rb is None and rc is not None:
                rb = raw_to_reading_band(rc, exam_type)
            if rb is None:
                rb = 5.5

            wb = round_ielts_half_scalar(_safe_float(mock.get("writing_band"), 5.0) or 5.0)
            sb = round_ielts_half_scalar(_safe_float(mock.get("speaking_band"), 5.0) or 5.0)
            lb = round_ielts_half_scalar(lb)
            rb = round_ielts_half_scalar(rb)

            sum_score = round(lb + rb + wb + sb, 1)
            overall = round_ielts_half_scalar(sum_score / 4.0)
            note = str(mock.get("notes") or "").strip()

            entry = {
                "id": mock.get("id") or f"mock-{int(dt.datetime.now().timestamp() * 1000)}",
                "date": date_str,
                "label": label,
                "listening_correct": lc,
                "listening_band": lb,
                "reading_correct": rc,
                "reading_band": rb,
                "writing_band": wb,
                "speaking_band": sb,
                "sum_score": sum_score,
                "overall": overall,
                "notes": note,
                "created_at": dt.datetime.now().isoformat(timespec="seconds"),
            }
            state.setdefault("mock_scores", []).append(entry)
            # Sort chronologically
            state["mock_scores"].sort(key=lambda x: (x.get("date", ""), x.get("created_at", "")))

            # Preserve existing red-line note tags in tracker.csv when syncing
            rows = self._read_tracker_unlocked()
            existing_note = ""
            for r in rows:
                if r.get("date") == date_str:
                    existing_note = r.get("notes", "")
                    break
            tag = f"[模考 {label}: L{lb}/R{rb}/W{wb}/S{sb}={overall}]"
            merged_note = existing_note
            if tag not in existing_note:
                merged_note = (existing_note + " " + tag).strip() if existing_note else tag

            csv_patch: Dict[str, Any] = {"notes": merged_note}
            if lc is not None:
                csv_patch["listening_correct_40"] = str(lc)
            if rc is not None:
                csv_patch["reading_correct_40"] = str(rc)
            csv_synced = self._upsert_tracker_row_unlocked(date_str, csv_patch)

            # Update daily_logs mirror
            day_log = state.setdefault("daily_logs", {}).setdefault(date_str, {})
            if lc is not None:
                day_log["listening_correct_40"] = lc
            if rc is not None:
                day_log["reading_correct_40"] = rc
            day_log["notes"] = merged_note

            self._write_state_unlocked(state, force_backup=True)

            return {
                "ok": True,
                "mock": entry,
                "csv_synced": csv_synced,
                "state": state,
                "tracker_rows": self._read_tracker_unlocked(),
            }

    def delete_mock_score(self, mock_id: str) -> Dict[str, Any]:
        with self._lock:
            state = self._read_state_unlocked()
            mocks = state.get("mock_scores", [])
            new_mocks = [m for m in mocks if not (m.get("id") == mock_id and not m.get("is_baseline"))]
            if len(new_mocks) == len(mocks):
                return {"ok": False, "error": "Mock record not found or is baseline"}
            state["mock_scores"] = new_mocks
            self._write_state_unlocked(state, force_backup=True)
            return {"ok": True, "state": state}

    def update_settings(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            state = self._read_state_unlocked()
            settings = state.setdefault("settings", {})
            date_changed = False
            for k, v in patch.items():
                if k in ("exam_date", "exam_type", "target_overall", "target_sum", "min_band", "onboarded"):
                    if k == "exam_date" and v and v != state.get("exam_date"):
                        date_changed = True
                    state[k] = v
                else:
                    settings[k] = v
            if date_changed:
                try:
                    cutoff = self._get_cutoff_hour(state)
                    today = current_study_date(cutoff_hour=cutoff)
                    ex_d = dt.date.fromisoformat(str(state["exam_date"]))
                    if ex_d >= today:
                        self._generate_tracker_for_range(today, ex_d, planned_h=float(settings.get("nominal_daily_h", 4.0)))
                except Exception:
                    pass
            self._write_state_unlocked(state, force_backup=False)
            return {
                "ok": True,
                "settings": settings,
                "exam_date": state.get("exam_date"),
                "exam_type": state.get("exam_type"),
                "target_overall": state.get("target_overall"),
                "target_sum": state.get("target_sum"),
                "min_band": state.get("min_band"),
                "tracker_rows": self._read_tracker_unlocked() if date_changed else None,
            }

    # ------------------------------------------------------------------
    # Window Always-on-Top & Mini Floating Pill Mode
    # ------------------------------------------------------------------
    def _set_winforms_borderless(self, borderless: bool) -> None:
        """Toggle Windows WinForms border cleanly when supported by pywebview."""
        if self._window is None:
            return
        native = getattr(self._window, "native", None)
        if native is None:
            return
        try:
            import clr  # type: ignore
            clr.AddReference("System.Windows.Forms")
            from System.Windows.Forms import FormBorderStyle  # type: ignore
            from System import Action  # type: ignore

            def _apply():
                native.FormBorderStyle = (
                    FormBorderStyle.None_ if hasattr(FormBorderStyle, "None_") else getattr(FormBorderStyle, "None")
                ) if borderless else FormBorderStyle.Sizable
                native.TopMost = self._on_top

            if getattr(native, "InvokeRequired", False):
                native.Invoke(Action(_apply))
            else:
                _apply()
        except Exception:
            pass

    def _get_winforms_rect(self) -> Optional[Dict[str, int]]:
        if self._window is None:
            return None
        native = getattr(self._window, "native", None)
        if native is not None:
            try:
                return {
                    "x": int(native.Location.X),
                    "y": int(native.Location.Y),
                    "width": int(native.Width),
                    "height": int(native.Height),
                }
            except Exception:
                pass
        try:
            return {
                "x": int(self._window.x),
                "y": int(self._window.y),
                "width": int(self._window.width),
                "height": int(self._window.height),
            }
        except Exception:
            return None

    def _get_dpi_scale(self, hint: Optional[float] = None) -> float:
        if hint is not None:
            try:
                h = float(hint)
                if 0.75 <= h <= 4.0:
                    self._dpi_scale = h
                    return h
            except Exception:
                pass
        if self._dpi_scale is not None:
            return self._dpi_scale
        # Try Win32 GetDpiForWindow on the actual native form handle
        if self._window is not None:
            native = getattr(self._window, "native", None)
            if native is not None:
                try:
                    import ctypes
                    hwnd = int(native.Handle.ToInt64())
                    dpi = ctypes.windll.user32.GetDpiForWindow(hwnd)
                    if dpi >= 72:
                        self._dpi_scale = float(dpi) / 96.0
                        return self._dpi_scale
                except Exception:
                    pass
                # Infer exact scale from physical width vs logical width if known
                try:
                    pw = float(native.Width)
                    lw = float(self._window.width)
                    if lw > 100 and pw > lw * 1.1:
                        inferred = round((pw / lw) * 4.0) / 4.0
                        if 1.0 <= inferred <= 4.0:
                            self._dpi_scale = inferred
                            return inferred
                except Exception:
                    pass
        return 1.0

    def _apply_winforms_rect(self, width: int, height: int, x: Optional[int] = None, y: Optional[int] = None) -> None:
        if self._window is None:
            return
        native = getattr(self._window, "native", None)
        if native is not None:
            try:
                from System import Action  # type: ignore
                from System.Drawing import Point, Size  # type: ignore

                def _apply():
                    native.MinimumSize = Size(int(round(320 * self._get_dpi_scale())), int(round(64 * self._get_dpi_scale())))
                    native.Size = Size(int(width), int(height))
                    if x is not None and y is not None:
                        native.Location = Point(int(x), int(y))

                if getattr(native, "InvokeRequired", False):
                    native.Invoke(Action(_apply))
                else:
                    _apply()
                return
            except Exception:
                pass
        try:
            self._window.resize(int(width), int(height))
            if x is not None and y is not None:
                self._window.move(int(x), int(y))
        except Exception:
            pass

    def toggle_always_on_top(self, enabled: Optional[bool] = None) -> Dict[str, Any]:
        with self._lock:
            if enabled is None:
                self._on_top = not self._on_top
            else:
                self._on_top = bool(enabled)
            if self._window is not None:
                try:
                    self._window.on_top = self._on_top
                except Exception as exc:
                    return {"ok": False, "on_top": self._on_top, "error": str(exc)}
            state = self._read_state_unlocked()
            state.setdefault("settings", {})["always_on_top"] = self._on_top
            self._write_state_unlocked(state, force_backup=False)
            return {"ok": True, "on_top": self._on_top}

    def _apply_mini_state_winforms(
        self,
        borderless: bool,
        on_top: bool,
        width: int,
        height: int,
        scale: float,
        center_top: bool = False,
        x: Optional[int] = None,
        y: Optional[int] = None,
    ) -> None:
        """Apply borderless/topmost/size/position in a single UI-thread WinForms call (no cross-thread races)."""
        if self._window is None:
            return
        native = getattr(self._window, "native", None)
        if native is None:
            try:
                self._window.on_top = on_top
                self._window.resize(int(width), int(height))
                if x is not None and y is not None:
                    self._window.move(int(x), int(y))
            except Exception:
                pass
            return

        import clr  # type: ignore
        clr.AddReference("System.Windows.Forms")
        clr.AddReference("System.Drawing")
        from System import Action  # type: ignore
        from System.Drawing import Point, Size  # type: ignore
        from System.Windows.Forms import FormBorderStyle, Screen  # type: ignore

        target_border = (
            getattr(FormBorderStyle, "None")
            if borderless
            else FormBorderStyle.Sizable
        )

        def _apply():
            native.MinimumSize = Size(int(round(320 * scale)), int(round(64 * scale)))
            native.FormBorderStyle = target_border
            native.TopMost = bool(on_top)
            native.Size = Size(int(width), int(height))
            if center_top:
                wa = Screen.FromControl(native).WorkingArea
                tx = int(wa.Left + max(16, (wa.Width - int(width)) // 2))
                ty = int(wa.Top + round(16 * scale))
                native.Location = Point(tx, ty)
            elif x is not None and y is not None:
                native.Location = Point(int(x), int(y))

        if getattr(native, "InvokeRequired", False):
            native.Invoke(Action(_apply))
        else:
            _apply()

    def set_mini_mode(self, enabled: Optional[bool] = None, expanded: bool = False, dpr: Optional[float] = None) -> Dict[str, Any]:
        """Switch between full window and DPI-aware 380x76 logical borderless always-on-top mini pill."""
        # Do not hold self._lock while invoking the WinForms UI thread (prevents re-entrancy deadlocks)
        scale = self._get_dpi_scale(dpr)
        mini_w = int(round(380 * scale))
        mini_h = int(round((132 if expanded else 76) * scale))
        target = (not self._mini_mode) if enabled is None else bool(enabled)

        if target and not self._mini_mode:
            self._saved_geometry = self._get_winforms_rect() or {
                "width": int(round(1280 * scale)),
                "height": int(round(840 * scale)),
                "x": None,
                "y": None,
            }
            self._saved_geometry["prev_on_top"] = self._on_top
            self._mini_mode = True
            self._on_top = True
            self._apply_mini_state_winforms(
                borderless=True,
                on_top=True,
                width=mini_w,
                height=mini_h,
                scale=scale,
                center_top=True,
            )
        elif not target and self._mini_mode:
            prev = self._saved_geometry or {
                "width": int(round(1280 * scale)),
                "height": int(round(840 * scale)),
                "x": None,
                "y": None,
                "prev_on_top": False,
            }
            self._mini_mode = False
            self._on_top = bool(prev.get("prev_on_top", False))
            self._apply_mini_state_winforms(
                borderless=False,
                on_top=self._on_top,
                width=int(prev.get("width") or round(1280 * scale)),
                height=int(prev.get("height") or round(840 * scale)),
                scale=scale,
                center_top=False,
                x=prev.get("x"),
                y=prev.get("y"),
            )
        elif target and self._mini_mode:
            self._apply_mini_state_winforms(
                borderless=True,
                on_top=True,
                width=mini_w,
                height=mini_h,
                scale=scale,
                center_top=False,
            )
        return {"ok": True, "mini_mode": self._mini_mode, "on_top": self._on_top, "expanded": bool(expanded), "dpi_scale": scale}

    def move_window_by(self, dx: int, dy: int) -> Dict[str, Any]:
        """Allows dragging the borderless mini pill smoothly 1:1 from JS on high-DPI displays."""
        if self._window is None:
            return {"ok": False}
        scale = self._get_dpi_scale()
        pdx = int(round(dx * scale))
        pdy = int(round(dy * scale))
        native = getattr(self._window, "native", None)
        if native is not None:
            try:
                from System import Action  # type: ignore
                from System.Drawing import Point  # type: ignore

                def _move():
                    native.Location = Point(int(native.Location.X + pdx), int(native.Location.Y + pdy))

                if getattr(native, "InvokeRequired", False):
                    native.Invoke(Action(_move))
                else:
                    _move()
                return {"ok": True}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}
        try:
            self._window.move(int(self._window.x + pdx), int(self._window.y + pdy))
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    # ------------------------------------------------------------------
    # Active Timer Persistence & Close Protection
    # ------------------------------------------------------------------
    def save_active_timer(self, timer_state: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        with self._lock:
            if not timer_state or not isinstance(timer_state, dict):
                self._timer_running = False
                state = self._read_state_unlocked()
                state["active_timer"] = None
                self._write_state_unlocked(state, force_backup=False)
                return {"ok": True, "active_timer": None}
            self._timer_running = bool(timer_state.get("running", False))
            was_running = False
            state = self._read_state_unlocked()
            prev_at = state.get("active_timer") or {}
            was_running = bool(prev_at.get("running", False))
            cutoff = self._get_cutoff_hour(state)
            clean = {
                "running": self._timer_running,
                "mode": str(timer_state.get("mode") or "countdown"),
                "skill": str(timer_state.get("skill") or "L").upper(),
                "total_sec": int(timer_state.get("total_sec") or 2400),
                "remain_sec": int(timer_state.get("remain_sec") or 0),
                "elapsed_sec": int(timer_state.get("elapsed_sec") or 0),
                "task_id": timer_state.get("task_id"),
                "task_title": timer_state.get("task_title"),
                "study_date": _clamp_date_str(timer_state.get("study_date"), cutoff_hour=cutoff),
                "saved_at": dt.datetime.now().isoformat(timespec="seconds"),
            }
            state["active_timer"] = clean
            self._write_state_unlocked(state, force_backup=False)
            if self._timer_running and not was_running:
                sk_lbl = {"L": "听力", "R": "阅读", "W": "写作", "S": "口语", "V": "背词", "T": "其他"}.get(clean["skill"], clean["skill"])
                mins = max(1, int(round(clean["total_sec"] / 60)))
                self._async_webhook("notify_session_start", f"开始专注：{sk_lbl}", f"{mins} 分钟" + (f" · {clean['task_title']}" if clean.get("task_title") else ""))
            return {"ok": True, "active_timer": clean}

    def clear_active_timer(self) -> Dict[str, Any]:
        return self.save_active_timer(None)

    def get_active_timer(self) -> Dict[str, Any]:
        with self._lock:
            state = self._read_state_unlocked()
            return {"ok": True, "active_timer": state.get("active_timer")}

    def is_timer_running(self) -> bool:
        return bool(self._timer_running)

    # ------------------------------------------------------------------
    # daily_plan.json Hot-Reload (Antigravity <-> Focus Studio)
    # ------------------------------------------------------------------
    def _get_daily_plan_mtime(self) -> float:
        try:
            return os.path.getmtime(self.daily_plan_path)
        except OSError:
            return 0.0

    def _read_daily_plan_doc_unlocked(self) -> Dict[str, Any]:
        if not os.path.exists(self.daily_plan_path):
            return {"updated_at": "", "source": "local", "plans": {}}
        try:
            with open(self.daily_plan_path, "r", encoding="utf-8") as f:
                doc = json.load(f)
            if not isinstance(doc, dict):
                return {"updated_at": "", "source": "local", "plans": {}}
            doc.setdefault("plans", {})
            return doc
        except Exception:
            return {"updated_at": "", "source": "local", "plans": {}}

    def _write_daily_plan_doc_unlocked(self, doc: Dict[str, Any]) -> None:
        doc["updated_at"] = dt.datetime.now().isoformat(timespec="seconds")
        tmp = self.daily_plan_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.daily_plan_path)

    def _normalize_plan_task(self, t: Dict[str, Any], date_str: str, idx: int) -> Dict[str, Any]:
        """Normalize a daily_plan task with full backward compatibility for legacy 5-field items."""
        if not isinstance(t, dict):
            t = {}
        subj = str(t.get("subject") or t.get("skill") or "L").upper()
        if subj not in ("L", "R", "W", "S", "V", "T"):
            subj = "L"
        raw_slot = str(t.get("slot") or "").strip()
        slot = raw_slot if raw_slot in ("上午", "下午", "晚间") else ""
        raw_prio = str(t.get("priority") or "").strip().lower()
        priority = raw_prio if raw_prio in ("must", "boost") else "must"
        criteria = str(t.get("criteria") or "").strip()[:160]
        return {
            "id": str(t.get("id") or f"{date_str}-{idx+1}"),
            "slot": slot,
            "priority": priority,
            "title": str(t.get("title") or "").strip()[:160],
            "criteria": criteria,
            "subject": subj,
            "minutes": max(5, min(180, _safe_int(t.get("minutes"), 30) or 30)),
            "done": bool(t.get("done", False)),
        }

    def _read_daily_plan_unlocked(self, date_str: str) -> List[Dict[str, Any]]:
        doc = self._read_daily_plan_doc_unlocked()
        tasks = doc.get("plans", {}).get(date_str, [])
        if not isinstance(tasks, list):
            return []
        return [self._normalize_plan_task(t, date_str, idx) for idx, t in enumerate(tasks[:30])]

    def load_daily_plan(self, date_str: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            cutoff = self._get_cutoff_hour()
            ds = _clamp_date_str(date_str, cutoff_hour=cutoff)
            return {
                "ok": True,
                "date": ds,
                "tasks": self._read_daily_plan_unlocked(ds),
                "mtime": self._get_daily_plan_mtime(),
            }

    def check_daily_plan_update(self, last_mtime: float = 0.0, date_str: Optional[str] = None) -> Dict[str, Any]:
        cur_mtime = self._get_daily_plan_mtime()
        if cur_mtime > float(last_mtime or 0.0) + 1e-6:
            with self._lock:
                cutoff = self._get_cutoff_hour()
                ds = _clamp_date_str(date_str, cutoff_hour=cutoff)
                return {
                    "ok": True,
                    "changed": True,
                    "mtime": cur_mtime,
                    "date": ds,
                    "tasks": self._read_daily_plan_unlocked(ds),
                }
        return {"ok": True, "changed": False, "mtime": cur_mtime}

    def save_daily_plan_tasks(self, date_str: str, tasks: List[Dict[str, Any]]) -> Dict[str, Any]:
        with self._lock:
            cutoff = self._get_cutoff_hour()
            ds = _clamp_date_str(date_str, cutoff_hour=cutoff)
            doc = self._read_daily_plan_doc_unlocked()
            clean_tasks = [self._normalize_plan_task(t, ds, idx) for idx, t in enumerate((tasks or [])[:30])]
            doc.setdefault("plans", {})[ds] = clean_tasks
            doc.setdefault("day_sources", {})[ds] = "manual"
            self._write_daily_plan_doc_unlocked(doc)
            self._check_must_clear_webhook_unlocked(ds, clean_tasks)
            self._async_monitor_push()
            return {"ok": True, "date": ds, "tasks": clean_tasks, "mtime": self._get_daily_plan_mtime()}

    def _load_plan_module(self):
        if self._plan_module is not None:
            return self._plan_module
        if not os.path.exists(self.plan_gen_path):
            raise FileNotFoundError(f"找不到离线排课脚本: {self.plan_gen_path}")
        spec = importlib.util.spec_from_file_location("plan_generator_live", self.plan_gen_path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["plan_generator_live"] = mod
        spec.loader.exec_module(mod)
        # Prefer cached online catalog.json; fallback to bundled catalog.json
        for cpath in (self.catalog_cache_path, self.bundled_catalog_path):
            if cpath and os.path.exists(cpath) and hasattr(mod, "apply_catalog_cache"):
                mod.apply_catalog_cache(cpath)
                break
        self._plan_module = mod
        return mod

    def _generate_single_day_unlocked(
        self,
        state: Dict[str, Any],
        date_str: str,
        available_minutes: Optional[int] = None,
        mode: str = "auto",
    ) -> Dict[str, Any]:
        pg = self._load_plan_module()
        rows = self._read_tracker_unlocked()
        settings = state.get("settings", {})
        baseline = self._get_latest_baseline_and_stats(state, rows)["baseline"]
        daily_h = float(settings.get("nominal_daily_h", 4.0) or 4.0)
        avail = int(available_minutes) if available_minutes is not None else (60 if mode == "low_energy" else int(round(daily_h * 60)))
        start_book = max(10, min(19, _safe_int(settings.get("cambridge_start_book"), 15) or 15))
        top_err = pg.extract_top_error_tag(self.tracker_path)
        total_hint = max(14, len(rows) or 60)

        tasks, next_cur, meta = pg.generate_day_plan(
            date_str=date_str,
            baseline=baseline,
            target_overall=float(state.get("target_overall", 6.5) or 6.5),
            min_band=float(state.get("min_band", 0.0) or 0.0),
            exam_type=str(state.get("exam_type") or "academic"),
            exam_date_str=str(state.get("exam_date") or ""),
            available_minutes=avail,
            mode=mode,
            cursor=state.get("plan_cursor"),
            start_book=start_book,
            top_err=top_err,
            day_index=0,
            total_days_hint=total_hint,
        )
        doc = self._read_daily_plan_doc_unlocked()
        doc.setdefault("plans", {})[date_str] = tasks
        doc.setdefault("day_sources", {})[date_str] = "offline_auto"
        doc["source"] = "offline_auto"
        self._write_daily_plan_doc_unlocked(doc)
        state["plan_cursor"] = next_cur
        self._write_state_unlocked(state, force_backup=False)
        return {"tasks": tasks, "meta": meta, "mtime": self._get_daily_plan_mtime()}

    def generate_daily_plan(
        self,
        date_str: Optional[str] = None,
        available_minutes: Optional[int] = None,
        mode: str = "auto",
    ) -> Dict[str, Any]:
        """Generate or replace one day's offline task list based on baseline, stage & time."""
        try:
            with self._lock:
                state = self._read_state_unlocked()
                cutoff = self._get_cutoff_hour(state)
                ds = _clamp_date_str(date_str, cutoff_hour=cutoff)
                res = self._generate_single_day_unlocked(state, ds, available_minutes=available_minutes, mode=mode)
                return {
                    "ok": True,
                    "date": ds,
                    "tasks": res["tasks"],
                    "meta": res["meta"],
                    "mtime": res["mtime"],
                    "state": state,
                }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def generate_upcoming_plan(
        self,
        days: int = 7,
        available_minutes: Optional[int] = None,
        force: bool = True,
    ) -> Dict[str, Any]:
        """Generate rolling upcoming N days (never overwrites `ai-coach` or `manual` when force=False)."""
        try:
            with self._lock:
                pg = self._load_plan_module()
                state = self._read_state_unlocked()
                rows = self._read_tracker_unlocked()
                settings = state.get("settings", {})
                cutoff = self._get_cutoff_hour(state)
                today = current_study_date(cutoff_hour=cutoff)
                today_str = today.isoformat()
                baseline = self._get_latest_baseline_and_stats(state, rows)["baseline"]
                daily_h = float(settings.get("nominal_daily_h", 4.0) or 4.0)
                avail = int(available_minutes) if available_minutes is not None else int(round(daily_h * 60))
                start_book = max(10, min(19, _safe_int(settings.get("cambridge_start_book"), 15) or 15))
                top_err = pg.extract_top_error_tag(self.tracker_path)
                total_hint = max(14, len(rows) or 60)

                week_plans, next_cur, metas = pg.generate_week_plan(
                    start_date_str=today_str,
                    days=max(1, min(14, int(days or 7))),
                    baseline=baseline,
                    target_overall=float(state.get("target_overall", 6.5) or 6.5),
                    min_band=float(state.get("min_band", 0.0) or 0.0),
                    exam_type=str(state.get("exam_type") or "academic"),
                    exam_date_str=str(state.get("exam_date") or ""),
                    daily_minutes=avail,
                    cursor=state.get("plan_cursor"),
                    start_book=start_book,
                    top_err=top_err,
                    total_days_hint=total_hint,
                )
                doc = self._read_daily_plan_doc_unlocked()
                plans_map = doc.setdefault("plans", {})
                day_sources = doc.setdefault("day_sources", {})
                written = 0
                for ds, tlist in week_plans.items():
                    existing_src = day_sources.get(ds) or doc.get("source")
                    if not force and plans_map.get(ds) and existing_src in ("ai-coach", "manual"):
                        continue
                    plans_map[ds] = tlist
                    day_sources[ds] = "offline_auto"
                    written += 1
                doc["source"] = "offline_auto"
                self._write_daily_plan_doc_unlocked(doc)
                state["plan_cursor"] = next_cur
                self._write_state_unlocked(state, force_backup=True)
                return {
                    "ok": True,
                    "date": today_str,
                    "written_days": written,
                    "tasks": self._read_daily_plan_unlocked(today_str),
                    "meta": metas[0] if metas else None,
                    "mtime": self._get_daily_plan_mtime(),
                    "state": state,
                }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def _mark_plan_task_done_unlocked(self, date_str: str, task_id: str, done: bool = True) -> bool:
        doc = self._read_daily_plan_doc_unlocked()
        tasks = doc.get("plans", {}).get(date_str, [])
        changed = False
        for t in tasks:
            if str(t.get("id")) == str(task_id):
                if bool(t.get("done")) != bool(done):
                    t["done"] = bool(done)
                    changed = True
                break
        if changed:
            self._write_daily_plan_doc_unlocked(doc)
        return changed

    # ------------------------------------------------------------------
    # Zero-friction Quick Log (Full Mock vs Single-Passage Separated!)
    # ------------------------------------------------------------------
    def quick_log(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Atomic one-call logger with full 40Q mock vs single-passage separation."""
        if not isinstance(payload, dict):
            return {"ok": False, "error": "Invalid payload"}
        with self._lock:
            state = self._read_state_unlocked()
            cutoff = self._get_cutoff_hour(state)
            date_str = _clamp_date_str(payload.get("date"), cutoff_hour=cutoff)
            now_iso = dt.datetime.now().isoformat(timespec="seconds")

            self._last_undo = {
                "date": date_str,
                "memory_snapshot": json.loads(json.dumps(state)),
                "tracker_snapshot": self._read_tracker_unlocked(),
                "daily_plan_snapshot": json.loads(json.dumps(self._read_daily_plan_doc_unlocked())),
            }

            day_log = state.setdefault("daily_logs", {}).setdefault(date_str, {})
            rows = self._read_tracker_unlocked()
            cur_row = next((r for r in rows if r.get("date") == date_str), {})
            csv_patch: Dict[str, Any] = {}
            summary_parts: List[str] = []

            skill = str(payload.get("skill") or "").upper()
            duration_min = _safe_float(payload.get("duration_min"), None)
            note = str(payload.get("note") or "").strip()
            score_scope = str(payload.get("score_scope") or "full_mock")
            total_q = _safe_int(payload.get("total_questions"), 40) or 40
            if total_q != 40:
                score_scope = "passage"

            # 1) Focus session duration
            if duration_min is not None and duration_min > 0:
                if skill not in ("L", "R", "W", "S", "V", "T"):
                    skill = "L"
                rec = {
                    "id": f"fs-{int(dt.datetime.now().timestamp() * 1000)}",
                    "date": date_str,
                    "timestamp": now_iso,
                    "duration_min": round(duration_min, 1),
                    "duration_hours": round(duration_min / 60.0, 3),
                    "skill": skill,
                    "mode": str(payload.get("mode") or "quick"),
                    "note": note or f"{skill} 速记 {int(round(duration_min))}m",
                    "created_at": now_iso,
                }
                state.setdefault("focus_sessions", []).append(rec)
                day_min = sum(
                    float(s.get("duration_min", 0))
                    for s in state["focus_sessions"]
                    if s.get("date") == date_str
                )
                day_hours = round(day_min / 60.0, 2)
                day_log["actual_net_hours"] = day_hours
                day_log["focus_minutes"] = round(day_min, 1)
                csv_patch["actual_net_hours"] = f"{day_hours:.2f}"
                if skill == "T":
                    prev_th = _safe_float(day_log.get("other_hours"), _safe_float(cur_row.get("other_hours"), 0.0)) or 0.0
                    new_th = round(prev_th + duration_min / 60.0, 2)
                    day_log["other_hours"] = new_th
                    csv_patch["other_hours"] = f"{new_th:.2f}"
                if skill == "S":
                    prev_s = _safe_int(day_log.get("speaking_recordings"), _safe_int(cur_row.get("speaking_recordings"), 0)) or 0
                    day_log["speaking_recordings"] = prev_s + 1
                    csv_patch["speaking_recordings"] = str(prev_s + 1)
                if skill == "W" and duration_min >= 25:
                    prev_w = _safe_int(day_log.get("writing_tasks_done"), _safe_int(cur_row.get("writing_tasks_done"), 0)) or 0
                    day_log["writing_tasks_done"] = prev_w + 1
                    csv_patch["writing_tasks_done"] = str(prev_w + 1)
                summary_parts.append(f"{skill} +{int(round(duration_min))}m")

            # 2) Listening / Reading scores — STRICTLY separate full 40Q mock vs single passage!
            lc = _safe_int(payload.get("listening_correct"), None)
            rc = _safe_int(payload.get("reading_correct"), None)
            existing_note = cur_row.get("notes", "")
            note_tags: List[str] = []

            if lc is not None:
                if score_scope == "passage":
                    total_q_safe = max(1, min(40, total_q))
                    lc_c = max(0, min(total_q_safe, lc))
                    est_40 = int(round(lc_c / float(total_q_safe) * 40))
                    est_band = raw_to_listening_band(est_40)
                    state.setdefault("practice_logs", []).append({
                        "id": f"pl-{int(dt.datetime.now().timestamp() * 1000)}",
                        "date": date_str,
                        "timestamp": now_iso,
                        "skill": "L",
                        "correct": lc_c,
                        "total_questions": total_q_safe,
                        "est_40": est_40,
                        "est_band": est_band,
                        "note": note,
                    })
                    note_tags.append(f"[单篇 L {lc_c}/{total_q_safe}≈{est_band:.1f}]")
                    summary_parts.append(f"单篇L {lc_c}/{total_q_safe} (参考{est_band:.1f},不改模考基线)")
                else:
                    lc_c = max(0, min(40, lc))
                    lb = raw_to_listening_band(lc_c)
                    day_log["listening_correct_40"] = lc_c
                    csv_patch["listening_correct_40"] = str(lc_c)
                    note_tags.append(f"[全模 L{lc_c}/40({lb:.1f})]")
                    summary_parts.append(f"全模L {lc_c}/40 ({lb:.1f})")

            exam_type = str(state.get("exam_type") or "academic")
            if rc is not None:
                if score_scope == "passage":
                    total_q_safe = max(1, min(40, total_q))
                    rc_c = max(0, min(total_q_safe, rc))
                    est_40 = int(round(rc_c / float(total_q_safe) * 40))
                    est_band = raw_to_reading_band(est_40, exam_type)
                    state.setdefault("practice_logs", []).append({
                        "id": f"pl-{int(dt.datetime.now().timestamp() * 1000)}",
                        "date": date_str,
                        "timestamp": now_iso,
                        "skill": "R",
                        "correct": rc_c,
                        "total_questions": total_q_safe,
                        "est_40": est_40,
                        "est_band": est_band,
                        "note": note,
                    })
                    note_tags.append(f"[单篇 R {rc_c}/{total_q_safe}≈{est_band:.1f}]")
                    summary_parts.append(f"单篇R {rc_c}/{total_q_safe} (参考{est_band:.1f},不改模考基线)")
                else:
                    rc_c = max(0, min(40, rc))
                    rb = raw_to_reading_band(rc_c, str(state.get("exam_type") or "academic"))
                    day_log["reading_correct_40"] = rc_c
                    csv_patch["reading_correct_40"] = str(rc_c)
                    note_tags.append(f"[全模 R{rc_c}/40({rb:.1f})]")
                    summary_parts.append(f"全模R {rc_c}/40 ({rb:.1f})")

            # 3) Writing / Speaking band quick log
            wb = _safe_float(payload.get("writing_band"), None)
            sb = _safe_float(payload.get("speaking_band"), None)
            if wb is not None:
                wb = round_ielts_half_scalar(wb)
                day_log["writing_band"] = wb
                note_tags.append(f"[W {wb:.1f}]")
                summary_parts.append(f"W {wb:.1f}")
            if sb is not None:
                sb = round_ielts_half_scalar(sb)
                day_log["speaking_band"] = sb
                note_tags.append(f"[S {sb:.1f}]")
                summary_parts.append(f"S {sb:.1f}")

            # 4) Vocab counts (new + review)
            vnew = _safe_int(payload.get("vocab_new"), None)
            vrev = _safe_int(payload.get("vocab_review"), None)
            if vnew is not None and vnew > 0:
                prev_v = _safe_int(day_log.get("vocab_new"), _safe_int(cur_row.get("vocab_new"), 0)) or 0
                new_v = prev_v + vnew
                day_log["vocab_new"] = new_v
                csv_patch["vocab_new"] = str(new_v)
                summary_parts.append(f"新词+{vnew}")
            if vrev is not None and vrev > 0:
                prev_vr = _safe_int(day_log.get("vocab_review"), _safe_int(cur_row.get("vocab_review"), 0)) or 0
                new_vr = prev_vr + vrev
                day_log["vocab_review"] = new_vr
                csv_patch["vocab_review"] = str(new_vr)
                summary_parts.append(f"复习+{vrev}")

            # 5) Sleep hours
            sleep_h = _safe_float(payload.get("sleep_hours"), None)
            if sleep_h is not None:
                sleep_h = round(max(2.0, min(14.0, sleep_h)), 2)
                day_log["sleep_hours"] = sleep_h
                csv_patch["sleep_hours"] = f"{sleep_h:.2f}".rstrip("0").rstrip(".")
                summary_parts.append(f"睡眠 {csv_patch['sleep_hours']}h")

            # 6) ADHD focus rating (1..5)
            focus_rating = _safe_int(payload.get("adhd_focus_1_to_5"), None)
            if focus_rating is not None:
                focus_rating = max(1, min(5, focus_rating))
                day_log["adhd_focus_1_to_5"] = focus_rating
                csv_patch["adhd_focus_1_to_5"] = str(focus_rating)
                rating_lbl = {5: "稳", 4: "良", 3: "一般", 2: "分心", 1: "散"}.get(focus_rating, str(focus_rating))
                summary_parts.append(f"专注:{rating_lbl}")

            # 7) Optional top error tag
            err_tag = str(payload.get("top_error_tag") or "").strip()
            if err_tag:
                day_log["top_error_tag"] = err_tag
                csv_patch["top_error_tag"] = err_tag
                summary_parts.append(f"错因:{err_tag}")

            if note_tags:
                merged = existing_note
                for tg in note_tags:
                    if tg not in merged:
                        merged = (merged + " " + tg).strip() if merged else tg
                csv_patch["notes"] = merged

            # ONLY update mock_scores baseline when it is a FULL 40Q mock (or explicit W/S band)!
            update_baseline = (
                (score_scope == "full_mock" and (lc is not None or rc is not None))
                or wb is not None
                or sb is not None
            )
            if update_baseline:
                mocks = state.get("mock_scores", [])
                latest = mocks[-1] if mocks else None
                cur_lb = raw_to_listening_band(lc) if (score_scope == "full_mock" and lc is not None) else (latest["listening_band"] if latest else 5.5)
                cur_rb = raw_to_reading_band(rc, str(state.get("exam_type") or "academic")) if (score_scope == "full_mock" and rc is not None) else (latest["reading_band"] if latest else 5.5)
                cur_wb = wb if wb is not None else (latest["writing_band"] if latest else 5.0)
                cur_sb = sb if sb is not None else (latest["speaking_band"] if latest else 5.0)
                today_snap = next(
                    (m for m in mocks if m.get("date") == date_str and m.get("is_quick_snap")),
                    None,
                )
                s_sum = round(cur_lb + cur_rb + cur_wb + cur_sb, 1)
                s_ov = round_ielts_half_scalar(s_sum / 4.0)
                if today_snap:
                    today_snap.update({
                        "listening_correct": lc if (score_scope == "full_mock" and lc is not None) else today_snap.get("listening_correct"),
                        "listening_band": cur_lb,
                        "reading_correct": rc if (score_scope == "full_mock" and rc is not None) else today_snap.get("reading_correct"),
                        "reading_band": cur_rb,
                        "writing_band": cur_wb,
                        "speaking_band": cur_sb,
                        "sum_score": s_sum,
                        "overall": s_ov,
                        "notes": " ".join(note_tags),
                        "timestamp": now_iso,
                    })
                else:
                    mocks.append({
                        "id": f"qs-{int(dt.datetime.now().timestamp() * 1000)}",
                        "date": date_str,
                        "timestamp": now_iso,
                        "label": "全套模考速记" if score_scope == "full_mock" and (lc is not None or rc is not None) else "写作/口语评分",
                        "listening_correct": lc if (score_scope == "full_mock" and lc is not None) else None,
                        "listening_band": cur_lb,
                        "reading_correct": rc if (score_scope == "full_mock" and rc is not None) else None,
                        "reading_band": cur_rb,
                        "writing_band": cur_wb,
                        "speaking_band": cur_sb,
                        "sum_score": s_sum,
                        "overall": s_ov,
                        "notes": " ".join(note_tags),
                        "is_quick_snap": True,
                        "created_at": now_iso,
                    })
                    state["mock_scores"] = mocks

            # 8) Optional auto-check completed daily_plan.json task
            completed_task_id = payload.get("completed_task_id")
            if completed_task_id:
                self._mark_plan_task_done_unlocked(date_str, str(completed_task_id), True)

            day_log["updated_at"] = now_iso
            csv_synced = self._upsert_tracker_row_unlocked(date_str, csv_patch) if csv_patch else False
            self._write_state_unlocked(state, force_backup=True)

            summary_txt = " · ".join(summary_parts) if summary_parts else "已记录"
            self._async_webhook("notify_session_done", "完成专注记录", summary_txt)
            if completed_task_id:
                cur_tasks = self._read_daily_plan_unlocked(date_str)
                self._check_must_clear_webhook_unlocked(date_str, cur_tasks)
                self._async_monitor_push()

            return {
                "ok": True,
                "summary": summary_txt,
                "csv_synced": csv_synced,
                "can_undo": True,
                "state": state,
                "daily_plan": self._read_daily_plan_unlocked(date_str),
                "daily_plan_mtime": self._get_daily_plan_mtime(),
                "tracker_rows": self._read_tracker_unlocked(),
            }

    def undo_last_quick_log(self) -> Dict[str, Any]:
        with self._lock:
            if not self._last_undo:
                return {"ok": False, "error": "没有可撤销的记录"}
            snap = self._last_undo
            self._last_undo = None
            self._write_state_unlocked(snap["memory_snapshot"], force_backup=True)
            if snap.get("tracker_snapshot"):
                self._write_tracker_unlocked(snap["tracker_snapshot"])
            if snap.get("daily_plan_snapshot"):
                self._write_daily_plan_doc_unlocked(snap["daily_plan_snapshot"])
            study_date = current_study_date(cutoff_hour=self._get_cutoff_hour()).isoformat()
            return {
                "ok": True,
                "state": self._read_state_unlocked(),
                "daily_plan": self._read_daily_plan_unlocked(study_date),
                "daily_plan_mtime": self._get_daily_plan_mtime(),
                "tracker_rows": self._read_tracker_unlocked(),
            }

    def save_daily_tasks(self, date_str: str, tasks: List[Dict[str, Any]]) -> Dict[str, Any]:
        with self._lock:
            date_str = _clamp_date_str(date_str)
            state = self._read_state_unlocked()
            clean_tasks = []
            for t in (tasks or [])[:5]:
                clean_tasks.append({
                    "id": str(t.get("id") or f"t-{len(clean_tasks)}"),
                    "title": str(t.get("title") or "").strip()[:80],
                    "skill": str(t.get("skill") or "L").upper(),
                    "minutes": max(5, min(180, _safe_int(t.get("minutes"), 30) or 30)),
                    "done": bool(t.get("done", False)),
                })
            state.setdefault("daily_tasks", {})[date_str] = clean_tasks
            self._write_state_unlocked(state, force_backup=False)
            return {"ok": True, "tasks": clean_tasks, "state": state}

    # ------------------------------------------------------------------
    # Live probability_model.py engine linkage
    # ------------------------------------------------------------------
    def _load_prob_module(self):
        if self._prob_module is not None:
            return self._prob_module
        if not os.path.exists(self.prob_model_path):
            raise FileNotFoundError(f"找不到模型脚本: {self.prob_model_path}")
        spec = importlib.util.spec_from_file_location("probability_model_live", self.prob_model_path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["probability_model_live"] = mod
        spec.loader.exec_module(mod)
        self._prob_module = mod
        return mod

    def _get_latest_baseline_and_stats(self, state: Dict[str, Any], rows: List[Dict[str, str]]) -> Dict[str, Any]:
        mocks = state.get("mock_scores", [])
        latest_mock = mocks[-1] if mocks else None
        base = {
            "L": float(latest_mock["listening_band"]) if latest_mock else 5.5,
            "R": float(latest_mock["reading_band"]) if latest_mock else 5.5,
            "W": float(latest_mock["writing_band"]) if latest_mock else 5.0,
            "S": float(latest_mock["speaking_band"]) if latest_mock else 5.0,
        }
        logged_hours = []
        sleep_vals = []
        for r in rows:
            nh = _safe_float(r.get("actual_net_hours"), None)
            if nh is not None and nh > 0:
                logged_hours.append(nh)
            sh = _safe_float(r.get("sleep_hours"), None)
            if sh is not None and 2.0 <= sh <= 14.0:
                sleep_vals.append(sh)
        return {
            "baseline": base,
            "has_baseline": latest_mock is not None,
            "latest_mock": latest_mock,
            "logged_days": len(logged_hours),
            "logged_total_hours": round(sum(logged_hours), 2),
            "avg_logged_daily_h": round(sum(logged_hours) / len(logged_hours), 2) if logged_hours else None,
            "avg_sleep_h": round(sum(sleep_vals) / len(sleep_vals), 2) if sleep_vals else None,
        }

    def recompute_probability(self, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Compute BOTH planned (theoretical) and real 7-day calibrated win rates for ANY target."""
        try:
            pm = self._load_prob_module()

            with self._lock:
                state = self._read_state_unlocked()
                rows = self._read_tracker_unlocked()
                settings = state.get("settings", {})
                live_stats = self._get_latest_baseline_and_stats(state, rows)
                cutoff = self._get_cutoff_hour(state)

            p = dict(settings)
            if isinstance(params, dict):
                p.update(params)

            baseline = dict(live_stats["baseline"])
            if isinstance(params, dict) and isinstance(params.get("baseline"), dict):
                for sk in ("L", "R", "W", "S"):
                    v = _safe_float(params["baseline"].get(sk), None)
                    if v is not None:
                        baseline[sk] = round_ielts_half_scalar(v)

            target_overall = round_ielts_half_scalar(float(p.get("target_overall", state.get("target_overall", 6.5))))
            min_band = float(p.get("min_band", state.get("min_band", 0.0)) or 0.0)
            if min_band > 0:
                min_band = round_ielts_half_scalar(min_band)

            today = current_study_date(cutoff_hour=cutoff)
            exam_date_str = str(state.get("exam_date") or "").strip()
            default_rem_days = 60
            if exam_date_str:
                try:
                    default_rem_days = max(1, (dt.date.fromisoformat(exam_date_str) - today).days)
                except ValueError:
                    default_rem_days = 60
            rem_days = max(1, min(365, int(p.get("remaining_days", default_rem_days))))

            nom_h = float(p.get("nominal_daily_h", 4.0))
            hol_days = max(0, min(rem_days, int(p.get("holiday_days", 0) or 0)))
            hol_h = max(0.0, float(p.get("holiday_daily_h", 1.0) or 0.0))
            sleep_h = float(p.get("sleep_hours", 7.0))
            class_share = max(0.0, min(0.6, float(p.get("class_share", 0.0))))
            other_crowding = max(0.0, min(0.35, float(p.get("other_crowding", 0.08))))
            body_doubling = str(p.get("body_doubling", "none"))
            two_exams = bool(p.get("two_exams", False))
            extra_time_bonus = bool(p.get("extra_time_bonus", False))
            strategy = str(p.get("strategy", "auto"))

            cfg_planned = pm.DynamicConfig(
                baseline=baseline,
                target_overall=target_overall,
                min_band=min_band,
                remaining_days=rem_days,
                nominal_daily_h=nom_h,
                holiday_days=hol_days,
                holiday_daily_h=hol_h,
                sleep_hours=sleep_h,
                class_share=class_share,
                other_crowding=other_crowding,
                body_doubling=body_doubling,
                extra_time_bonus=extra_time_bonus,
                two_exams=two_exams,
                strategy=strategy,
            )
            planned_res = pm.simulate_dynamic(cfg_planned)

            cal = pm.compute_recent_7d_calibration(self.tracker_path, nom_h, sleep_h, max_days=7)
            if cal["has_real_data"]:
                cfg_cal = pm.DynamicConfig(
                    baseline=baseline,
                    target_overall=target_overall,
                    min_band=min_band,
                    remaining_days=rem_days,
                    nominal_daily_h=cal["calibrated_nom_h"],
                    holiday_days=hol_days,
                    holiday_daily_h=hol_h,
                    sleep_hours=cal["calibrated_sleep_h"],
                    class_share=class_share,
                    other_crowding=other_crowding,
                    body_doubling=body_doubling,
                    extra_time_bonus=extra_time_bonus,
                    two_exams=two_exams,
                    strategy=strategy,
                )
                cal_res = pm.simulate_dynamic(cfg_cal)
            else:
                cal_res = planned_res

            result = dict(cal_res)
            result.update({
                "ok": True,
                "computed_at": dt.datetime.now().isoformat(timespec="seconds"),
                "baseline": baseline,
                "has_baseline": live_stats["has_baseline"],
                "live_stats": live_stats,
                "calibration": cal,
                "planned_p_pass_cum": planned_res["p_pass_cum"],
                "planned_p_pass_final": planned_res["p_pass_final"],
                "planned_net_h_mean": planned_res["net_h_mean"],
                "calibrated_p_pass_cum": cal_res["p_pass_cum"],
                "params": {
                    "nominal_daily_h": nom_h,
                    "holiday_days": hol_days,
                    "holiday_daily_h": hol_h,
                    "sleep_hours": sleep_h,
                    "strategy": strategy,
                    "two_exams": planned_res["two_exams_effective"],
                    "body_doubling": body_doubling,
                    "class_share": class_share,
                    "other_crowding": other_crowding,
                    "extra_time_bonus": extra_time_bonus,
                    "remaining_days": rem_days,
                    "target_overall": target_overall,
                    "min_band": min_band,
                },
            })

            with self._lock:
                state = self._read_state_unlocked()
                state["last_probability"] = result
                for k in ("nominal_daily_h", "holiday_days", "holiday_daily_h", "sleep_hours", "strategy", "two_exams", "body_doubling", "class_share", "other_crowding", "extra_time_bonus"):
                    state.setdefault("settings", {})[k] = result["params"][k]
                self._write_state_unlocked(state, force_backup=False)

            return result
        except Exception as exc:
            return {
                "ok": False,
                "error": str(exc),
                "traceback": traceback.format_exc(),
            }

    # ------------------------------------------------------------------
    # Backup & Desktop Utility Helpers
    # ------------------------------------------------------------------
    def create_backup_now(self) -> Dict[str, Any]:
        with self._lock:
            ts = dt.datetime.now().strftime("%Y-%m-%d_%H%M%S")
            dest = os.path.join(self.backups_dir, f"ielts_memory_manual_{ts}.json")
            shutil.copy2(self.memory_path, dest)
            return {"ok": True, "path": dest, "backups": self.list_backups()}

    def list_backups(self) -> List[Dict[str, Any]]:
        if not os.path.isdir(self.backups_dir):
            return []
        items = []
        for fn in sorted(os.listdir(self.backups_dir), reverse=True)[:15]:
            if fn.endswith(".json"):
                fp = os.path.join(self.backups_dir, fn)
                st = os.stat(fp)
                items.append({
                    "name": fn,
                    "path": fp,
                    "size_bytes": st.st_size,
                    "mtime": dt.datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
                })
        return items

    def open_data_folder(self) -> Dict[str, Any]:
        try:
            os.startfile(self.app_dir)
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def open_file(self, filename: str) -> Dict[str, Any]:
        """Safely open one of the project files (dashboard or markdown guides)."""
        allowed = {
            "README.md",
            "tracker.csv",
            "ielts_memory.json",
            "daily_plan.json",
            "probability_model.py",
            "probability_analysis.png",
            "skill_gain_curves.png",
        }
        if filename not in allowed:
            return {"ok": False, "error": f"不允许打开未登记文件: {filename}"}
        target = os.path.join(self.app_dir, filename)
        if not os.path.exists(target):
            return {"ok": False, "error": f"文件不存在: {target}"}
        try:
            os.startfile(target)
            return {"ok": True, "path": target}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    # ------------------------------------------------------------------
    # Optional Lightweight Online Extensions (v2.4.0, offline-first)
    # ------------------------------------------------------------------
    def _load_cloud_module(self):
        if self._cloud_module is not None:
            return self._cloud_module
        if not os.path.exists(self.cloud_sync_path):
            raise FileNotFoundError(f"找不到联网扩展模块: {self.cloud_sync_path}")
        spec = importlib.util.spec_from_file_location("cloud_sync_live", self.cloud_sync_path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["cloud_sync_live"] = mod
        spec.loader.exec_module(mod)
        self._cloud_module = mod
        return mod

    def _check_must_clear_webhook_unlocked(self, date_str: str, tasks: List[Dict[str, Any]]) -> None:
        must = [t for t in (tasks or []) if (t.get("priority") or "must") == "must"]
        if must and all(bool(t.get("done")) for t in must) and self._last_sent_must_clear != date_str:
            self._last_sent_must_clear = date_str
            done_cnt = sum(1 for t in tasks if t.get("done"))
            self._async_webhook("notify_must_clear", "今日保底全部通关！", f"保底 {len(must)}/{len(must)} · 总进度 {done_cnt}/{len(tasks)}")

    def _async_webhook(self, flag_key: str, title: str, body: str) -> None:
        def _worker():
            try:
                cs = self._load_cloud_module()
                cfg = cs.load_cloud_config(self.cloud_cfg_path)
                wh = cfg.get("webhook") or {}
                if wh.get("enabled") and wh.get(flag_key) and wh.get("url"):
                    cs.send_webhook(wh, title, body)
            except Exception:
                pass
        threading.Thread(target=_worker, daemon=True).start()

    def _async_monitor_push(self) -> None:
        def _worker():
            try:
                cs = self._load_cloud_module()
                cfg = cs.load_cloud_config(self.cloud_cfg_path)
                mon = cfg.get("monitor") or {}
                if mon.get("enabled") and mon.get("auto_push") and mon.get("passcode"):
                    self.monitor_push_now()
            except Exception:
                pass
        threading.Thread(target=_worker, daemon=True).start()

    def check_for_update(self) -> Dict[str, Any]:
        try:
            cs = self._load_cloud_module()
            cfg = cs.load_cloud_config(self.cloud_cfg_path)
            if not cfg.get("check_updates", True):
                return {"ok": True, "has_update": False, "disabled": True, "current_version": cs.APP_VERSION}
            return cs.check_latest_release(current_version=cs.APP_VERSION, timeout=3)
        except Exception:
            return {"ok": False, "has_update": False}

    def open_external_url(self, url: str) -> Dict[str, Any]:
        target = str(url or "").strip()
        if not target.startswith("https://"):
            return {"ok": False, "error": "仅允许打开 HTTPS 链接"}
        try:
            import webbrowser
            webbrowser.open(target)
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def get_cloud_config(self) -> Dict[str, Any]:
        try:
            cs = self._load_cloud_module()
            cfg = cs.load_cloud_config(self.cloud_cfg_path)
            return {
                "ok": True,
                "config": cfg,
                "version": cs.APP_VERSION,
                "has_catalog_cache": os.path.exists(self.catalog_cache_path),
                "ai_presets": cs.AI_PRESETS,
                "resource_sources": cs.RESOURCE_SOURCES,
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def select_backup_folder(self) -> Dict[str, Any]:
        try:
            import webview
            win = self._window or (webview.windows[0] if webview.windows else None)
            if not win:
                return {"ok": False, "error": "窗口未就绪"}
            res = win.create_file_dialog(webview.FOLDER_DIALOG)
            if not res:
                return {"ok": False, "cancelled": True}
            folder = res[0] if isinstance(res, (list, tuple)) else str(res)
            folder = str(folder).strip()
            if not folder:
                return {"ok": False, "cancelled": True}
            cs = self._load_cloud_module()
            cs.save_cloud_config(self.cloud_cfg_path, {"backup": {"local_folder": folder, "provider": "folder"}})
            return {"ok": True, "folder": folder}
        except Exception as exc:
            return {"ok": False, "error": f"选择文件夹失败：{exc}"}

    def _build_ai_context_unlocked(self, state: Dict[str, Any], user_text: str = "", available_minutes: Optional[int] = None, date_str: Optional[str] = None) -> Dict[str, Any]:
        rows = self._read_tracker_unlocked()
        cutoff = self._get_cutoff_hour(state)
        ds = _clamp_date_str(date_str, cutoff_hour=cutoff)
        baseline = self._get_latest_baseline_and_stats(state, rows)["baseline"]
        pg = self._load_plan_module()
        top_err = pg.extract_top_error_tag(self.tracker_path)
        daily_h = float((state.get("settings") or {}).get("nominal_daily_h", 4.0) or 4.0)
        avail = int(available_minutes) if available_minutes else int(round(daily_h * 60))
        return {
            "study_date": ds,
            "exam_date": str(state.get("exam_date") or ""),
            "exam_type": str(state.get("exam_type") or "academic"),
            "target_overall": float(state.get("target_overall", 6.5) or 6.5),
            "min_band": float(state.get("min_band", 0.0) or 0.0),
            "baseline": baseline,
            "available_minutes": max(30, min(600, avail)),
            "top_error_tag": top_err,
            "user_text": str(user_text or "").strip(),
        }

    def ai_test_connection(self, override_cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        try:
            cs = self._load_cloud_module()
            if isinstance(override_cfg, dict) and override_cfg:
                cs.save_cloud_config(self.cloud_cfg_path, {"ai": override_cfg})
            cfg = cs.load_cloud_config(self.cloud_cfg_path)
            return cs.test_ai_connection(cfg.get("ai") or {})
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def build_web_ai_prompt(self, kind: str = "plan", user_text: str = "", available_minutes: Optional[int] = None) -> Dict[str, Any]:
        try:
            cs = self._load_cloud_module()
            with self._lock:
                state = self._read_state_unlocked()
                ctx = self._build_ai_context_unlocked(state, user_text=user_text, available_minutes=available_minutes)
            sys_p, usr_p = cs.build_prompt_template(kind, ctx)
            combined = f"{sys_p}\n\n{usr_p}"
            return {"ok": True, "prompt": combined, "system": sys_p, "user": usr_p}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def ai_coach_ask(self, kind: str = "writing", user_text: str = "") -> Dict[str, Any]:
        try:
            cs = self._load_cloud_module()
            cfg = cs.load_cloud_config(self.cloud_cfg_path)
            with self._lock:
                state = self._read_state_unlocked()
                ctx = self._build_ai_context_unlocked(state, user_text=user_text)
            sys_p, usr_p = cs.build_prompt_template(kind, ctx)
            return cs.call_openai_compat(cfg.get("ai") or {}, sys_p, usr_p, timeout=55, temperature=0.4)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def ai_generate_plan(self, date_str: Optional[str] = None, available_minutes: Optional[int] = None, extra_note: str = "") -> Dict[str, Any]:
        try:
            cs = self._load_cloud_module()
            cfg = cs.load_cloud_config(self.cloud_cfg_path)
            with self._lock:
                state = self._read_state_unlocked()
                ctx = self._build_ai_context_unlocked(state, user_text=extra_note, available_minutes=available_minutes, date_str=date_str)
                ds = ctx["study_date"]
            sys_p, usr_p = cs.build_prompt_template("plan", ctx)
            resp = cs.call_openai_compat(cfg.get("ai") or {}, sys_p, usr_p, timeout=55, temperature=0.35)
            if not resp.get("ok"):
                return resp
            tasks = cs.parse_ai_plan_json(resp.get("text") or "", ds)
            with self._lock:
                doc = self._read_daily_plan_doc_unlocked()
                doc.setdefault("plans", {})[ds] = tasks
                doc.setdefault("day_sources", {})[ds] = "ai_api"
                doc["source"] = "ai_api"
                self._write_daily_plan_doc_unlocked(doc)
                mtime = self._get_daily_plan_mtime()
            return {"ok": True, "date": ds, "tasks": tasks, "model": resp.get("model", ""), "mtime": mtime}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def get_catalog_topics(self) -> Dict[str, Any]:
        try:
            cs = self._load_cloud_module()
            data = cs.load_effective_catalog(self.catalog_cache_path, self.bundled_catalog_path)
            return {"ok": True, "catalog": data, "sources": cs.RESOURCE_SOURCES}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def save_cloud_config(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        try:
            cs = self._load_cloud_module()
            cfg = cs.save_cloud_config(self.cloud_cfg_path, patch if isinstance(patch, dict) else {})
            return {"ok": True, "config": cfg}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def _collect_backup_files_unlocked(self) -> Dict[str, str]:
        files_map: Dict[str, str] = {}
        for name, fp in (
            ("ielts_memory.json", self.memory_path),
            ("tracker.csv", self.tracker_path),
            ("daily_plan.json", self.daily_plan_path),
        ):
            if os.path.exists(fp):
                with open(fp, "r", encoding="utf-8") as f:
                    files_map[name] = f.read()
        return files_map

    def cloud_backup_upload(self) -> Dict[str, Any]:
        try:
            cs = self._load_cloud_module()
            cfg = cs.load_cloud_config(self.cloud_cfg_path)
            bk = cfg.get("backup") or {}
            with self._lock:
                files_map = self._collect_backup_files_unlocked()
            prov = str(bk.get("provider") or "folder").lower()
            if prov == "folder":
                return cs.backup_to_local_folder(bk, files_map)
            res = cs.upload_encrypted_backup(bk, files_map)
            if res.get("ok") and res.get("gist_id") and not bk.get("gist_id"):
                cs.save_cloud_config(self.cloud_cfg_path, {"backup": {"gist_id": res["gist_id"]}})
            return res
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def cloud_backup_restore(self) -> Dict[str, Any]:
        try:
            cs = self._load_cloud_module()
            cfg = cs.load_cloud_config(self.cloud_cfg_path)
            bk = cfg.get("backup") or {}
            prov = str(bk.get("provider") or "folder").lower()
            if prov == "folder":
                res = cs.restore_from_local_folder(bk)
            else:
                res = cs.download_encrypted_backup(bk)
            if not res.get("ok"):
                return res
            files = (res.get("bundle") or {}).get("files") or {}
            if not isinstance(files, dict) or not files:
                return {"ok": False, "error": "备份内容为空"}
            with self._lock:
                # Snapshot local state before restoring
                self.create_backup_now()
                mapping = {
                    "ielts_memory.json": self.memory_path,
                    "tracker.csv": self.tracker_path,
                    "daily_plan.json": self.daily_plan_path,
                }
                restored = []
                for name, target in mapping.items():
                    if name in files and isinstance(files[name], str):
                        tmp = target + ".tmp"
                        with open(tmp, "w", encoding="utf-8") as f:
                            f.write(files[name])
                        os.replace(tmp, target)
                        restored.append(name)
            return {"ok": True, "restored": restored, "exported_at": (res.get("bundle") or {}).get("exported_at", "")}
        except Exception as exc:
            return {"ok": False, "error": f"恢复失败（请核对口令与路径/配置）：{exc}"}

    def maybe_sync_on_close(self) -> None:
        try:
            cs = self._load_cloud_module()
            cfg = cs.load_cloud_config(self.cloud_cfg_path)
            bk = cfg.get("backup") or {}
            if bk.get("enabled") and bk.get("sync_on_close") and bk.get("passcode"):
                self.cloud_backup_upload()
        except Exception:
            pass

    def monitor_push_now(self) -> Dict[str, Any]:
        try:
            cs = self._load_cloud_module()
            cfg = cs.load_cloud_config(self.cloud_cfg_path)
            with self._lock:
                state = self._read_state_unlocked()
                cutoff = self._get_cutoff_hour(state)
                study_date = current_study_date(cutoff_hour=cutoff).isoformat()
                doc = self._read_daily_plan_doc_unlocked()
            snap = cs.build_sanitized_monitor_snapshot(study_date, doc.get("plans") or {}, cutoff_hour=cutoff)
            return cs.push_monitor_snapshot(cfg.get("monitor") or {}, snap)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def export_monitor_viewer(self) -> Dict[str, Any]:
        try:
            cs = self._load_cloud_module()
            cfg = cs.load_cloud_config(self.cloud_cfg_path)
            repo = str((cfg.get("monitor") or {}).get("github_repo") or "")
            out_path = os.path.join(self.app_dir, "viewer.html")
            with open(out_path, "w", encoding="utf-8") as f:
                f.write(cs.build_viewer_html(repo))
            return {"ok": True, "path": out_path}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def webhook_test(self) -> Dict[str, Any]:
        try:
            cs = self._load_cloud_module()
            cfg = cs.load_cloud_config(self.cloud_cfg_path)
            return cs.send_webhook(cfg.get("webhook") or {}, "IELTS Focus Studio 通知测试", "Webhook 连接成功！")
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def update_catalog(self) -> Dict[str, Any]:
        try:
            cs = self._load_cloud_module()
            cfg = cs.load_cloud_config(self.cloud_cfg_path)
            url = str((cfg.get("catalog") or {}).get("url") or cs.DEFAULT_CATALOG_URL)
            res = cs.fetch_catalog(url, self.catalog_cache_path, timeout=6)
            if res.get("ok"):
                cs.save_cloud_config(self.cloud_cfg_path, {
                    "catalog": {
                        "url": url,
                        "last_checked": dt.datetime.now().isoformat(timespec="seconds"),
                        "cached_version": res.get("version", ""),
                    }
                })
                # Force reload plan_generator with fresh catalog cache
                self._plan_module = None
            return res
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def _load_import_module(self):
        if self._import_module is not None:
            return self._import_module
        spec = importlib.util.spec_from_file_location("score_importer_dyn", self.score_importer_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self._import_module = mod
        return mod

    def start_import_server(self) -> bool:
        try:
            if self._import_server is not None:
                return True
            si = self._load_import_module()
            def _on_recv(item: Dict[str, Any]):
                with self._lock:
                    self._pending_imports.append(item)
                    if len(self._pending_imports) > 20:
                        self._pending_imports = self._pending_imports[-20:]
            srv = si.LocalImportServer(_on_recv, self.import_token_path)
            ok = srv.start()
            if ok:
                self._import_server = srv
            return ok
        except Exception:
            return False

    def stop_import_server(self) -> None:
        if self._import_server is not None:
            try:
                self._import_server.stop()
            except Exception:
                pass
            self._import_server = None

    def get_import_bookmarklet(self) -> Dict[str, Any]:
        try:
            if self._import_server is None:
                self.start_import_server()
            if self._import_server is not None:
                return self._import_server.get_bookmarklet_info()
            return {"ok": False, "error": "本地接收端口启动失败（仍可使用「粘贴结果文字导入」）"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def parse_import_text(self, text: str) -> Dict[str, Any]:
        try:
            si = self._load_import_module()
            return si.parse_practice_result_text(str(text or ""))
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def get_pending_imports(self) -> Dict[str, Any]:
        with self._lock:
            return {"ok": True, "items": list(self._pending_imports)}

    def dismiss_pending_import(self, item_id: str) -> Dict[str, Any]:
        with self._lock:
            self._pending_imports = [x for x in self._pending_imports if str(x.get("id")) != str(item_id)]
            return {"ok": True, "count": len(self._pending_imports)}

    def commit_imported_score(self, item: Dict[str, Any]) -> Dict[str, Any]:
        try:
            if not isinstance(item, dict):
                return {"ok": False, "error": "无效的导入数据"}
            skill = str(item.get("skill") or "L").upper()
            scope = "full_mock" if str(item.get("score_scope")) == "full_mock" else "passage"
            total_q = max(1, min(40, _safe_int(item.get("total_questions"), 40) or 40))
            if total_q != 40:
                scope = "passage"
            payload: Dict[str, Any] = {
                "skill": skill,
                "duration_min": _safe_float(item.get("minutes"), None),
                "score_scope": scope,
                "total_questions": total_q,
                "note": str(item.get("note") or "刷题结果导入").strip(),
                "mode": "import",
            }
            correct = _safe_int(item.get("correct"), None)
            if correct is not None:
                if skill == "L":
                    payload["listening_correct"] = correct
                elif skill == "R":
                    payload["reading_correct"] = correct
            band = _safe_float(item.get("band"), None)
            if band is not None and skill in ("W", "S"):
                payload["band"] = band
            res = self.quick_log(payload)
            if res.get("ok") and item.get("id"):
                self.dismiss_pending_import(str(item["id"]))
            return res
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def get_app_info(self) -> Dict[str, Any]:
        return {
            "app_dir": self.app_dir,
            "data_mode": self.data_mode,
            "memory_path": self.memory_path,
            "tracker_path": self.tracker_path,
            "daily_plan_path": self.daily_plan_path,
            "backups_dir": self.backups_dir,
            "prob_model_path": self.prob_model_path,
            "html_path": self.html_path,
            "icon_path": self.icon_path,
            "vbs_path": self.vbs_path,
            "shortcut_path": self.shortcut_path,
            "shortcut_exists": os.path.exists(self.shortcut_path),
            "study_date": current_study_date(cutoff_hour=self._get_cutoff_hour()).isoformat(),
            "backups": self.list_backups(),
        }
