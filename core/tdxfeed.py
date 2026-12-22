# -*- coding: utf-8 -*-
"""通达信行情服务的客户端（走本机 HTTP，端口 8000）。

TradingGo 后端只跟这一个模块打交道；通达信服务挂了这里会安静地返回空，
让 feed.py 自动退回网页源。

对外：
    health()            -> dict  {ok, tdx, error}
    quotes(symbols)     -> {symbol: {...}}      价格/量额/五档/内外盘/T+0标记…
    kline(symbol, period, count)                 日/周/月线（分钟线通达信没有权限）
    more(symbols)       -> {symbol: {...}}      扩展字段
    info(symbols)       -> {symbol: {...}}      名称/每手股数/是否ST
    search(word)        -> [{symbol, name}]
    supported(symbol)   -> bool                 通达信认不认这个代码
"""

from __future__ import annotations

import json
import threading
import time
import urllib.parse
import urllib.request

BASE = "http://127.0.0.1:8000"

# 本机服务，绝不能走系统代理（VPN 一开代理端口就在，走代理会连不上本机）
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

_lock = threading.Lock()
_health = {"at": 0.0, "ok": False, "tdx": False, "error": ""}

# 同花顺自己编的指数 / 境外指数，通达信没有，交给网页源
NOT_SUPPORTED = {"883957", "883958", "883959"}


def _get(path: str, params: dict | None = None, timeout: float = 3.0) -> dict:
    url = BASE + path
    if params:
        url += "?" + urllib.parse.urlencode(params, doseq=True)
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with _OPENER.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def supported(symbol: str) -> bool:
    code = str(symbol or "").split(".")[0]
    if not code.isdigit() or len(code) != 6:
        return False
    return code not in NOT_SUPPORTED


def health(ttl: float = 1.0) -> dict:
    """服务是否活着 + 通达信是否连上。1 秒内复用上次结果（用户要求断了就每秒扫）。"""
    now = time.time()
    with _lock:
        if now - _health["at"] < ttl:
            return dict(_health)
    info = {"at": now, "ok": False, "tdx": False, "error": "没连上通达信行情服务"}
    try:
        raw = _get("/health", timeout=1.5)
        info.update(ok=bool(raw.get("ok")), tdx=bool(raw.get("tdx")),
                    error=raw.get("error") or "")
    except Exception as exc:
        info["error"] = "%s: %s" % (type(exc).__name__, exc)
    with _lock:
        _health.update(info)
    return dict(info)


def available() -> bool:
    return health().get("tdx", False)


def _f(v, default=0.0) -> float:
    try:
        f = float(v)
        return f if f == f else default
    except (TypeError, ValueError):
        return default


def quotes(symbols: list[str]) -> dict[str, dict]:
    """实时快照（正常情况 1 秒一轮）。通达信没起来就返回空字典。"""
    codes = [s for s in symbols if supported(s)]
    if not codes or not available():
        return {}
    try:
        raw = _get("/snapshot", {"codes": ",".join(codes)}, timeout=4.0)
    except Exception:
        return {}
    if not raw.get("ok"):
        return {}

    extras = _extras(codes)
    out: dict[str, dict] = {}
    for symbol, q in (raw.get("quotes") or {}).items():
        if not isinstance(q, dict) or "error" in q:
            continue
        price = _f(q.get("price"))
        prev = _f(q.get("last_close"))
        if price <= 0:
            continue
        more = extras.get(symbol) or {}
        high = _f(q.get("high"))
        low = _f(q.get("low"))
        amplitude = ((high - low) / prev * 100) if prev and high and low else 0.0
        turnover = _f(more.get("fHSL"))
        out[symbol] = {
            "symbol": symbol,
            "name": q.get("name") or "",
            "price": round(price, 4),
            "prevClose": round(prev, 4),
            "open": round(_f(q.get("open")), 4),
            "high": round(high, 4),
            "low": round(low, 4),
            "volume": _f(q.get("volume")),
            "amount": _f(q.get("amount")),
            "turnover": round(turnover, 2),
            "amplitude": round(amplitude, 2),
            "change": round(price - prev, 4) if prev else 0.0,
            "changePct": round((price - prev) / prev * 100, 2) if prev else 0.0,
            # —— 通达信独有（界面现在没画，留着以后用）——
            "inside": _f(q.get("inside")),
            "outside": _f(q.get("outside")),
            "iopv": q.get("iopv"),
            "avgPrice": q.get("avg_price"),
            "upHome": int(_f(q.get("up_home"))),
            "downHome": int(_f(q.get("down_home"))),
            "isT0": str(more.get("IsT0Fund") or "0") == "1",
            "limitUp": _f(more.get("ZTPrice")) or None,
            "limitDown": _f(more.get("DTPrice")) or None,
            "volumeRatio": _f(more.get("fLianB")) or None,
            "orderImbalance": _f(more.get("Wtb")) or None,
            "marketCap": _f(more.get("Zsz")) or None,
            "floatCap": _f(more.get("Ltsz")) or None,
            "bids": q.get("bids") or [],
            "asks": q.get("asks") or [],
        }
    return out


def _extras(codes: list[str]) -> dict[str, dict]:
    """扩展字段（T+0 标记、换手、涨跌停…）。服务端缓存 60 秒，这里不再缓存。"""
    try:
        raw = _get("/more", {"codes": ",".join(codes)}, timeout=4.0)
    except Exception:
        return {}
    return (raw.get("items") or {}) if isinstance(raw, dict) else {}


def more(symbols: list[str]) -> dict[str, dict]:
    codes = [s for s in symbols if supported(s)]
    if not codes or not available():
        return {}
    return _extras(codes)


def info(symbols: list[str]) -> dict[str, dict]:
    codes = [s for s in symbols if supported(s)]
    if not codes or not available():
        return {}
    try:
        raw = _get("/info", {"codes": ",".join(codes)}, timeout=4.0)
    except Exception:
        return {}
    return (raw.get("items") or {}) if isinstance(raw, dict) else {}


# TradingGo 的中文周期 -> 通达信的周期写法
PERIOD_CODE = {
    "1分": "1m", "5分": "5m", "15分": "15m", "1小时": "1h",
    "日线": "1d", "周线": "1w", "月线": "1mon", "季线": "1q", "年线": "1y",
}
DAYLIKE = {"1d", "1w", "1mon", "1q", "1y", "45d"}


def kline(symbol: str, period: str, count: int = 400) -> list[dict]:
    """K线。period 用通达信写法（1d/1w/1mon…）。取不到返回空列表。"""
    if not supported(symbol) or not available():
        return []
    try:
        raw = _get("/kline", {"code": symbol, "period": period, "count": count,
                              "dividend": "front"}, timeout=25.0)
    except Exception:
        return []
    if not raw.get("ok"):
        return []
    bars = []
    for bar in raw.get("bars") or []:
        stamp = str(bar.get("t") or "")
        if not stamp:
            continue
        if period in DAYLIKE:
            stamp = stamp[:10]          # 日线只留日期，和前端的解析规则对齐
        bars.append({
            "t": stamp,
            "o": _f(bar.get("open")),
            "h": _f(bar.get("high")),
            "l": _f(bar.get("low")),
            "c": _f(bar.get("close")),
            "v": _f(bar.get("volume")),
        })
    return bars


def formula(code: str, src: str, period: str = "1d", count: int = 120,
            return_count: int = 3) -> dict:
    """跑通达信公式（228 个内置的都能用，也可以直接写源码）。

    返回 {"ok":1, "data": {"OUTPUT1": [...]}} 或 {"ok":0, "error": "..."}。
    """
    if not code or not src or not available():
        return {"ok": 0, "error": "通达信没连上或参数不全"}
    try:
        return _get("/formula", {"code": code, "src": src, "period": period,
                                 "count": count, "return_count": return_count},
                    timeout=25.0)
    except Exception as exc:
        return {"ok": 0, "error": "%s: %s" % (type(exc).__name__, exc)}


def search(word: str) -> list[dict]:
    if not word or not available():
        return []
    try:
        raw = _get("/search", {"q": word}, timeout=6.0)
    except Exception:
        return []
    return raw.get("items") or []