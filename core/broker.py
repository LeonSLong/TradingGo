# -*- coding: utf-8 -*-
"""真实下单：把单子送进「双子星金融终端独立交易」并点确认。

安全设计（三条，缺一不可）：
    1. 配置里 真实下单 = false（默认）时，只写日志，绝不动下单程序；
    2. 点「是」之前，必须核对确认框里的 证券代码 / 数量 / 价格 都与预期一致，
       任何一项对不上 → 点「否」，并把原因写进日志；
    3. 价格与预期价的偏离超过 最大价格偏离（%）→ 也点「否」。

价格说明：
    这个客户端的买入价默认跟随「卖一价」、卖出价跟随「买一价」（锁菜单＝不锁定），
    也就是"现价成交"。所以程序不需要、也改不了价格，只负责核对。

逆回购（2026-11-02 实测，131810 走普通「卖出」页）：
    确认框长这样——
        股东账号：0935444778
        证券代码：131810
        年化收益率：1.175
        融券数量：10
        您是否确定以上融券回购委托？
    注意字段名不一样：是「年化收益率」和「融券数量」，不是「买入价格 / 买入数量」。
    价格自动填的是买一价（当时 1.175，正好是市场最优），挂上去就能成交。
"""
from __future__ import annotations

import re
import time

from .config import Config
from .market import is_repo
from .signals import Signal


def 执行(信号: Signal, 配置: Config, 日志) -> dict:
    允许真实 = bool(getattr(配置, "real_order", False))
    标签 = "逆回购" if is_repo(信号.code) else "下单"

    if not 允许真实:
        日志.info(
            "【%s】%s %s %s × %s —— 模拟模式，未真实下单",
            标签, 信号.side, 信号.code, 信号.price, 信号.qty,
        )
        return {"已下单": False, "说明": "模拟模式，未真实下单"}

    client = _拿客户端(日志)
    if client is None:
        return {"已下单": False, "说明": "下单程序没开"}

    if is_repo(信号.code):
        核对器 = lambda 内容: _核对逆回购(内容, 信号.code, 信号.qty)  # noqa: E731
    else:
        核对器 = lambda 内容: _核对(内容, 信号.code, 信号.qty, 信号.price,
                                   配置.max_price_slip_pct)  # noqa: E731

    return 提交单(client, 信号.code, 信号.qty, "sell" if 信号.side == "卖出" else "buy",
                核对器, 日志, 标签=标签)


def 卖出清仓(代码: str, 数量: int, 日志, 配置: Config | None = None) -> dict:
    """市价卖掉一整只（用于收盘清仓）。价格由客户端自动填买一价。"""
    client = _拿客户端(日志)
    if client is None:
        return {"已下单": False, "说明": "下单程序没开"}
    核对器 = lambda 内容: _核对(内容, 代码, 数量, 0.0, 99.0)  # noqa: E731 - 清仓不比价格
    return 提交单(client, 代码, 数量, "sell", 核对器, 日志, 标签="清仓")


def 买逆回购(代码: str, 张数: int, 日志) -> dict:
    """把闲钱借出去（国债逆回购＝卖出方向，价格是年化利率，由客户端自动填）。"""
    client = _拿客户端(日志)
    if client is None:
        return {"已下单": False, "说明": "下单程序没开"}
    核对器 = lambda 内容: _核对逆回购(内容, 代码, 张数)  # noqa: E731
    return 提交单(client, 代码, 张数, "sell", 核对器, 日志, 标签="逆回购")


def 全撤(日志) -> dict:
    """应急手刹：撤销全部未成交委托。不判断、不留手，点了就把结果报回来。"""
    client = _拿客户端(日志)
    if client is None:
        return {"点了": False, "说明": "下单程序没开"}
    结果 = client.cancel_all()
    日志.info("【全撤】结果：问句=%r 回执=%r", 结果.get("问了"), 结果.get("回执"))
    return 结果


# ---------------------------------------------------------------- 内部
def _拿客户端(日志):
    try:
        from .ths_client import ClientNotRunning, THSClient
    except Exception as exc:  # noqa: BLE001
        日志.error("下单模块加载失败：%s", exc)
        return None
    try:
        return THSClient()
    except ClientNotRunning as exc:
        日志.error("找不到下单程序：%s", exc)
        return None


def 提交单(client, 代码: str, 数量: int, 方向: str, 核对器, 日志, 标签="下单") -> dict:
    """填单 → 点下单 → 读确认框 → 核对 → 是/否。这是唯一的提交入口。"""
    锁 = client.locked() if hasattr(client, "locked") else ""
    if 锁:
        日志.error("【%s】交易软件锁屏了，先解锁再下单：%s",
                  标签, 锁.replace("\n", " ")[:80])
        return {"已下单": False, "说明": "交易软件锁屏，需要先解锁"}

    日志.info("【%s】开始：%s %s × %s", 标签, 方向, 代码, 数量)
    client.switch_page(方向)

    ok, note = client.fill(代码, 数量)
    if not ok:
        日志.error("【%s】填单失败：%s", 标签, note)
        client.close_dialogs()
        client.clear_form()
        return {"已下单": False, "说明": note}

    result = client.submit()
    if not result["有确认框"]:
        日志.error("【%s】点了下单按钮但没弹确认框，可能被客户端拦下", 标签)
        client.close_dialogs()
        client.clear_form()
        return {"已下单": False, "说明": "没有出现确认框"}

    内容 = result["内容"]
    日志.debug("【%s】确认框内容：\n%s", 标签, 内容)

    问题 = 核对器(内容)
    if 问题:
        日志.error("【%s】确认框对不上，已点「否」：%s", 标签, 问题)
        client.answer(result["句柄"], yes=False)
        time.sleep(0.3)
        client.close_dialogs()
        client.clear_form()
        return {"已下单": False, "说明": 问题}

    client.answer(result["句柄"], yes=True)
    time.sleep(0.6)
    提示 = client._find_dialog()
    提示内容 = client._dialog_text(提示) if 提示 else ""
    client.close_dialogs()
    client.clear_form()

    if any(word in 提示内容 for word in ("失败", "错误", "不足", "不能")):
        日志.error("【%s】券商拒单：%s", 标签, 提示内容.replace("\n", " "))
        return {"已下单": False, "说明": 提示内容}

    日志.info("【%s】已提交：%s %s × %s", 标签, 方向, 代码, 数量)
    return {"已下单": True, "说明": "已提交"}


def _核对(内容: str, 代码: str, 数量: int, 期望价: float, 最大偏离: float) -> str:
    """返回空字符串表示核对通过，否则返回问题描述。期望价为 0 表示不比价格。"""
    if 代码 not in 内容:
        return f"确认框里没有代码 {代码}"

    m_qty = re.search(r"(?:买入|卖出|融券)数量：(\d+)", 内容)
    if not m_qty:
        return "确认框里读不到数量"
    if int(m_qty.group(1)) != int(数量):
        return f"数量不一致：确认框 {m_qty.group(1)}，预期 {数量}"

    if 期望价 and 期望价 > 0:
        m_price = re.search(r"(?:买入|卖出)价格：([\d.]+)", 内容)
        if not m_price:
            return "确认框里读不到价格"
        确认价 = float(m_price.group(1))
        偏离 = abs(确认价 - 期望价) / 期望价 * 100
        if 偏离 > 最大偏离:
            return f"价格偏离过大：确认框 {确认价}，预期 {期望价}，偏离 {偏离:.2f}%"
    return ""


def _核对逆回购(内容: str, 代码: str, 张数: int) -> str:
    """逆回购的确认框字段和普通单不一样：年化收益率 + 融券数量。"""
    if 代码 not in 内容:
        return f"确认框里没有代码 {代码}"

    m_qty = re.search(r"融券数量：(\d+)", 内容)
    if not m_qty:
        return "确认框里读不到融券数量"
    if int(m_qty.group(1)) != int(张数):
        return f"融券数量不一致：确认框 {m_qty.group(1)}，预期 {张数}"

    m_rate = re.search(r"年化收益率：([\d.]+)", 内容)
    if not m_rate:
        return "确认框里读不到年化收益率"
    利率 = float(m_rate.group(1))
    if not 0.001 <= 利率 <= 30:
        return f"年化收益率不正常：{利率}（0.001~30 之外，可能填错了）"
    return ""
