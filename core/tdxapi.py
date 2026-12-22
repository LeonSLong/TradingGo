# -*- coding: utf-8 -*-
"""通达信服务器协议客户端（连本机 8001 端口的 tdxapi.exe）。

用途：本机通达信客户端（tqcenter）拿不到的东西——**分钟 K 线**、分笔成交、
板块、全市场统计——从这里取。同时也是交叉验证的第二条独立通道：
同一根 K 线，客户端和服务器各算一遍，对不上就报警。

对外：
    health()                        -> dict
    kline(symbol, period, count)    -> [{t,o,h,l,c,v}]    period 用中文周期
    minute(symbol)                  -> 当日分时
    trade(symbol, count)            -> 分笔成交
"""

from __future__ import annotations

import json
import statistics
import threading
import time
import urllib.parse
import urllib.request

BASE = "http://127.0.0.1:8001"
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

_lock = threading.Lock()
_health = {"at": 0.0, "ok": False}

PERIOD_PATH = {
    "1分": "minute", "5分": "5minute", "15分": "15minute",
    "1小时": "60minute", "日线": "day", "周线": "week", "月线": "month",
}


def _get(path: str, params: dict | None = None, timeout: float = 8.0) -> dict:
    url = BASE + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with OPENER.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def health(ttl: float = 5.0) -> dict:
    now = time.time()
    with _lock:
        if now - _health["at"] < ttl:
            return dict(_health)
    info = {"at": now, "ok": False}
    try:
        raw = _get("/", timeout=2.0)
        info["ok"] = int(raw.get("code", -1)) == 0
    except Exception as exc:
        info["error"] = "%s: %s" % (type(exc).__name__, exc)
    with _lock:
        _health.update(info)
    return dict(info)


def available() -> bool:
    return health().get("ok", False)


# ---------------------------------------------------------------- 代码/字段

def _code(symbol: str) -> str:
    """600519.SH -> sh600519"""
    text = str(symbol or "").upper()
    if "." in text:
        code, ex = text.split(".", 1)
        return ("sh" if ex in ("SH", "SS") else "sz") + code
    if text[:2] in ("SH", "SZ"):
        return text.lower()
    return ("sh" if text.startswith(("6", "5", "9")) else "sz") + text


# ---------------------------------------------------------------- 单位校准
# 实测（2026-11-21，510300.SH 日线对账）：
#   价格字段 = 厘（元×1000）   例：4018 -> 4.018 元
#   成交量   = 手（×100=份）   例：45417168 -> 4541716992 份
#   成交额   = 厘（×0.001=元） 例：18175531008000 -> 18175531300 元
PRICE_SCALE = 0.001
VOLUME_SCALE = 100.0
AMOUNT_SCALE = 0.001


def _pick(row: dict, *names):
    for name in names:
        if name in row:
            return row[name]
        low = name.lower()
        for key in row:
            if key.lower() == low:
                return row[key]
    return None


def _f(v, default=0.0) -> float:
    try:
        f = float(v)
        return f if f == f else default
    except (TypeError, ValueError):
        return default


def _rows(payload) -> list:
    data = payload.get("data")
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("List", "list", "bars", "Items"):
            if isinstance(data.get(key), list):
                return data[key]
        return [data]
    return []


def _scale(bars: list[dict]) -> float:
    """保留这个函数名给老调用方；现在单位固定是厘，直接给系数。"""
    return PRICE_SCALE


def kline(symbol: str, period: str, count: int = 400) -> list[dict]:
    """period 用中文（1分/5分/15分/1小时/日线/周线/月线）。取不到返回空列表。"""
    kind = PERIOD_PATH.get(period)
    if not kind or not available():
        return []
    code = _code(symbol)
    index = str(symbol).split(".")[0].startswith(("000", "399", "880", "999"))
    path = "/index/%s" % kind if index else "/kline/%s" % kind
    try:
        payload = _get(path, {"code": code, "start": 0, "count": min(count, 800)},
                       timeout=10.0)
    except Exception:
        return []
    if int(payload.get("code", -1)) != 0:
        return []
    raw = _rows(payload)
    bars = []
    for row in raw:
        if not isinstance(row, dict):
            continue
        stamp = _pick(row, "Time", "time", "Date", "date")
        close = _f(_pick(row, "Close", "close"))
        if not stamp or not close:
            continue
        bars.append({
            "t": str(stamp).replace("T", " ")[:19],
            "o": round(_f(_pick(row, "Open", "open")) * PRICE_SCALE, 4),
            "h": round(_f(_pick(row, "High", "high")) * PRICE_SCALE, 4),
            "l": round(_f(_pick(row, "Low", "low")) * PRICE_SCALE, 4),
            "c": round(close * PRICE_SCALE, 4),
            "v": _f(_pick(row, "Volume", "volume")) * VOLUME_SCALE,
        })
    bars.sort(key=lambda b: b["t"])
    return bars


def quotes(symbols: list[str]) -> dict[str, dict]:
    """服务器协议的实时快照（客户端没开时用它顶）。给全 5 档 + 内外盘。"""
    codes = [_code(s) for s in symbols if s]
    if not codes or not available():
        return {}
    try:
        payload = _get("/quote", {"codes": ",".join(codes)}, timeout=10.0)
    except Exception:
        return {}
    if int(payload.get("code", -1)) != 0:
        return {}
    data = payload.get("data")
    rows = data if isinstance(data, list) else ([data] if isinstance(data, dict) else [])
    out = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        code = str(row.get("Code") or "")
        ex = int(_f(row.get("Exchange"), -1))
        if not code:
            continue
        symbol = "%s.%s" % (code, {1: "SH", 2: "BJ"}.get(ex, "SZ"))
        k = row.get("Kline") or {}
        price = _f(_pick(k, "Close")) * PRICE_SCALE
        prev = _f(_pick(k, "Last")) * PRICE_SCALE
        if not price:
            continue
        bids, asks = [], []
        for lv in row.get("BuyLevel") or []:
            p = _f(lv.get("Price")) * PRICE_SCALE
            if p:
                bids.append({"price": round(p, 4), "lots": _f(lv.get("Number"))})
        for lv in row.get("SellLevel") or []:
            p = _f(lv.get("Price")) * PRICE_SCALE
            if p:
                asks.append({"price": round(p, 4), "lots": _f(lv.get("Number"))})
        out[symbol] = {
            "symbol": symbol,
            "name": "",
            "price": round(price, 4),
            "prevClose": round(prev, 4),
            "open": round(_f(_pick(k, "Open")) * PRICE_SCALE, 4),
            "high": round(_f(_pick(k, "High")) * PRICE_SCALE, 4),
            "low": round(_f(_pick(k, "Low")) * PRICE_SCALE, 4),
            "volume": _f(_pick(k, "Volume")) * VOLUME_SCALE,
            "amount": _f(_pick(k, "Amount")) * AMOUNT_SCALE,
            "turnover": 0.0,
            "amplitude": 0.0,
            "change": round(price - prev, 4) if prev else 0.0,
            "changePct": round((price - prev) / prev * 100, 2) if prev else 0.0,
            "inside": _f(row.get("InsideDish")) * VOLUME_SCALE,
            "outside": _f(row.get("OuterDisc")) * VOLUME_SCALE,
            "nowVol": _f(row.get("Intuition")),
            "upHome": int(_f(_pick(k, "UpCount"))),
            "downHome": int(_f(_pick(k, "DownCount"))),
            "bids": bids,
            "asks": asks,
            "extra": {},
        }
    return out


def finance(symbol: str) -> dict:
    """财务/基本面（流通股本、总股本、上市日期、行业…）。"""
    if not available():
        return {}
    code, ex = (str(symbol).split(".") + [""])[:2]
    try:
        payload = _get("/finance", {"exchange": ex.lower(), "code": code}, timeout=10.0)
    except Exception:
        return {}
    return payload.get("data") or {} if int(payload.get("code", -1)) == 0 else {}


def stat() -> dict:
    """全市场逐股统计（PE_TTM / 静态PE / 股息率 / 连涨跌天数 / 5·20·60日涨幅 / YTD）。"""
    if not available():
        return {}
    try:
        payload = _get("/tdx/stat", timeout=25.0)
    except Exception:
        return {}
    rows = payload.get("data") or []
    out = {}
    for row in rows if isinstance(rows, list) else []:
        code = str(row.get("Code") or "")
        if code:
            out[code] = row
    return out


def blocks() -> list[dict]:
    """板块列表 + 成分股。"""
    if not available():
        return []
    try:
        payload = _get("/block/data", {"file": "block_gn.dat"}, timeout=25.0)
    except Exception:
        return []
    rows = payload.get("data") or []
    return rows if isinstance(rows, list) else []


def depth(symbol: str) -> dict:
    """五档报价。服务器协议给全 5 档（本机客户端免费版只有第 1 档）。"""
    if not available():
        return {}
    try:
        payload = _get("/quote", {"codes": _code(symbol)}, timeout=8.0)
    except Exception:
        return {}
    if int(payload.get("code", -1)) != 0:
        return {}
    data = payload.get("data")
    row = data[0] if isinstance(data, list) and data else (data if isinstance(data, dict) else {})

    def side(key):
        out = []
        for level in row.get(key) or []:
            price = _f(level.get("Price")) * PRICE_SCALE
            if price:
                out.append({"price": round(price, 4), "lots": _f(level.get("Number"))})
        return out

    bids, asks = side("BuyLevel"), side("SellLevel")
    if not bids and not asks:
        return {}
    return {"bids": bids, "asks": asks, "source": "tdx-server"}


def minute(symbol: str) -> dict:
    """当日分时（1 分钟一点）。取不到返回空字典。"""
    if not available():
        return {}
    try:
        payload = _get("/minute", {"code": _code(symbol)}, timeout=10.0)
    except Exception:
        return {}
    if int(payload.get("code", -1)) != 0:
        return {}
    rows = _rows(payload)
    bars = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        stamp = str(_pick(row, "Time", "time") or "")
        price = _f(_pick(row, "Price", "price"))
        if not stamp or not price:
            continue
        bars.append({"t": stamp[-5:], "c": round(price * PRICE_SCALE, 4),
                     "v": _f(_pick(row, "Volume", "volume")) * VOLUME_SCALE})
    return {"bars": bars}


def trade(symbol: str, count: int = 40) -> list[dict]:
    """当日分笔成交（逐笔），最新的在最前面。"""
    if not available():
        return []
    try:
        payload = _get("/trade", {"code": _code(symbol), "start": 0, "count": count},
                       timeout=10.0)
    except Exception:
        return []
    if int(payload.get("code", -1)) != 0:
        return []
    rows = _rows(payload)
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        stamp = str(_pick(row, "Time", "time") or "").replace("T", " ")
        out.append({
            "t": stamp[11:19] if len(stamp) >= 19 else stamp[-8:],
            "price": round(_f(_pick(row, "Price", "price")) * PRICE_SCALE, 4),
            "lots": _f(_pick(row, "Volume", "volume")),
            "side": "B" if _f(_pick(row, "Status", "status", "BuyOrSell")) > 0 else "S",
        })
    out.reverse()
    return out