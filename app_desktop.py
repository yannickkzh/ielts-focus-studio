# -*- coding: utf-8 -*-
"""
Desktop Shell for IELTS Focus Studio (Public Edition v2.2.0).

Features:
- Dedicated public Windows Named Mutex (`Local\\IELTSFocusStudioPublicSingleton`)
  so it never conflicts with any personal customized build.
- Close confirmation dialog when focus timer is actively running.
- Full DPI-aware 380x76 borderless always-on-top mini floating pill support.
"""

from __future__ import annotations

import ctypes
import json
import os
import socket
import sys
import traceback

import webview

from app_backend import DesktopAPI, resolve_app_dir

APP_TITLE = "IELTS Focus Studio"
DEFAULT_WIDTH = 1280
DEFAULT_HEIGHT = 840
MUTEX_NAME = "Local\\IELTSFocusStudioPublicSingleton"
ERROR_ALREADY_EXISTS = 183


def log_error(app_dir: str, text: str) -> None:
    try:
        os.makedirs(app_dir, exist_ok=True)
        log_path = os.path.join(app_dir, "app.log")
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(text + "\n")
    except Exception:
        pass


def acquire_single_instance_mutex():
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
        last_err = kernel32.GetLastError()
        if not handle:
            return None, True
        if last_err == ERROR_ALREADY_EXISTS:
            try:
                user32 = ctypes.windll.user32
                hwnd = user32.FindWindowW(None, APP_TITLE)
                if hwnd:
                    user32.ShowWindow(hwnd, 9)
                    user32.SetForegroundWindow(hwnd)
            except Exception:
                pass
            return handle, False
        return handle, True
    except Exception:
        return None, True


def release_mutex(handle) -> None:
    if handle:
        try:
            ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            pass


def find_free_port(preferred: int = 42108) -> int:
    """Pick a dedicated local port (avoiding pywebview default 42001 collision with personal builds)."""
    for candidate in (preferred, 42109, 42110, 0):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind(("127.0.0.1", candidate))
            return int(sock.getsockname()[1])
        except OSError:
            continue
        finally:
            sock.close()
    return 0


def create_and_run():
    app_dir = resolve_app_dir()
    mutex_handle, is_primary = acquire_single_instance_mutex()
    if not is_primary:
        try:
            ctypes.windll.user32.MessageBoxW(
                0,
                "「IELTS Focus Studio」已在运行中，已为你切回原窗口。",
                APP_TITLE,
                0x40,
            )
        except Exception:
            pass
        release_mutex(mutex_handle)
        return

    try:
        api = DesktopAPI(app_dir=app_dir)
        api.start_import_server()
        html_path = api.html_path
        if not os.path.exists(html_path):
            raise FileNotFoundError(f"未找到前端 HTML 文件: {api.html_path}")

        init_state = api.load_state().get("state", {})
        init_settings = init_state.get("settings", {})
        init_on_top = bool(init_settings.get("always_on_top", False))
        init_theme = str(init_settings.get("theme", "light"))
        init_bg = "#0c0c0e" if init_theme == "dark" else "#ffffff"
        api._on_top = init_on_top

        window = webview.create_window(
            title=APP_TITLE,
            url=html_path,
            js_api=api,
            width=DEFAULT_WIDTH,
            height=DEFAULT_HEIGHT,
            min_size=(340, 68),
            resizable=True,
            on_top=init_on_top,
            background_color=init_bg,
            text_select=True,
        )
        api.attach_window(window)

        def on_closing():
            try:
                if api.is_timer_running():
                    MB_YESNO = 0x04
                    MB_ICONQUESTION = 0x20
                    MB_DEFBUTTON2 = 0x100
                    MB_TOPMOST = 0x40000
                    IDYES = 6
                    ans = ctypes.windll.user32.MessageBoxW(
                        0,
                        "正在专注中，确定退出并保存当前倒计时状态？\n（选“否”继续专注与褐噪音）",
                        APP_TITLE,
                        MB_YESNO | MB_ICONQUESTION | MB_DEFBUTTON2 | MB_TOPMOST,
                    )
                    if ans != IDYES:
                        return False
                    try:
                        snap = window.evaluate_js("window.__getActiveTimerSnapshot && window.__getActiveTimerSnapshot()")
                        if isinstance(snap, dict):
                            snap["running"] = False
                            api.save_active_timer(snap)
                    except Exception:
                        pass
            except Exception as exc:
                log_error(app_dir, f"[on_closing] {exc}")
            try:
                api.maybe_sync_on_close()
            except Exception as exc:
                log_error(app_dir, f"[sync_on_close] {exc}")
            try:
                api.stop_import_server()
            except Exception:
                pass
            return True

        window.events.closing += on_closing

        icon_arg = api.icon_path if os.path.exists(api.icon_path) else None
        http_port = find_free_port(42108)
        # Ensure pywebview uses our isolated port instead of DEFAULT_HTTP_PORT (42001)
        webview.settings["DEFAULT_HTTP_PORT"] = http_port
        try:
            webview.start(
                gui="edgechromium",
                debug=False,
                private_mode=False,
                http_port=http_port,
                icon=icon_arg,
            )
        except TypeError:
            webview.start(
                gui="edgechromium",
                debug=False,
                private_mode=False,
                http_port=http_port,
            )
    finally:
        release_mutex(mutex_handle)


if __name__ == "__main__":
    try:
        create_and_run()
    except Exception:
        app_dir = resolve_app_dir()
        err = traceback.format_exc()
        log_error(app_dir, err)
        try:
            ctypes.windll.user32.MessageBoxW(
                0,
                f"IELTS Focus Studio 启动失败：\n\n{err[-1200:]}\n\n详细日志: {os.path.join(app_dir, 'app.log')}",
                APP_TITLE,
                0x10,
            )
        except Exception:
            pass
        sys.exit(1)
