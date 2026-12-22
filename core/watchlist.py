# -*- coding: utf-8 -*-
"""自选股：本地清单 + 从同花顺远航版同步。

同花顺把自选股存在它自己的用户目录里（SelfStockCache.json），是明文 JSON：
    {"Data": {"Selfstock": "600715|002547|...", ...}}
所以不需要登录网页、也不用抓包，直接读文件就行。
"""

from __future__ import annotations

import copy
import json
import os
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STORE = ROOT / ".runtime" / "watchlist.json"

# 读写都要排队：界面里连着快速删好几只时，会同时进来好几个请求，
# 不加锁的话会互相盖掉，甚至把清单读坏。
LOCK = threading.RLock()
_last_good: list[dict] | None = None

SEED = [
    {"code": "000001.SH", "name": "上证指数"},
    {"code": "399001.SZ", "name": "深证成指"},
    {"code": "399006.SZ", "name": "创业板指"},
    {"code": "000300.SH", "name": "沪深300"},
]

THS_ROOT = Path(r"D:\同花顺远航版\同花顺远航版")
SNAPSHOT = ROOT / ".runtime" / "ths-selfstock.json"

# 同花顺有好几个进程各自存一份自选，格式还不一样；这里全都认
THS_PATTERNS = [
    "bin/users/*/SelfStockCache.json",
    "transaction/*/selfstock_*.json",
]


# ------------------------------------------------------------------ 代码


def guess_symbol(code: str) -> str | None:
    """6 位代码 -> 带市场的写法。猜错也没关系，取不到价界面会显示 --。"""
    text = (code or "").strip().upper()
    if "." in text:
        return text
    digits = "".join(ch for ch in text if ch.isdigit())
    if len(digits) != 6:
        return None
    if digits in ("000300", "000016", "000905", "000852", "000001"):
        return digits + ".SH"
    if digits.startswith(("6", "5", "9", "11", "13", "18")):
        return digits + ".SH"
    return digits + ".SZ"


def display_name(symbol: str) -> str:
    return symbol.split(".")[0]


# ------------------------------------------------------------------ 存取


def load() -> list[dict]:
    global _last_good
    with LOCK:
        if not STORE.exists():
            save(SEED)
            return list(SEED)
        for attempt in range(4):
            try:
                data = json.loads(STORE.read_text(encoding="utf-8"))
                items = data.get("items")
                if isinstance(items, list):
                    _last_good = copy.deepcopy(items)
                    return items
                break
            except Exception:
                time.sleep(0.05 * (attempt + 1))     # 可能正被别人写，等一下重试
        # 真读不出来了：宁可保留内存里最后一份好的，也不要清空
        if _last_good is not None:
            return copy.deepcopy(_last_good)
        return []


def save(items: list[dict]) -> None:
    global _last_good
    with LOCK:
        STORE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STORE.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps({"items": items, "updated": time.strftime("%Y-%m-%d %H:%M:%S")},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(tmp, STORE)                       # 原子替换，不会读到半截文件
        _last_good = copy.deepcopy(items)


def add(code: str, name: str = "") -> list[dict]:
    symbol = guess_symbol(code)
    if not symbol:
        return load()
    with LOCK:
        items = load()
        if any(item["code"] == symbol for item in items):
            return items
        items.append({"code": symbol, "name": name or display_name(symbol)})
        save(items)
        return items


def remove(code: str) -> list[dict]:
    symbol = guess_symbol(code) or code
    with LOCK:
        items = [item for item in load() if item["code"] != symbol]
        save(items)
        return items


def restore(item: dict, index: int = -1) -> list[dict]:
    """把刚删掉的那只放回去（尽量放回原来的位置）。"""
    symbol = item.get("code")
    with LOCK:
        items = load()
        if not symbol or any(i["code"] == symbol for i in items):
            return items
        row = {"code": symbol, "name": item.get("name") or display_name(symbol)}
        if 0 <= index <= len(items):
            items.insert(index, row)
        else:
            items.append(row)
        save(items)
        return items


# ------------------------------------------------------------------ 只留 T+0 ETF


T0_CACHE = ROOT / ".runtime" / "t0flags.json"

# 通达信取不到时的兜底：按名字认跨境/债券/货币/商品这几类（都是 T+0）
T0_WORDS = (
    "纳指", "纳斯达克", "标普", "道琼斯", "美国", "美股", "中概",
    "港", "恒生", "恒指", "H股", "海外", "全球", "亚太", "东南亚",
    "日经", "东京", "德国", "法国", "欧洲", "沙特", "印度", "越南",
    "债", "国债", "政金", "城投", "信用", "短融",
    "货币", "现金", "日利", "添益", "快线", "保证金",
    "黄金", "白银", "豆粕", "有色", "能源化工", "原油", "商品",
)


def is_etf(symbol: str) -> bool:
    """沪市 5 开头、深市 15/16/18 开头，就是 ETF（基金）。"""
    code, ex = (symbol.split(".") + [""])[:2]
    if len(code) != 6 or not code.isdigit():
        return False
    if ex.upper() == "SH" or code.startswith("5"):
        return code.startswith("5")
    return code.startswith(("15", "16", "18"))


def _load_t0_cache() -> dict:
    try:
        data = json.loads(T0_CACHE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_t0_cache(cache: dict) -> None:
    try:
        T0_CACHE.parent.mkdir(parents=True, exist_ok=True)
        T0_CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass


def _tdx_t0_flags(symbols: list[str]) -> dict[str, bool]:
    """问通达信要 IsT0Fund（最权威）。通达信没开着就返回空，走名字兜底。"""
    try:
        from . import tdxfeed

        items = tdxfeed.more(symbols)
    except Exception:
        return {}
    flags = {}
    for symbol, row in (items or {}).items():
        if isinstance(row, dict) and "IsT0Fund" in row:
            flags[symbol] = str(row.get("IsT0Fund")) == "1"
    return flags


def t0_flags(symbols: list[str]) -> dict[str, bool]:
    """每只标的是不是 T+0 可交易基金。优先通达信，其次缓存，最后按名字猜。"""
    cache = _load_t0_cache()
    unknown = [s for s in symbols if s not in cache]
    if unknown:
        fresh = _tdx_t0_flags(unknown)
        if fresh:
            cache.update(fresh)
            _save_t0_cache(cache)
    out = {}
    for symbol in symbols:
        if symbol in cache:
            out[symbol] = bool(cache[symbol])
        else:
            out[symbol] = False
    return out


def keep_t0_etf(items: list[dict]) -> list[dict]:
    """只保留"能做 T+0 的 ETF"：股票、指数、T+1 的宽基 ETF 全部不要。"""
    etfs = [i for i in items if is_etf(i.get("code", ""))]
    if not etfs:
        return []
    flags = t0_flags([i["code"] for i in etfs])
    cache = _load_t0_cache()
    kept = []
    for item in etfs:
        code = item["code"]
        if code in flags and flags[code]:
            kept.append(item)
            continue
        if code not in cache:                    # 通达信没给答案，按名字兜底
            name = str(item.get("name") or "")
            if any(word in name for word in T0_WORDS):
                kept.append(item)
    return kept


# ------------------------------------------------------------------ 同花顺


def _extract_codes(payload: dict) -> tuple[list[str], str]:
    """从两种格式里挖出代码串和它的时间戳。"""
    data = payload.get("Data") or payload.get("data") or {}
    raw = str(data.get("Selfstock") or data.get("selfstock") or "")
    codes = [chunk.strip() for chunk in raw.split("|") if len(chunk.strip()) == 6 and chunk.strip().isdigit()]

    stamp = str(data.get("rtime") or data.get("ModifyTime") or "")
    if len(stamp) >= 12:
        stamp = f"{stamp[0:4]}-{stamp[4:6]}-{stamp[6:8]} {stamp[8:10]}:{stamp[10:12]}"
    return codes, stamp


def _candidates() -> list[Path]:
    found: list[Path] = []
    for pattern in THS_PATTERNS:
        found.extend(THS_ROOT.glob(pattern))
    return [p for p in found if p.is_file()]


def read_ths_selfstock() -> dict:
    """读同花顺自选。客户端开着关着都能读——它读的是磁盘上的缓存文件。

    远航版、独立下单端各存一份，取时间最新的那份；全读不到就用上次的快照。
    """
    best: dict | None = None
    for path in _candidates():
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        codes, stamp = _extract_codes(payload)
        if not codes:
            continue
        item = {
            "codes": codes,
            "count": len(codes),
            "file": str(path),
            "stamp": stamp,
            "mtime": path.stat().st_mtime,
        }
        # 有 rtime 就按 rtime 比，没有就按文件修改时间
        if best is None:
            best = item
        else:
            key_new = (item["stamp"], item["mtime"])
            key_old = (best["stamp"], best["mtime"])
            if key_new > key_old:
                best = item

    if best:
        try:                                  # 存一份快照，客户端被卸了也不至于丢
            SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
            SNAPSHOT.write_text(json.dumps({"codes": best["codes"], "stamp": best["stamp"],
                                            "file": best["file"]}, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
        best["source"] = "同花顺本地缓存"
        best["stale"] = False
        return best

    try:                                      # 没有缓存文件，用上次同步的快照
        snap = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
        codes = snap.get("codes") or []
        if codes:
            return {"codes": codes, "count": len(codes), "file": snap.get("file", ""),
                    "stamp": snap.get("stamp", ""), "source": "上次同步的快照", "stale": True}
    except Exception:
        pass

    return {"codes": [], "error": "没找到同花顺的自选（客户端从没登录过，也没有历史快照）"}

def _sync_exact(symbols: list[str], source: str) -> dict:
    """把本地清单改成和同花顺一模一样：它多的加进来，它没有的删掉。

    但只保留「能做 T+0 的 ETF」——同花顺自选里的股票、指数、T+1 的宽基 ETF
    一律不进清单（用户要的就是这一份 T+0 清单）。

    注意：过滤后一只都不剩时宁可报错，也不清空——防止接口抽风把自选清光。
    """
    wanted: list[str] = []
    for code in symbols:
        symbol = guess_symbol(code)
        if symbol and symbol not in wanted:
            wanted.append(symbol)
    if not wanted:
        return {"ok": False, "error": "同花顺那边返回的自选是空的，为了安全没有清空本地清单"}

    # 先把名字凑齐：通达信最快最准，其次本地已有的，最后才问行情
    known = {item["code"]: item.get("name") for item in load()}
    names: dict[str, str] = {}
    try:
        from . import tdxfeed

        for symbol, row in (tdxfeed.info(wanted) or {}).items():
            if isinstance(row, dict) and row.get("Name"):
                names[symbol] = row["Name"]
    except Exception:
        pass
    rows = [{"code": s, "name": names.get(s) or known.get(s) or ""} for s in wanted]
    kept = keep_t0_etf(rows)
    if not kept:
        return {"ok": False,
                "error": "同花顺自选里没找到能做 T+0 的 ETF（现在 %d 只都不是），"
                         "为了安全没有清空本地清单" % len(wanted)}

    fresh_rows = [r for r in rows if not r["name"]]
    if fresh_rows:                                     # 名字还缺的先问一次行情
        try:
            from . import feed

            quotes = feed.get_quotes([r["code"] for r in fresh_rows], ttl=0)
            for r in fresh_rows:
                got = (quotes.get("quotes", {}).get(r["code"]) or {}).get("name")
                if got:
                    names[r["code"]] = got
        except Exception:
            pass

    dropped = [r["code"] for r in rows if r not in kept]
    wanted = [r["code"] for r in kept]

    old_now = {item["code"]: item for item in load()}
    fresh = [s for s in wanted if s not in old_now]
    if fresh:
        try:
            from . import feed

            quotes = feed.get_quotes(wanted, ttl=0)
            for symbol in fresh:
                got = (quotes.get("quotes", {}).get(symbol) or {}).get("name")
                if got:
                    names[symbol] = got
        except Exception:
            pass

    with LOCK:
        old = {item["code"]: item for item in load()}
        items: list[dict] = []
        added: list[str] = []
        for symbol in wanted:
            if symbol in old:
                items.append(old[symbol])
            else:
                items.append({"code": symbol,
                              "name": names.get(symbol) or display_name(symbol)})
                added.append(symbol)
        removed = [code for code in old if code not in wanted]

        save(items)
    return {"ok": True, "added": len(added), "removed": len(removed),
            "addedCodes": added, "removedCodes": removed, "dropped": len(dropped),
            "total": len(wanted), "items": items, "source": source,
            "mode": "T+0 ETF"}


def sync_from_ths_web() -> dict:
    """从同花顺网页版自选取（用上次登录留下的凭证，不开浏览器）。"""
    from . import ths_web

    info = ths_web.fetch()
    if not info.get("ok"):
        return {"ok": False, "needLogin": bool(info.get("needLogin")),
                "error": info.get("error") or "取不到同花顺自选"}
    result = _sync_exact([row["symbol"] for row in info["items"]], "同花顺网页版自选")
    result["stamp"] = info.get("saved", "")
    result["stale"] = False
    return result


def sync_from_ths() -> dict:
    """兜底：从同花顺客户端留在硬盘上的自选文件里读。"""
    info = read_ths_selfstock()
    if info.get("error"):
        return {"ok": False, **info}
    result = _sync_exact(info["codes"], info.get("source", "同花顺本地缓存"))
    result["stamp"] = info.get("stamp", "")
    result["stale"] = info.get("stale", False)
    result["file"] = info.get("file", "")
    return result