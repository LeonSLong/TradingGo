# -*- coding: utf-8 -*-
"""行情源：通达信为主，同花顺兜底。

取数顺序（每个接口都是这个优先级）：
  1. `tdx`    —— 本机通达信客户端（tdx_service.py, 8000）：最快、字段最全
  2. `tdxapi` —— 通达信服务器协议（bin/tdxapi.exe, 8001）：客户端没开也能用，
                 分钟 K 线、分笔成交、完整五档、板块、统计都靠它
  3. `ths`    —— 同花顺网页（只在前面两个都拿不到时兜一把；指数它不支持）

数据口径（踩过的坑，别改）：
  · 客户端：Volume/Inside/Outside 单位「手」→ ×100 才是「份」；Amount 是「万元」→ ×10000
  · 服务器协议：价格「厘」×0.001，成交量「手」×100，成交额「厘」×0.001
  · 五档挂单量统一是「手」

对外接口：
  get_quotes() / get_kline() / get_depth() / get_intraday() / get_indices()
  get_breadth() / search() / extras()
"""

from __future__ import annotations

import json
import logging
import statistics
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

SOURCE_LABELS = {"tdx": "通达信", "tdxapi": "服务器协议", "ths": "同花顺"}
CONFLICT_PCT = 0.5        # 两家报价差超过这个百分比就算"打架"
quote_cache: dict[str, tuple[float, dict]] = {}
kline_cache: dict[str, tuple[float, dict]] = {}
extra_cache: dict[str, tuple[float, dict]] = {}
cache_lock = threading.Lock()

log = logging.getLogger("feed")


# ------------------------------------------------------------------ 工具


def split_symbol(symbol: str) -> tuple[str, str]:
    """'000001.SH' -> ('000001', 'sh')；也接受 'sh000001' 或 '000001'。"""
    raw = (symbol or "").strip().upper()
    if "." in raw:
        code, ex = raw.split(".", 1)
        return code, "sh" if ex in ("SH", "SS") else "sz"
    if raw[:2] in ("SH", "SZ") and len(raw) == 8:
        return raw[2:], raw[:2].lower()
    return raw, "sh" if raw.startswith(("6", "5", "9", "000001")) else "sz"


def src_code(symbol: str) -> str:
    code, ex = split_symbol(symbol)
    return ex + code


def is_index(symbol: str) -> bool:
    code, ex = split_symbol(symbol)
    return code.startswith("399") or (ex == "sh" and code.startswith(("000", "880", "950")))


def _f(v, default: float = 0.0) -> float:
    try:
        f = float(v)
        return f if f == f else default
    except (TypeError, ValueError):
        return default


# 同花顺是网页源，必须绕开系统代理（VPN 一开，代理端口就在）
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")


def _http(url: str, timeout: float, referer: str | None = None, encoding: str = "gbk") -> str:
    headers = {"User-Agent": UA, "Accept": "*/*"}
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    with _OPENER.open(req, timeout=timeout) as resp:
        return resp.read().decode(encoding, "replace")


# ------------------------------------------------------------------ 搜索
# 通达信客户端最准（和客户端排序一致），它没开就让同花顺顶上。


def search(keyword: str, limit: int = 12, timeout: float = 5.0) -> list[dict]:
    word = (keyword or "").strip()
    if not word:
        return []
    try:
        from . import tdxfeed

        items = tdxfeed.search(word)
        if items:
            return [{"symbol": i["symbol"], "code": i["code"], "name": i["name"]}
                    for i in items[:limit]]
    except Exception:
        pass
    try:
        from . import ths_web

        items = ths_web.suggest(word, limit)
        if items:
            return items
    except Exception:
        pass
    return []


# ------------------------------------------------------------------ 快照


@dataclass
class SourceQuote:
    source: str
    name: str
    price: float
    prev_close: float
    open: float
    high: float
    low: float
    volume: float = 0.0
    amount: float = 0.0
    turnover: float = 0.0      # 换手率 %
    amplitude: float = 0.0     # 振幅 %
    extra: dict = field(default_factory=dict)   # 通达信独有的那些字段


EXTRA_KEYS = (
    "inside", "outside", "iopv", "avgPrice", "upHome", "downHome", "isT0",
    "limitUp", "limitDown", "volumeRatio", "orderImbalance", "marketCap",
    "floatCap", "nowVol",
)


def fetch_tdx_quotes(symbols: list[str], timeout: float = 4.0) -> dict[str, SourceQuote]:
    """本机通达信客户端。没开就返回空，由服务器协议接上。"""
    from . import tdxfeed

    out: dict[str, SourceQuote] = {}
    for symbol, q in (tdxfeed.quotes(symbols) or {}).items():
        out[symbol] = SourceQuote(
            source="tdx",
            name=q.get("name") or "",
            price=_f(q.get("price")),
            prev_close=_f(q.get("prevClose")),
            open=_f(q.get("open")),
            high=_f(q.get("high")),
            low=_f(q.get("low")),
            volume=_f(q.get("volume")),
            amount=_f(q.get("amount")),
            turnover=_f(q.get("turnover")),
            amplitude=_f(q.get("amplitude")),
            extra={k: q.get(k) for k in EXTRA_KEYS if q.get(k) not in (None, 0, "")},
        )
    return out


def fetch_tdxapi_quotes(symbols: list[str], timeout: float = 4.0) -> dict[str, SourceQuote]:
    """通达信服务器协议。客户端没开时靠它撑住。"""
    from . import tdxapi

    out: dict[str, SourceQuote] = {}
    for symbol, q in (tdxapi.quotes(symbols) or {}).items():
        prev = _f(q.get("prevClose"))
        high, low = _f(q.get("high")), _f(q.get("low"))
        out[symbol] = SourceQuote(
            source="tdxapi",
            name=q.get("name") or "",
            price=_f(q.get("price")),
            prev_close=prev,
            open=_f(q.get("open")),
            high=high,
            low=low,
            volume=_f(q.get("volume")),
            amount=_f(q.get("amount")),
            turnover=_f(q.get("turnover")),
            amplitude=round((high - low) / prev * 100, 2) if prev and high and low else 0.0,
            extra={k: q.get(k) for k in EXTRA_KEYS if q.get(k) not in (None, 0, "")},
        )
    return out


def fetch_ths_quotes(symbols: list[str], timeout: float = 4.0) -> dict[str, SourceQuote]:
    """同花顺网页（兜底）。只认股票/ETF，指数和转债会失败，失败就跳过。"""
    from . import ths_web

    out: dict[str, SourceQuote] = {}
    for symbol in symbols:
        if is_index(symbol):
            continue
        try:
            item = ths_web.quote(symbol, timeout)
        except Exception:
            continue
        if not item or not item.get("price"):
            continue
        out[symbol] = SourceQuote(
            source="ths",
            name=item.get("name") or "",
            price=_f(item.get("price")),
            prev_close=_f(item.get("prevClose")),
            open=_f(item.get("open")),
            high=_f(item.get("high")),
            low=_f(item.get("low")),
            volume=_f(item.get("volume")),
            amount=_f(item.get("amount")),
        )
    return out


SOURCES = {
    "tdx": fetch_tdx_quotes,
    "tdxapi": fetch_tdxapi_quotes,
    "ths": fetch_ths_quotes,
}


def _merge(symbols: list[str], per_source: dict[str, dict[str, SourceQuote]],
           skipped: set[str] | None = None) -> dict[str, dict]:
    merged: dict[str, dict] = {}
    health = {}
    skipped = skipped or set()
    for name, data in per_source.items():
        health[name] = "skip" if name in skipped else ("ok" if data else "fail")

    for symbol in symbols:
        rows = [per_source[n][symbol] for n in per_source if symbol in per_source[n]]
        if not rows:
            continue
        prices = [r.price for r in rows if r.price > 0]
        if not prices:
            continue
        median = statistics.median(prices)
        good = [r for r in rows if r.price > 0 and abs(r.price - median) / median * 100 <= CONFLICT_PCT]
        if not good:
            good = rows

        # 优先级：客户端 > 服务器协议 > 同花顺
        base = next((r for r in good if r.source == "tdx"), None) \
            or next((r for r in good if r.source == "tdxapi"), None) \
            or max(good, key=lambda r: r.volume)
        good_prices = [r.price for r in good]
        spread = (max(good_prices) - min(good_prices)) / median * 100 if len(good_prices) > 1 else 0.0

        prev = base.prev_close or median
        amp = base.amplitude
        if not amp and prev and base.high and base.low:
            amp = (base.high - base.low) / prev * 100
        tv = next((r for r in good if r.turnover), None)
        merged[symbol] = {
            "symbol": symbol,
            "name": next((r.name for r in rows if r.name), base.name),
            "price": round(base.price, 4),
            "prevClose": round(prev, 4),
            "open": round(base.open, 4),
            "high": round(base.high, 4),
            "low": round(base.low, 4),
            "volume": base.volume,
            "amount": base.amount,
            "turnover": round(tv.turnover, 2) if tv else 0.0,
            "amplitude": round(amp, 2),
            "change": round(base.price - prev, 4),
            "changePct": round((base.price - prev) / prev * 100, 2) if prev else 0.0,
            "sources": [r.source for r in good],
            "spreadPct": round(spread, 3),
            "conflict": spread > CONFLICT_PCT,
            "base": base.source,
            "extra": base.extra or {},
        }
    return {"quotes": merged, "health": health}


def get_quotes(symbols: list[str], timeout: float = 4.0, ttl: float = 1.0) -> dict:
    key = ",".join(sorted(symbols))
    now = time.time()
    with cache_lock:
        hit = quote_cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]

    per_source: dict[str, dict[str, SourceQuote]] = {}
    errors: dict[str, str] = {}
    skipped: set[str] = set()
    timings: dict[str, int] = {}
    threads = []

    def run(name, fn, targets):
        if not targets:
            per_source[name] = {}
            skipped.add(name)
            return
        started = time.time()
        try:
            per_source[name] = fn(targets, timeout)
        except Exception as exc:
            per_source[name] = {}
            errors[name] = f"{type(exc).__name__}: {exc}"
        timings[name] = int((time.time() - started) * 1000)

    # 客户端和服务器协议并发；同花顺只有在两个通达信都空着时才出动（省得白等）
    for name in ("tdx", "tdxapi"):
        thread = threading.Thread(target=run, args=(name, SOURCES[name], symbols), daemon=True)
        thread.start()
        threads.append(thread)
    for thread in threads:
        thread.join(timeout + 1)

    if not any(per_source.get(n) for n in ("tdx", "tdxapi")):
        run("ths", SOURCES["ths"], symbols)
    else:
        per_source["ths"] = {}
        skipped.add("ths")

    result = _merge(symbols, per_source, skipped)
    result["at"] = time.strftime("%H:%M:%S")
    result["sources"] = [
        {
            "name": name,
            "label": SOURCE_LABELS.get(name, name),
            "state": result["health"].get(name, "fail"),
            "ms": timings.get(name, 0),
            "count": len(per_source.get(name, {})),
        }
        for name in SOURCES
    ]
    if errors:
        result["errors"] = errors
    with cache_lock:
        quote_cache[key] = (now, result)
    return result


# ------------------------------------------------------------------ 底栏指数

# 顺序就是底栏从左到右的顺序（纳指原来走新浪，已按要求去掉）
INDEX_BAR = (
    ("ths_all", "同花顺全指"),
    ("sh", "沪指"),
    ("sz", "深指"),
    ("kc", "科创综指"),
)
A_INDEX_CODES = {"sh": "000001.SH", "sz": "399001.SZ", "kc": "000680.SH"}


def _cached_extra(key: str, ttl: float, fn) -> dict | None:
    now = time.time()
    with cache_lock:
        hit = extra_cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    value = fn()
    if value:
        with cache_lock:
            extra_cache[key] = (now, value)
    return value


def _ths_own_index(code: str = "883957", timeout: float = 5.0) -> dict | None:
    """同花顺自己编的指数（883957 这类），通达信体系里没有，只能问同花顺。"""
    try:
        text = _http(
            f"http://d.10jqka.com.cn/v6/realhead/48_{code}/last.js",
            timeout,
            f"http://stockpage.10jqka.com.cn/{code}/",
        )
    except Exception:
        return None
    start = text.find("{")
    if start < 0:
        return None
    try:
        payload = json.loads(text[start : text.rfind("}") + 1])
    except Exception:
        return None
    item = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(item, dict):
        return None
    price = _f(str(item.get("10", "")))
    prev = _f(str(item.get("6", "")))
    if price <= 0 or prev <= 0:
        return None
    return {"price": price, "changePct": round((price - prev) / prev * 100, 2)}


def get_indices(ttl: float = 3.0) -> dict:
    """底栏那四个指数：名字、点数、当天涨跌幅。取不到的留 None，界面显示 --。"""
    quotes = get_quotes(list(A_INDEX_CODES.values()), ttl=ttl).get("quotes") or {}
    ths_all = _cached_extra("ths_all", 8.0, _ths_own_index)

    items = []
    for key, label in INDEX_BAR:
        row = {"key": key, "name": label, "price": None, "changePct": None}
        if key == "ths_all":
            row.update(ths_all or {})
        else:
            quote = quotes.get(A_INDEX_CODES[key])
            if quote:
                row["price"] = quote.get("price")
                row["changePct"] = quote.get("changePct")
        row["name"] = label
        items.append(row)
    return {"items": items, "at": time.strftime("%H:%M:%S")}


# ---------------------------------------------------------------- 涨跌家数


def _breadth_tdx() -> dict:
    """每个指数里有多少只涨/跌。通达信快照直接带 UpHome/DownHome。"""
    quotes = get_quotes(list(A_INDEX_CODES.values()), ttl=3.0).get("quotes") or {}
    out = {}
    for key, symbol in A_INDEX_CODES.items():
        extra = (quotes.get(symbol) or {}).get("extra") or {}
        up = int(_f(extra.get("upHome")))
        down = int(_f(extra.get("downHome")))
        if up or down:
            out[key] = {"up": up, "flat": 0, "down": down}
    return out


def get_breadth(ttl: float = 10.0) -> dict:
    """底栏指数悬停时那根柱状图：各指数涨/跌家数。

    通达信只给「涨」「跌」两头的家数，没有「平」也没有 23 档分布，
    所以 dist 一律给空数组（前端会自己隐藏那根分布图）。
    """
    per = _cached_extra("breadth", ttl, _breadth_tdx) or {}
    out = {}
    for key, _label in INDEX_BAR:
        if key == "ths_all":
            # 沪市里已经包含科创板，所以只加「沪 + 深」，别把科创再加一遍
            up = int((per.get("sh") or {}).get("up", 0)) + int((per.get("sz") or {}).get("up", 0))
            down = int((per.get("sh") or {}).get("down", 0)) + int((per.get("sz") or {}).get("down", 0))
            out[key] = {"up": up, "flat": 0, "down": down, "dist": []}
        elif key in per:
            out[key] = dict(per[key], dist=[])
    return {"items": out, "at": time.strftime("%H:%M:%S")}


# ---------------------------------------------------------------- 五档 / 分笔


def get_depth(symbol: str, ttl: float = 2.0) -> dict:
    """五档挂单 + 成交明细（单位：手）。

    五档：客户端能凑几档算几档，不够就找服务器协议补满 5 档。
    分笔：通达信客户端免费版没有，走服务器协议。
    """
    key = "depth:" + symbol
    now = time.time()
    with cache_lock:
        hit = extra_cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]

    result = {"symbol": symbol, "bids": [], "asks": [], "ticks": [],
              "at": time.strftime("%H:%M:%S"), "ok": False}

    try:
        from . import tdxfeed

        quote = (tdxfeed.quotes([symbol]) or {}).get(symbol) or {}
        bids = [b for b in (quote.get("bids") or []) if b.get("price")]
        asks = [a for a in (quote.get("asks") or []) if a.get("price")]
        if bids or asks:
            result["bids"], result["asks"] = bids, asks
            result["depthSource"] = "tdx"
            for field in ("inside", "outside", "iopv"):
                if quote.get(field) not in (None, 0):
                    result[field] = quote[field]
    except Exception:
        pass

    if len(result["bids"]) < 5:
        try:
            from . import tdxapi

            full = tdxapi.depth(symbol)
            if full and len(full.get("bids") or []) > len(result["bids"]):
                result["bids"] = full["bids"]
                result["asks"] = full["asks"]
                result["depthSource"] = "tdx-server"
        except Exception:
            pass

    try:
        from . import tdxapi

        result["ticks"] = tdxapi.trade(symbol, 40)
    except Exception:
        pass

    result["ok"] = bool(result["bids"] or result["ticks"])
    with cache_lock:
        extra_cache[key] = (now, result)
    return result


# ---------------------------------------------------------------- 今日分时


def _ths_minute(code: str = "883957", timeout: float = 6.0) -> dict:
    """同花顺自家指数的分时：data 是 0930,价格,量,均价,额;0931,... 这种串。"""
    try:
        text = _http(
            f"http://d.10jqka.com.cn/v6/time/48_{code}/last.js",
            timeout,
            f"http://stockpage.10jqka.com.cn/{code}/",
        )
    except Exception:
        return {}
    start = text.find("{")
    if start < 0:
        return {}
    try:
        payload = json.loads(text[start : text.rfind("}") + 1])
    except Exception:
        return {}
    block = payload.get(f"48_{code}") or {}
    bars = []
    for chunk in str(block.get("data") or "").split(";"):
        parts = chunk.split(",")
        if len(parts) < 2:
            continue
        clock = parts[0].strip()
        price = _f(parts[1])
        if len(clock) != 4 or price <= 0:
            continue
        bars.append({"t": clock[:2] + ":" + clock[2:], "c": price})
    if not bars:
        return {}
    return {"bars": bars, "prevClose": _f(str(block.get("pre") or "")),
            "day": str(block.get("date") or "")}


def _tdxapi_minute(symbol: str) -> dict:
    """用服务器协议的 1 分钟 K 线拼出今天的分时。"""
    from . import tdxapi

    bars = tdxapi.kline(symbol, "1分", 300)
    if not bars:
        return {}
    day = bars[-1]["t"][:10]
    today = [b for b in bars if b["t"][:10] == day]
    return {"bars": [{"t": b["t"][11:16], "c": b["c"], "v": b["v"]} for b in today],
            "day": day}


def get_intraday(key: str, ttl: float = 10.0) -> dict:
    """今日分时。key 可以是底栏那四个指数，也可以是一只股票（如 600519.SH）。"""
    label = dict(INDEX_BAR).get(key)
    if not label and "." in str(key):
        label = key

    cache_key = "intraday:" + key
    now = time.time()
    with cache_lock:
        hit = extra_cache.get(cache_key)
        if hit and now - hit[0] < ttl:
            return hit[1]

    opening = 0.0
    prev = 0.0
    if key == "ths_all":
        raw = _ths_minute("883957")
        prev = raw.get("prevClose") or 0.0
        name = dict(INDEX_BAR).get(key, key)
    else:
        symbol = A_INDEX_CODES.get(key, key)
        raw = _tdxapi_minute(symbol)
        quote = (get_quotes([symbol], ttl=ttl).get("quotes") or {}).get(symbol) or {}
        prev = quote.get("prevClose") or 0.0
        opening = quote.get("open") or 0.0
        name = quote.get("name") or label or symbol

    bars = raw.get("bars") or []
    # 服务器给的 1 分钟线从 09:31 开始，补一个 09:30 的开盘点，分时线才是完整一天
    if opening and bars and bars[0]["t"] == "09:31":
        bars.insert(0, {"t": "09:30", "c": opening, "v": 0})
    price = bars[-1]["c"] if bars else None
    if not prev and bars:
        prev = bars[0]["c"]
    result = {
        "key": key,
        "name": name,
        "day": raw.get("day") or "",
        "prevClose": round(prev, 4) if prev else None,
        "price": round(price, 4) if price else None,
        "changePct": round((price - prev) / prev * 100, 2) if price and prev else None,
        "bars": bars,
        "count": len(bars),
        "at": time.strftime("%H:%M:%S"),
    }
    if bars:
        with cache_lock:
            extra_cache[cache_key] = (now, result)
    return result


# ------------------------------------------------------------------ K线

PERIOD_MAP = {
    "1分": "1分", "5分": "5分", "15分": "15分", "1小时": "1小时",
    "日线": "日线", "周线": "周线", "月线": "月线",
}
MINUTE_PERIODS = ("1分", "5分", "15分", "1小时")


def get_kline(symbol: str, period: str = "日线", count: int = 400, ttl: float = 30.0) -> dict:
    key = f"{symbol}|{period}|{count}"
    now = time.time()
    with cache_lock:
        hit = kline_cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]

    period = PERIOD_MAP.get(period, "日线")
    result = {"symbol": symbol, "period": period, "bars": [],
              "source": "", "checked": [], "conflict": False}

    def client_bars():
        try:
            from . import tdxfeed

            code = tdxfeed.PERIOD_CODE.get(period)
            if code and tdxfeed.supported(symbol):
                return tdxfeed.kline(symbol, code, count)
        except Exception as exc:
            log.warning("客户端K线失败：%s", exc)
        return []

    def server_bars():
        try:
            from . import tdxapi

            return tdxapi.kline(symbol, period, count)
        except Exception as exc:
            log.warning("服务器K线失败：%s", exc)
        return []

    if period in MINUTE_PERIODS:
        # 分钟线客户端没有 L2 权限，只能走服务器协议
        bars = server_bars()
        result.update(bars=bars, source="tdx-server" if bars else "",
                      checked=["tdx-server"] if bars else [])
    else:
        client = client_bars()
        server = server_bars()
        checked = [n for n, rows in (("tdx", client), ("tdx-server", server)) if rows]
        if client and server:
            idx = -2 if len(client) >= 2 else -1
            ref_day = client[idx]["t"]
            by_day = {b["t"]: b["c"] for b in server}
            ref = by_day.get(ref_day)
            if ref:
                diff = abs(client[idx]["c"] - ref) / max(ref, 1e-6) * 100
                result["conflict"] = diff > CONFLICT_PCT
                result["diffPct"] = round(diff, 3)
        bars = client or server
        result.update(bars=bars, source="tdx" if client else ("tdx-server" if server else ""),
                      checked=checked)

    result["count"] = len(result["bars"])
    with cache_lock:
        kline_cache[key] = (now, result)
    return result


# ---------------------------------------------------------------- 全字段


# 常用指标名 -> 通达信公式源码（直接写源码也行，这个是图省事）
FORMULAS = {
    "MA5": "MA(C,5);", "MA10": "MA(C,10);", "MA20": "MA(C,20);", "MA60": "MA(C,60);",
    "EMA12": "EMA(C,12);",
    "BOLL": "MID:MA(C,20);UPPER:MID+2*STD(C,20);LOWER:MID-2*STD(C,20);",
    "MACD": "DIF:EMA(C,12)-EMA(C,26);DEA:EMA(DIF,9);MACD:(DIF-DEA)*2;",
    "KDJ": ("RSV:=(C-LLV(L,9))/(HHV(H,9)-LLV(L,9))*100;"
            "K:SMA(RSV,3,1);D:SMA(K,3,1);J:3*K-2*D;"),
    "RSI": ("LC:=REF(C,1);RSI1:SMA(MAX(C-LC,0),6,1)/SMA(ABS(C-LC),6,1)*100;"
            "RSI2:SMA(MAX(C-LC,0),12,1)/SMA(ABS(C-LC),12,1)*100;"),
    "ATR": "TR:=MAX(MAX(H-L,ABS(H-REF(C,1))),ABS(L-REF(C,1)));ATR:MA(TR,14);",
    "WR": "WR:100*(HHV(H,14)-C)/(HHV(H,14)-LLV(L,14));",
    "CCI": "TYP:=(H+L+C)/3;CCI:(TYP-MA(TYP,14))/(0.015*AVEDEV(TYP,14));",
    "OBV": "OBV:SUM(IF(C>REF(C,1),V,IF(C<REF(C,1),-V,0)),0);",
    "VR": "VR:SUM(IF(C>REF(C,1),V,0),26)/SUM(IF(C<REF(C,1),V,0),26)*100;",
    "DMI": ("HD:=H-REF(H,1);LD:=REF(L,1)-L;"
            "DMP:=SUM(IF(HD>0&&HD>LD,HD,0),14);DMM:=SUM(IF(LD>0&&LD>HD,LD,0),14);"
            "PDI:DMP*100/SUM(TR:=MAX(MAX(H-L,ABS(H-REF(C,1))),ABS(L-REF(C,1))),14);"
            "MDI:DMM*100/SUM(TR,14);ADX:MA(ABS(MDI-PDI)/(MDI+PDI)*100,6);"),
}


def formula(symbol: str, src: str, period: str = "1d", count: int = 120,
            return_count: int = 3) -> dict:
    """跑通达信公式（228 个内置公式名都认，也可以直接写源码）。"""
    text = (src or "").strip()
    if text.upper() in FORMULAS:
        text = FORMULAS[text.upper()]
    try:
        from . import tdxfeed

        return tdxfeed.formula(symbol, text, period, count, return_count)
    except Exception as exc:
        return {"ok": 0, "error": "%s: %s" % (type(exc).__name__, exc)}


def formulas() -> dict:
    """可用的公式名字表（前端做下拉用）。"""
    return {k: v for k, v in sorted(FORMULAS.items())}


def extras(symbol: str) -> dict:
    """把这只票能读到的所有指标一次性给出来（客户端优先，服务器协议补）。"""
    out = {"symbol": symbol, "source": {}, "quote": {}, "more": {}, "info": {},
           "finance": {}, "stat": {}}
    try:
        from . import tdxfeed

        quote = (tdxfeed.quotes([symbol]) or {}).get(symbol) or {}
        if quote:
            out["source"]["quote"] = "tdx"
            out["quote"] = quote
        more = (tdxfeed.more([symbol]) or {}).get(symbol) or {}
        if more:
            out["source"]["more"] = "tdx"
            out["more"] = more
        info = (tdxfeed.info([symbol]) or {}).get(symbol) or {}
        if info:
            out["source"]["info"] = "tdx"
            out["info"] = info
    except Exception:
        pass

    if not out["quote"]:
        try:
            from . import tdxapi

            quote = (tdxapi.quotes([symbol]) or {}).get(symbol) or {}
            if quote:
                out["source"]["quote"] = "tdxapi"
                out["quote"] = quote
        except Exception:
            pass

    try:
        from . import tdxapi

        fin = tdxapi.finance(symbol)
        if fin:
            out["source"]["finance"] = "tdxapi"
            out["finance"] = fin
        code = str(symbol).split(".")[0]
        row = (tdxapi.stat() or {}).get(code)
        if row:
            out["source"]["stat"] = "tdxapi"
            out["stat"] = row
            # 这几个是文档里标注「已核验」的字段，直接用
            out["fundamental"] = {
                "peTTM": row.get("PETTM"),
                "peStatic": row.get("PEStatic"),
                "dividendYield": row.get("DivYield"),
                "trendDays": row.get("TrendDays"),
                "chg5": row.get("Chg5"),
                "chg10": row.get("Chg10"),
                "chg20": row.get("Chg20"),
                "chg60": row.get("Chg60"),
                "chgYTD": row.get("ChgYTD"),
            }
    except Exception:
        pass

    return out