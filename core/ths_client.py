# -*- coding: utf-8 -*-
"""
双子星金融终端独立交易客户端驱动。

它做的事：在**后台**把单子填好、点按钮、读确认框、按需提交。
全程不发真实鼠标事件、不移动光标，只有"提交"那一下会短暂抢一下键盘焦点
（券商自己的确认框需要），其余时间你可以照常用电脑。

实测结论（2026-11-01）：
    * 主窗口类 Afx:...，标题「网上股票交易系统5.0」
    * 买入页 / 卖出页 共用同一套控件编号：
        证券代码 1032、价格 1033、数量 1034
        下单按钮 1006（买入时文字是「买入[B]」，卖出时是「卖出[S]」）
        重填 1007
    * 价格框不可手输：程序按「锁」菜单的设置自动填（默认不锁定＝跟随市价，
      买填卖一价、卖填买一价），这正是"现价交易"要的效果
    * 切页面：点左侧菜单树第 0 行＝买入，第 1 行＝卖出
    * 提交后必定弹确认框：股东账号 / 证券代码 / 价格 / 数量 → 是(Y) / 否(N)
"""
from __future__ import annotations

import ctypes
import re
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)

WM_CHAR = 0x0102
BM_CLICK = 0x00F5
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
VK_HOME = 0x24
MK_LBUTTON = 0x0001
TVM_GETITEMHEIGHT = 0x1100 + 28

MAIN_TITLE_KEY = "网上股票交易系统"

# 共用控件编号
ID_CODE = 1032
ID_PRICE = 1033
ID_QTY = 1034
ID_NAME = 1036          # 证券名称（注意：五档里也有同编号格子）
ID_TRADE_BTN = 1006     # 买入 / 卖出 是同一个按钮
ID_REFILL = 1007
ID_REFRESH = 32790
ID_CANCEL_ALL = 30001
ID_LOCK = 1201          # 价格框旁边那个自绘的「锁」按钮（点一下切换是否跟随市价）

# 资金面板（平时隐藏，但一直有值）
ID_CASH = 1016
ID_ASSET = 1015
ID_USER = 1753

EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

# 粘贴用：把字放进剪贴板，再给「代码/价格」框发一次 Ctrl+V（比逐字敲快得多）
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
EM_SETSEL = 0x00B1
VK_CONTROL = 0x11
VK_V = 0x56
KEYEVENTF_KEYUP = 0x0002
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class ClientNotRunning(RuntimeError):
    pass


def _text(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(1024)
    user32.GetWindowTextW(hwnd, buf, 1024)
    return buf.value.strip()


def _class(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _visible(hwnd: int) -> bool:
    return bool(user32.IsWindowVisible(hwnd))


def _find_main_window() -> int:
    found: list[int] = []

    @EnumProc
    def cb(hwnd, _):
        if _visible(hwnd) and MAIN_TITLE_KEY in _text(hwnd):
            found.append(hwnd)
        return True

    user32.EnumWindows(cb, 0)
    if not found:
        raise ClientNotRunning(
            "没找到正在运行的下单程序。\n"
            "请先把「双子星金融终端独立交易」打开并登录，再试一次。"
        )
    return found[0]


class THSClient:
    def __init__(self) -> None:
        self.hwnd = _find_main_window()
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(self.hwnd, ctypes.byref(pid))
        self.pid = pid.value

    # ---------------------------------------------------------------- 基础
    def _children(self) -> list[int]:
        items: list[int] = []

        @EnumProc
        def cb(hwnd, _):
            items.append(hwnd)
            return True

        user32.EnumChildWindows(self.hwnd, cb, 0)
        return items

    def find(self, cls: str, ctrl_id: int) -> int:
        """按 类名+编号 找控件，优先可见的（编号会重复）。"""
        fallback = 0
        for hwnd in self._children():
            if user32.GetDlgCtrlID(hwnd) != ctrl_id or _class(hwnd) != cls:
                continue
            if _visible(hwnd):
                return hwnd
            if not fallback:
                fallback = hwnd
        return fallback

    def texts_of(self, cls: str, ctrl_id: int) -> list[str]:
        out = []
        for hwnd in self._children():
            if user32.GetDlgCtrlID(hwnd) == ctrl_id and _class(hwnd) == cls:
                value = _text(hwnd)
                if value:
                    out.append(value)
        return out

    def money_of(self, ctrl_id: int, cls: str = "Static") -> str:
        for value in self.texts_of(cls, ctrl_id):
            try:
                float(value.replace(",", ""))
            except ValueError:
                continue
            return value
        return ""

    def code_name(self) -> str:
        for value in self.texts_of("Static", ID_NAME):
            if value and value not in ("-", "证券名称"):
                return value
        return ""

    def form_values(self) -> dict:
        """读表单里现在填了什么。

        输入框本身是自绘的，`GetWindowText` 永远返回空；但每个框旁边都有一块
        编号相同的 Static 当"影子"，显示的是同样的字。读影子等于读到框里的值。
        """
        out = {}
        for cid, label in ((ID_CODE, "代码"), (ID_PRICE, "价格"),
                           (ID_QTY, "数量"), (ID_NAME, "名称")):
            values = [v for v in self.texts_of("Static", cid) if v and v != "-"]
            out[label] = values[0] if values else ""
        return out

    def 价格框(self) -> str:
        return self.form_values().get("价格", "")

    def type_text(self, cls: str, ctrl_id: int, text: str, gap: float = 0.05) -> bool:
        """逐字符输入（程序的自绘输入框只认逐字）。"""
        hwnd = self.find(cls, ctrl_id)
        if not hwnd:
            return False
        for ch in text:
            user32.SendMessageW(hwnd, WM_CHAR, ord(ch), 0)
            time.sleep(gap)
        return True

    # ------------------------------------------------------- 一次填进去（快）
    def shadow(self, ctrl_id: int, cls: str = "Static") -> str:
        """读输入框旁边那块"影子"，等于读到框里的值。"""
        for value in self.texts_of(cls, ctrl_id):
            if value and value != "-":
                return value
        return ""

    def _set_clipboard(self, text: str) -> bool:
        try:
            if not user32.OpenClipboard(None):
                return False
            try:
                user32.EmptyClipboard()
                buf = ctypes.create_unicode_buffer(text)
                size = ctypes.sizeof(buf)
                handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, size)
                if not handle:
                    return False
                ptr = kernel32.GlobalLock(handle)
                ctypes.memmove(ptr, buf, size)
                kernel32.GlobalUnlock(handle)
                user32.SetClipboardData(CF_UNICODETEXT, handle)
                return True
            finally:
                user32.CloseClipboard()
        except Exception:
            return False

    def _ctrl_v(self) -> None:
        user32.keybd_event(VK_CONTROL, 0, 0, 0)
        user32.keybd_event(VK_V, 0, 0, 0)
        time.sleep(0.02)
        user32.keybd_event(VK_V, 0, KEYEVENTF_KEYUP, 0)
        user32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)

    def paste(self, cls: str, ctrl_id: int, text: str) -> bool:
        """全选 → 粘贴。先全选，框里原来的字（比如自动带的卖一价）会被整体替换，不会叠成两遍。"""
        hwnd = self.find(cls, ctrl_id)
        if not hwnd:
            return False
        user32.SendMessageW(hwnd, EM_SETSEL, 0, -1)
        if not self._set_clipboard(text):
            return False
        try:
            user32.SetForegroundWindow(self.hwnd)
            user32.SetFocus(hwnd)
        except Exception:
            pass
        time.sleep(0.06)
        self._ctrl_v()
        time.sleep(0.12)
        return True

    def write(self, cls: str, ctrl_id: int, text: str, gap: float = 0.02) -> bool:
        """把一段字填进去：先尝试一次粘贴，验不上再退回逐字敲。"""
        user32.SendMessageW(self.find(cls, ctrl_id) or 0, EM_SETSEL, 0, -1)
        if self.paste(cls, ctrl_id, text):
            got = self.shadow(ctrl_id).replace(",", "").strip()
            if got == text:
                return True
        return self.type_text(cls, ctrl_id, text, gap)

    def click(self, ctrl_id: int, cls: str = "Button") -> bool:
        hwnd = self.find(cls, ctrl_id)
        if not hwnd:
            return False
        user32.SendMessageW(hwnd, BM_CLICK, 0, 0)
        return True

    def post_click(self, ctrl_id: int, cls: str = "Button") -> bool:
        """点完立刻返回，不等对方处理完（下单按钮必须用它，否则会卡住）。"""
        hwnd = self.find(cls, ctrl_id)
        if not hwnd:
            return False
        user32.PostMessageW(hwnd, BM_CLICK, 0, 0)
        return True

    # ---------------------------------------------------------------- 状态
    def state(self) -> dict:
        user = self.text_of_user()
        cash = self.money_of(ID_CASH)
        asset = self.money_of(ID_ASSET)
        锁屏 = self.locked()
        return {
            "登录账号": user or "(未登录)",
            "可用金额": cash or "-",
            "总资产": asset or "-",
            "已登录": bool(user and user != "用户状态"),
            "已锁屏": "锁屏" if 锁屏 else "",
            "窗口句柄": self.hwnd,
            "进程号": self.pid,
        }

    def locked(self) -> str:
        """客户端是不是自己锁屏了。锁了返回提示原文，没锁返回空串。

        锁屏后所有操作都会被拒（表现为弹一个「提示」框），与其让程序在后面
        一堆不明所以的失败里打转，不如一开始就问清楚。
        """
        for dlg in self._dialogs():
            text = self._dialog_text(dlg)
            if "锁定" in text or "解锁" in text:
                return text
        return ""

    def text_of_user(self) -> str:
        for value in self.texts_of("Static", ID_USER):
            if value and value != "用户状态":
                return value
        return ""

    # ---------------------------------------------------------------- 切页面
    def switch_page(self, side: str) -> bool:
        """side: buy / sell —— 点左侧菜单树第 0 / 1 行。

        坑：这棵树会被滚动、节点也会被展开/收起，一旦滚过，"第 1 行"就不是卖出了
        （实测点了一串菜单之后切不到卖出页）。所以每次先按 VK_HOME 把光标送回第一项，
        保证行号和项目对得上。客户端是 32 位进程，我们 64 位读不了节点文字，
        只能靠这个办法定位，别改成按名字找。
        """
        trees = [h for h in self._children() if _class(h) == "SysTreeView32" and _visible(h)]
        if not trees:
            return False
        tree = trees[0]
        user32.SendMessageW(tree, WM_KEYDOWN, VK_HOME, 0)
        time.sleep(0.1)
        user32.SendMessageW(tree, WM_KEYUP, VK_HOME, 0)
        time.sleep(0.3)

        row = 0 if side == "buy" else 1
        height = user32.SendMessageW(tree, TVM_GETITEMHEIGHT, 0, 0) or 22
        x, y = 40, height * row + height // 2
        lparam = (y << 16) | x
        user32.SendMessageW(tree, WM_LBUTTONDOWN, MK_LBUTTON, lparam)
        time.sleep(0.08)
        user32.SendMessageW(tree, WM_LBUTTONUP, 0, lparam)
        time.sleep(0.6)
        return True

    def current_page(self) -> str:
        for value in self.texts_of("Static", 1478):
            if "卖出" in value:
                return "sell"
            if "买入" in value:
                return "buy"
        return "?"

    def clear_form(self) -> None:
        self.click(ID_REFILL)
        time.sleep(0.35)

    # ---------------------------------------------------------------- 下单
    def fill(self, code: str, qty: int) -> tuple[bool, str]:
        """填代码和数量。价格由程序按「锁」设置自动带（默认跟随市价）。"""
        self.clear_form()
        if not self.type_text("Edit", ID_CODE, code):
            return False, "找不到代码输入框"

        name = ""
        for _ in range(25):
            time.sleep(0.1)
            name = self.code_name()
            if name:
                break
        if not name:
            return False, f"程序没认出代码 {code}"

        self.type_text("Edit", ID_QTY, str(qty))
        time.sleep(0.4)
        # 逆回购这类品种没有"证券名称"，软件只显示一个 "?"，那不是错
        return True, (f"{code}（软件没给名称）" if name == "?" else name)

    def submit(self, timeout: float = 3.0) -> dict:
        """点下单按钮，等确认框，把确认框里的内容读出来（**还没提交**）。"""
        self.post_click(ID_TRADE_BTN)
        deadline = time.time() + timeout
        while time.time() < deadline:
            time.sleep(0.1)
            dlg = self._find_dialog()
            if dlg:
                return {"有确认框": True, "句柄": dlg, "内容": self._dialog_text(dlg)}
        return {"有确认框": False, "句柄": 0, "内容": ""}

    def answer(self, dlg: int, yes: bool) -> bool:
        target = "是" if yes else "否"

        @EnumProc
        def cb(h, _):
            if _class(h) == "Button" and _text(h).startswith(target):
                user32.SendMessageW(h, BM_CLICK, 0, 0)
                return False
            return True

        user32.EnumChildWindows(dlg, cb, 0)
        time.sleep(0.5)
        return True

    def close_dialogs(self, times: int = 4) -> None:
        for _ in range(times):
            dlg = self._find_dialog()
            if not dlg:
                return
            closed = False

            @EnumProc
            def cb(h, _):
                nonlocal closed
                if _class(h) == "Button" and _text(h) in ("确定", "否(&N)", "取消", "否"):
                    user32.SendMessageW(h, BM_CLICK, 0, 0)
                    closed = True
                    return False
                return True

            user32.EnumChildWindows(dlg, cb, 0)
            if not closed:
                user32.SendMessageW(dlg, 0x0010, 0, 0)  # WM_CLOSE
            time.sleep(0.4)

    # ---------------------------------------------------------------- 内部
    def _dialogs(self) -> list[int]:
        """当前进程所有可见的弹框（#32770）。"""
        found: list[int] = []

        @EnumProc
        def cb(hwnd, _):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == self.pid and _visible(hwnd) and _class(hwnd) == "#32770":
                found.append(hwnd)
            return True

        user32.EnumWindows(cb, 0)
        return found

    def _find_dialog(self) -> int:
        found = self._dialogs()
        return found[0] if found else 0

    def _dialog_text(self, dlg: int) -> str:
        out = []

        @EnumProc
        def cb(h, _):
            t = _text(h)
            if t:
                out.append(t)
            return True

        user32.EnumChildWindows(dlg, cb, 0)
        return "\n".join(out)

    # ---------------------------------------------------------------- 撤单兜底
    def cancel_all(self, timeout: float = 4.0) -> dict:
        """一键全撤：点「全撤」→ 有"确定要撤吗"就点「是」→ 把回执读回来。

        返回 {"点了": bool, "问了": str, "回执": str}：
            * 点了 —— 有没有找到并点到那个按钮
            * 问了 —— 弹出来的确认问句（没弹就是空）
            * 回执 —— 撤完的提示（"已撤销 3 笔"之类），没弹也是空

        注：这个按钮在客户端的工具栏上，跟「刷新」一样是全局的，不用先切页面。
        """
        点了 = self.post_click(ID_CANCEL_ALL)
        问了 = ""
        回执 = ""
        deadline = time.time() + timeout
        while time.time() < deadline:
            time.sleep(0.2)
            dlg = self._find_dialog()
            if not dlg:
                continue
            text = self._dialog_text(dlg)
            if not 问了:
                问了 = text
            if "是否" in text or "确定" in text:
                self.answer(dlg, yes=True)      # 撤单确认一律点「是」
                time.sleep(0.4)
                continue
            回执 = text
            break

        rest = self._find_dialog()
        if rest:
            extra = self._dialog_text(rest)
            if extra and extra != 回执:
                回执 = (回执 + "\n" + extra).strip()
        self.close_dialogs()
        return {"点了": bool(点了), "问了": 问了, "回执": 回执}
