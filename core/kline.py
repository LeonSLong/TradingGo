# -*- coding: utf-8 -*-
"""分钟 K 线（1 分钟一根）。

为什么要它：这个策略看的是"K线形态"（晨星、反转），不是"3 秒一跳的现价"。
自己攒快照攒不出真正的分钟 K（开盘那根、跳空、上下影线都不对），
所以直接跟行情站要**已经合成好的**分钟K。

两家源，任一能通就行：
    * 东财  push2his.eastmoney.com/api/qt/stock/kline/get  klt=1（主力，ETF/转债都认）
    * 腾讯  ifzq.gtimg.cn/appstock/app/kline/mkline       m1（备用）

返回的 Bar.when 是"这根K线走完的时刻"，比如 09:31 表示 09:30–09:31 这一分钟。
"""
from __future__ import annotations

import json
import time
import urllib.request
from dataclasses import dataclass

from .market import market_of

_UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    "Accept": "*/*",
}

# 取太勤没意义（一分钟就多一根），也容易让人家限流
_缓存: dict[str, tuple[float, list["Bar"]]] = {}
_名字: dict[str, str] = {}
缓存秒 = 10.0


def 名字(code: str) -> str:
    """顺手记下来的证券名称（东财的响应里带着），没取过就返回空串。"""
    return _名字.get(code, "")


@dataclass
class Bar:
    when: str        # "2026-11-02 09:31"
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0

    @property
    def 涨(self) -> bool:
        return self.close > self.open

    @property
    def 跌(self) -> bool:
        return self.close < self.open

    @property
    def 实体(self) -> float:
        return abs(self.close - self.open)

    @property
    def 振幅(self) -> float:
        return max(self.high - self.low, 1e-9)

    @property
    def 上影(self) -> float:
        return self.high - max(self.open, self.close)

    @property
    def 下影(self) -> float:
        return min(self.open, self.close) - self.low


def 取分钟K(code: str, 条数: int = 80, timeout: float = 6.0,
             缓存: bool = True, logger=None) -> list[Bar]:
    """拿最近 N 根 1 分钟K（从旧到新）。拿不到就返回空列表，不抛异常。"""
    now = time.time()
    if 缓存:
        hit = _缓存.get(code)
        if hit and now - hit[0] < 缓存秒:
            return hit[1]

    for 名字, 抓 in (("东财", _东财), ("腾讯", _腾讯)):
        try:
            bars = 抓(code, 条数, timeout)
        except Exception as exc:  # noqa: BLE001 - 一家挂了换下一家
            if logger is not None:
                logger.debug("分钟K（%s）%s 取失败：%s", 名字, code, exc)
            continue
        if bars:
            _缓存[code] = (now, bars)
            return bars

    if logger is not None:
        logger.debug("分钟K %s 两家都没取到", code)
    return []


def 已走完的K(bars: list[Bar], 现在: float | None = None) -> list[Bar]:
    """去掉还没走完的那根（此刻正在走的分钟，形态会变，不能拿它判断）。"""
    if not bars:
        return []
    现在 = 现在 if 现在 is not None else time.time()
    当前分钟 = time.strftime("%Y-%m-%d %H:%M", time.localtime(现在))
    # 东财/腾讯给的最后一根标的就是"它走完的时刻"：
    # 当前分钟是 10:05，说明 10:05 这根还在走（标的是 10:06），可以直接用。
    return [b for b in bars if b.when <= 当前分钟] or bars


def 最后几根(bars: list[Bar], n: int = 3) -> list[Bar]:
    return bars[-n:] if len(bars) >= n else []


# ---------------------------------------------------------------- 内部
def _get(url: str, timeout: float, referer: str) -> str:
    req = urllib.request.Request(url, headers=dict(_UA, Referer=referer))
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def _东财(code: str, 条数: int, timeout: float) -> list[Bar]:
    市场 = market_of(code)
    if 市场 not in ("sh", "sz"):
        return []
    secid = f"{1 if 市场 == 'sh' else 0}.{code}"
    url = (
        "https://push2his.eastmoney.com/api/qt/stock/kline/get"
        f"?secid={secid}&klt=1&fqt=1&lmt={int(条数)}&end=20500101"
        "&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57"
    )
    raw = _get(url, timeout, "https://quote.eastmoney.com/")
    data = json.loads(raw).get("data") or {}
    if data.get("name"):
        _名字[code] = str(data["name"])
    out: list[Bar] = []
    for line in data.get("klines") or []:
        p = line.split(",")
        if len(p) < 6:
            continue
        try:
            out.append(Bar(
                when=p[0], open=float(p[1]), close=float(p[2]),
                high=float(p[3]), low=float(p[4]),
                volume=float(p[5]) if len(p) > 5 else 0.0,
            ))
        except ValueError:
            continue
    return out


def _腾讯(code: str, 条数: int, timeout: float) -> list[Bar]:
    市场 = market_of(code)
    if 市场 not in ("sh", "sz"):
        return []
    sym = ("sh" if 市场 == "sh" else "sz") + code
    url = f"https://ifzq.gtimg.cn/appstock/app/kline/mkline?param={sym},m1,,{int(条数)}"
    raw = _get(url, timeout, "https://gu.qq.com/")
    node = (json.loads(raw).get("data") or {}).get(sym) or {}
    out: list[Bar] = []
    for row in node.get("m1") or []:
        if not row or len(row) < 6:
            continue
        t = str(row[0])          # 202611021456
        if len(t) < 12 or not t.isdigit():
            continue
        when = f"{t[0:4]}-{t[4:6]}-{t[6:8]} {t[8:10]}:{t[10:12]}"
        try:
            out.append(Bar(
                when=when, open=float(row[1]), close=float(row[2]),
                high=float(row[3]), low=float(row[4]),
                volume=float(row[5]) if len(row) > 5 else 0.0,
            ))
        except ValueError:
            continue
    return out
