# -*- coding: utf-8 -*-
"""三家免费行情源（新浪 / 腾讯 / 东方财富），拉回来做交叉核对。

设计要点：
1. 三家并发拉，哪家慢/挂了都不影响另外两家；
2. 同一个代码取三家的中位数当"准价"，偏差超过阈值就标记为"数据打架"；
3. 单家失败只记日志，不中断。
"""
from __future__ import annotations

import json
import logging
import re
import statistics
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

from .market import market_of

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
CHUNK = 50

# 源的技术名 -> 屏幕上给人看的名字
SOURCE_NAMES = {
    "sina": "新浪",
    "tencent": "腾讯",
    "eastmoney": "东财",
    "ths": "同花顺",
}

# 单家报价和别的家差得太多（超过这个百分比），基本可以断定是解析错了，
# 直接丢掉这一家的数据，别让它污染中位数。真正的"三家打架"在 0.5% 上下就算。
IMPLAUSIBLE_PCT = 20.0


@dataclass
class Quote:
    code: str
    market: str = ""
    name: str = ""
    price: float = 0.0
    prev_close: float = 0.0
    open: float = 0.0
    high: float = 0.0
    low: float = 0.0
    bid1: float = 0.0
    ask1: float = 0.0
    volume: float = 0.0
    amount: float = 0.0
    date: str = ""
    time: str = ""
    per_source: dict = field(default_factory=dict)
    deviation_pct: float = 0.0
    conflict: bool = False
    hist: list = field(default_factory=list)  # [(单调时钟, 价格)]，由运行层维护
    bars: list = field(default_factory=list)  # 1 分钟K线（quant.kline.Bar），策略要看才取

    @property
    def pct_change(self) -> float:
        if self.prev_close <= 0:
            return 0.0
        return (self.price / self.prev_close - 1) * 100

    @property
    def sources_ok(self) -> list[str]:
        return sorted(self.per_source.keys())

    @property
    def best_bid(self) -> float:
        return self.bid1 if self.bid1 > 0 else self.price

    @property
    def best_ask(self) -> float:
        return self.ask1 if self.ask1 > 0 else self.price


def _http(url: str, timeout: float, referer: str | None = None) -> bytes:
    headers = {"User-Agent": UA}
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _chunks(items: list[str], size: int = CHUNK):
    for i in range(0, len(items), size):
        yield items[i : i + size]


def _to_float(text, default: float = 0.0) -> float:
    try:
        value = float(text)
    except (TypeError, ValueError):
        return default
    return value if value == value else default  # 挡掉 nan


# ---------------------------------------------------------------- 新浪
def _fetch_sina(codes: list[str], timeout: float) -> dict[str, dict]:
    result: dict[str, dict] = {}
    for group in _chunks(codes):
        symbols = []
        for code in group:
            mk = market_of(code)
            if mk:
                symbols.append(f"{mk}{code}")
        if not symbols:
            continue
        url = "https://hq.sinajs.cn/list=" + ",".join(symbols)
        text = _http(url, timeout, "https://finance.sina.com.cn").decode("gbk", "replace")
        result.update(_parse_sina(text))
    return result


def _parse_sina(text: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for match in re.finditer(r'var hq_str_(\w+)="([^"]*)"', text):
        key, body = match.group(1), match.group(2)
        if not body:
            continue
        fields = body.split(",")
        if len(fields) < 32:
            continue
        code = key[2:] if key[:2].lower() in ("sh", "sz") else key
        out[code] = {
            "name": fields[0],
            "open": _to_float(fields[1]),
            "prev_close": _to_float(fields[2]),
            "price": _to_float(fields[3]),
            "high": _to_float(fields[4]),
            "low": _to_float(fields[5]),
            "bid1": _to_float(fields[6]),
            "ask1": _to_float(fields[7]),
            "volume": _to_float(fields[8]),
            "amount": _to_float(fields[9]),
            "date": fields[30],
            "time": fields[31],
        }
    return out


# ---------------------------------------------------------------- 腾讯
def _fetch_tencent(codes: list[str], timeout: float) -> dict[str, dict]:
    result: dict[str, dict] = {}
    for group in _chunks(codes):
        symbols = []
        for code in group:
            mk = market_of(code)
            if mk in ("sh", "sz"):
                symbols.append(f"{mk}{code}")
        if not symbols:
            continue
        url = "https://qt.gtimg.cn/q=" + ",".join(symbols)
        text = _http(url, timeout, "https://gu.qq.com/").decode("gbk", "replace")
        result.update(_parse_tencent(text))
    return result


def _parse_tencent(text: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for match in re.finditer(r'v_(\w+)="([^"]*)"', text):
        key, body = match.group(1), match.group(2)
        fields = body.split("~")
        if len(fields) < 35:
            continue
        code = fields[2] or key[2:]
        stamp = fields[30]
        date = f"{stamp[0:4]}-{stamp[4:6]}-{stamp[6:8]}" if len(stamp) >= 8 else ""
        hhmmss = f"{stamp[8:10]}:{stamp[10:12]}:{stamp[12:14]}" if len(stamp) >= 14 else ""
        out[code] = {
            "name": fields[1],
            "price": _to_float(fields[3]),
            "prev_close": _to_float(fields[4]),
            "open": _to_float(fields[5]),
            "volume": _to_float(fields[6]),
            "bid1": _to_float(fields[9]),
            "ask1": _to_float(fields[19]),
            "date": date,
            "time": hhmmss,
            "high": _to_float(fields[33]),
            "low": _to_float(fields[34]),
        }
    return out


# ---------------------------------------------------------------- 东方财富
def _fetch_eastmoney(codes: list[str], timeout: float) -> dict[str, dict]:
    result: dict[str, dict] = {}
    fields = "f2,f3,f4,f12,f13,f14,f15,f16,f17,f18"
    for group in _chunks(codes):
        secids = []
        for code in group:
            mk = market_of(code)
            if mk == "sh":
                secids.append(f"1.{code}")
            elif mk == "sz":
                secids.append(f"0.{code}")
        if not secids:
            continue
        query = f"/api/qt/ulist.np/get?fltt=2&fields={fields}&secids=" + ",".join(secids)
        last_error: Exception | None = None
        for base in ("http://push2.eastmoney.com", "https://82.push2.eastmoney.com"):
            try:
                text = _http(base + query, timeout, "https://quote.eastmoney.com/").decode(
                    "utf-8", "replace"
                )
                data = json.loads(text)
                result.update(_parse_eastmoney(data))
                last_error = None
                break
            except Exception as exc:  # noqa: BLE001 - 换一个域名再试
                last_error = exc
        if last_error is not None and not result:
            raise last_error
    return result


def _parse_eastmoney(payload: dict) -> dict[str, dict]:
    out: dict[str, dict] = {}
    diff = ((payload or {}).get("data") or {}).get("diff") or []
    for item in diff:
        code = str(item.get("f12") or "")
        if not code:
            continue
        out[code] = {
            "name": str(item.get("f14") or ""),
            "price": _to_float(item.get("f2")),
            "prev_close": _to_float(item.get("f18")),
            "open": _to_float(item.get("f17")),
            "high": _to_float(item.get("f15")),
            "low": _to_float(item.get("f16")),
            "pct_change": _to_float(item.get("f3")),
        }
    return out


# ---------------------------------------------------------------- 同花顺
# 同花顺是券商客户端的同门（核新/同花顺），它报的价最贴近下单时看到的价，
# 所以拿它当第四家校验。缺点是：一次只能查一个代码，而且不认可转债（返回 404）。
THS_URL = "http://d.10jqka.com.cn/v6/realhead/hs_{code}/last.js"


def _fetch_ths(codes: list[str], timeout: float) -> dict[str, dict]:
    result: dict[str, dict] = {}
    if not codes:
        return result
    # 一次只能查一个，就并发查，别把一个一个等串起来
    with ThreadPoolExecutor(max_workers=min(8, len(codes))) as pool:
        futures = {pool.submit(_fetch_ths_one, code, timeout): code for code in codes}
        real_errors = 0
        for future in as_completed(futures):
            try:
                code, item = future.result()
            except Exception as exc:  # noqa: BLE001
                # 404 = 同花顺压根没有这个品种（可转债、逆回购都是这样），不算故障；
                # 别的错（超时、连不上）才是真故障
                if getattr(exc, "code", None) != 404:
                    real_errors += 1
                continue
            if item:
                result[code] = item
    if not result and real_errors:
        raise RuntimeError(f"{real_errors} 个代码都没查到")
    return result


def _fetch_ths_one(code: str, timeout: float) -> tuple[str, dict]:
    text = _http(THS_URL.format(code=code), timeout, "http://stockpage.10jqka.com.cn/").decode(
        "gbk", "replace"
    )
    return code, _parse_ths(text).get(code, {})


def _parse_ths(text: str) -> dict[str, dict]:
    """解析同花顺 quotebridge 返回。

    它是个"数字当键名"的接口，看着费劲，映射如下（已用新浪逐字段核对过）：
        5=代码 6=昨收 7=开盘 8=最高 9=最低 10=现价
        13=成交量(股) 19=成交额(元)
        24=买一价 25=买一量(股) 30=卖一价 31=卖一量(股)
        name=名称 updateTime="2026-11-02 11:30"
    """
    start, end = text.find("("), text.rfind(")")
    if start < 0 or end <= start:
        return {}
    try:
        payload = json.loads(text[start + 1: end])
    except json.JSONDecodeError:
        return {}
    items = (payload or {}).get("items") or {}
    code = str(items.get("5") or "")
    if not code:
        return {}

    stamp = str(items.get("updateTime") or "")          # 2026-11-02 11:30
    date = stamp[:10] if len(stamp) >= 10 else ""
    hhmm = stamp[11:16] if len(stamp) >= 16 else ""
    return {
        code: {
            "name": str(items.get("name") or ""),
            "price": _to_float(items.get("10")),
            "prev_close": _to_float(items.get("6")),
            "open": _to_float(items.get("7")),
            "high": _to_float(items.get("8")),
            "low": _to_float(items.get("9")),
            "volume": _to_float(items.get("13")),
            "amount": _to_float(items.get("19")),
            "bid1": _to_float(items.get("24")),
            "ask1": _to_float(items.get("30")),
            "date": date,
            "time": f"{hhmm}:00" if hhmm else "",
        }
    }


FETCHERS = {
    "sina": _fetch_sina,
    "tencent": _fetch_tencent,
    "eastmoney": _fetch_eastmoney,
    "ths": _fetch_ths,
}


RETRY_TIMES = 2          # 一家拉失败，马上再试一次（总共 2 次机会）
RETRY_WAIT_SEC = 0.3


class SourceHealth:
    """盯住每一家的连续失败情况，决定什么时候值得喊一嗓子。

    为什么要有这个：偶尔一次网络抖，重试一次就好了，没必要吓人。
    真挂了才报，报了之后也别每 3 秒刷一遍——那比不报还烦。

        * 第 1、2 次失败：重试；还是失败就先不吭声（只写进日志细节）
        * 连续 3 次都失败：屏幕上红一次「XX 失败」
        * 之后：安静，只在页脚显示状态，不再重复警告
        * 连续失败超过 10 分钟：认定它「已暂停」，页脚也不再红字闪眼
        * 恢复了：说一句「XX 恢复」
    """

    WARN_AFTER = 3          # 连续失败几次才开口
    PAUSE_AFTER_SEC = 600   # 连续失败多少秒之后当成"已暂停"

    def __init__(self) -> None:
        self.fails: dict[str, int] = {}
        self.since: dict[str, float] = {}
        self.warned: dict[str, bool] = {}
        self.paused: dict[str, bool] = {}
        self.last_error: dict[str, str] = {}

    # -------------------------------------------------------------- 记录
    def ok(self, name: str, logger: logging.Logger | None = None) -> None:
        was = self.fails.get(name, 0)
        if was and logger is not None:
            logger.info(
                "行情源 %s 恢复了（刚才连续失败 %d 次，持续 %d 秒）",
                name, was, int(time.monotonic() - self.since.get(name, time.monotonic())),
            )
        self.fails.pop(name, None)
        self.since.pop(name, None)
        self.warned.pop(name, None)
        self.paused.pop(name, None)
        self.last_error.pop(name, None)

    def fail(self, name: str, error: str, logger: logging.Logger | None = None) -> None:
        count = self.fails.get(name, 0) + 1
        self.fails[name] = count
        self.last_error[name] = error
        if name not in self.since:
            self.since[name] = time.monotonic()
        down = time.monotonic() - self.since[name]

        if count == self.WARN_AFTER and not self.warned.get(name):
            self.warned[name] = True
            if logger is not None:
                logger.warning(
                    "行情源 %s 连续 %d 次拉取失败，先不用它（另外几家还在）：%s",
                    name, count, error,
                )
        elif down >= self.PAUSE_AFTER_SEC and not self.paused.get(name):
            self.paused[name] = True
            if logger is not None:
                logger.warning(
                    "行情源 %s 已经连续失败 %d 分钟，当作暂停处理，不再重复提示：%s",
                    name, int(down / 60), error,
                )
        elif logger is not None:
            logger.debug("行情源 %s 第 %d 次失败：%s", name, count, error)

    # -------------------------------------------------------------- 查询
    def down_seconds(self, name: str) -> int:
        if name not in self.since:
            return 0
        return int(time.monotonic() - self.since[name])

    def state(self, name: str) -> str:
        """给页脚用的一句话状态。"""
        count = self.fails.get(name, 0)
        if not count:
            return "正常"
        if self.paused.get(name):
            return "已暂停"
        if count >= self.WARN_AFTER:
            return f"失败{max(1, self.down_seconds(name))}秒"
        return "重试中"

    def snapshot(self, sources) -> dict[str, str]:
        return {name: self.state(name) for name in sources}

    def ok_count(self, sources) -> int:
        return sum(1 for name in sources if not self.fails.get(name))


def _fetch_one(
    name: str, fetcher, codes: list[str], timeout: float,
    health: SourceHealth | None, logger: logging.Logger,
) -> dict[str, dict]:
    """拉一家；失败就原地再试一次。两次都不行才算真失败。"""
    last: Exception | None = None
    for attempt in range(RETRY_TIMES):
        try:
            data = fetcher(codes, timeout)
            if health is not None:
                health.ok(name, logger)
            return data
        except Exception as exc:  # noqa: BLE001 - 网络问题什么都能抛
            last = exc
            if attempt + 1 < RETRY_TIMES:
                logger.debug("行情源 %s 第 %d 次失败，马上重试：%s", name, attempt + 1, exc)
                time.sleep(RETRY_WAIT_SEC)
    assert last is not None
    text = f"{type(last).__name__}: {last}"
    if health is not None:
        health.fail(name, text, logger)
    else:
        logger.warning("行情源 %s 拉取失败：%s", name, text)
    raise last


def fetch_all(
    codes: list[str],
    sources: tuple[str, ...],
    timeout: float,
    deviation_pct: float,
    logger: logging.Logger,
    health: SourceHealth | None = None,
) -> tuple[dict[str, Quote], dict[str, str]]:
    """并发拉取，返回 (代码 -> 行情, 源名 -> 错误)。

    health 传进来时，失败只在"值得说"的时候才写日志（见 SourceHealth）。
    """
    raw: dict[str, dict] = {}
    errors: dict[str, str] = {}
    if not codes:
        return {}, {"": "标的清单是空的"}

    with ThreadPoolExecutor(max_workers=max(1, len(sources))) as pool:
        futures = {}
        for name in sources:
            fetcher = FETCHERS.get(name)
            if fetcher is None:
                errors[name] = "不认识的数据源"
                continue
            futures[pool.submit(_fetch_one, name, fetcher, codes, timeout, health, logger)] = name
        for future in as_completed(futures):
            name = futures[future]
            try:
                data = future.result()
                raw[name] = data
                logger.debug("行情源 %s 返回 %d 条", name, len(data))
            except Exception as exc:  # noqa: BLE001 - 单源失败不影响整体
                errors[name] = f"{type(exc).__name__}: {exc}"

    return _merge(codes, raw, deviation_pct, logger), errors


def _merge(
    codes: list[str],
    raw: dict[str, dict],
    deviation_pct: float,
    logger: logging.Logger,
) -> dict[str, Quote]:
    quotes: dict[str, Quote] = {}
    for code in codes:
        parts = {}
        for source, table in raw.items():
            item = table.get(code)
            if item and item.get("price", 0) > 0:
                parts[source] = item

        # 先剔掉离谱的：同一时刻同一只票，两家不该差 20%。差这么多只能是解析错了。
        if len(parts) >= 3:
            middle = statistics.median([item["price"] for item in parts.values()])
            if middle > 0:
                junk = [
                    source for source, item in parts.items()
                    if abs(item["price"] - middle) / middle * 100 > IMPLAUSIBLE_PCT
                ]
                for source in junk:
                    logger.warning(
                        "行情源 %s 报的 %s 价格 %.3f 明显不对（别的家 %.3f），这次丢掉不用",
                        source, code, parts[source]["price"], middle,
                    )
                    del parts[source]

        quote = Quote(code=code, market=market_of(code) or "?")
        quote.per_source = parts
        if not parts:
            quotes[code] = quote
            continue

        prices = [item["price"] for item in parts.values()]
        quote.price = statistics.median(prices)
        if len(prices) > 1:
            spread = max(prices) - min(prices)
            quote.deviation_pct = spread / quote.price * 100 if quote.price else 0.0
            quote.conflict = quote.deviation_pct > deviation_pct
            if quote.conflict:
                logger.warning(
                    "%s 各源价格打架：%s，偏差 %.3f%%",
                    code,
                    {s: d["price"] for s, d in parts.items()},
                    quote.deviation_pct,
                )
        prevs = [item["prev_close"] for item in parts.values() if item.get("prev_close", 0) > 0]
        if prevs:
            quote.prev_close = statistics.median(prevs)

        # 其余字段按 新浪 > 腾讯 > 东财 > 同花顺 的顺序取第一个有值的
        for source in ("sina", "tencent", "eastmoney", "ths"):
            item = parts.get(source)
            if not item:
                continue
            for name, attr in (
                ("name", "name"),
                ("open", "open"),
                ("high", "high"),
                ("low", "low"),
                ("bid1", "bid1"),
                ("ask1", "ask1"),
                ("volume", "volume"),
                ("amount", "amount"),
                ("date", "date"),
                ("time", "time"),
            ):
                if not getattr(quote, attr) and item.get(name):
                    setattr(quote, attr, item[name])
            if quote.name and quote.date and quote.bid1 and quote.ask1:
                break

        quotes[code] = quote
    return quotes