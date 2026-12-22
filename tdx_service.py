# -*- coding: utf-8 -*-
"""tdx_service.py —— 通达信行情服务（TradingGo 专用，只读，不含任何下单函数）

数据链路：本服务 -> 通达信客户端(TQ, 127.0.0.1:17709) -> 通达信服务器
对外接口（只绑 127.0.0.1，纯 HTTP + JSON，端口默认 8000）：

  GET /health                            服务与通达信是否就绪
  GET /snapshot?codes=a,b,c              实时快照（价格/量额/五档/内外盘/涨跌家数…）
  GET /kline?code=&period=1d&count=400   K线（日/周/月可用；分钟线客户端无权限）
  GET /more?codes=a,b                    扩展信息（IsT0Fund 是否T+0基金、涨跌停价、换手、量比、市值…）
  GET /info?codes=a,b                    基础资料（名称、每手股数、是否ST…）
  GET /search?q=茅台                      代码/名称模糊搜索

周期写法：1m/5m/15m/30m/1h/1d/1w/1mon（另有 10m/45d/1q/1y）
复权写法：none（默认）/ front 前复权 / back 后复权

单位约定（下游务必按这个解析）：
  volume / inside / outside      份(股)
  amount                         元
  bid*_vol / ask*_vol / now_vol  手
  up_home / down_home            家

空值约定：
  某侧一档价为 0 -> 该侧 5 档价格全部给 null、量给 0（表示"无报价"）
  取数彻底失败   -> {"ok": 0, "error": "原因"}
"""

import io
import json
import os
import sys
import threading
import time
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

# ---------------- 基础配置 ----------------
TDX_PY_DIR = os.environ.get("TDX_PY_DIR") or os.path.join(
    os.environ.get("TDX_HOME", r"D:\tdx"), "PYPlugins", "sys"
)
HOST = "127.0.0.1"
PORT = 8000
VERSION = "2.1.0"
RETRY_INTERVAL = 1.0        # 没连上时每秒重连一次（用户要求）

ROOT = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(ROOT, ".runtime")
LOG_FILE = os.path.join(LOG_DIR, "tdx-service.log")

_log_lock = threading.Lock()


def log(msg):
    """日志写文件（用 pythonw 跑时没有控制台，print 会失效）。"""
    line = "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        with _log_lock:
            os.makedirs(LOG_DIR, exist_ok=True)
            if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > 2 * 1024 * 1024:
                os.replace(LOG_FILE, LOG_FILE + ".1")
            with open(LOG_FILE, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
    except Exception:
        pass
    try:
        print(line, flush=True)
    except Exception:
        pass


def _num(v, default=None):
    if v is None or v == "":
        return default
    try:
        f = float(v)
        return f if f == f else default
    except (TypeError, ValueError):
        return default


def _idx(seq, i):
    if isinstance(seq, (list, tuple)):
        try:
            return seq[i]
        except (IndexError, TypeError):
            return None
    return None


# ---------------- TQ 数据访问层 ----------------
class TqSource:
    """所有对通达信接口的调用都串行化，避免多线程同时戳 DLL。"""

    def __init__(self):
        self.lock = threading.Lock()
        self.tq = None
        self.ready = False
        self.last_error = ""
        self.last_try = 0.0
        self._info_at = 0.0
        self._info_cache = {}
        self._more_at = 0.0
        self._more_cache = {}
        self._kline_cache = {}
        self._snap_at = 0.0
        self._snap_key = None
        self._snap_val = {}

    # ---- 连接 ----
    def ensure(self):
        """没连上就重连。每秒试一次（用户要求：断了就每秒扫）。"""
        if self.ready and self.tq is not None:
            return True
        now = time.time()
        if now - self.last_try < RETRY_INTERVAL:
            return False
        self.last_try = now
        try:
            if TDX_PY_DIR not in sys.path:
                sys.path.insert(0, TDX_PY_DIR)
            from tqcenter import tq
            self.tq = tq
            buf = io.StringIO()
            with self.lock:
                with redirect_stdout(buf):
                    try:
                        tq.close()
                    except Exception:
                        pass
                    tq.initialize(os.path.abspath(__file__))
            self.ready = True
            self.last_error = ""
            log("通达信接口已连接")
        except Exception as exc:
            self.ready = False
            self.last_error = "%s: %s" % (type(exc).__name__, exc)
        return self.ready

    def close(self):
        try:
            if self.tq:
                self.tq.close()
        except Exception:
            pass
        self.ready = False

    def _call_capture(self, fn, *a, **kw):
        """调用并把接口自己 print 的提示抓回来；调用炸了说明连接坏了，标记重连。"""
        buf = io.StringIO()
        try:
            with self.lock:
                with redirect_stdout(buf):
                    r = fn(*a, **kw)
            return r, buf.getvalue().strip()
        except Exception:
            self.ready = False
            raise

    # ---- 名称 / 基础资料 ----
    def info(self, codes):
        """基础资料，缓存 10 分钟（名字、每手股数、是否 ST 几乎不变）。"""
        if not self.ensure():
            return {}
        now = time.time()
        missing = [c for c in codes if c not in self._info_cache]
        if now - self._info_at > 600 or missing:
            want = list(dict.fromkeys(list(self._info_cache) + missing))
            try:
                data, _ = self._call_capture(self.tq.get_stock_info_batch, stock_list=want)
                if isinstance(data, dict):
                    for c, v in data.items():
                        if isinstance(v, dict):
                            self._info_cache[c] = v
                    self._info_at = now
            except Exception as exc:
                log("取基础资料失败：%r" % (exc,))
        return {c: self._info_cache[c] for c in codes if c in self._info_cache}

    def more(self, codes):
        """扩展信息，缓存 60 秒（换手、量比这些盘中会变）。"""
        if not self.ensure():
            return {}
        now = time.time()
        missing = [c for c in codes if c not in self._more_cache]
        if now - self._more_at > 60 or missing:
            want = list(dict.fromkeys(list(self._more_cache) + missing))
            try:
                data, _ = self._call_capture(self.tq.get_more_info_batch, stock_list=want)
                if isinstance(data, dict):
                    for c, v in data.items():
                        if isinstance(v, dict):
                            self._more_cache[c] = v
                    self._more_at = now
            except Exception as exc:
                log("取扩展信息失败：%r" % (exc,))
        return {c: self._more_cache[c] for c in codes if c in self._more_cache}

    # ---- 快照 ----
    def snapshot(self, codes):
        """实时快照；同一批代码 0.6 秒内直接吃缓存（前端 1 秒轮询不会打爆 DLL）。"""
        if not self.ensure():
            return {}
        key = tuple(sorted(codes))
        now = time.time()
        if self._snap_key == key and now - self._snap_at < 0.6 and self._snap_val:
            return self._snap_val
        raw, _ = self._call_capture(self.tq.get_market_snapshot_batch, stock_list=list(codes))
        self.info(codes)
        out = self._format(raw, codes)
        if codes and not any("error" not in v for v in out.values()):
            # 一只都没取到，多半是客户端掉线了：标记重连
            self.ready = False
            self.last_error = "客户端返回空数据（可能掉线了）"
        self._snap_key, self._snap_at, self._snap_val = key, now, out
        return out

    def _format(self, raw, codes):
        out = {}
        for code in codes:
            d = raw.get(code) if isinstance(raw, dict) else None
            if not isinstance(d, dict):
                out[code] = {"code": code, "error": "接口没返回这只"}
                continue
            if d.get("ErrorId") not in (None, "0", 0):
                out[code] = {"code": code, "error": str(d.get("Error") or "接口报错")}
                continue

            price = _num(d.get("Now"))
            last = _num(d.get("LastClose"))
            vol_lots = _num(d.get("Volume"), 0.0) or 0.0       # 接口单位：手
            amt_wan = _num(d.get("Amount"), 0.0) or 0.0        # 接口单位：万元
            name = (self._info_cache.get(code) or {}).get("Name") or ""

            item = {
                "code": code,
                "name": name,
                "price": price,
                "last_close": last,
                "open": _num(d.get("Open")),
                "high": _num(d.get("Max")),
                "low": _num(d.get("Min")),
                "volume": int(round(vol_lots * 100)),           # 份
                "amount": int(round(amt_wan * 10000)),          # 元
                "now_vol": int(_num(d.get("NowVol"), 0) or 0),  # 手
                "inside": int(round((_num(d.get("Inside"), 0.0) or 0.0) * 100)),
                "outside": int(round((_num(d.get("Outside"), 0.0) or 0.0) * 100)),
                "avg_price": _num(d.get("Average")),
                "pre5min_price": _num(d.get("Before5MinNow")),
                "iopv": _num(d.get("Jjjz")),
                "up_home": int(_num(d.get("UpHome"), 0) or 0),
                "down_home": int(_num(d.get("DownHome"), 0) or 0),
                "item_num": int(_num(d.get("ItemNum"), 0) or 0),
                "zangsu": _num(d.get("Zangsu")),
                "time": time.strftime("%H:%M:%S"),
            }
            if price is not None and last:
                item["change"] = round(price - last, 4)
                item["change_pct"] = round((price - last) / last * 100, 2)
            else:
                item["change"] = None
                item["change_pct"] = None

            # 五档盘口（免费 L1 通常只有第 1 档有值）
            bids, asks = [], []
            for i in range(5):
                bp = _num(_idx(d.get("Buyp"), i))
                bv = _num(_idx(d.get("Buyv"), i))
                ap = _num(_idx(d.get("Sellp"), i))
                av = _num(_idx(d.get("Sellv"), i))
                bids.append({"price": bp, "lots": bv})
                asks.append({"price": ap, "lots": av})
                item["bid%d" % (i + 1)] = bp
                item["bid%d_vol" % (i + 1)] = int(bv or 0)
                item["ask%d" % (i + 1)] = ap
                item["ask%d_vol" % (i + 1)] = int(av or 0)
            # 一档为空 -> 整侧视为无报价
            for side, rows in (("bid", bids), ("ask", asks)):
                if not rows[0]["price"]:
                    for i in range(5):
                        item["%s%d" % (side, i + 1)] = None
                        item["%s%d_vol" % (side, i + 1)] = 0
                        rows[i]["price"] = None
                        rows[i]["lots"] = 0
            item["bids"] = bids
            item["asks"] = asks
            out[code] = item
        return out

    # ---- K 线 ----
    PERIODS = ("1m", "5m", "15m", "30m", "10m", "1h", "1d", "1w", "1mon", "45d", "1q", "1y")
    FIELDS = ["Open", "High", "Low", "Close", "Volume", "Amount"]

    def kline(self, code, period, count, dividend="none"):
        if not self.ensure():
            return {"ok": 0, "code": code, "period": period, "bars": [],
                    "error": "通达信没连上（客户端没开或没登录行情）"}
        if period not in self.PERIODS:
            return {"ok": 0, "code": code, "period": period, "bars": [],
                    "error": "不认识的周期：%s" % period}
        key = (code, period, count, dividend)
        now = time.time()
        hit = self._kline_cache.get(key)
        if hit and now - hit[0] < 30:
            return hit[1]

        try:
            df, hint = self._call_capture(
                self.tq.get_market_data,
                field_list=self.FIELDS, stock_list=[code], period=period,
                count=count, dividend_type=dividend or "none",
            )
        except Exception as exc:
            return {"ok": 0, "code": code, "period": period, "bars": [],
                    "error": "%s: %s" % (type(exc).__name__, exc)}

        bars = self._bars_from_df(df, code)
        # 日线不足（指数第一次取常常只有当天一根）-> 让客户端补一次缓存再取
        if len(bars) < min(count, 20) and period in ("1d", "1w", "1mon", "1q", "1y"):
            try:
                self._call_capture(self.tq.refresh_kline, stock_list=[code], period=period)
                df, hint2 = self._call_capture(
                    self.tq.get_market_data,
                    field_list=self.FIELDS, stock_list=[code], period=period,
                    count=count, dividend_type=dividend or "none",
                )
                hint = (hint + " " + hint2).strip()
                bars = self._bars_from_df(df, code)
            except Exception as exc:
                hint = (hint + " 刷新失败：%r" % (exc,)).strip()

        if not bars:
            reason = hint or "接口没返回数据"
            if period not in ("1d", "1w", "1mon", "1q", "1y", "45d"):
                reason += " ｜ 小于日线的周期需要 L2 权限或客户端『盘后数据下载』"
            else:
                reason += " ｜ 请确认通达信客户端已登录、已连上行情"
            res = {"ok": 0, "code": code, "period": period, "bars": [], "error": reason}
        else:
            res = {"ok": 1, "code": code, "period": period, "bars": bars,
                   "count": len(bars), "source": "tdx"}
        self._kline_cache[key] = (now, res)
        return res

    def _bars_from_df(self, df, code):
        if not isinstance(df, dict) or not df:
            return []
        idx, cols = None, {}
        for f in self.FIELDS:
            sub = df.get(f)
            if sub is None or getattr(sub, "empty", True):
                continue
            try:
                series = sub[code] if code in sub.columns else sub.iloc[:, 0]
            except Exception:
                continue
            cols[f] = series
            if idx is None:
                idx = list(series.index)
        if idx is None:
            return []
        bars = []
        for i, t in enumerate(idx):
            stamp = str(t)
            bar = {"t": stamp}
            for f in ("Open", "High", "Low", "Close", "Volume", "Amount"):
                s = cols.get(f)
                if s is None:
                    continue
                try:
                    v = s.iloc[i]
                except Exception:
                    continue
                if v != v:                       # NaN
                    continue
                val = float(v)
                key = f.lower()
                if key == "amount":
                    val = round(val * 10000, 2)  # 万元 -> 元
                elif key == "volume":
                    val = int(round(val))        # 份
                else:
                    val = round(val, 4)
                bar[key] = val
            if "close" in bar:
                bars.append(bar)
        return bars

    # ---- 公式指标（通达信 228 个内置公式 + 自定义源码）----
    def formula(self, code, src, period="1d", count=60, return_count=3):
        if not self.ensure():
            return {"ok": 0, "code": code, "error": "通达信没连上"}
        try:
            raw, hint = self._call_capture(
                self.tq.formula_by_src,
                formula_src=src, stock_list=[code], stock_period=period,
                count=count, return_count=return_count,
            )
        except Exception as exc:
            return {"ok": 0, "code": code, "src": src,
                    "error": "%s: %s" % (type(exc).__name__, exc)}
        if not isinstance(raw, dict) or raw.get("ErrorId") not in ("0", 0, "00"):
            return {"ok": 0, "code": code, "src": src,
                    "error": (raw or {}).get("Error") or hint or "公式没算出来"}
        data = {k: v for k, v in raw.items() if k not in ("ErrorId", "Error")}
        if not data:
            return {"ok": 0, "code": code, "src": src,
                    "error": "公式没返回数值（可能是历史K线不够长，加大 count 再试）"}
        return {"ok": 1, "code": code, "src": src, "data": data}

    # ---- 搜索 ----
    def search(self, word, limit=12):
        if not self.ensure() or not word:
            return []
        try:
            rows, _ = self._call_capture(self.tq.get_match_stkinfo, key_word=word)
        except Exception as exc:
            log("搜索失败：%r" % (exc,))
            return []
        out = []
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            code = str(row.get("Code") or "")
            name = str(row.get("Name") or "")
            if not code:
                continue
            out.append({"symbol": code, "code": code.split(".")[0], "name": name})
            if len(out) >= limit:
                break
        return out


SOURCE = TqSource()


# ---------------- HTTP 接口 ----------------
MORE_PICK = ("IsT0Fund", "ZTPrice", "DTPrice", "fHSL", "fLianB", "Wtb", "Zsz", "Ltsz",
             "ZAF", "MA5Value", "Yield", "BetaValue", "DynaPE", "StaticPE_TTM", "HisHigh",
             "HisLow", "ZAFPre5", "ZAFPre10", "ZAFPre20", "ZAFPre60", "ZAFYear",
             "vzangsu", "HqDate", "TotalBVol", "TotalSVol", "IsKzz")
INFO_PICK = ("Name", "Unit", "IsSTGP", "IsQuitGP", "BelongHS300", "BelongHSGT",
             "BelongRZRQ", "XsFlag", "tdx_dyname", "rs_hyname", "ActiveCapital")


def _pick(raw, fields):
    items = {}
    for code, d in (raw or {}).items():
        if isinstance(d, dict):
            items[code] = {k: d.get(k) for k in fields if k in d}
    return items


class Handler(BaseHTTPRequestHandler):
    server_version = "TdxService/" + VERSION
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):        # 别把每个请求都刷进日志
        pass

    def _send(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        def one(key, default=""):
            return (query.get(key) or [default])[0]

        codes = [c.strip() for c in one("codes").split(",") if c.strip()][:200]
        try:
            if path == "/health":
                return self._send({
                    "ok": 1 if SOURCE.ready else 0,
                    "service": VERSION,
                    "tdx": SOURCE.ready,
                    "error": SOURCE.last_error,
                    "time": time.strftime("%H:%M:%S"),
                })
            if path == "/snapshot":
                if not codes:
                    return self._send({"ok": 0, "error": "缺少 codes"}, 400)
                quotes = SOURCE.snapshot(codes)
                good = sum(1 for q in quotes.values() if "error" not in q)
                return self._send({"ok": 1 if good else 0, "at": time.strftime("%H:%M:%S"),
                                   "count": good, "quotes": quotes})
            if path == "/kline":
                code = one("code")
                if not code:
                    return self._send({"ok": 0, "error": "缺少 code"}, 400)
                try:
                    count = int(one("count", "400") or 400)
                except ValueError:
                    count = 400
                return self._send(SOURCE.kline(code, one("period", "1d") or "1d",
                                               max(5, min(5000, count)),
                                               one("dividend", "none") or "none"))
            if path == "/more":
                if not codes:
                    return self._send({"ok": 0, "error": "缺少 codes"}, 400)
                items = SOURCE.more(codes)          # 全部字段，不过滤
                return self._send({"ok": 1 if items else 0, "at": time.strftime("%H:%M:%S"),
                                   "items": items})
            if path == "/info":
                if not codes:
                    return self._send({"ok": 0, "error": "缺少 codes"}, 400)
                items = SOURCE.info(codes)          # 全部字段，不过滤
                return self._send({"ok": 1 if items else 0, "at": time.strftime("%H:%M:%S"),
                                   "items": items})
            if path == "/search":
                return self._send({"ok": 1, "items": SOURCE.search(one("q"), 12)})
            if path == "/formula":
                code = one("code")
                if not code:
                    return self._send({"ok": 0, "error": "缺少 code"}, 400)
                try:
                    count = int(one("count", "120") or 120)
                except ValueError:
                    count = 120
                try:
                    rc = int(one("return_count", "3") or 3)
                except ValueError:
                    rc = 3
                return self._send(SOURCE.formula(code, one("src", "MA(C,5);") or "MA(C,5);",
                                                 one("period", "1d") or "1d",
                                                 max(10, min(2000, count)),
                                                 max(1, min(500, rc))))
            return self._send({"ok": 0, "error": "没有这个地址"}, 404)
        except Exception as exc:
            log("接口出错 %s：%r" % (path, exc))
            return self._send({"ok": 0, "error": "%s: %s" % (type(exc).__name__, exc)}, 500)


def connector():
    """每秒扫一次：没连上就一直试，连上之后每 2 秒确认一次。"""
    while True:
        try:
            SOURCE.ensure()
        except Exception:
            pass
        time.sleep(2.0 if SOURCE.ready else RETRY_INTERVAL)


def main():
    SOURCE.ensure()
    threading.Thread(target=connector, daemon=True).start()
    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    httpd.daemon_threads = True
    log("服务已启动：http://%s:%d/health（通达信%s）"
        % (HOST, PORT, "已连接" if SOURCE.ready else "未连接，稍后自动重试"))
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        log("收到停止信号，正在退出")
    finally:
        httpd.server_close()
        SOURCE.close()


if __name__ == "__main__":
    main()
