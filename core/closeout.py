# -*- coding: utf-8 -*-
"""14:00 收工：市价清仓 → 闲钱全买 1 天期逆回购。

用户定的规矩（2026-11-02）：**14:00、直接市价、全仓清掉、剩下的钱全买 R-001**。

实测依据（2026-11-02，双子星独立交易 5.0）：
    * 逆回购走**普通「卖出」页**，不用专门的菜单：
      填代码 131810、填张数 → 点「卖出[S]」→ 确认框
    * 价格不用管，客户端自动填**买一价**（当时 1.175，正好是市场最优，挂上就成交）
    * 确认框字段和普通单不一样：
          证券代码：131810
          年化收益率：1.175
          融券数量：10
    * 1 张 = 100 元；深市 10 张起（1000 元一档）；
      沪市 GC001（204001）要 10 万元起，1000 元的账户够不着

安全：
    * 只要还有持仓没卖掉，就不买逆回购（否则钱不够、也是自欺欺人）
    * 真实下单开关（real_order）关着时，整个过程只记账 + 写日志，绝不动账户
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time

from . import broker
from .market import AFTERNOON, repo_lots_for_cash
from .signals import Signal

FEE_BUFFER = 0.02          # 逆回购手续费留 2 分钱缓冲，别卡在整数上被券商拒


@dataclass
class Result:
    ok: bool = True
    sim: bool = True                               # True = 模拟模式，没动真钱
    sold: list = field(default_factory=list)      # [(代码, 数量, 价格)]
    failed: list = field(default_factory=list)    # ["代码：原因"]
    repo_lots: int = 0
    repo_code: str = ""
    note: str = ""

    def lines(self) -> list[str]:
        """给屏幕看的一行行说明。"""
        out: list[str] = []
        if self.sold:
            for code, qty, price in self.sold:
                out.append(f"清仓 {code} × {qty} @ {price:.3f}")
        else:
            out.append("清仓：（本来就没持仓）")
        for item in self.failed:
            out.append(f"没卖掉 {item}")
        if self.repo_lots:
            out.append(f"逆回购 {self.repo_code} {self.repo_lots} 张"
                       f"（约 {self.repo_lots * 100:,} 元）")
        if self.note:
            out.append(self.note)
        if self.sim:
            out.append("（模拟模式：以上都是账面上的，没动真钱）")
        return out

    def summary(self) -> str:
        return "；".join(self.lines())


def 收工时刻(cfg) -> time:
    hour, minute = str(getattr(cfg, "close_out_time", "14:00")).split(":")
    return time(int(hour), int(minute))


def 该收工了(cfg, now: datetime, done: bool = False) -> bool:
    if done or not getattr(cfg, "close_out_enabled", False):
        return False
    if now.weekday() >= 5:
        return False
    return 收工时刻(cfg) <= now.time() <= AFTERNOON[1]


def 执行(cfg, ledger, quotes: dict, logger) -> Result:
    """跑一次收工流程。只跑一次，成败都不重试（避免重复下单）。"""
    result = Result(repo_code=getattr(cfg, "repo_code", "131810"))
    真实 = bool(getattr(cfg, "real_order", False))
    result.sim = not 真实
    logger.info("【收工】到点了：先市价清仓，再用闲钱买逆回购（真实下单=%s）", 真实)

    # ---------- 1 清仓 ----------
    for code, pos in list(ledger.positions.items()):
        数量 = int(pos.get("qty") or 0)
        if 数量 <= 0:
            continue
        quote = (quotes or {}).get(code)
        价格 = quote.best_bid if quote is not None and quote.price > 0 else float(pos["cost"])

        if 真实:
            结果 = broker.卖出清仓(code, 数量, logger, cfg)
            if not 结果.get("已下单"):
                result.ok = False
                result.failed.append(f"{code}（{结果.get('说明')}）")
                logger.error("【收工】%s 没卖成：%s", code, 结果.get("说明"))
                continue

        信号 = Signal(
            when=datetime.now(), code=code, name=pos.get("name") or code, side="卖出",
            price=round(float(价格), 3), qty=数量,
            fee=ledger.fee_for("卖出", round(float(价格), 3) * 数量),
            reason="14:00 收工清仓",
        )
        ok, note = ledger.sell(信号)
        result.sold.append((code, 数量, float(价格)))
        logger.info("【收工】清仓 %s × %d：%s", code, 数量, note if ok else f"未记账（{note}）")

    if ledger.positions:
        result.ok = False
        result.note = "还有持仓没卖掉，逆回购这次不做"
        logger.error("【收工】还有 %d 只没清掉，逆回购跳过：%s",
                     len(ledger.positions), list(ledger.positions))
        return result

    # ---------- 2 逆回购 ----------
    if not getattr(cfg, "repo_enabled", False):
        result.note = "配置里关了逆回购，这次只清仓"
        return result

    代码 = result.repo_code
    现金 = _读可用资金(cfg, ledger, logger)
    张数 = repo_lots_for_cash(代码, max(0.0, 现金 - FEE_BUFFER))
    if 张数 <= 0:
        result.note = f"可用 {现金:.2f} 元，不够一手（1000 元），逆回购跳过"
        logger.info("【收工】%s", result.note)
        return result

    if 真实:
        结果 = broker.买逆回购(代码, 张数, logger)
        if not 结果.get("已下单"):
            result.ok = False
            result.note = f"逆回购没买成：{结果.get('说明')}"
            logger.error("【收工】%s", result.note)
            return result
    else:
        logger.info("【收工】模拟模式：本来要卖 %s %d 张（约 %d 元）做逆回购",
                    代码, 张数, 张数 * 100)

    result.repo_lots = 张数
    logger.info("【收工】完成：清仓 %d 只，逆回购 %s %d 张", len(result.sold), 代码, 张数)
    return result


def _读可用资金(cfg, ledger, logger) -> float:
    """真实模式下读券商账户的可用金额；读不到就别瞎买（返回 0）。"""
    if not getattr(cfg, "real_order", False):
        return float(ledger.cash)

    try:
        from .ths_client import ID_CASH, ID_REFRESH, THSClient

        client = THSClient()
    except Exception as exc:  # noqa: BLE001
        logger.error("【收工】读不到券商可用金额：%s", exc)
        return 0.0

    best = 0.0
    for attempt in range(3):
        raw = client.money_of(ID_CASH).replace(",", "")
        try:
            值 = float(raw)
        except ValueError:
            值 = 0.0
        best = max(best, 值)
        if best > 0:
            return best
        client.click(ID_REFRESH)          # 刚卖完，资金面板可能是旧的，刷一下再读
        logger.debug("【收工】可用金额读成 0，第 %d 次刷新后重读", attempt + 1)
        import time as _t

        _t.sleep(0.9)
    logger.warning("【收工】券商可用金额读出来是 0，逆回购先不做")
    return best
