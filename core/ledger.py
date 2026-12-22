# -*- coding: utf-8 -*-
"""模拟账本：信号触发时按当时价格假装成交，算盈亏和手续费。

只管"假设成交"，不碰真钱。每天一个文件，重启程序不会丢。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path

from .config import Config
from .market import instrument_type
from .signals import Signal


def _unit(code: str) -> str:
    """给数字配个单位，看着顺眼。"""
    kind = instrument_type(code)
    return {"bond": "张", "etf": "份", "stock": "股"}.get(kind, "")


class Ledger:
    def __init__(self, cfg: Config, logger: logging.Logger, state_dir: Path):
        self.cfg = cfg
        self.logger = logger
        self.state_dir = state_dir
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.date = datetime.now().strftime("%Y-%m-%d")
        self.path = self.state_dir / f"账本-{self.date}.json"
        self.cash = float(cfg.initial_cash)
        self.realized = 0.0
        self.fees = 0.0
        self.trades = 0
        self.positions: dict[str, dict] = {}
        self._load()

    # ---------------------------------------------------------------- 存取
    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001 - 账本坏了就当新的一天
            self.logger.warning("账本读取失败，按新的开始：%s", exc)
            return
        self.cash = float(data.get("cash", self.cfg.initial_cash))
        self.realized = float(data.get("realized", 0.0))
        self.fees = float(data.get("fees", 0.0))
        self.trades = int(data.get("trades", 0))
        self.positions = data.get("positions", {}) or {}

    def save(self) -> None:
        payload = {
            "date": self.date,
            "cash": round(self.cash, 4),
            "realized": round(self.realized, 4),
            "fees": round(self.fees, 4),
            "trades": self.trades,
            "positions": self.positions,
        }
        self.path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    # ---------------------------------------------------------------- 查询
    def qty_of(self, code: str) -> int:
        return int(self.positions.get(code, {}).get("qty", 0))

    def holdings(self) -> dict[str, int]:
        return {code: int(pos.get("qty", 0)) for code, pos in self.positions.items()}

    # ---------------------------------------------------------------- 成交
    def buy(self, sig: Signal) -> tuple[bool, str]:
        cost = sig.amount + sig.fee
        if cost > self.cash:
            return False, f"资金不够：需要 {cost:,.2f}，只剩 {self.cash:,.2f}"
        held = self.qty_of(sig.code)
        limit = max(self.cfg.max_position, sig.qty)
        if held + sig.qty > limit:
            return False, f"超单只上限 {limit}"

        old = self.positions.get(sig.code)
        if old:
            total_qty = old["qty"] + sig.qty
            old["cost"] = (old["cost"] * old["qty"] + sig.price * sig.qty) / total_qty
            old["qty"] = total_qty
            old["name"] = sig.name
        else:
            self.positions[sig.code] = {"name": sig.name, "qty": sig.qty, "cost": sig.price}
        self.cash -= cost
        self.fees += sig.fee
        self.trades += 1
        self.save()
        return True, "已按信号模拟买入"

    def sell(self, sig: Signal) -> tuple[bool, str]:
        held = self.qty_of(sig.code)
        if held < sig.qty:
            return False, f"没那么多可卖：持有 {held}，要卖 {sig.qty}"
        pos = self.positions[sig.code]
        self.realized += (sig.price - pos["cost"]) * sig.qty
        self.cash += sig.amount - sig.fee
        self.fees += sig.fee
        self.trades += 1
        pos["qty"] = held - sig.qty
        if pos["qty"] <= 0:
            self.positions.pop(sig.code, None)
        self.save()
        return True, "已按信号模拟卖出"

    def fee_for(self, side: str, amount: float) -> float:
        fee = self.cfg.commission_per_trade
        if side == "卖出":
            fee += amount * self.cfg.stamp_tax_rate / 100.0
        return round(fee, 4)

    # ---------------------------------------------------------------- 小结
    def summary(self, quotes: dict | None = None) -> str:
        lines = ["", "=" * 62, f"  当日小结  {self.date}", "=" * 62]
        lines.append(f"  成交笔数：{self.trades}")
        lines.append(f"  已实现盈亏：{self.realized:+,.2f} 元（未扣手续费）")
        lines.append(f"  手续费合计：{self.fees:,.2f} 元")
        lines.append(f"  净盈亏：{self.realized - self.fees:+,.2f} 元")

        if self.positions:
            lines.append("  当前持仓：")
            float_pnl = 0.0
            for code, pos in self.positions.items():
                last = pos["cost"]
                if quotes and code in quotes and quotes[code].price > 0:
                    last = quotes[code].price
                pnl = (last - pos["cost"]) * pos["qty"]
                float_pnl += pnl
                lines.append(
                    f"    {code} {pos['name']}  {pos['qty']} {_unit(code)}  成本 {pos['cost']:.3f}  "
                    f"现价 {last:.3f}  浮动 {pnl:+,.2f}"
                )
            lines.append(f"  浮动盈亏合计：{float_pnl:+,.2f} 元")
            lines.append(f"  总盈亏：{self.realized + float_pnl - self.fees:+,.2f} 元")
        else:
            lines.append("  当前空仓")
        lines.append(f"  可用资金：{self.cash:,.2f} 元")
        lines.append("=" * 62)
        return "\n".join(lines)