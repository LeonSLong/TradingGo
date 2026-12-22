# -*- coding: utf-8 -*-
"""屏幕显示：一块会原地刷新的面板。

设计原则：
    * 开窗口跑时，屏幕是一块固定面板（不滚动、不刷屏），一屏看全
    * 内容宁可折行也不截断——被切掉的那半句往往正是有用的那半句
    * 输出被重定向到文件时，自动退回逐行文本（不带颜色控制符）
    * 红涨绿跌（A 股习惯），信号行高亮
    * 出信号时响一声，不盯着屏幕也知道
"""
from __future__ import annotations

import shutil
import sys
import time
from dataclasses import dataclass
from datetime import datetime

from .quotes import SOURCE_NAMES
from .selfcheck import _pad, _width, _wrap

ENABLE_VT = 0x0004

RED = "31"
GREEN = "32"
YELLOW = "33"
GREY = "90"
BOLD = "1"
BOLD_RED = "1;31"
BOLD_GREEN = "1;32"

RECENT_KEEP = 6          # 最近信号留几条
MAX_WIDTH = 120          # 面板最宽多少格（太宽了眼睛要横着扫）


@dataclass
class Entry:
    """一条"最近信号"。存原件不存上色后的串：折行要按可见宽度算，带颜色会把宽度算错。"""

    stamp: str
    code: str
    text: str
    side: str = "买入"


def _enable_ansi() -> bool:
    try:
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(kernel32.SetConsoleMode(handle, mode.value | ENABLE_VT))
    except Exception:  # noqa: BLE001
        return False


def maximize_window(title: str = "LQmt") -> bool:
    """把命令行窗口拉到最大，顺便改个名字。

    双击图标进来时窗口往往是半屏的，面板一行行折得很乱；拉满就好了。
    在 Windows Terminal 里拿到的是后台窗口句柄，拉不动也无所谓，不影响使用。
    """
    try:
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        try:
            kernel32.SetConsoleTitleW(title)
        except Exception:  # noqa: BLE001
            pass
        hwnd = kernel32.GetConsoleWindow()
        if not hwnd:
            return False
        user32.ShowWindow(hwnd, 3)          # 3 = SW_MAXIMIZE
        return True
    except Exception:  # noqa: BLE001
        return False


def _beep() -> None:
    try:
        import winsound

        winsound.Beep(1000, 90)
        winsound.Beep(1300, 90)
    except Exception:  # noqa: BLE001
        try:
            sys.stdout.write("\a")
            sys.stdout.flush()
        except Exception:  # noqa: BLE001
            pass


class Dashboard:
    def __init__(self, codes: list[str], cfg) -> None:
        self.codes = codes
        self.cfg = cfg
        self.started = time.monotonic()
        self.cycle = 0
        self.recent: list[Entry] = []
        self.status: dict[str, str] = {}
        self.note = ""
        self.quotes = {}
        self.signals_total = 0
        self.last_update: datetime | None = None
        self.broker_ok = False
        self.broker_text = "未检查"
        self.sources_ok = 0
        self.sources_total = len(getattr(cfg, "sources", ()) or ())
        self.source_state: dict[str, str] = {}
        self.tty = sys.stdout.isatty()
        self.ansi = self.tty and _enable_ansi() and bool(getattr(cfg, "ui_color", True))
        self.sound = bool(getattr(cfg, "ui_sound", True))
        self._drawn_lines = 0

    # ---------------------------------------------------------------- 上色
    def c(self, text: str, code: str) -> str:
        if not self.ansi:
            return text
        return f"\x1b[{code}m{text}\x1b[0m"

    def padc(self, text: str, width: int, code: str) -> str:
        """先按显示宽度补齐，再上色。反过来的话空格会被算进颜色里，整列错位。"""
        return self.c(_pad(text, width), code)

    def pct_color(self, value: float) -> str:
        if value > 0:
            return RED
        if value < 0:
            return GREEN
        return GREY

    # ---------------------------------------------------------------- 记录
    def remember(self, code: str, text: str, side: str = "买入") -> None:
        self.status[code] = text
        self.signals_total += 1
        entry = Entry(datetime.now().strftime("%H:%M:%S"), code, text, side)
        self.recent.insert(0, entry)
        del self.recent[RECENT_KEEP:]
        if self.sound:
            _beep()

    def set_links(
        self, sources_ok: int, broker_ok: bool, broker_text: str,
        source_state: dict[str, str] | None = None,
    ) -> None:
        """更新连接状态。交易软件断线的那一刻响一声（只响一次）。"""
        was_ok = self.broker_ok
        self.sources_ok = sources_ok
        self.broker_ok = broker_ok
        self.broker_text = broker_text
        if source_state is not None:
            self.source_state = dict(source_state)
        if was_ok and not broker_ok and self.sound:
            _beep()

    # ---------------------------------------------------------------- 小工具
    def width(self) -> int:
        return max(64, min(shutil.get_terminal_size((80, 24)).columns, MAX_WIDTH))

    def _name_width(self) -> int:
        """名称列宽度跟着最长的那只走，宁宽不截。"""
        widest = 0
        for code in self.codes:
            quote = self.quotes.get(code)
            if quote and quote.name:
                widest = max(widest, _width(quote.name))
        return max(14, widest)

    def _source_cells(self) -> str:
        """页脚里的源状态：正常就报个数，不正常把谁不正常说清楚。"""
        total = self.sources_total or len(getattr(self.cfg, "sources", ()) or ())
        bad = [
            (name, self.source_state.get(name, "正常"))
            for name in (getattr(self.cfg, "sources", ()) or ())
            if self.source_state.get(name, "正常") not in ("", "正常")
        ]
        good = total - len(bad) if self.source_state else (self.sources_ok or total)
        head = self.c(f"源 {good}/{total} 正常", GREY if not bad else YELLOW)
        if not bad:
            return head
        pieces = []
        for name, state in bad:
            label = SOURCE_NAMES.get(name, name)
            code_color = GREY if state == "已暂停" else BOLD_RED
            pieces.append(self.c(f"{label}{state}", code_color))
        return head + self.c("  ", GREY) + "  ".join(pieces)

    # ---------------------------------------------------------------- 渲染
    def render(self, ledger, market_text: str, now: datetime | None = None) -> str:
        now = now or datetime.now()
        width = self.width()
        line = self.c("-" * width, GREY)
        heavy = self.c("=" * width, GREY)

        spent = time.monotonic() - self.started
        hours, rem = divmod(int(spent), 3600)
        minutes, seconds = divmod(rem, 60)

        out: list[str] = []
        out.append(heavy)
        out.append(
            f" LQmt  {now:%H:%M:%S}  {market_text}  "
            f"已运行 {hours:02d}:{minutes:02d}:{seconds:02d}  第 {self.cycle} 轮"
        )

        # 连接状态：行情 + 交易软件
        quotes_ok = self.sources_ok >= max(1, self.sources_total - 1)
        quotes_text = self.c(
            f"行情 {self.sources_ok}/{self.sources_total}",
            GREY if quotes_ok else BOLD_RED,
        )
        broker_text = self.c(
            f"交易 {'已连接' if self.broker_ok else '未连接'}",
            GREY if self.broker_ok else BOLD_RED,
        )
        mode_text = "真实下单" if getattr(self.cfg, "real_order", False) else "只出信号"
        out.append(f" {quotes_text}   {broker_text}   {self.broker_text}   模式 {mode_text}")

        if not quotes_ok:
            out.append(self.c(" ⚠ 行情源异常 —— 数据可能不准，已停止出信号", BOLD_RED))
        out.append(line)

        # 资金
        market_value = 0.0
        float_pnl = 0.0
        for code, pos in ledger.positions.items():
            quote = self.quotes.get(code)
            price = quote.price if quote and quote.price > 0 else pos["cost"]
            market_value += price * pos["qty"]
            float_pnl += (price - pos["cost"]) * pos["qty"]
        pnl = ledger.realized - ledger.fees
        pnl_text = self.c(f"{pnl:+,.2f}", RED if pnl > 0 else GREEN if pnl < 0 else GREY)
        out.append(
            f" 资金 {ledger.cash:,.2f}   持仓市值 {market_value:,.2f}   "
            f"今日盈亏 {pnl_text}   成交 {ledger.trades} 笔   信号 {self.signals_total} 条"
        )
        out.append(line)

        # 标的表
        name_w = self._name_width()
        head = (
            f" {_pad('代码', 8)}{_pad('名称', name_w)}{_pad('现价', 10)}"
            f"{_pad('涨跌%', 9)}状态"
        )
        out.append(self.c(head, GREY))
        prefix_len = 1 + 8 + name_w + 10 + 9

        for code in self.codes:
            quote = self.quotes.get(code)
            if quote is None or quote.price <= 0:
                status = self.status.get(code) or "还没取到价格"
                prefix = f" {_pad(code, 8)}{_pad('-', name_w)}{_pad('无数据', 10)}{_pad('-', 9)}"
                chunks = _wrap(status, max(16, width - prefix_len))
                out.append(prefix + chunks[0])
                for chunk in chunks[1:]:
                    out.append(" " * prefix_len + chunk)
                continue
            name = quote.name or "-"
            pct = quote.pct_change
            pct_cell = self.padc(f"{pct:+.2f}", 9, self.pct_color(pct))
            price_cell = self.padc(f"{quote.price:.3f}", 10, self.pct_color(pct))
            status = self.status.get(code) or ("源冲突，跳过" if quote.conflict else "观察中")
            prefix = f" {_pad(code, 8)}{_pad(name, name_w)}{price_cell}{pct_cell}"
            chunks = _wrap(status, max(16, width - prefix_len))
            out.append(prefix + chunks[0])
            for chunk in chunks[1:]:
                out.append(" " * prefix_len + chunk)
        out.append(line)

        # 持仓明细
        out.append(self.c(" 持仓明细", GREY))
        if not ledger.positions:
            out.append("   （空仓）")
        else:
            head2 = (
                f"   {_pad('代码', 8)}{_pad('名称', name_w)}{_pad('数量', 7)}"
                f"{_pad('成本', 10)}{_pad('现价', 10)}{_pad('浮动', 12)}"
            )
            out.append(self.c(head2, GREY))
            for code, pos in ledger.positions.items():
                quote = self.quotes.get(code)
                price = quote.price if quote and quote.price > 0 else pos["cost"]
                delta = (price - pos["cost"]) * pos["qty"]
                delta_cell = self.padc(
                    f"{delta:+,.2f}", 12, RED if delta > 0 else GREEN if delta < 0 else GREY
                )
                cost_text = f"{pos['cost']:.3f}"
                price_text = f"{price:.3f}"
                out.append(
                    f"   {_pad(code, 8)}{_pad(pos['name'], name_w)}"
                    f"{_pad(str(pos['qty']), 7)}{_pad(cost_text, 10)}"
                    f"{_pad(price_text, 10)}{delta_cell}"
                )
            total_text = self.c(
                f"{float_pnl:+,.2f}",
                RED if float_pnl > 0 else GREEN if float_pnl < 0 else GREY,
            )
            out.append(f"   合计浮动 {total_text}")
        out.append(line)

        # 最近信号
        if self.recent:
            out.append(self.c(f" 最近信号（最多留 {RECENT_KEEP} 条）", GREY))
            for entry in self.recent:
                color = BOLD_RED if entry.side == "买入" else BOLD_GREEN
                prefix = f"  {entry.stamp}  {entry.code}  "
                chunks = _wrap(entry.text, max(20, width - _width(prefix)))
                out.append(prefix + self.c(chunks[0], color))
                for chunk in chunks[1:]:
                    out.append(" " * _width(prefix) + self.c(chunk, color))
        else:
            out.append(self.c(" 最近信号    （还没触发过）", GREY))
        out.append(line)

        # 页脚
        if self.note:
            for chunk in _wrap(self.note, width - 2):
                out.append(self.c(" " + chunk, YELLOW))
        else:
            updated = self.last_update.strftime("%H:%M:%S") if self.last_update else "--:--:--"
            out.append(
                f" 数据更新 {updated}   {self._source_cells()}   按 Ctrl+C 停止"
            )
        out.append(heavy)
        return "\n".join(out)

    # ---------------------------------------------------------------- 落地
    def draw(self, ledger, market_text: str, now: datetime | None = None) -> None:
        now = now or datetime.now()
        if self.last_update is None:
            self.last_update = now
        text = self.render(ledger, market_text, now)
        if not self.ansi:
            print(text, flush=True)
            return

        lines = text.splitlines()
        if self._drawn_lines == 0:
            sys.stdout.write("\x1b[2J\x1b[H")
        else:
            sys.stdout.write("\x1b[H")
        for item in lines:
            sys.stdout.write(item + "\x1b[K\n")
        if len(lines) < self._drawn_lines:
            sys.stdout.write("\x1b[J")
        self._drawn_lines = len(lines)
        sys.stdout.flush()
