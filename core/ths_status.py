# -*- coding: utf-8 -*-
"""双子星独立交易客户端状态读取。

只做三件事，全是"看"，不点任何按钮：
  · 检测客户端开没开、登录没登录
  · 读资金账户 / 股东账号 / 姓名
  · 读可用金额、股票市值、总资产、冻结

控件编号都写在这里了，客户端改版时只需要改这几个数字。
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import time
from ctypes import wintypes
from pathlib import Path

def _find_client_dir() -> Path:
    """优先用环境变量指定；否则在常见安装位置找客户端目录。"""
    explicit = os.environ.get("THS_CLIENT_DIR")
    if explicit:
        return Path(explicit)
    candidates = [Path(r"D:\双子星金融终端独立交易")]
    for drive in (Path("D:/"), Path("C:/")):
        try:
            candidates.extend(drive.glob("双子星金融终端独立交易*"))
        except OSError:
            pass
    for candidate in candidates:
        if (candidate / "xiadan.exe").is_file():
            return candidate
    return candidates[0]


CLIENT_DIR = _find_client_dir()
CLIENT_EXE = CLIENT_DIR / "xiadan.exe"
MAIN_TITLE = "网上股票交易系统5.0"

# 控件编号（取自实机探测 2026-11-17）
ID_CASH = 1016          # 可用金额
ID_MARKET_VALUE = 1014  # 股票市值
ID_TOTAL = 1015         # 总资产
ID_FROZEN = 1013        # 冻结金额
ID_ACCOUNT = 1711       # 资金账户（下拉框）
ID_BROKER = 1004        # 股东账号（下拉框）
ID_USER = 1463          # 登录姓名

user32 = ctypes.windll.user32
user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]

CB_GETCOUNT = 0x0146
CB_GETCURSEL = 0x0147
CB_GETLBTEXT = 0x0148
CB_GETLBTEXTLEN = 0x0149


# ------------------------------------------------------------------ 窗口


def _window_title(hwnd) -> str:
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _class_name(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(128)
    user32.GetClassNameW(hwnd, buf, 128)
    return buf.value


def find_windows(title_part: str = MAIN_TITLE) -> list[int]:
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        if user32.IsWindow(hwnd) and title_part in _window_title(hwnd):
            found.append(hwnd)
        return True

    user32.EnumWindows(cb, 0)
    return found


def descendants(hwnd, depth: int = 0, out: list | None = None) -> list[tuple]:
    """返回 [(hwnd, parent, class, id, text, visible), ...]"""
    if out is None:
        out = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def cb(child, _):
        out.append(
            (
                child,
                user32.GetParent(child),
                _class_name(child),
                user32.GetDlgCtrlID(child),
                _window_title(child),
                bool(user32.IsWindowVisible(child)),
            )
        )
        if depth < 8:
            descendants(child, depth + 1, out)
        return True

    user32.EnumChildWindows(hwnd, cb, 0)
    return out


def _combo_items(hwnd) -> list[str]:
    count = user32.SendMessageW(hwnd, CB_GETCOUNT, 0, 0)
    items = []
    for i in range(min(int(count or 0), 8)):
        length = user32.SendMessageW(hwnd, CB_GETLBTEXTLEN, i, 0)
        if length < 0:
            continue
        buf = ctypes.create_unicode_buffer(int(length) + 2)
        user32.SendMessageW(hwnd, CB_GETLBTEXT, i, ctypes.cast(buf, ctypes.c_void_p).value)
        items.append(buf.value)
    return items


def _number(text: str) -> float | None:
    try:
        return float(str(text).replace(",", "").strip())
    except Exception:
        return None


# ------------------------------------------------------------------ 对外


def is_running() -> bool:
    return bool(find_windows())


def focus() -> dict:
    """把双子星主窗口拉到最前面（最小化了就先还原）。

    Windows 默认不让后台程序抢前台，所以这里用两步兜底：
    先按一下 Alt 解锁前台权限，再不行就 AttachThreadInput 借用前台线程的输入队列。
    """
    kernel32 = ctypes.windll.kernel32
    wins = [h for h in find_windows(MAIN_TITLE) if user32.IsWindow(h)]
    if not wins:
        return {"ok": False, "running": False}

    hwnd = wins[0]
    SW_RESTORE, SW_SHOW, SW_MINIMIZE = 9, 5, 6
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    else:
        user32.ShowWindow(hwnd, SW_SHOW)

    user32.BringWindowToTop(hwnd)
    user32.SetForegroundWindow(hwnd)
    if user32.GetForegroundWindow() == hwnd:
        return {"ok": True, "running": True}

    # 兜底 1：假装按了一下 Alt，解锁前台权限
    VK_MENU, KEYEVENTF_KEYUP = 0x12, 0x0002
    try:
        user32.keybd_event(VK_MENU, 0, 0, 0)
        user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
        user32.SetForegroundWindow(hwnd)
    except Exception:
        pass
    if user32.GetForegroundWindow() == hwnd:
        return {"ok": True, "running": True}

    # 兜底 2：把自己的输入队列挂到前台线程上，再抢一次
    try:
        fg = user32.GetForegroundWindow()
        fg_thread = user32.GetWindowThreadProcessId(fg, None)
        my_thread = kernel32.GetCurrentThreadId()
        if fg_thread and fg_thread != my_thread:
            user32.AttachThreadInput(my_thread, fg_thread, True)
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            user32.SetFocus(hwnd)
            user32.AttachThreadInput(my_thread, fg_thread, False)
        else:
            user32.SetFocus(hwnd)
    except Exception:
        pass

    return {"ok": True, "running": True,
            "front": bool(user32.GetForegroundWindow() == hwnd)}


def launch() -> dict:
    """客户端没开就拉起来。已经在跑就什么都不做。"""
    if is_running():
        return {"launched": False, "reason": "已经在运行"}
    if not CLIENT_EXE.exists():
        return {"launched": False, "reason": f"找不到客户端：{CLIENT_EXE}"}
    try:
        subprocess.Popen([str(CLIENT_EXE)], cwd=str(CLIENT_DIR), close_fds=True)
    except Exception as exc:
        return {"launched": False, "reason": f"启动失败：{exc}"}
    return {"launched": True, "reason": "已拉起客户端"}


def snapshot() -> dict:
    """读一次当前状态。没开客户端就返回 running=False。"""
    result = {
        "running": False,
        "loggedIn": False,
        "locked": False,
        "user": "",
        "account": "",
        "brokerAccount": "",
        "cash": 0.0,
        "marketValue": 0.0,
        "total": 0.0,
        "frozen": 0.0,
        "positionPct": 0.0,
        "at": time.strftime("%H:%M:%S"),
    }

    windows = find_windows()
    if not windows:
        return result
    result["running"] = True

    for main in windows:
        nodes = descendants(main)
        if not nodes:
            continue

        # 1) 找“可用金额”这个标签所在的容器，再在同容器里按编号取值
        funds_parent = None
        for hwnd, parent, cls, cid, text, _vis in nodes:
            if text.strip() == "可用金额":
                funds_parent = parent
                break

        if funds_parent is not None:
            for hwnd, parent, cls, cid, text, _vis in nodes:
                if parent != funds_parent:
                    continue
                value = _number(text)
                if value is None:
                    continue
                if cid == ID_CASH:
                    result["cash"] = value
                elif cid == ID_MARKET_VALUE:
                    result["marketValue"] = value
                elif cid == ID_TOTAL:
                    result["total"] = value
                elif cid == ID_FROZEN:
                    result["frozen"] = value

        # 2) 账号 / 姓名
        for hwnd, parent, cls, cid, text, _vis in nodes:
            if cid == ID_USER and not result["user"] and text.strip():
                result["user"] = text.strip()
            if cls != "ComboBox":
                continue
            if cid == ID_ACCOUNT and not result["account"]:
                items = _combo_items(hwnd)
                if items:
                    result["account"] = items[0]
            elif cid == ID_BROKER and not result["brokerAccount"]:
                items = _combo_items(hwnd)
                if items:
                    result["brokerAccount"] = items[0]


        # 3) 锁屏 / 登录判断
        for hwnd, parent, cls, cid, text, vis in nodes:
            if "锁定" in text and vis:
                result["locked"] = True

        if result["cash"] or result["total"] or result["account"]:
            result["loggedIn"] = True
        if result["loggedIn"]:
            break

    if result["total"] > 0:
        result["positionPct"] = round(result["marketValue"] / result["total"] * 100, 1)
    return result


if __name__ == "__main__":
    import json

    print(json.dumps(snapshot(), ensure_ascii=False, indent=2))
