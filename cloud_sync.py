# -*- coding: utf-8 -*-
"""
IELTS Focus Studio — Optional Lightweight Online Extensions (v2.5.0)

100% offline-first: every feature degrades silently when offline or disabled.
Includes:
  1. Silent GitHub Releases update checker (zero blocking popups)
  2. Encrypted Backup / Multi-device Sync (PBKDF2-SHA256 + AES-256-GCM) via Local Cloud Sync Folder (Baidu/Quark/Aliyun/OneDrive), WebDAV, or GitHub Private Gist
  3. Optional Partner / Study-Buddy Monitor encrypted checklist push (GitHub repo or WebDAV)
  4. Minimal Webhook notifier (DingTalk HMAC / Feishu / ServerChan / Bark / Telegram / Discord / Generic JSON)
  5. Static `catalog.json` content pack fetcher with local offline cache + legal resource search links
  6. OpenAI-compatible AI Coach presets (DeepSeek / Doubao Ark / Kimi / Qwen / Custom) + zero-config web prompts
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

APP_VERSION = "2.5.0"
GITHUB_REPO = "yannickkzh/ielts-focus-studio"
RELEASES_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
DEFAULT_CATALOG_URL = f"https://raw.githubusercontent.com/{GITHUB_REPO}/main/catalog.json"

AI_PRESETS: Dict[str, Dict[str, Any]] = {
    "deepseek": {
        "id": "deepseek",
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "default_model": "deepseek-chat",
        "model_placeholder": "deepseek-chat",
        "key_url": "https://platform.deepseek.com/api_keys",
        "web_url": "https://chat.deepseek.com/",
        "guide": [
            "点击右侧「获取 Key」登录 DeepSeek 开放平台",
            "在 API keys 页面点「创建 API key」并复制",
            "粘贴到下方 API Key 框，点「测试并保存」即可（充 10 元可用很久）",
        ],
    },
    "doubao": {
        "id": "doubao",
        "name": "豆包（火山方舟）",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "default_model": "",
        "model_placeholder": "填模型 ID（如 doubao-seed-1-6-...）或接入点 ep-...",
        "key_url": "https://console.volcengine.com/ark/region:ark+cn-beijing/apiKey",
        "web_url": "https://www.doubao.com/chat/",
        "guide": [
            "点击右侧「获取 Key」登录火山方舟控制台（个人可免费开通试用额度）",
            "在「API Key 管理」新建并复制 API Key，粘贴到下方框里",
            "再点左侧「在线推理 → 创建推理接入点」（或「模型广场」查看模型 ID），把 ep-... 或完整模型 ID 填进「模型 ID」框，点「测试并保存」",
        ],
    },
    "kimi": {
        "id": "kimi",
        "name": "Kimi（月之暗面）",
        "base_url": "https://api.moonshot.cn/v1",
        "default_model": "moonshot-v1-8k",
        "model_placeholder": "moonshot-v1-8k",
        "key_url": "https://platform.moonshot.cn/console/api-keys",
        "web_url": "https://kimi.moonshot.cn/",
        "guide": [
            "点击右侧「获取 Key」登录 Moonshot 开放平台",
            "在 API Key 管理里新建并复制 Key",
            "粘贴后点「测试并保存」，默认使用 moonshot-v1-8k",
        ],
    },
    "qwen": {
        "id": "qwen",
        "name": "通义千问（百炼）",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "default_model": "qwen-plus",
        "model_placeholder": "qwen-plus",
        "key_url": "https://bailian.console.aliyun.com/",
        "web_url": "https://tongyi.aliyun.com/qianwen/",
        "guide": [
            "点击右侧「获取 Key」打开阿里云百炼控制台",
            "右上角头像或左侧「API-KEY」新建并复制 Key",
            "粘贴后点「测试并保存」，默认使用 qwen-plus",
        ],
    },
    "custom": {
        "id": "custom",
        "name": "自定义兼容接口",
        "base_url": "",
        "default_model": "",
        "model_placeholder": "模型名称（如 gpt-4o-mini / glm-4-flash）",
        "key_url": "",
        "web_url": "https://www.doubao.com/chat/",
        "guide": [
            "适用于任何兼容 OpenAI `/v1/chat/completions` 的平台（如硅基流动、智谱、中转站、本地 Ollama）",
            "填入接口地址 Base URL、API Key 与模型名称",
            "点击「测试并保存」确认连通",
        ],
    },
}

RESOURCE_SOURCES: List[Dict[str, str]] = [
    {"id": "bilibili", "name": "B站精听/解析", "url": "https://search.bilibili.com/all?keyword=雅思+{q}"},
    {"id": "zhihu", "name": "知乎解析", "url": "https://www.zhihu.com/search?type=content&q=雅思+{q}"},
    {"id": "xhs", "name": "小红书笔记", "url": "https://www.xiaohongshu.com/search_result?keyword=雅思+{q}"},
    {"id": "liz", "name": "IELTS Liz", "url": "https://www.google.com/search?q=site:ieltsliz.com+{q}"},
    {"id": "simon", "name": "IELTS Simon", "url": "https://www.google.com/search?q=site:ielts-simon.com+{q}"},
    {"id": "official", "name": "雅思官方样例", "url": "https://ielts.org/take-a-test/preparation-resources/sample-test-questions"},
]

PBKDF2_ITERS = 200_000
PHONE_RE = re.compile(r"(?<!\d)(?:0\d{2,3}[-\s]?\d{7,8}|1[3-9]\d{9})(?!\d)")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
WEEKDAY_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
SUBJECT_NAME = {"L": "听力", "R": "阅读", "W": "写作", "S": "口语", "V": "词汇", "T": "其他"}


def default_cloud_config() -> Dict[str, Any]:
    return {
        "check_updates": True,
        "ai": {
            "enabled": False,
            "provider": "deepseek",   # deepseek | doubao | kimi | qwen | custom
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-chat",
            "api_key": "",
        },
        "backup": {
            "enabled": False,
            "provider": "folder",     # "folder" | "webdav" | "gist"
            "local_folder": "",
            "passcode": "",
            "sync_on_close": False,
            "webdav_url": "",
            "webdav_user": "",
            "webdav_password": "",
            "github_token": "",
            "gist_id": "",
        },
        "monitor": {
            "enabled": False,
            "provider": "github",     # "github" | "webdav"
            "auto_push": True,
            "passcode": "",
            "github_repo": "",
            "github_token": "",
            "remote_path": "status.enc.json",
            "webdav_url": "",
            "webdav_user": "",
            "webdav_password": "",
        },
        "webhook": {
            "enabled": False,
            "platform": "dingtalk",   # dingtalk | feishu | serverchan | bark | telegram | discord | custom
            "url": "",
            "secret": "",             # optional DingTalk SEC... or bearer token / TG chat_id
            "notify_session_done": True,
            "notify_must_clear": True,
            "notify_session_start": False,
        },
        "catalog": {
            "url": DEFAULT_CATALOG_URL,
            "last_checked": "",
            "cached_version": "",
        },
    }


def _merge_dict(base: Dict[str, Any], patch: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(base)
    for k, v in (patch or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge_dict(out[k], v)
        else:
            out[k] = v
    return out


def load_cloud_config(config_path: str) -> Dict[str, Any]:
    cfg = default_cloud_config()
    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                cfg = _merge_dict(cfg, saved)
        except Exception:
            pass
    return cfg


def save_cloud_config(config_path: str, patch: Dict[str, Any]) -> Dict[str, Any]:
    cfg = _merge_dict(load_cloud_config(config_path), patch)
    tmp = config_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, config_path)
    return cfg


def _parse_semver(tag: str) -> Tuple[int, ...]:
    nums = re.findall(r"\d+", str(tag or ""))
    return tuple(int(n) for n in nums[:3]) if nums else (0,)


def _http_req(
    url: str,
    method: str = "GET",
    data: Optional[bytes] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 8,
) -> Tuple[int, bytes]:
    hdrs = {"User-Agent": f"IELTSFocusStudio/{APP_VERSION}"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return int(resp.status), resp.read()


# ------------------------------------------------------------------
# 1. Silent Update Checker (GitHub Releases API)
# ------------------------------------------------------------------
def check_latest_release(current_version: str = APP_VERSION, timeout: int = 3) -> Dict[str, Any]:
    try:
        _, raw = _http_req(RELEASES_API, headers={"Accept": "application/vnd.github+json"}, timeout=timeout)
        info = json.loads(raw.decode("utf-8"))
        tag = str(info.get("tag_name") or "").strip()
        html_url = str(info.get("html_url") or f"https://github.com/{GITHUB_REPO}/releases")
        has_update = bool(tag) and (_parse_semver(tag) > _parse_semver(current_version))
        return {
            "ok": True,
            "current_version": current_version,
            "latest_tag": tag,
            "has_update": has_update,
            "release_url": html_url,
            "published_at": str(info.get("published_at") or ""),
        }
    except Exception:
        # Silent fail when offline or rate-limited
        return {
            "ok": False,
            "current_version": current_version,
            "has_update": False,
        }


# ------------------------------------------------------------------
# Crypto helpers (PBKDF2-SHA256 + AES-256-GCM, Web Crypto compatible)
# ------------------------------------------------------------------
def _require_crypto():
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    return hashes, AESGCM, PBKDF2HMAC


def encrypt_json_envelope(payload: Dict[str, Any], passcode: str) -> Dict[str, Any]:
    if not passcode or len(passcode.strip()) < 4:
        raise ValueError("加密口令至少需要 4 个字符")
    hashes, AESGCM, PBKDF2HMAC = _require_crypto()
    salt = os.urandom(16)
    iv = os.urandom(12)
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=PBKDF2_ITERS)
    key = kdf.derive(passcode.encode("utf-8"))
    pt = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ct = AESGCM(key).encrypt(iv, pt, None)
    return {
        "v": 1,
        "alg": "PBKDF2-SHA256/AES-256-GCM",
        "iter": PBKDF2_ITERS,
        "salt": base64.b64encode(salt).decode("ascii"),
        "iv": base64.b64encode(iv).decode("ascii"),
        "ct": base64.b64encode(ct).decode("ascii"),
    }


def decrypt_json_envelope(env: Dict[str, Any], passcode: str) -> Dict[str, Any]:
    hashes, AESGCM, PBKDF2HMAC = _require_crypto()
    salt = base64.b64decode(env["salt"])
    iv = base64.b64decode(env["iv"])
    ct = base64.b64decode(env["ct"])
    iters = int(env.get("iter") or PBKDF2_ITERS)
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=iters)
    key = kdf.derive(passcode.encode("utf-8"))
    pt = AESGCM(key).decrypt(iv, ct, None)
    return json.loads(pt.decode("utf-8"))


# ------------------------------------------------------------------
# 2. Encrypted Backup / Multi-device Sync (WebDAV or GitHub Gist)
# ------------------------------------------------------------------
def _basic_auth(user: str, password: str) -> Dict[str, str]:
    if not user and not password:
        return {}
    token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
    return {"Authorization": f"Basic {token}"}


def _webdav_put(url: str, user: str, password: str, body: bytes) -> None:
    hdrs = {"Content-Type": "application/json; charset=utf-8"}
    hdrs.update(_basic_auth(user, password))
    _http_req(url, method="PUT", data=body, headers=hdrs, timeout=12)


def _webdav_get(url: str, user: str, password: str) -> bytes:
    _, raw = _http_req(url, method="GET", headers=_basic_auth(user, password), timeout=12)
    return raw


def upload_encrypted_backup(backup_cfg: Dict[str, Any], files_map: Dict[str, str]) -> Dict[str, Any]:
    passcode = str(backup_cfg.get("passcode") or "").strip()
    provider = str(backup_cfg.get("provider") or "webdav").lower()
    bundle = {
        "app": "ielts-focus-studio",
        "version": APP_VERSION,
        "exported_at": dt.datetime.now().isoformat(timespec="seconds"),
        "files": files_map,
    }
    env = encrypt_json_envelope(bundle, passcode)
    raw_bytes = json.dumps(env, ensure_ascii=False, indent=2).encode("utf-8")

    if provider == "webdav":
        url = str(backup_cfg.get("webdav_url") or "").strip()
        if not url:
            return {"ok": False, "error": "请先填写 WebDAV 备份文件 URL"}
        if not url.lower().endswith(".json"):
            url = url.rstrip("/") + "/ielts_focus_backup.enc.json"
        _webdav_put(url, str(backup_cfg.get("webdav_user") or ""), str(backup_cfg.get("webdav_password") or ""), raw_bytes)
        return {"ok": True, "provider": "webdav", "bytes": len(raw_bytes), "url": url}

    if provider == "gist":
        token = str(backup_cfg.get("github_token") or "").strip()
        gist_id = str(backup_cfg.get("gist_id") or "").strip()
        if not token:
            return {"ok": False, "error": "请先填写 GitHub Personal Access Token（需 gist 权限）"}
        payload = json.dumps({
            "description": "IELTS Focus Studio encrypted backup",
            "public": False,
            "files": {"ielts_focus_backup.enc.json": {"content": raw_bytes.decode("utf-8")}},
        }, ensure_ascii=False).encode("utf-8")
        hdrs = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json; charset=utf-8",
        }
        if gist_id:
            _, resp = _http_req(f"https://api.github.com/gists/{gist_id}", method="PATCH", data=payload, headers=hdrs, timeout=12)
        else:
            _, resp = _http_req("https://api.github.com/gists", method="POST", data=payload, headers=hdrs, timeout=12)
        info = json.loads(resp.decode("utf-8"))
        return {"ok": True, "provider": "gist", "gist_id": str(info.get("id") or gist_id), "bytes": len(raw_bytes)}

    return {"ok": False, "error": f"不支持的备份方式: {provider}"}


def download_encrypted_backup(backup_cfg: Dict[str, Any]) -> Dict[str, Any]:
    passcode = str(backup_cfg.get("passcode") or "").strip()
    provider = str(backup_cfg.get("provider") or "webdav").lower()
    if not passcode:
        return {"ok": False, "error": "请先填写解密口令"}

    if provider == "webdav":
        url = str(backup_cfg.get("webdav_url") or "").strip()
        if not url:
            return {"ok": False, "error": "请先填写 WebDAV 备份文件 URL"}
        if not url.lower().endswith(".json"):
            url = url.rstrip("/") + "/ielts_focus_backup.enc.json"
        raw = _webdav_get(url, str(backup_cfg.get("webdav_user") or ""), str(backup_cfg.get("webdav_password") or ""))
        env = json.loads(raw.decode("utf-8"))
    elif provider == "gist":
        token = str(backup_cfg.get("github_token") or "").strip()
        gist_id = str(backup_cfg.get("gist_id") or "").strip()
        if not token or not gist_id:
            return {"ok": False, "error": "请先填写 GitHub Token 与 Gist ID"}
        hdrs = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
        _, raw = _http_req(f"https://api.github.com/gists/{gist_id}", headers=hdrs, timeout=12)
        info = json.loads(raw.decode("utf-8"))
        fobj = (info.get("files") or {}).get("ielts_focus_backup.enc.json") or {}
        content = fobj.get("content") or ""
        if not content and fobj.get("raw_url"):
            _, raw_c = _http_req(fobj["raw_url"], headers=hdrs, timeout=12)
            content = raw_c.decode("utf-8")
        env = json.loads(content)
    else:
        return {"ok": False, "error": f"不支持的备份方式: {provider}"}

    bundle = decrypt_json_envelope(env, passcode)
    return {"ok": True, "bundle": bundle}


# ------------------------------------------------------------------
# 3. Optional Partner / Study-Buddy Monitor Push (sanitized + encrypted)
# ------------------------------------------------------------------
def _sanitize(s: Any) -> str:
    txt = str(s or "").strip()
    txt = PHONE_RE.sub("[已隐藏号码]", txt)
    txt = EMAIL_RE.sub("[已隐藏邮箱]", txt)
    return txt[:200]


def build_sanitized_monitor_snapshot(study_date_str: str, plans_map: Dict[str, Any], cutoff_hour: int = 4) -> Dict[str, Any]:
    today = dt.date.fromisoformat(study_date_str)
    days: Dict[str, Any] = {}
    for offset in (-2, -1, 0, 1):
        ds = (today + dt.timedelta(days=offset)).isoformat()
        raw_tasks = plans_map.get(ds) or []
        if not raw_tasks and offset != 0:
            continue
        d = dt.date.fromisoformat(ds)
        clean_tasks: List[Dict[str, Any]] = []
        for idx, t in enumerate(raw_tasks):
            if not isinstance(t, dict):
                continue
            subj = str(t.get("subject") or t.get("skill") or "L").upper()
            if subj not in SUBJECT_NAME:
                subj = "T"
            slot = str(t.get("slot") or "").strip()
            if slot not in ("上午", "下午", "晚间"):
                slot = "待安排"
            prio = "boost" if str(t.get("priority") or "must").lower() == "boost" else "must"
            mins = max(5, min(240, int(round(float(t.get("minutes") or 30)))))
            clean_tasks.append({
                "id": str(t.get("id") or f"t-{idx+1}"),
                "slot": slot,
                "priority": prio,
                "subject": subj,
                "subject_name": SUBJECT_NAME[subj],
                "title": _sanitize(t.get("title")),
                "criteria": _sanitize(t.get("criteria")),
                "minutes": mins,
                "done": bool(t.get("done", False)),
            })
        total = len(clean_tasks)
        done_cnt = sum(1 for t in clean_tasks if t["done"])
        must = [t for t in clean_tasks if t["priority"] == "must"]
        boost = [t for t in clean_tasks if t["priority"] == "boost"]
        t_min = sum(t["minutes"] for t in clean_tasks)
        d_min = sum(t["minutes"] for t in clean_tasks if t["done"])
        days[ds] = {
            "date": ds,
            "label": f"{d.month}/{d.day}",
            "weekday": WEEKDAY_CN[d.weekday()],
            "summary": {
                "total": total,
                "done": done_cnt,
                "must_total": len(must),
                "must_done": sum(1 for t in must if t["done"]),
                "boost_total": len(boost),
                "boost_done": sum(1 for t in boost if t["done"]),
                "total_minutes": t_min,
                "done_minutes": d_min,
                "pct": round(d_min / t_min * 100) if t_min > 0 else 0,
            },
            "tasks": clean_tasks,
        }
    return {
        "v": 1,
        "study_date": study_date_str,
        "cutoff_hour": cutoff_hour,
        "synced_at": dt.datetime.now().isoformat(timespec="seconds"),
        "days": days,
    }


def push_monitor_snapshot(monitor_cfg: Dict[str, Any], snapshot: Dict[str, Any]) -> Dict[str, Any]:
    passcode = str(monitor_cfg.get("passcode") or "").strip()
    provider = str(monitor_cfg.get("provider") or "github").lower()
    env = encrypt_json_envelope(snapshot, passcode)
    raw_bytes = json.dumps(env, ensure_ascii=False, indent=2).encode("utf-8")

    if provider == "webdav":
        url = str(monitor_cfg.get("webdav_url") or "").strip()
        if not url:
            return {"ok": False, "error": "请填写监督看板 WebDAV URL"}
        if not url.lower().endswith(".json"):
            url = url.rstrip("/") + "/status.enc.json"
        _webdav_put(url, str(monitor_cfg.get("webdav_user") or ""), str(monitor_cfg.get("webdav_password") or ""), raw_bytes)
        return {"ok": True, "provider": "webdav", "bytes": len(raw_bytes)}

    if provider == "github":
        repo = str(monitor_cfg.get("github_repo") or "").strip().strip("/")
        token = str(monitor_cfg.get("github_token") or "").strip()
        rpath = str(monitor_cfg.get("remote_path") or "status.enc.json").strip().lstrip("/")
        if not repo or not token:
            return {"ok": False, "error": "请填写监督看板 GitHub 仓库（owner/repo）与 Token"}
        hdrs = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json; charset=utf-8",
        }
        api_url = f"https://api.github.com/repos/{repo}/contents/{rpath}"
        sha = ""
        try:
            _, cur = _http_req(api_url, headers=hdrs, timeout=8)
            sha = str(json.loads(cur.decode("utf-8")).get("sha") or "")
        except Exception:
            pass
        body: Dict[str, Any] = {
            "message": "chore: sync encrypted daily status",
            "content": base64.b64encode(raw_bytes).decode("ascii"),
        }
        if sha:
            body["sha"] = sha
        _http_req(api_url, method="PUT", data=json.dumps(body).encode("utf-8"), headers=hdrs, timeout=12)
        return {"ok": True, "provider": "github", "repo": repo, "bytes": len(raw_bytes)}

    return {"ok": False, "error": f"不支持的推送方式: {provider}"}


def build_viewer_html(github_repo: str = "") -> str:
    raw_api = f"https://api.github.com/repos/{github_repo.strip('/')}/contents/status.enc.json" if github_repo.strip() else ""
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>今日学习监督</title>
<style>
  body {{ font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; background:#F6F6F7; color:#111; margin:0; padding:18px; }}
  .wrap {{ max-width:520px; margin:0 auto; }}
  .card {{ background:#fff; border:1px solid #E8E8EC; border-radius:16px; padding:16px; margin-bottom:12px; }}
  input, button {{ width:100%; height:40px; border-radius:10px; font-size:14px; box-sizing:border-box; margin-top:8px; }}
  input {{ border:1px solid #D8D8DC; padding:0 12px; }}
  button {{ background:#111; color:#fff; border:none; font-weight:600; cursor:pointer; }}
  .item {{ display:flex; gap:10px; padding:10px; border:1px solid #ECECF0; border-radius:10px; margin-bottom:8px; }}
  .item.done {{ opacity:.55; text-decoration:line-through; }}
</style>
</head>
<body>
<div class="wrap" id="lock">
  <div class="card">
    <h2 style="margin:0 0 6px;">今日学习监督</h2>
    <div style="font-size:13px;color:#666;">端到端 AES-256-GCM 加密 · 输入口令查看</div>
    <input id="pw" type="password" placeholder="输入访问口令" />
    <button onclick="unlock()">解锁查看</button>
    <div id="err" style="color:#DC2626;font-size:12px;margin-top:8px;"></div>
  </div>
</div>
<div class="wrap" id="main" style="display:none;">
  <div class="card"><h2 id="hd" style="margin:0;"></h2><div id="sub" style="font-size:13px;color:#666;margin-top:4px;"></div></div>
  <div class="card" id="list"></div>
</div>
<script>
const RAW_API = {json.dumps(raw_api)};
const b64 = s => Uint8Array.from(atob(s), c => c.charCodeAt(0));
async function decrypt(env, pw) {{
  const k0 = await crypto.subtle.importKey("raw", new TextEncoder().encode(pw), "PBKDF2", false, ["deriveKey"]);
  const k = await crypto.subtle.deriveKey({{name:"PBKDF2", salt:b64(env.salt), iterations:env.iter||200000, hash:"SHA-256"}}, k0, {{name:"AES-GCM", length:256}}, false, ["decrypt"]);
  return JSON.parse(new TextDecoder().decode(await crypto.subtle.decrypt({{name:"AES-GCM", iv:b64(env.iv)}}, k, b64(env.ct))));
}}
async function loadEnv() {{
  if (RAW_API) {{ try {{ const r = await fetch(RAW_API + "?t=" + Date.now(), {{headers:{{Accept:"application/vnd.github.raw"}}}}); if (r.ok) return await r.json(); }} catch (e) {{}} }}
  return await (await fetch("./status.enc.json?t=" + Date.now())).json();
}}
async function unlock(code) {{
  const pw = code || document.getElementById("pw").value.trim();
  try {{
    const data = await decrypt(await loadEnv(), pw);
    localStorage.setItem("ielts_buddy_pw", pw);
    const d = data.days[data.study_date];
    document.getElementById("lock").style.display = "none";
    document.getElementById("main").style.display = "block";
    document.getElementById("hd").textContent = `${{d.date}} ${{d.weekday}} · ${{d.summary.done}}/${{d.summary.total}} (${{d.summary.pct}}%)`;
    document.getElementById("sub").textContent = `保底 ${{d.summary.must_done}}/${{d.summary.must_total}} · 同步于 ${{data.synced_at}}`;
    document.getElementById("list").innerHTML = d.tasks.map(t => `<div class="item ${{t.done?'done':''}}"><div>${{t.done?'✅':'⬜'}}</div><div><b>${{t.title}}</b><div style="font-size:12px;color:#666;">${{t.slot}} · ${{t.priority==='must'?'保底':'冲刺'}} · ${{t.minutes}}m</div></div></div>`).join("");
  }} catch (e) {{ document.getElementById("err").textContent = "口令错误或网络不可用"; }}
}}
const m = location.hash.match(/[#&]k=([^&]+)/);
const saved = m ? decodeURIComponent(m[1]) : localStorage.getItem("ielts_buddy_pw");
if (saved) unlock(saved);
</script>
</body>
</html>
"""


# ------------------------------------------------------------------
# 4. Minimal Multi-Platform Webhook Notifier
# ------------------------------------------------------------------
def _sign_dingtalk(url: str, secret: str) -> str:
    if not secret:
        return url
    ts = str(round(time.time() * 1000))
    mac = hmac.new(secret.encode("utf-8"), f"{ts}\n{secret}".encode("utf-8"), hashlib.sha256).digest()
    sign = urllib.parse.quote_plus(base64.b64encode(mac))
    return f"{url}{'&' if '?' in url else '?'}timestamp={ts}&sign={sign}"


def send_webhook(webhook_cfg: Dict[str, Any], title: str, body: str) -> Dict[str, Any]:
    url = str(webhook_cfg.get("url") or "").strip()
    secret = str(webhook_cfg.get("secret") or "").strip()
    if not url:
        return {"ok": False, "error": "未配置 Webhook URL"}

    low = url.lower()
    headers = {"Content-Type": "application/json; charset=utf-8"}
    try:
        if "oapi.dingtalk.com" in low:
            final_url = _sign_dingtalk(url, secret)
            payload = json.dumps({"msgtype": "markdown", "markdown": {"title": title, "text": f"### {title}\n\n{body}"}}, ensure_ascii=False).encode("utf-8")
        elif "open.feishu.cn" in low or "open.larksuite.com" in low:
            final_url = url
            payload = json.dumps({"msg_type": "text", "content": {"text": f"{title}\n{body}"}}, ensure_ascii=False).encode("utf-8")
        elif "sctapi.ftqq.com" in low:
            final_url = url
            data_qs = urllib.parse.urlencode({"title": title, "desp": body}).encode("utf-8")
            headers = {"Content-Type": "application/x-www-form-urlencoded"}
            payload = data_qs
        elif "api.day.app" in low or "/push" in low and "bark" in low:
            final_url = url
            payload = json.dumps({"title": title, "body": body}, ensure_ascii=False).encode("utf-8")
        elif "discord.com/api/webhooks" in low:
            final_url = url
            payload = json.dumps({"content": f"**{title}**\n{body}"}, ensure_ascii=False).encode("utf-8")
        elif "api.telegram.org" in low:
            final_url = url
            payload = json.dumps({"chat_id": secret, "text": f"{title}\n{body}"}, ensure_ascii=False).encode("utf-8")
        else:
            final_url = url
            payload = json.dumps({"title": title, "body": body, "text": f"{title}\n{body}"}, ensure_ascii=False).encode("utf-8")

        if secret and "oapi.dingtalk.com" not in low and "api.telegram.org" not in low:
            headers["Authorization"] = f"Bearer {secret}"
        _http_req(final_url, method="POST", data=payload, headers=headers, timeout=6)
        return {"ok": True}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


# ------------------------------------------------------------------
# 5. Static Content Pack (`catalog.json`) Offline-First Cache
# ------------------------------------------------------------------
def fetch_catalog(url: str, cache_path: str, timeout: int = 6) -> Dict[str, Any]:
    target = str(url or DEFAULT_CATALOG_URL).strip()
    try:
        _, raw = _http_req(target, timeout=timeout)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict) or "version" not in data:
            return {"ok": False, "error": "内容包格式无效"}
        tmp = cache_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, cache_path)
        return {
            "ok": True,
            "version": str(data.get("version") or ""),
            "cambridge_max_book": int(data.get("cambridge_max_book") or 19),
            "speaking_count": len(data.get("speaking_p1_topics") or []) + len(data.get("speaking_p2_topics") or []),
            "updated_at": str(data.get("updated_at") or ""),
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


# ------------------------------------------------------------------
# 6. Local Cloud Sync Folder Backup (Baidu / Quark / Aliyun / OneDrive)
# ------------------------------------------------------------------
def backup_to_local_folder(backup_cfg: Dict[str, Any], files_map: Dict[str, str]) -> Dict[str, Any]:
    folder = str(backup_cfg.get("local_folder") or "").strip()
    passcode = str(backup_cfg.get("passcode") or "").strip()
    if not folder:
        return {"ok": False, "error": "请先选择网盘同步文件夹（如百度网盘/夸克/阿里云盘同步目录）"}
    if not os.path.isdir(folder):
        return {"ok": False, "error": f"文件夹不存在或无访问权限：{folder}"}
    bundle = {
        "app": "ielts-focus-studio",
        "version": APP_VERSION,
        "exported_at": dt.datetime.now().isoformat(timespec="seconds"),
        "files": files_map,
    }
    env = encrypt_json_envelope(bundle, passcode)
    raw_bytes = json.dumps(env, ensure_ascii=False, indent=2).encode("utf-8")
    today_tag = dt.date.today().isoformat()
    latest_path = os.path.join(folder, "ielts_focus_backup_latest.enc.json")
    dated_path = os.path.join(folder, f"ielts_focus_backup_{today_tag}.enc.json")
    for p in (latest_path, dated_path):
        tmp = p + ".tmp"
        with open(tmp, "wb") as f:
            f.write(raw_bytes)
        os.replace(tmp, p)
    return {
        "ok": True,
        "provider": "folder",
        "path": latest_path,
        "dated_path": dated_path,
        "bytes": len(raw_bytes),
    }


def restore_from_local_folder(backup_cfg: Dict[str, Any]) -> Dict[str, Any]:
    folder = str(backup_cfg.get("local_folder") or "").strip()
    passcode = str(backup_cfg.get("passcode") or "").strip()
    if not folder or not os.path.isdir(folder):
        return {"ok": False, "error": "请先选择有效的网盘同步文件夹"}
    if not passcode:
        return {"ok": False, "error": "请填写解密口令"}

    latest_path = os.path.join(folder, "ielts_focus_backup_latest.enc.json")
    target = latest_path if os.path.exists(latest_path) else ""
    if not target:
        cands = sorted(
            [
                os.path.join(folder, fn)
                for fn in os.listdir(folder)
                if fn.startswith("ielts_focus_backup_") and fn.endswith(".enc.json")
            ],
            reverse=True,
        )
        if cands:
            target = cands[0]
    if not target:
        return {"ok": False, "error": "该文件夹内未找到 ielts_focus_backup_*.enc.json 备份文件"}

    with open(target, "r", encoding="utf-8") as f:
        env = json.load(f)
    bundle = decrypt_json_envelope(env, passcode)
    return {"ok": True, "bundle": bundle, "source_file": os.path.basename(target)}


# ------------------------------------------------------------------
# 7. OpenAI-Compatible AI Coach (DeepSeek / Doubao / Kimi / Qwen)
# ------------------------------------------------------------------
def _resolve_ai_endpoint(ai_cfg: Dict[str, Any]) -> Tuple[str, str, str]:
    prov = str(ai_cfg.get("provider") or "deepseek").strip().lower()
    preset = AI_PRESETS.get(prov) or AI_PRESETS["custom"]
    base_url = str(ai_cfg.get("base_url") or preset.get("base_url") or "").strip().rstrip("/")
    model = str(ai_cfg.get("model") or preset.get("default_model") or "").strip()
    api_key = str(ai_cfg.get("api_key") or "").strip()
    return base_url, model, api_key


def _human_http_error(code: int, detail: str, provider: str) -> str:
    if code == 401:
        return "API Key 无效或已过期，请核对是否完整复制（不要带多余空格）"
    if code == 402:
        return "账户余额或免费额度不足，请到平台控制台查看余额"
    if code == 404:
        if provider == "doubao":
            return "未找到该模型/接入点：请核对「模型 ID」是否填对了火山方舟的模型 ID 或 ep-... 推理接入点"
        return f"接口地址或模型名称不存在（404）：{detail[:120]}"
    if code == 429:
        return "请求过于频繁或触发限流，请稍后再试"
    return f"接口返回异常（HTTP {code}）：{detail[:160]}"


def call_openai_compat(
    ai_cfg: Dict[str, Any],
    system_prompt: str,
    user_prompt: str,
    timeout: int = 40,
    temperature: float = 0.4,
) -> Dict[str, Any]:
    prov = str(ai_cfg.get("provider") or "deepseek").strip().lower()
    base_url, model, api_key = _resolve_ai_endpoint(ai_cfg)
    if not base_url:
        return {"ok": False, "error": "请先填写接口地址（Base URL）"}
    if not api_key:
        return {"ok": False, "error": "请先填写 API Key（或使用上方「免配置·复制去网页版」）"}
    if not model:
        hint = "（豆包请填模型 ID 或 ep-... 推理接入点）" if prov == "doubao" else ""
        return {"ok": False, "error": f"请先填写模型名称{hint}"}

    endpoint = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"
    body = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": temperature,
    }, ensure_ascii=False).encode("utf-8")
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Authorization": f"Bearer {api_key}",
    }
    try:
        _, raw = _http_req(endpoint, method="POST", data=body, headers=headers, timeout=timeout)
        resp = json.loads(raw.decode("utf-8"))
        choices = resp.get("choices") or []
        content = ""
        if choices and isinstance(choices[0], dict):
            msg = choices[0].get("message") or {}
            content = str(msg.get("content") or "").strip()
        if not content:
            return {"ok": False, "error": "AI 返回内容为空，请重试"}
        return {"ok": True, "text": content, "model": str(resp.get("model") or model)}
    except urllib.error.HTTPError as he:
        detail = ""
        try:
            detail = he.read().decode("utf-8", errors="ignore")
        except Exception:
            pass
        return {"ok": False, "error": _human_http_error(int(he.code), detail, prov)}
    except Exception as exc:
        return {"ok": False, "error": f"连接失败（请检查网络/代理或接口地址）：{exc}"}


def test_ai_connection(ai_cfg: Dict[str, Any]) -> Dict[str, Any]:
    res = call_openai_compat(
        ai_cfg,
        system_prompt="You are a concise health-check assistant.",
        user_prompt="请只回复：连接成功",
        timeout=15,
        temperature=0.0,
    )
    if res.get("ok"):
        return {"ok": True, "model": res.get("model", ""), "reply": res.get("text", "")[:40]}
    return res


def build_prompt_template(kind: str, ctx: Dict[str, Any]) -> Tuple[str, str]:
    """Return (system_prompt, user_prompt) suitable for both API calls and one-click Web paste."""
    kind = str(kind or "plan").lower()
    target = ctx.get("target_overall", 6.5)
    min_band = ctx.get("min_band", 0)
    exam_type = "培训类(G类)" if ctx.get("exam_type") == "general" else "学术类(A类)"
    baseline = ctx.get("baseline") or {}
    base_str = f"听{baseline.get('L', 5.5)} / 读{baseline.get('R', 5.5)} / 写{baseline.get('W', 5.0)} / 口{baseline.get('S', 5.0)}"
    exam_date = ctx.get("exam_date") or "未设置"
    study_date = ctx.get("study_date") or dt.date.today().isoformat()
    avail_min = int(ctx.get("available_minutes") or 180)
    top_err = str(ctx.get("top_error_tag") or "").strip() or "暂无"
    user_text = str(ctx.get("user_text") or "").strip()
    min_note = f"（单科不低于 {min_band}）" if float(min_band or 0) > 0 else ""

    if kind == "plan":
        sys_p = (
            "你是温和但严格、擅长带 ADHD 考生备考雅思的 1 对 1 私人教练。"
            "任务必须具体、可执行、低启动阻力，分为保底(must)和冲刺(boost)两档。"
            "当用户要求 JSON 时，只输出纯 JSON 数组，不要多余解释。"
        )
        usr_p = (
            f"请帮我规划 {study_date} 这一天的雅思作战清单：\n"
            f"- 考试类型：{exam_type}，目标总分：{target}{min_note}，考试日期：{exam_date}\n"
            f"- 当前基线：{base_str}\n"
            f"- 今日可用净时长：约 {avail_min} 分钟\n"
            f"- 近期头号错因：{top_err}\n"
            + (f"- 补充要求：{user_text}\n" if user_text else "")
            + "\n请输出 4~6 条任务，严格使用 JSON 数组格式，每条包含字段：\n"
            '[{"slot":"上午|下午|晚间","priority":"must|boost","subject":"L|R|W|S|V|T",'
            '"title":"具体动作（≤28字）","criteria":"完成验收标准（≤26字）","minutes":30}]'
        )
        return sys_p, usr_p

    if kind == "writing":
        sys_p = (
            "你是严格务实的雅思写作考官（零吹捧），专注帮考生稳步提分。"
            "按官方四维(TR/CC/LR/GRA)打分，逐句揪出真实语法/搭配硬伤，"
            "然后给出「最小改动、考场可复现」的高一档改写版本，用清晰中文输出。"
        )
        usr_p = (
            f"我的目标是雅思 {exam_type} 总分 {target}{min_note}（当前写作基线约 {baseline.get('W', 5.0)}）。\n"
            f"请批改下面这段作文/句子：\n\n{user_text or '（请把你的雅思作文粘贴到这里）'}"
        )
        return sys_p, usr_p

    if kind == "speaking":
        sys_p = (
            "你是雅思口语考官与流利度教练，擅长给考生写「自然好背、绝不假大空」的口语素材卡。"
            "每条示例句保持英文在上、中文对照在下，避免生僻大词，重点给容易直接套用的短语和 Part 3 追问。"
        )
        usr_p = (
            f"我的目标是雅思总分 {target}{min_note}（当前口语基线约 {baseline.get('S', 5.0)}）。\n"
            f"请围绕下面这个口语话题，生成 1 分钟~2 分钟好背的回答骨架 + 5 个高频连接短语 + 3 个常见 Part 3 追问：\n\n"
            f"{user_text or '（请输入一个口语话题，如：一个你喜欢的安静场所）'}"
        )
        return sys_p, usr_p

    return (
        "你是专注雅思备考的实用教练，回答简洁直接、分点清晰。",
        user_text or f"我目前基线 {base_str}，目标 {target}{min_note}，请给我 3 条最立刻见效的提分建议。",
    )


def parse_ai_plan_json(text: str, date_str: str) -> List[Dict[str, Any]]:
    raw = str(text or "").strip()
    if not raw:
        return []
    m = re.search(r"\[[\s\S]*\]", raw)
    if not m:
        raise ValueError("AI 未返回可识别的任务 JSON 数组，请重试或换个模型")
    data = json.loads(m.group(0))
    if not isinstance(data, list) or not data:
        raise ValueError("AI 返回的任务列表为空")

    tasks: List[Dict[str, Any]] = []
    valid_slots = {"上午", "下午", "晚间"}
    valid_subj = {"L", "R", "W", "S", "V", "T"}
    for idx, item in enumerate(data[:10]):
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        slot = str(item.get("slot") or "上午").strip()
        if slot not in valid_slots:
            slot = ("上午", "下午", "晚间")[min(2, idx // 2)]
        prio = "boost" if str(item.get("priority") or "must").strip().lower() == "boost" else "must"
        subj = str(item.get("subject") or "L").strip().upper()
        if subj not in valid_subj:
            subj = "T"
        try:
            mins = max(5, min(180, int(round(float(item.get("minutes") or 30)))))
        except Exception:
            mins = 30
        tasks.append({
            "id": f"ai-{date_str.replace('-', '')}-{idx + 1}",
            "slot": slot,
            "priority": prio,
            "subject": subj,
            "title": title[:60],
            "criteria": str(item.get("criteria") or "完成并记录用时与错因").strip()[:60],
            "minutes": mins,
            "done": False,
        })
    if not tasks:
        raise ValueError("未能解析出有效任务条目")
    return tasks


def load_effective_catalog(cache_path: str, bundled_path: str) -> Dict[str, Any]:
    for p in (cache_path, bundled_path):
        if p and os.path.exists(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    data["_source"] = "cache" if p == cache_path else "bundled"
                    return data
            except Exception:
                continue
    return {"version": "内置", "cambridge_max_book": 20, "_source": "empty"}
