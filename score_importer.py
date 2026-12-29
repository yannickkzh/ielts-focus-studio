# -*- coding: utf-8 -*-
"""
IELTS Focus Studio — Local Practice Score Importer & Bookmarklet Bridge (v2.5.1)

Privacy & compliance design:
- NEVER collects credentials, cookies, or scrapes third-party servers.
- Pure local text parser for copied result-page text (e.g. 九分学长, 新东方, 雅思哥, etc.).
- Optional localhost-only (`127.0.0.1`) receiver for a user-triggered browser bookmarklet.
- Imported results ALWAYS land in a pending confirmation queue before saving to `ielts_memory.json`.
"""

from __future__ import annotations

import datetime as dt
import http.server
import json
import os
import re
import secrets
import socketserver
import threading
import time
import urllib.parse
from typing import Any, Callable, Dict, List, Optional, Tuple

DEFAULT_IMPORT_PORT = 42188

_CAMBRIDGE_RE = re.compile(
    r"(?:剑雅?|Cambridge|C)\s*(\d{1,2})\s*(?:Test|T)\s*(\d)(?:\s*(?:Passage|Part|Section|P|S)\s*(\d))?",
    re.I,
)
_PASSAGE_RE = re.compile(r"(?:Passage|Part|Section|第\s*[一二三四1234]\s*[篇部分])\s*([一二三四1234])?", re.I)
_CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4}


def _to_int(val: str) -> Optional[int]:
    if not val:
        return None
    if val in _CN_NUM:
        return _CN_NUM[val]
    try:
        return int(val)
    except Exception:
        return None


def _extract_minutes(text: str) -> Optional[int]:
    # "1小时15分" / "1h 12m"
    m = re.search(r"(\d{1,2})\s*(?:小时|h(?:our)?s?)\s*(\d{1,2})?\s*(?:分钟?|m(?:in)?s?)?", text, re.I)
    if m and (m.group(2) is not None or "小时" in m.group(0) or "h" in m.group(0).lower()):
        mins = int(m.group(1)) * 60 + (int(m.group(2)) if m.group(2) else 0)
        if 1 <= mins <= 240:
            return mins
    # "用时 52分18秒" / "耗时 18分钟" / "时长 45 min"
    m = re.search(r"(?:用时|耗时|时长|time|duration)[^\d]{0,8}(\d{1,3})\s*(?:分钟|分|min(?:ute)?s?|m(?![a-z]))(?:\s*(\d{1,2})\s*秒)?", text, re.I)
    if m:
        mins = int(m.group(1)) + (1 if (m.group(2) and int(m.group(2)) >= 30) else 0)
        if 1 <= mins <= 240:
            return mins
    # "用时 52:18" or standalone "00:52:18"
    m = re.search(r"(?:用时|耗时|时长|time)[^\d]{0,8}(?:(\d{1,2}):)?(\d{1,2}):(\d{2})", text, re.I)
    if m:
        hrs = int(m.group(1)) if m.group(1) else 0
        mins = hrs * 60 + int(m.group(2)) + (1 if int(m.group(3)) >= 30 else 0)
        if 1 <= mins <= 240:
            return mins
    # Generic "52分钟" / "18min"
    m = re.search(r"\b(\d{1,3})\s*(?:分钟|min(?:ute)?s?)\b", text, re.I)
    if m:
        mins = int(m.group(1))
        if 1 <= mins <= 240:
            return mins
    return None


def _extract_skill(text: str) -> str:
    low = text.lower()
    if re.search(r"听力|listening|\bsection\s*[1-4]\b", low):
        if re.search(r"阅读|reading|\bpassage\s*[1-3]\b", low):
            # Pick whichever appears earlier
            il = re.search(r"听力|listening", low).start()
            ir = re.search(r"阅读|reading", low).start()
            return "L" if il < ir else "R"
        return "L"
    if re.search(r"阅读|reading|\bpassage\s*[1-3]\b", low):
        return "R"
    if re.search(r"写作|writing|\btask\s*[12]\b", low):
        return "W"
    if re.search(r"口语|speaking", low):
        return "S"
    # Shorthand "L 24/40" / "R 11/13"
    if re.search(r"(?<![a-z])l\s*\d+\s*/\s*\d+", low):
        return "L"
    if re.search(r"(?<![a-z])r\s*\d+\s*/\s*\d+", low):
        return "R"
    return "R" if re.search(r"/\s*(?:13|14|26|27)\b", low) else "L"


def _extract_score_pair(text: str, skill: str, part_hint: Optional[int]) -> Tuple[Optional[int], int]:
    # 1) Explicit "答对 11 题 / 共 13 题" or "正确 26 共 40"
    m = re.search(r"(?:答对|做对|正确(?:题数)?)\s*[:：]?\s*(\d{1,2})\s*(?:题)?\s*[/／,，、]?\s*(?:共|总计|总题数|/|／)?\s*(\d{1,2})?", text)
    if m:
        c = int(m.group(1))
        t = int(m.group(2)) if m.group(2) else None
        if t and 1 <= t <= 40 and 0 <= c <= t:
            return c, t
        if c <= 40 and not t:
            default_t = 40
            if part_hint is not None:
                default_t = 10 if skill == "L" else (14 if part_hint == 3 else 13)
            return min(c, default_t), default_t

    # 2) Fraction "26/40", "11 / 13" with valid IELTS denominators
    for fm in re.finditer(r"(?<!\d)(\d{1,2})\s*/\s*(\d{1,2})(?!\d)", text):
        c, t = int(fm.group(1)), int(fm.group(2))
        if t in (40, 20, 14, 13, 10, 26, 27, 30) and 0 <= c <= t:
            return c, t

    # 3) Any reasonable fraction "x/y"
    for fm in re.finditer(r"(?<!\d)(\d{1,2})\s*/\s*(\d{1,2})(?!\d)", text):
        c, t = int(fm.group(1)), int(fm.group(2))
        if 5 <= t <= 40 and 0 <= c <= t:
            return c, t

    # 4) Percentage + no fraction (rare fallback): leave correct None
    return None, 40


def _extract_source_label(text: str, page_url: str = "") -> str:
    parts: List[str] = []
    if "jiufen" in page_url.lower() or "九分学长" in text:
        parts.append("九分学长")
    elif "ieltsbro" in page_url.lower() or "雅思哥" in text:
        parts.append("雅思哥")
    elif "koolearn" in page_url.lower() or "新东方" in text:
        parts.append("新东方")

    cm = _CAMBRIDGE_RE.search(text)
    if cm:
        tag = f"C{cm.group(1)} T{cm.group(2)}"
        if cm.group(3):
            tag += f" P{cm.group(3)}"
        parts.append(tag)
    return " · ".join(parts) if parts else "刷题结果导入"


def parse_practice_result_text(text: str, page_title: str = "", page_url: str = "") -> Dict[str, Any]:
    """Parse pasted or bookmarklet-captured result page text into an editable preview dict."""
    combined = "\n".join(x for x in (page_title.strip(), text.strip()) if x).strip()
    if not combined:
        return {"ok": False, "error": "内容为空，请先粘贴刷题结果页文字"}

    # Detect part/passage hint first
    part_hint: Optional[int] = None
    cm = _CAMBRIDGE_RE.search(combined)
    if cm and cm.group(3):
        part_hint = _to_int(cm.group(3))
    else:
        pm = _PASSAGE_RE.search(combined)
        if pm and pm.group(1):
            part_hint = _to_int(pm.group(1))

    skill = _extract_skill(combined)
    correct, total_q = _extract_score_pair(combined, skill, part_hint)
    minutes = _extract_minutes(combined)
    scope = "full_mock" if (total_q >= 36 or re.search(r"全套|完整|模考|full\s*test", combined, re.I)) and total_q == 40 else "passage"
    if total_q != 40:
        scope = "passage"
    if minutes is None:
        minutes = (40 if skill == "L" else 60) if scope == "full_mock" else 18

    note = _extract_source_label(combined, page_url)
    # Try extracting explicit band score for W/S
    band_val: Optional[float] = None
    bm = re.search(r"(?:总分|得分|预估分|band|score)[^\d]{0,6}([3-9](?:\.[05])?)", combined, re.I)
    if bm and skill in ("W", "S"):
        try:
            bv = float(bm.group(1))
            if 3.0 <= bv <= 9.0:
                band_val = bv
        except Exception:
            pass

    return {
        "ok": True,
        "skill": skill,
        "score_scope": scope,
        "correct": correct,
        "total_questions": total_q,
        "band": band_val,
        "minutes": minutes,
        "note": note,
        "raw_preview": combined[:240],
        "captured_at": dt.datetime.now().isoformat(timespec="seconds"),
    }


def build_bookmarklet_code(port: int, token: str) -> str:
    """
    Build a safe one-click browser bookmarklet:
    - Reads ONLY visible page title/text snippet from the current tab (never cookies/passwords).
    - Sends to localhost `127.0.0.1:<port>/import?t=<token>`.
    - Falls back to copying result text to clipboard if localhost request is blocked or app is closed.
    """
    js = (
        f"(()=>{{const p='http://127.0.0.1:{port}/import?t={token}';"
        "const d={title:document.title||'',url:location.href||'',text:(document.body?document.body.innerText:'').slice(0,3000)};"
        "const fb=()=>{const t=document.createElement('textarea');t.value=(d.title+'\\n'+d.text);document.body.appendChild(t);t.select();try{document.execCommand('copy');}catch(e){}t.remove();alert('未连上雅思专注台（可能被浏览器拦截或未启动），已自动复制结果文字！切回软件点「粘贴导入」即可。');};"
        "fetch(p,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(d)})"
        ".then(r=>r.ok?alert('✅ 已发送到雅思专注台，切回软件确认入库即可！'):fb())"
        ".catch(fb);})();"
    )
    return "javascript:" + js


class LocalImportServer:
    """Lightweight localhost-only HTTP receiver for bookmarklet imports."""

    def __init__(self, on_receive: Callable[[Dict[str, Any]], None], token_path: str, preferred_port: int = DEFAULT_IMPORT_PORT):
        self.on_receive = on_receive
        self.token_path = token_path
        self.token = self._load_or_create_token()
        self.port = 0
        self._server: Optional[socketserver.TCPServer] = None
        self._thread: Optional[threading.Thread] = None
        self.preferred_port = preferred_port

    def _load_or_create_token(self) -> str:
        try:
            if os.path.exists(self.token_path):
                with open(self.token_path, "r", encoding="utf-8") as f:
                    tok = f.read().strip()
                if len(tok) >= 16:
                    return tok
        except Exception:
            pass
        tok = secrets.token_hex(12)
        try:
            os.makedirs(os.path.dirname(self.token_path), exist_ok=True)
            with open(self.token_path, "w", encoding="utf-8") as f:
                f.write(tok)
        except Exception:
            pass
        return tok

    def start(self) -> bool:
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def _cors(self):
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Access-Control-Allow-Private-Network", "true")

            def do_OPTIONS(self):
                self.send_response(204)
                self._cors()
                self.end_headers()

            def do_GET(self):
                if self.path.startswith("/ping"):
                    self.send_response(200)
                    self._cors()
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(b'{"ok":true,"app":"ielts-focus-studio"}')
                    return
                self.send_response(404)
                self._cors()
                self.end_headers()

            def do_POST(self):
                parsed_url = urllib.parse.urlparse(self.path)
                if parsed_url.path != "/import":
                    self.send_response(404)
                    self._cors()
                    self.end_headers()
                    return
                qs = urllib.parse.parse_qs(parsed_url.query)
                got_tok = (qs.get("t") or [""])[0]
                if not secrets.compare_digest(got_tok, outer.token):
                    self.send_response(403)
                    self._cors()
                    self.end_headers()
                    self.wfile.write(b'{"ok":false,"error":"invalid token"}')
                    return
                try:
                    length = min(65536, int(self.headers.get("Content-Length") or "0"))
                    raw = self.rfile.read(length)
                    payload = json.loads(raw.decode("utf-8", errors="ignore"))
                    parsed = parse_practice_result_text(
                        str(payload.get("text") or ""),
                        str(payload.get("title") or ""),
                        str(payload.get("url") or ""),
                    )
                    if not parsed.get("ok"):
                        self.send_response(400)
                        self._cors()
                        self.end_headers()
                        self.wfile.write(json.dumps(parsed, ensure_ascii=False).encode("utf-8"))
                        return
                    parsed["id"] = f"imp-{int(time.time() * 1000)}"
                    outer.on_receive(parsed)
                    self.send_response(200)
                    self._cors()
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(json.dumps({"ok": True, "id": parsed["id"]}, ensure_ascii=False).encode("utf-8"))
                except Exception as exc:
                    self.send_response(500)
                    self._cors()
                    self.end_headers()
                    self.wfile.write(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False).encode("utf-8"))

        for cand in (self.preferred_port, self.preferred_port + 1, self.preferred_port + 2):
            try:
                srv = http.server.ThreadingHTTPServer(("127.0.0.1", cand), Handler)
                self._server = srv
                self.port = cand
                self._thread = threading.Thread(target=srv.serve_forever, daemon=True)
                self._thread.start()
                return True
            except OSError:
                continue
        return False

    def stop(self) -> None:
        if self._server:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None

    def get_bookmarklet_info(self) -> Dict[str, Any]:
        return {
            "ok": bool(self.port),
            "port": self.port,
            "code": build_bookmarklet_code(self.port or self.preferred_port, self.token),
        }
