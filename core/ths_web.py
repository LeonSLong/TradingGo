# -*- coding: utf-8 -*-
"""同花顺网页版自选股（走登录态，不再依赖客户端）。

原理：
  1. 我们自己开一个 Edge 窗口，让用户在同花顺网页上登录一次；
  2. 登录成功后，通过浏览器调试通道把登录凭证（cookie）抄下来存到硬盘；
  3. 以后同步就直接用这份凭证请求同花顺的接口，不开浏览器、不弹窗；
  4. 凭证过期（接口回「当前用户未登录」）时，再把登录窗口弹出来。

接口（浏览器里实测到的）：
  https://t.10jqka.com.cn/newcircle/group/getSelfStockWithMarket/?callback=selfStock
  返回 JSONP：selfStock({"errorCode":0,"result":[{"code":"600715","marketid":"17"},...]})
"""

from __future__ import annotations

import json
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COOKIE_FILE = ROOT / ".runtime" / "ths-web-cookie.json"
PROFILE = ROOT / ".runtime" / "ths-browser"
DOWNLOAD_DIR = ROOT / ".runtime"

EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
PORT = 9223

PAGE_URL = "https://t.10jqka.com.cn/newcircle/user/userPersonal/?from=finance&tab=zx"
API = ("https://t.10jqka.com.cn/newcircle/group/getSelfStockWithMarket/"
       "?callback=selfStock&_={ts}")
MODIFY_API = "https://t.10jqka.com.cn/newcircle/group/modifySelfStock/"
REFERER = PAGE_URL

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0")

# 同花顺的 marketid -> 交易所后缀
MARKET_SUFFIX = {
    "16": ".SH", "17": ".SH", "18": ".SH", "20": ".SH", "21": ".SH", "19": ".SH",
    "32": ".SZ", "33": ".SZ", "34": ".SZ", "36": ".SZ", "37": ".SZ", "35": ".SZ",
}


def _opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


# ------------------------------------------------------------------ 凭证


def load_cookies() -> dict:
    try:
        payload = json.loads(COOKIE_FILE.read_text(encoding="utf-8"))
        cookies = payload.get("cookies") or {}
        return cookies if isinstance(cookies, dict) else {}
    except Exception:
        return {}


def save_cookies(cookies: dict) -> None:
    COOKIE_FILE.parent.mkdir(parents=True, exist_ok=True)
    COOKIE_FILE.write_text(
        json.dumps({"cookies": cookies,
                    "saved": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "userid": cookies.get("userid", ""),
                    "name": _cookie_text(cookies.get("escapename", ""))},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _cookie_text(value: str) -> str:
    try:
        from urllib.parse import unquote

        return unquote(value or "")
    except Exception:
        return value or ""


def saved_at() -> str:
    try:
        payload = json.loads(COOKIE_FILE.read_text(encoding="utf-8"))
        return payload.get("saved", "")
    except Exception:
        return ""


def has_cookie() -> bool:
    cookies = load_cookies()
    return bool(cookies.get("userid") and cookies.get("ticket"))


# ------------------------------------------------------------------ 取数


def to_symbol(code: str, marketid: str = "") -> str | None:
    digits = ("".join(ch for ch in str(code) if ch.isdigit()))[:6]
    if len(digits) != 6:
        return None
    suffix = MARKET_SUFFIX.get(str(marketid))
    if suffix:
        return digits + suffix
    if digits.startswith(("6", "5", "9", "11", "13", "18")):
        return digits + ".SH"
    return digits + ".SZ"


REALHEAD = "http://d.10jqka.com.cn/v6/realhead/hs_{code}/last.js"


def quote(symbol: str, timeout: float = 5.0) -> dict:
    """单只股票/ETF 的实时快照（同花顺网页的 realhead 接口，不用登录）。

    只在通达信两条通道都拿不到时兜底用，所以字段够用就行。
    """
    code = "".join(ch for ch in str(symbol).split(".")[0] if ch.isdigit())[:6]
    if len(code) != 6:
        return {}
    try:
        req = urllib.request.Request(
            REALHEAD.format(code=code),
            headers={"User-Agent": UA, "Referer": "http://stockpage.10jqka.com.cn/"},
        )
        with _opener().open(req, timeout=timeout) as resp:
            text = resp.read().decode("gbk", "replace")
    except Exception:
        return {}
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        items = (json.loads(text[start : end + 1]) or {}).get("items") or {}
    except Exception:
        return {}

    def num(key: str) -> float:
        try:
            return float(items.get(key) or 0)
        except (TypeError, ValueError):
            return 0.0

    price, prev = num("10"), num("6")
    if price <= 0:
        return {}
    return {
        "symbol": symbol,
        "name": str(items.get("55") or ""),
        "price": price,
        "prevClose": prev,
        "open": num("7"),
        "high": num("8"),
        "low": num("9"),
        "volume": num("13"),
        "amount": num("19"),
    }


def fetch(timeout: float = 8.0) -> dict:
    """用存下来的登录凭证取自选。不启动任何程序。"""
    cookies = load_cookies()
    if not cookies:
        return {"ok": False, "needLogin": True,
                "error": "还没有登录过同花顺网页版"}

    url = API.format(ts=int(time.time() * 1000))
    headers = {
        "User-Agent": UA,
        "Referer": REFERER,
        "Accept": "*/*",
        "Cookie": "; ".join(f"{k}={v}" for k, v in cookies.items()),
    }
    try:
        req = urllib.request.Request(url, headers=headers)
        with _opener().open(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return {"ok": False, "needLogin": True, "error": "同花顺登录已过期"}
        return {"ok": False, "error": f"同花顺接口出错（HTTP {e.code}）"}
    except Exception as e:
        return {"ok": False, "error": f"连不上同花顺（{type(e).__name__}）"}

    match = re.search(r"\((\{.*\})\)", body, re.S)
    if not match:
        return {"ok": False, "needLogin": True, "error": "同花顺返回了看不懂的内容"}
    try:
        data = json.loads(match.group(1))
    except Exception:
        return {"ok": False, "needLogin": True, "error": "同花顺返回了看不懂的内容"}

    if data.get("errorCode") != 0:
        msg = data.get("errorMsg") or "同花顺说未登录"
        return {"ok": False, "needLogin": True, "error": msg}

    items, seen = [], set()
    for row in data.get("result") or []:
        symbol = to_symbol(row.get("code", ""), str(row.get("marketid", "")))
        if symbol and symbol not in seen:
            seen.add(symbol)
            items.append({"code": row.get("code"), "symbol": symbol,
                          "marketid": str(row.get("marketid", ""))})

    return {"ok": True, "items": items, "count": len(items), "saved": saved_at()}


# ------------------------------------------------------------------ 增删

# ------------------------------------------------------------------ 联想搜索

SUGGEST_API = "https://search.10jqka.com.cn/gateway/mobi-stockdict/search"

# 同花顺的 hq_market -> 交易所后缀。只留我们取得到行情的：A股、科创、创业、ETF。
# 16/18/19/21 沪指类、32 深指、20 沪基、36 深基、17 沪A、33 深A
SUGGEST_SUFFIX = {
    "16": ".SH", "17": ".SH", "18": ".SH", "19": ".SH", "20": ".SH", "21": ".SH",
    "32": ".SZ", "33": ".SZ", "34": ".SZ", "36": ".SZ", "37": ".SZ",
}


def suggest(keyword: str, limit: int = 12, timeout: float = 6.0) -> list[dict]:
    """同花顺的股票字典联想：代码、中文名、拼音首字母都认，排序就是同花顺客户端那样。

    要网页版登录凭证；没凭证/过期就返回空，调用方自己去用别的源。
    """
    word = (keyword or "").strip()
    if not word:
        return []
    cookies = load_cookies()
    if not cookies:
        return []

    query = urllib.parse.urlencode({
        "isrealcode": "1", "markettype": "2", "associate": "1",
        "json": "1", "query": word,
    })
    headers = {
        "User-Agent": UA,
        "Referer": "https://search.10jqka.com.cn/",
        "Accept": "application/json, text/plain, */*",
        "Cookie": "; ".join(f"{k}={v}" for k, v in cookies.items()),
    }
    try:
        req = urllib.request.Request(SUGGEST_API + "?" + query, headers=headers)
        with _opener().open(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:
        return []

    if str(data.get("status_code")) != "0":
        return []
    body = ((data.get("result") or {}).get("data") or {}).get("body") or []

    out, seen = [], set()
    for row in body:
        if not isinstance(row, (list, tuple)) or len(row) < 6:
            continue
        code, name = str(row[0]).strip(), str(row[1]).strip()
        market = str(row[3]).strip()
        if len(code) != 6 or not code.isdigit() or not name:
            continue
        suffix = SUGGEST_SUFFIX.get(market)
        if not suffix:
            continue
        symbol = code + suffix
        if symbol in seen:
            continue
        seen.add(symbol)
        out.append({"code": symbol, "name": name, "raw": code})
        if len(out) >= limit:
            break
    return out


def market_id(symbol: str) -> str:
    """把 600715.SH 这种写法换成同花顺的 marketid。"""
    code, _, suffix = (symbol or "").upper().partition(".")
    code = "".join(ch for ch in code if ch.isdigit())
    if suffix == "SH":
        return "20" if code.startswith("5") else "17"
    if suffix == "SZ":
        return "36" if code.startswith("1") else "33"
    if code.startswith(("6", "5", "9")):
        return "20" if code.startswith("5") else "17"
    return "36" if code.startswith("1") else "33"


def _modify(op: str, stockcode: str, timeout: float = 10.0) -> dict:
    cookies = load_cookies()
    if not cookies:
        return {"ok": False, "needLogin": True, "error": "还没有登录过同花顺网页版"}

    url = MODIFY_API + "?" + urllib.parse.urlencode(
        {"op": op, "stockcode": stockcode, "_": int(time.time() * 1000)})
    headers = {
        "User-Agent": UA,
        "Referer": REFERER,
        "Accept": "*/*",
        "X-Requested-With": "XMLHttpRequest",
        "Cookie": "; ".join(f"{k}={v}" for k, v in cookies.items()),
    }
    try:
        req = urllib.request.Request(url, headers=headers)
        with _opener().open(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return {"ok": False, "needLogin": True, "error": "同花顺登录已过期"}
        return {"ok": False, "error": f"同花顺返回 HTTP {e.code}"}
    except Exception as e:
        return {"ok": False, "error": f"连不上同花顺（{type(e).__name__}）"}

    try:
        data = json.loads(body)
    except Exception:
        return {"ok": False, "error": "同花顺返回了看不懂的内容"}

    code = data.get("errorCode")
    msg = data.get("errorMsg") or ""
    if code == 0:
        return {"ok": True, "message": msg or "成功"}
    if msg == "股票已经存在":
        return {"ok": True, "message": "同花顺里本来就有"}
    if "未登录" in msg or "登录" in msg:
        return {"ok": False, "needLogin": True, "error": msg}
    return {"ok": False, "error": msg or f"同花顺没同意（{code}）"}


def add_stock(symbol: str) -> dict:
    return _modify("add", f"{symbol.split('.')[0]}_{market_id(symbol)}")


def del_stock(symbol: str) -> dict:
    return _modify("del", f"{symbol.split('.')[0]}_{market_id(symbol)}")


# ------------------------------------------------------------------ 登录窗口

_state = {"state": "idle", "message": "", "at": ""}
_lock = threading.Lock()
_thread: threading.Thread | None = None


def status() -> dict:
    with _lock:
        data = dict(_state)
    data["hasCookie"] = has_cookie()
    data["saved"] = saved_at()
    return data


def _set(state: str, message: str = "") -> None:
    with _lock:
        _state.update({"state": state, "message": message,
                       "at": time.strftime("%H:%M:%S")})


def _launch_browser() -> subprocess.Popen | None:
    from core import cdp

    if cdp.debug_port_alive(PORT):
        return None
    PROFILE.mkdir(parents=True, exist_ok=True)
    return subprocess.Popen([
        EDGE,
        f"--remote-debugging-port={PORT}",
        f"--user-data-dir={PROFILE}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-features=msEdgeFirstRunExperience",
        "--window-size=980,760",
        f"--app={PAGE_URL}",
    ], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _close_browser() -> None:
    from core import cdp

    try:
        cdp.close_browser(PORT)
    except Exception:
        pass
    time.sleep(1.0)
    _sweep_browser()


def _sweep_browser() -> None:
    """兜底：把还挂着的、属于我们这个用户目录的 Edge 进程收干净。

    只管我们自己那个目录，不会碰用户自己开的 Edge。
    """
    pattern = "*" + str(PROFILE) + "*"
    script = ("Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | "
              f"Where-Object {{ $_.CommandLine -like '{pattern}' }} | "
              "ForEach-Object { Stop-Process -Id $_.ProcessId -Force "
              "-ErrorAction SilentlyContinue }")
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=20, check=False,
        )
    except Exception:
        pass


def _login_worker(timeout: float = 300.0) -> None:
    from core import cdp

    try:
        _launch_browser()
        target = cdp.wait_target(PORT, match="10jqka.com.cn", timeout=30)
        if not target:
            _set("error", "登录窗口没打开，请再点一次")
            return

        session = cdp.CDP(target["webSocketDebuggerUrl"])
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                href = session.eval("location.href", timeout=8) or ""
            except Exception:
                href = ""
            if not href:                                  # 窗口被关了
                _set("error", "登录窗口被关掉了")
                session.close()
                return
            if "10jqka.com.cn" in href and "upass.10jqka.com.cn" not in href:
                break
            time.sleep(1.5)
        else:
            _set("timeout", "等太久没登录，先关掉了")
            session.close()
            _close_browser()
            return

        time.sleep(2.0)                                   # 让页面把 cookie 写全
        cookies = {}
        for host in ("https://t.10jqka.com.cn/",
                     "https://www.10jqka.com.cn/",
                     "https://upass.10jqka.com.cn/"):
            try:
                cookies.update(session.cookies(host))
            except Exception:
                pass
        session.close()

        if not (cookies.get("userid") and cookies.get("ticket")):
            _set("error", "登录好像没成功，没拿到凭证")
            _close_browser()
            return

        save_cookies(cookies)
        check = fetch()
        if check.get("ok"):
            _set("ok", f"登录成功，自选 {check.get('count', 0)} 只")
        else:
            _set("error", check.get("error") or "登录后还是取不到自选")
    except Exception as e:                                # 任何意外都别把界面卡死
        _set("error", f"{type(e).__name__}: {e}")
    finally:
        _close_browser()


def start_login() -> dict:
    """开始登录流程（后台进行），立刻返回当前状态。"""
    global _thread

    with _lock:
        if _state["state"] == "waiting":
            return dict(_state)
    if fetch().get("ok") and has_cookie():
        _set("ok", "登录还有效")
        return status()

    _set("waiting", "登录窗口已打开，请在同花顺页面登录")
    _thread = threading.Thread(target=_login_worker, daemon=True)
    _thread.start()
    return status()


def forget() -> None:
    try:
        COOKIE_FILE.unlink()
    except Exception:
        pass
    _set("idle", "")