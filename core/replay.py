# -*- coding: utf-8 -*-
"""复盘（回滚）：把今天已经走完的 1 分钟K 从头再放一遍，
看策略当时会不会出手、出手了赚不赚。

为什么要它：调规则最怕"等一天才知道行不行"。有它，收盘后（或者盘中随时）
几秒钟就能看到今天所有信号和假设盈亏，改参数、再复盘，来回对比。

怎么做到"和实盘同一套规则"：**不复制一份规则**，而是直接调用 策略.py 里的
`判断()`，只把两样东西换掉：
    * 时间 —— 喂给它"那根K线走完的时刻"，2 分钟纪律才会按K线时间算；
    * 状态 —— 进场时间、最后买入的K线，都指向临时文件，不污染实盘状态。

成交假设（写死，故意的，宁可保守）：
    * 信号在某根K线**收盘时**产生 → 按**下一根K线的开盘价**成交；
    * 最后一根K线出信号时没有"下一根"，这笔不算；
    * 每笔都扣一次手续费（配置里的 commission_per_trade）。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

from . import kline

_时间格式 = "%Y-%m-%d %H:%M"


@dataclass
class 成交:
    when: str
    side: str
    price: float
    qty: int
    reason: str
    fee: float
    盈亏: float = 0.0          # 只有卖出那笔才有


@dataclass
class 标的复盘:
    code: str
    name: str
    bars: int = 0
    high: float = 0.0
    low: float = 0.0
    trades: list = field(default_factory=list)
    note: str = ""

    @property
    def 卖出笔数(self) -> int:
        return sum(1 for t in self.trades if t.side == "卖")

    @property
    def 总盈亏(self) -> float:
        return sum(t.盈亏 for t in self.trades)

    @property
    def 胜(self) -> int:
        return sum(1 for t in self.trades if t.side == "卖" and t.盈亏 > 0)

    @property
    def 负(self) -> int:
        return sum(1 for t in self.trades if t.side == "卖" and t.盈亏 <= 0)

    @property
    def 最大亏损(self) -> float:
        losses = [t.盈亏 for t in self.trades if t.side == "卖" and t.盈亏 < 0]
        return min(losses) if losses else 0.0

    @property
    def 手续费(self) -> float:
        return sum(t.fee for t in self.trades)


class _假时钟:
    """顶替 策略.py 里的 time 模块：只负责"现在几点"。"""

    def __init__(self, ts: float) -> None:
        self.ts = float(ts)

    def time(self) -> float:                      # noqa: A003
        return self.ts

    def strftime(self, fmt: str, *args) -> str:
        return time.strftime(fmt, *args)


class _假行情:
    def __init__(self, code: str, name: str, price: float, bars: list) -> None:
        self.code = code
        self.name = name
        self.price = price
        self.bars = bars


def _ts(when: str) -> float:
    try:
        return time.mktime(time.strptime(when, _时间格式))
    except ValueError:
        return 0.0


def 复盘一个(code: str, strategy, cfg, logger=None, 状态目录: Path | None = None) -> 标的复盘:
    """把一只标的今天的分钟K 从头放一遍。"""
    结果 = 标的复盘(code=code, name=code)
    bars = kline.取分钟K(code, 240, 缓存=False, logger=logger)
    if len(bars) < 5:
        结果.note = "拿不到分钟K（今天没交易？代码错了？）"
        return 结果

    结果.bars = len(bars)
    结果.high = max(b.high for b in bars)
    结果.low = min(b.low for b in bars)
    结果.name = kline.名字(code) or getattr(strategy, "名称", "") or code

    # 状态隔离：进场时间 / 最后买入的K线 都写到临时文件，别覆盖实盘的
    原状态文件 = getattr(strategy, "_状态文件", None)
    原进场 = getattr(strategy, "_进场", {})
    原最后买 = getattr(strategy, "_最后买", {})
    原时钟 = getattr(strategy, "time", None)
    if 状态目录 is not None:
        strategy._状态文件 = Path(状态目录) / "复盘-临时状态.json"
    else:
        import tempfile

        # 默认写到系统临时目录，别在项目的 state 里留垃圾
        strategy._状态文件 = Path(tempfile.gettempdir()) / "lqmt-复盘状态.json"
    strategy._进场 = {}
    strategy._最后买 = {}

    try:
        持仓 = 0
        成本 = 0.0
        买入手续费 = 0.0
        进场时间 = None
        待结算 = None          # 买入那笔的成交，等卖出时配对算盈亏

        for k in range(3, len(bars)):
            可见 = bars[:k]                 # 只喂"已经走完"的K线
            现在根 = 可见[-1]
            strategy.time = _假时钟(_ts(现在根.when))
            q = _假行情(code, 结果.name, 现在根.close, 可见)
            try:
                wanted = strategy.判断({code: q}, {code: 持仓})
            except Exception as exc:  # noqa: BLE001 - 复盘里出错就记下来，别炸
                结果.note = f"策略在第 {k} 根报错：{exc}"
                break

            for item in wanted or []:
                if not isinstance(item, (tuple, list)) or len(item) < 3:
                    continue
                side, reason = item[1], item[2]
                数量 = int(item[3]) if len(item) > 3 else int(getattr(cfg, "order_qty", 100))
                if k >= len(bars):
                    continue                 # 最后一根出信号，没有下一根可以成交
                价 = float(bars[k].open)
                成交时刻 = bars[k].when
                if side == "买" and 持仓 == 0 and 价 > 0:
                    fee = float(getattr(cfg, "commission_per_trade", 0.0))
                    待结算 = 成交(成交时刻, "买", 价, 数量, reason, fee)
                    结果.trades.append(待结算)
                    持仓, 成本, 买入手续费, 进场时间 = 数量, 价, fee, _ts(成交时刻)
                elif side == "卖" and 持仓 > 0 and 价 > 0:
                    fee = float(getattr(cfg, "commission_per_trade", 0.0))
                    盈亏 = (价 - 成本) * 持仓 - fee - 买入手续费
                    卖出 = 成交(成交时刻, "卖", 价, 持仓, reason, fee, 盈亏)
                    结果.trades.append(卖出)
                    if 待结算 is not None:
                        待结算.盈亏 = 0.0      # 盈亏记在卖出这一笔上
                    持仓, 成本, 待结算 = 0, 0.0, None
    finally:
        if 原状态文件 is not None:
            strategy._状态文件 = 原状态文件
        strategy._进场 = 原进场
        strategy._最后买 = 原最后买
        if 原时钟 is not None:
            strategy.time = 原时钟

    return 结果


def 复盘全部(codes: list[str], strategy, cfg, logger=None, 状态目录=None) -> list[标的复盘]:
    return [复盘一个(c, strategy, cfg, logger, 状态目录) for c in codes]


def 汇总(结果: list[标的复盘]) -> dict:
    全部成交 = [t for r in 结果 for t in r.trades]
    卖单 = [t for t in 全部成交 if t.side == "卖"]
    总盈亏 = sum(t.盈亏 for t in 卖单)
    手续 = sum(t.fee for t in 全部成交)
    return {
        "标的数": len(结果),
        "信号数": len(全部成交),
        "完成笔数": len(卖单),
        "胜": sum(1 for t in 卖单 if t.盈亏 > 0),
        "负": sum(1 for t in 卖单 if t.盈亏 <= 0),
        "盈亏": 总盈亏,
        "手续费": 手续,
        "最大亏损": min((t.盈亏 for t in 卖单), default=0.0),
    }
