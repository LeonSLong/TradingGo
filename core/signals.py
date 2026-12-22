# -*- coding: utf-8 -*-
"""信号：打印到屏幕、存成当天文件、可选推给别的程序。"""
from __future__ import annotations

import json
import logging
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .config import Config


@dataclass
class Signal:
    when: datetime
    code: str
    name: str
    side: str  # "买入" / "卖出"
    price: float
    qty: int
    fee: float
    reason: str
    deviation_pct: float = 0.0
    sources: list = field(default_factory=list)

    @property
    def amount(self) -> float:
        return self.price * self.qty

    def as_dict(self) -> dict:
        return {
            "时间": self.when.strftime("%Y-%m-%d %H:%M:%S"),
            "代码": self.code,
            "名称": self.name,
            "方向": self.side,
            "价格": round(self.price, 3),
            "数量": self.qty,
            "金额": round(self.amount, 2),
            "费用": round(self.fee, 2),
            "理由": self.reason,
            "数据源": self.sources,
            "价格偏差": round(self.deviation_pct, 3),
        }


def format_line(sig: Signal) -> str:
    return (
        f"{sig.when:%H:%M:%S}  【{sig.side}】 {sig.code} {sig.name}  "
        f"价 {sig.price:.3f} × {sig.qty} = {sig.amount:,.2f} 元  "
        f"费 {sig.fee:.2f}  理由：{sig.reason}"
    )


class SignalSink:
    def __init__(self, cfg: Config, logger: logging.Logger, echo: bool = True):
        self.cfg = cfg
        self.logger = logger
        self.echo = echo
        self.dir = Path(cfg.signal_dir)
        self.dir.mkdir(parents=True, exist_ok=True)

    def _file(self, when: datetime) -> Path:
        return self.dir / f"信号-{when:%Y-%m-%d}.jsonl"

    def emit(self, sig: Signal) -> None:
        if self.echo:
            print(format_line(sig), flush=True)

        path = self._file(sig.when)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(sig.as_dict(), ensure_ascii=False) + "\n")

        if self.cfg.webhook_url:
            self._push(sig)

    def _push(self, sig: Signal) -> None:
        body = json.dumps(sig.as_dict(), ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            self.cfg.webhook_url,
            data=body,
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=3) as resp:
                self.logger.debug("信号已推送，返回 %s", resp.status)
        except Exception as exc:  # noqa: BLE001 - 推送失败不能影响主流程
            self.logger.warning("信号推送失败（不影响继续运行）：%s", exc)