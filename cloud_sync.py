# -*- coding: utf-8 -*-
"""
IELTS Focus Studio — Optional Lightweight Online Extensions (v2.4.0)

100% offline-first: every feature degrades silently when offline or disabled.
Includes:
  1. Silent GitHub Releases update checker (zero blocking popups)
  2. Encrypted Backup / Multi-device Sync (PBKDF2-SHA256 + AES-256-GCM) via WebDAV or GitHub Private Gist
  3. Optional Partner / Study-Buddy Monitor encrypted checklist push (GitHub repo or WebDAV)
  4. Minimal Webhook notifier (Bark / ServerChan / DingTalk HMAC / Feishu / Telegram / Discord / Generic JSON)
  5. Static `catalog.json` content pack fetcher with local offline cache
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

APP_VERSION = "2.4.0"
GITHUB_REPO = "yannickkzh/ielts-focus-studio"
RELEASES_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
DEFAULT_CATALOG_URL = f"https://raw.githubusercontent.com/{GITHUB_REPO}/main/catalog.json"

PBKDF2_ITERS = 200_000
PHONE_RE = re.compile(r"(?<!\d)(?:0\d{2,3}[-\s]?\d{7,8}|1[3-9]\d{9})(?!\d)")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
WEEKDAY_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
SUBJECT_NAME = {"L": "听力", "R": "阅读", "W": "写作", "S": "口语", "V": "词汇", "T": "其他"}


def default_cloud_config() -> Dict[str, Any]:
    return {
        "check_updates": True,
        "backup": {
            "enabled": False,
            "provider": "webdav",   # "webdav" | "gist"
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
            "provider": "github",   # "github" | "webdav"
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
            "url": "",
            "secret": "",           # optional DingTalk SEC... or bearer token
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
