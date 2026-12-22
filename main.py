# -*- coding: utf-8 -*-
"""TradingGo 主程序（只有命令行，不画任何窗口）

它做这几件事：
  1) 在后台起一个只监听本机的网页服务（日志全部打在命令行里）
  2) 新建（或复用）一个专用虚拟桌面，把程序开在那里
  3) 用浏览器打开界面：默认全屏；界面上有「退出全屏 / 进入全屏」按钮
  4) 浏览器一关，程序就退出

常用参数：
  python main.py                 正常启动（专用虚拟桌面 + 全屏）
  python main.py --skip-desktop  不新建虚拟桌面
  python main.py --window        以窗口模式启动（默认全屏）
  python main.py --skip-browser  只起服务，自己用浏览器打开（调试用）
  python main.py --port 8800     指定端口

退出：界面上点「退出全屏」只是切窗口模式；真正关程序用 Alt+F4。
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from ctypes import wintypes
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from core import feed          # 行情源：多路取数 + 交叉核对
from core import blobstore      # 界面设置 / 画线的落盘存储
from core import ths_status   # 交易客户端：启动 / 登录状态 / 资金
from core import ths_web      # 同花顺网页版：登录态 / 自选股
from core import watchlist    # 自选股：本地清单 + 同花顺同步

# ---------------------------------------------------------------- 基础路径

ROOT = Path(__file__).resolve().parent
WEB_DIR = ROOT / "web"
RUNTIME = ROOT / ".runtime"
BROWSER_PROFILE = RUNTIME / "browser-profile"
DESKTOP_STATE = RUNTIME / "desktop.json"
LOG_FILE = RUNTIME / "运行.log"

APP_NAME = "TradingGo"
APP_USER_MODEL_ID = "TradingGo.Desktop.App"
DEFAULT_PORT = 8765
DEFAULT_SYMBOLS = ("000001.SH", "399001.SZ", "399006.SZ", "000300.SH")

EDGE_CANDIDATES = [
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
]


# ---------------------------------------------------------------- 日志
# 只有命令行输出，不做任何“面板/进度条”式绘制。

_log_lock = threading.Lock()


def log(msg: str) -> None:
    line = time.strftime("%H:%M:%S") + "  " + msg
    with _log_lock:
        try:
            print(line, flush=True)
        except Exception:
            pass
        try:
            LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            with LOG_FILE.open("a", encoding="utf-8") as fh:
                fh.write(time.strftime("%Y-%m-%d ") + line + "\n")
        except Exception:
            pass


# ---------------------------------------------------------------- 浏览器


class Browser:
    """全屏（kiosk）和窗口（app）两种模式之间切换。

    为什么退出全屏要重开窗口：浏览器的全屏一旦开起来，按 ESC 必然能退出，
    而我们要让 ESC 留给功能键用。kiosk 模式 ESC 退不出去，但没有“取消全屏”的接口，
    所以只能在两种模式之间换一次窗口（约 1 秒）。
    """

    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.mode = "full"          # full | window
        self.url = ""
        self.lock = threading.Lock()

    def _args(self, mode: str) -> list[str]:
        browser = find_browser()
        if browser is None:
            raise RuntimeError("没找到 Edge/Chrome")
        common = [
            f"--user-data-dir={BROWSER_PROFILE}",
            "--no-first-run",
            "--no-default-browser-check",
            # 让这个窗口在 Windows 里算作独立的程序（任务栏才好用我们自己的图标）
            f"--app-user-model-id={APP_USER_MODEL_ID}",
            "--disable-features=Translate,msEdgeTranslate,msEdgeSidebarV2,"
            "OverscrollHistoryNavigation,OverscrollHistoryNavigationOnSwipe,"
            "TouchpadOverscrollHistoryNavigation",
            # 关掉浏览器自带的"双指后退/前进"（保留捏合事件，图表要自己用）
            "--overscroll-history-navigation=0",
            "--disable-session-crashed-bubble",
            "--disable-infobars",
            "--autoplay-policy=no-user-gesture-required",
        ]
        if mode == "full":
            own = ["--kiosk", self.url, "--edge-kiosk-type=fullscreen"]
        else:
            own = [f"--app={self.url}", "--window-size=1280,820", "--window-position=120,60"]
        return [str(browser)] + own + common

    def launch(self, url: str, mode: str) -> subprocess.Popen:
        if not url:
            raise RuntimeError("还没有地址，不能开浏览器")
        kill_profile_browsers()          # 先清掉同一个配置的旧窗口，避免“新进程一闪就退”
        self.url = url
        self.mode = mode
        BROWSER_PROFILE.mkdir(parents=True, exist_ok=True)
        label = "全屏" if mode == "full" else "窗口"
        log(f"打开界面：{find_browser().name}（{label}）")
        proc = subprocess.Popen(self._args(mode), close_fds=True)
        self.proc = proc
        time.sleep(0.8)
        if proc.poll() is not None:
            log("浏览器进程提前退出了（被已有实例接管），继续等窗口")
        return proc

    def switch(self, mode: str) -> None:
        if mode not in ("full", "window") or mode == self.mode:
            return
        if self.proc is None:
            return
        with self.lock:
            old = self.proc
            self.mode = mode
        threading.Thread(target=self._restart, args=(old, mode), daemon=True).start()

    def _restart(self, old: subprocess.Popen | None, mode: str) -> None:
        if old is not None:
            try:
                old.terminate()
                old.wait(timeout=6)
            except Exception:
                pass
        try:
            self.launch(self.url, mode)
        except Exception as exc:
            log(f"切换窗口模式失败：{exc}")


def find_browser() -> Path | None:
    for candidate in EDGE_CANDIDATES:
        if candidate.exists():
            return candidate
    return None


def kill_trading_client() -> None:
    """关掉双子星交易客户端（只认它那个安装目录，不动别的同名程序）。"""
    script = (
        "Get-CimInstance Win32_Process -Filter \"Name='xiadan.exe'\" | "
        "Where-Object { $_.ExecutablePath -like '*双子星*' } | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            timeout=20,
            creationflags=0x08000000,
        )
    except Exception:
        pass


def kill_profile_browsers() -> None:
    """只关“用我们这份浏览器配置”的窗口，绝不动你日常的浏览器。"""
    script = (
        "Get-CimInstance Win32_Process -Filter \"Name='msedge.exe' or Name='chrome.exe'\" | "
        "Where-Object { $_.CommandLine -like '*TradingGo*' } | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            timeout=20,
            creationflags=0x08000000,   # 不弹黑窗口
        )
    except Exception:
        pass


def start_watchdog() -> None:
    """另起一个看不见的小进程：主程序一死（哪怕被强杀），它把浏览器也关掉。"""
    try:
        subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "--watchdog", str(os.getpid())],
            close_fds=True,
            creationflags=0x08000000 | 0x00000008,   # 不弹窗 + 独立进程
        )
    except Exception as exc:
        log(f"看门狗没起来：{exc}")


def run_watchdog(parent_pid: int) -> int:
    kernel32 = ctypes.windll.kernel32
    SYNCHRONIZE = 0x00100000
    handle = kernel32.OpenProcess(SYNCHRONIZE, False, parent_pid)
    if not handle:
        return 0
    kernel32.WaitForSingleObject(handle, 0xFFFFFFFF)
    kernel32.CloseHandle(handle)
    time.sleep(0.8)
    kill_profile_browsers()
    return 0


def alert(text: str) -> None:
    """没有控制台时（pythonw 启动），出错至少弹个框。"""
    try:
        if sys.stdout is None or sys.stderr is None:
            ctypes.windll.user32.MessageBoxW(None, text, APP_NAME, 0x10)
    except Exception:
        pass


def find_app_windows() -> list[int]:
    """所有标题带 TradingGo 的可见窗口（在别的虚拟桌面也算）。"""
    user32 = ctypes.windll.user32
    found = []

    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length == 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        if APP_NAME in buf.value:
            found.append(hwnd)
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return found


def has_app_window() -> bool:
    return bool(find_app_windows())


# ---------------------------------------------------------------- 任务栏图标
# Edge 的应用窗口默认用 Edge 自己的图标；这里直接给窗口塞我们的红点图标，
# 任务栏、Alt+Tab 就都跟着变了（浏览器更新后也一样管用）。

ICON_FILE = ROOT / "icon.ico"
_icon_handles: dict[int, int] = {}


def apply_window_icon() -> bool:
    user32 = ctypes.windll.user32
    hwnds = find_app_windows()
    if not hwnds or not ICON_FILE.exists():
        return False

    if not _icon_handles:
        LR_LOADFROMFILE, IMAGE_ICON = 0x0010, 1
        user32.LoadImageW.restype = wintypes.HANDLE
        user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                      ctypes.c_int, ctypes.c_int, wintypes.UINT]
        for size in (16, 32, 48):
            handle = user32.LoadImageW(None, str(ICON_FILE), IMAGE_ICON, size, size, LR_LOADFROMFILE)
            if handle:
                _icon_handles[size] = handle

    if not _icon_handles:
        return False

    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    WM_SETICON = 0x0080
    done = False
    for hwnd in hwnds:
        for which, size in ((0, 16), (1, 32)):      # ICON_SMALL / ICON_BIG
            handle = _icon_handles.get(size)
            if handle:
                user32.SendMessageW(hwnd, WM_SETICON, which, handle)
                done = True
    return done


def _icon_loop() -> None:
    """Chromium 偶尔会把图标改回去，所以隔一会儿再补一次。"""
    while True:
        try:
            apply_window_icon()
        except Exception:
            pass
        time.sleep(5)


# ---------------------------------------------------------------- 通达信服务
# 通达信客户端由用户自己启动（他明确要求不要自动开）。
# 这里只管 TradingGo 自己的两个行情服务：它们连不上客户端也不会崩，等就是了。

TDX_SERVICE = ROOT / "tdx_service.py"
TDXAPI_EXE = ROOT / "bin" / "tdxapi.exe"
TDX_SERVICE_PORT = 8000
TDXAPI_PORT = 8001

_child_procs: dict[str, subprocess.Popen] = {}
_child_lock = threading.Lock()


def port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.5) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            return sock.connect_ex((host, port)) == 0
    except Exception:
        return False


def _start_hidden(key: str, exe: Path, args: list[str], cwd: Path,
                  detached: bool = False) -> bool:
    """启动一个不弹窗口的进程。detached=True 表示父进程退出后它继续活着。"""
    try:
        info = subprocess.STARTUPINFO()
        info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        info.wShowWindow = 0                      # SW_HIDE
        flags = subprocess.DETACHED_PROCESS if detached else subprocess.CREATE_NO_WINDOW
        proc = subprocess.Popen([str(exe)] + list(args), cwd=str(cwd),
                                startupinfo=info, creationflags=flags)
        with _child_lock:
            _child_procs[key] = proc
        return True
    except Exception as exc:
        log(f"启动 {exe.name} 失败：{exc}")
        return False


def ensure_service(key: str, label: str, port: int, exe: Path, args: list[str],
                   wait: float = 25.0) -> str:
    if port_open(port):
        return f"{label} 已在运行"
    if not exe.exists():
        return f"{label} 没找到：{exe}"
    if not _start_hidden(key, exe, args, ROOT):
        return f"{label} 启动失败"
    deadline = time.time() + wait
    while time.time() < deadline:
        if port_open(port):
            return f"{label} 已启动"
        time.sleep(0.5)
    return f"{label} 启动超时（端口 {port} 没起来）"


def start_tdx_stack() -> None:
    """把两个行情服务拉起来。通达信客户端不动，用户自己开。"""
    try:
        log(ensure_service("tdx-service", "通达信行情服务", TDX_SERVICE_PORT,
                           Path(sys.executable), [str(TDX_SERVICE)], wait=30))
        if TDXAPI_EXE.exists():
            log(ensure_service("tdxapi", "通达信服务器协议服务", TDXAPI_PORT,
                               TDXAPI_EXE, [], wait=40))
        else:
            log("还没有 bin\\tdxapi.exe，分钟线先用网页源")
    except Exception as exc:
        log(f"行情服务没拉起来：{exc}")


def service_watchdog() -> None:
    """隔一会儿看一眼两个行情服务在不在，被关掉了就自己拉回来。"""
    while True:
        time.sleep(45)
        try:
            if not port_open(TDX_SERVICE_PORT):
                log(ensure_service("tdx-service", "通达信行情服务", TDX_SERVICE_PORT,
                                   Path(sys.executable), [str(TDX_SERVICE)], wait=20))
            if TDXAPI_EXE.exists() and not port_open(TDXAPI_PORT):
                log(ensure_service("tdxapi", "通达信服务器协议服务", TDXAPI_PORT,
                                   TDXAPI_EXE, [], wait=30))
        except Exception as exc:
            log(f"服务巡检出错：{exc}")


def stop_tdx_stack() -> None:
    """退出时只关我们自己拉起来的两个行情服务，通达信客户端留着（不碍事）。"""
    with _child_lock:
        procs = {k: p for k, p in _child_procs.items() if k != "tdx"}
    for key, proc in procs.items():
        try:
            proc.terminate()
        except Exception:
            pass


BROWSER = Browser()


# ---------------------------------------------------------------- 网页服务


class Handler(SimpleHTTPRequestHandler):
    """静态文件 + 几个只读接口。接行情/下单都加在这里。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB_DIR), **kwargs)

    def log_message(self, fmt, *args):
        return

    def end_headers(self):
        self.send_header("Cache-Control", "no-store, must-revalidate")
        self.send_header("Pragma", "no-cache")
        super().end_headers()

    def _same_origin(self) -> bool:
        """只接受本程序自己页面的请求，挡住其他网页对本地接口的调用。"""
        port = self.server.server_port
        hosts = (f"127.0.0.1:{port}", f"localhost:{port}")
        host = (self.headers.get("Host") or "").lower()
        if host not in hosts:
            return False
        allowed = {f"http://{name}" for name in hosts}
        origin = (self.headers.get("Origin") or "").rstrip("/").lower()
        if origin and origin not in allowed:
            return False
        site = (self.headers.get("Sec-Fetch-Site") or "").lower()
        if site and site not in ("same-origin", "none"):
            return False
        referer = (self.headers.get("Referer") or "").rstrip("/").lower()
        if referer and not any(referer.startswith(url + "/") or referer == url for url in allowed):
            return False
        return True

    def do_GET(self):
        if not self._same_origin():
            return self._json({"ok": False, "error": "只接受本程序页面的请求"}, 403)
        path = self.path.split("?")[0]

        if path in ("/", "/index.html"):
            log(f"页面加载（第 {getattr(self.server, 'page_hits', 0) + 1} 次）")
            self.server.page_hits = getattr(self.server, "page_hits", 0) + 1

        if path == "/api/meta":
            return self._json({
                "app": APP_NAME,
                "version": "0.2-ui",
                "window": BROWSER.mode,
                "data": "示意数据",
                "port": self.server.server_port,
            })
        if path == "/api/health":
            return self._json({"ok": True, "time": time.strftime("%Y-%m-%d %H:%M:%S")})
        if path == "/api/window":
            return self._window()
        if path == "/api/quotes":
            return self._quotes()
        if path == "/api/kline":
            return self._kline()
        if path == "/api/search":
            return self._search()
        if path == "/api/indices":
            return self._indices()
        if path == "/api/intraday":
            return self._intraday()
        if path == "/api/breadth":
            return self._breadth()
        if path == "/api/depth":
            return self._depth()
        if path == "/api/extras":
            return self._extras()
        if path == "/api/formula":
            return self._formula()
        if path == "/api/formulas":
            return self._json({"ok": True, "items": feed.formulas()})
        if path == "/api/trade/fill":
            return self._trade_fill()
        if path == "/api/trade/status":
            return self._json({"ok": True, **ths_status.snapshot()})
        if path == "/api/trade/launch":
            return self._trade_launch()
        if path == "/api/trade/focus":
            info = ths_status.focus()
            log("把双子星拉到前台" if info.get("running") else "双子星没开，准备拉起")
            return self._json({"ok": True, **info})
        if path == "/api/watchlist":
            return self._json({"ok": True, "items": watchlist.load()})
        if path == "/api/watchlist/add":
            return self._watch_add()
        if path == "/api/watchlist/remove":
            return self._watch_remove()
        if path == "/api/watchlist/restore":
            return self._watch_restore()
        if path == "/api/watchlist/remove-remote":
            return self._watch_remove_remote()
        if path == "/api/watchlist/sync":
            return self._watch_sync()
        if path == "/api/ths/login":
            return self._json({"ok": True, **ths_web.start_login()})
        if path == "/api/ths/status":
            return self._json({"ok": True, **ths_web.status()})
        if path == "/api/ths/logout":
            ths_web.forget()
            return self._json({"ok": True, **ths_web.status()})
        if path == "/api/store":
            from urllib.parse import parse_qs, urlparse

            query = parse_qs(urlparse(self.path).query)
            name = (query.get("name") or [""])[0].strip()
            if not name:
                return self._json({"ok": False, "error": "要带 name"}, 400)
            return self._json({"ok": True, "name": name, "value": blobstore.load(name)})
        if path == "/api/quit":
            return self._quit_app()
        return super().do_GET()

    def do_POST(self):
        if not self._same_origin():
            return self._json({"ok": False, "error": "只接受本程序页面的请求"}, 403)
        path = self.path.split("?")[0]
        if path == "/api/store":
            try:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b"{}"
                payload = json.loads(raw.decode("utf-8") or "{}")
            except Exception as exc:                       # noqa: BLE001
                return self._json({"ok": False, "error": f"内容读不出来：{exc}"}, 400)
            name = str(payload.get("name") or "").strip()
            if not name or not all(c.isalnum() or c in "-_." for c in name):
                return self._json({"ok": False, "error": "name 不对"}, 400)
            try:
                blobstore.save(name, payload.get("value"))
            except Exception as exc:                       # noqa: BLE001
                return self._json({"ok": False, "error": f"存不下来：{exc}"}, 500)
            return self._json({"ok": True, "name": name})
        return self._json({"ok": False, "error": "不认识的地址"}, 404)

    def _quit_app(self) -> None:
        """退出：把界面、双子星这些"附带程序"一起关掉，然后结束自己。"""
        log("收到退出指令：正在关闭界面和双子星…")
        self._json({"ok": True, "bye": True})

        def _worker() -> None:
            time.sleep(0.4)
            kill_profile_browsers()
            kill_trading_client()
            stop_tdx_stack()
            time.sleep(0.8)
            log("已退出")
            os._exit(0)

        threading.Thread(target=_worker, daemon=True).start()

    def _window(self):
        from urllib.parse import parse_qs, urlparse

        query = parse_qs(urlparse(self.path).query)
        mode = (query.get("mode") or [""])[0]
        if mode not in ("full", "window"):
            return self._json({"ok": False, "error": "mode 只能是 full 或 window"})
        log(f"切换窗口模式：{'全屏' if mode == 'full' else '窗口'}")
        self._json({"ok": True, "mode": mode})
        # 先把回复发出去，再重开窗口，避免页面等不到结果
        threading.Timer(0.25, BROWSER.switch, args=(mode,)).start()

    def _json(self, payload, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    # ---------------- 交易 ----------------

    def _trade_fill(self) -> None:
        """快速下单：把代码和价格填进双子星的买入/卖出页，**不提交**，等他自个儿点确认。"""
        from urllib.parse import parse_qs, urlparse

        from core.ths_client import ClientNotRunning, THSClient

        query = parse_qs(urlparse(self.path).query)
        code = (query.get("code") or [""])[0].strip()
        price = (query.get("price") or [""])[0].strip()
        side = (query.get("side") or ["buy"])[0]
        qty = (query.get("qty") or [""])[0].strip()
        bare = code.split(".")[0]
        if not (bare.isdigit() and len(bare) == 6):
            return self._json({"ok": False, "error": "代码不对"})
        if side not in ("buy", "sell"):
            side = "buy"

        try:
            if not ths_status.snapshot().get("running"):
                ths_status.launch()                    # 没开就先把它拉起来
                for _ in range(24):
                    time.sleep(0.5)
                    if ths_status.snapshot().get("running"):
                        break
                if not ths_status.snapshot().get("running"):
                    return self._json(
                        {"ok": False, "error": "双子星正在启动，等它开好了再双击一次"}, 500)
            client = THSClient()
        except ClientNotRunning:
            return self._json({"ok": False, "error": "双子星没开，先点右上角「未登录」把它打开"}, 500)
        except Exception as exc:                       # noqa: BLE001
            return self._json({"ok": False, "error": f"连不上双子星：{exc}"}, 500)

        try:
            ths_status.focus()
            client.switch_page(side)
            client.clear_form()
            client.write("Edit", 1032, bare)           # 代码：一次粘贴，不再逐字敲
            for _ in range(12):                        # 等它把证券名称认出来
                time.sleep(0.1)
                if client.code_name():
                    break
            # 价格框里原本就有一份自动带的价格，所以必须先全选再写，否则会叠成"1.221.22"
            client.write("Edit", 1033, price)
            time.sleep(0.2)
            got = client.价格框()
            if got and got.replace(",", "") != price:
                client.write("Edit", 1033, price)      # 再来一次（同样是全选替换）
                time.sleep(0.2)
                got = client.价格框()
            if qty:
                client.write("Edit", 1034, qty)
                time.sleep(0.2)
            values = client.form_values()
        except Exception as exc:                       # noqa: BLE001
            log(f"快速下单填单失败：{exc}")
            return self._json({"ok": False, "error": f"填单失败：{exc}"}, 500)

        log(f"快速下单：{'买入' if side == 'buy' else '卖出'} {bare} 价格 {price}（表单里现在是 {got or '?'}，等他确认）")
        return self._json({
            "ok": True,
            "side": side,
            "code": bare,
            "price": got or price,
            "want": price,
            "filled": values,
            "need_confirm": True,
        })

    def _trade_launch(self) -> None:
        info = ths_status.launch()
        log(f"交易客户端：{info.get('reason')}")
        time.sleep(0.6)
        self._json({"ok": True, **info, **ths_status.snapshot()})

    # ---------------- 自选股 ----------------

    def _watch_add(self) -> None:
        from urllib.parse import parse_qs, urlparse

        query = parse_qs(urlparse(self.path).query)
        code = (query.get("code") or [""])[0].strip()
        if not code:
            return self._json({"ok": False, "error": "要带代码，例如 600000"})
        symbol = watchlist.guess_symbol(code)
        if not symbol:
            return self._json({"ok": False, "error": "代码要是 6 位数字"})

        name = ""
        try:                                  # 顺手把名字查出来
            data = feed.get_quotes([symbol], ttl=0)
            name = (data.get("quotes", {}).get(symbol) or {}).get("name", "")
        except Exception:
            pass
        items = watchlist.add(symbol, name)
        push = {"ok": True, "skipped": True}
        if (query.get("nosync") or ["0"])[0] != "1":
            push = ths_web.add_stock(symbol)     # 同时写进同花顺自选
            log(f"加入同花顺自选：{symbol} -> {'成功' if push.get('ok') else push.get('error')}")
        log(f"自选加入 {symbol} {name}".strip())
        self._json({"ok": True, "items": items, "symbol": symbol, "push": push})

    def _watch_remove(self) -> None:
        from urllib.parse import parse_qs, urlparse

        query = parse_qs(urlparse(self.path).query)
        code = (query.get("code") or [""])[0].strip()
        symbol = watchlist.guess_symbol(code) or code
        remote = None
        if (query.get("ths") or [""])[0] == "1":
            remote = ths_web.del_stock(symbol)
            if not remote.get("ok"):
                # 同花顺那边删不掉，本地就先别删，免得两边不一致
                log(f"删除同花顺自选失败：{symbol} {remote.get('error')}")
                return self._json({"ok": False,
                                   "needLogin": bool(remote.get("needLogin")),
                                   "error": remote.get("error") or "同花顺那边没删掉，本地也保留了"})
            log(f"已从同花顺自选删除：{symbol}")
        self._json({"ok": True, "items": watchlist.remove(symbol), "remote": remote})

    def _watch_restore(self) -> None:
        from urllib.parse import parse_qs, urlparse

        query = parse_qs(urlparse(self.path).query)
        code = (query.get("code") or [""])[0].strip()
        name = (query.get("name") or [""])[0]
        try:
            index = int((query.get("index") or ["-1"])[0])
        except ValueError:
            index = -1
        symbol = watchlist.guess_symbol(code) or code
        push = ths_web.add_stock(symbol)          # 同花顺那边也加回来
        items = watchlist.restore({"code": symbol, "name": name}, index)
        log(f"撤销删除：{symbol} {name}".strip()
            + ("（同花顺已加回）" if push.get("ok") else f"（同花顺没加回：{push.get('error')}）"))
        self._json({"ok": True, "items": items, "push": push})

    def _watch_remove_remote(self) -> None:
        """只删同花顺那边的自选（本地早就删过了）。支持一次传多个代码。"""
        from urllib.parse import parse_qs, urlparse

        query = parse_qs(urlparse(self.path).query)
        raw = (query.get("codes") or [""])[0]
        codes = [c.strip() for c in raw.split(",") if c.strip()]
        if not codes:
            return self._json({"ok": False, "error": "没给代码"})

        removed, failed, need_login = [], [], False
        for code in codes:
            symbol = watchlist.guess_symbol(code) or code
            result = ths_web.del_stock(symbol)
            if result.get("ok"):
                removed.append(symbol)
            else:
                failed.append(symbol)
                need_login = need_login or bool(result.get("needLogin"))
        if removed:
            log(f"批量删除同花顺自选：{', '.join(removed)}")
        if failed:
            log(f"批量删除同花顺自选失败：{', '.join(failed)}")
        self._json({"ok": not failed, "removed": removed, "failed": failed,
                    "needLogin": need_login})

    def _watch_sync(self) -> None:
        from urllib.parse import parse_qs, urlparse

        query = parse_qs(urlparse(self.path).query)
        prefer_local = (query.get("source") or [""])[0] == "local"

        if prefer_local:
            result = watchlist.sync_from_ths()
        else:
            result = watchlist.sync_from_ths_web()
            if not result.get("ok") and result.get("needLogin"):
                log(f"同步同花顺自选：需要登录（{result.get('error')}）")
                return self._json(result)
            if not result.get("ok"):
                # 网页版临时取不到（断网等）→ 用硬盘上的缓存兜底，别让按钮点不动
                local = watchlist.sync_from_ths()
                if local.get("ok"):
                    local["fellBack"] = True
                    local["webError"] = result.get("error", "")
                    result = local

        log(f"同步自选：{result.get('source', '')} 共 {result.get('total', 0)} 只，"
            f"新增 {result.get('added', 0)} 只，移除 {result.get('removed', 0)} 只")
        self._json(result)

    # ---------------- 搜索 ----------------

    def _search(self) -> None:
        from urllib.parse import parse_qs, urlparse

        query = parse_qs(urlparse(self.path).query)
        word = (query.get("q") or [""])[0].strip()
        if not word:
            return self._json({"ok": True, "items": []})
        try:
            items = feed.search(word)
        except Exception as exc:
            return self._json({"ok": False, "error": str(exc), "items": []})
        self._json({"ok": True, "items": items})

    # ---------------- 行情 ----------------

    def _quotes(self) -> None:
        from urllib.parse import parse_qs, urlparse

        query = parse_qs(urlparse(self.path).query)
        raw = (query.get("symbols") or [""])[0]
        symbols = [s for s in raw.split(",") if s] or [i["code"] for i in watchlist.load()]
        try:
            data = feed.get_quotes(symbols, ttl=0.8)
        except Exception as exc:
            log(f"取行情失败：{exc}")
            return self._json({"ok": False, "error": str(exc)}, 500)
        self._json({"ok": True, **data})

    def _indices(self) -> None:
        try:
            data = feed.get_indices()
        except Exception as exc:
            log(f"取指数失败：{exc}")
            return self._json({"ok": False, "error": str(exc)}, 500)
        self._json({"ok": True, **data})

    def _intraday(self) -> None:
        from urllib.parse import parse_qs, urlparse

        query = parse_qs(urlparse(self.path).query)
        key = (query.get("key") or ["sh"])[0]
        try:
            data = feed.get_intraday(key)
        except Exception as exc:
            log(f"取分时失败（{key}）：{exc}")
            return self._json({"ok": False, "error": str(exc)}, 500)
        self._json({"ok": True, **data})

    def _breadth(self) -> None:
        try:
            data = feed.get_breadth()
        except Exception as exc:
            log(f"取涨跌家数失败：{exc}")
            return self._json({"ok": False, "error": str(exc)}, 500)
        self._json({"ok": True, **data})

    def _depth(self) -> None:
        from urllib.parse import parse_qs, urlparse

        query = parse_qs(urlparse(self.path).query)
        code = (query.get("code") or ["000001.SH"])[0]
        try:
            data = feed.get_depth(code)
        except Exception as exc:
            log(f"取五档明细失败（{code}）：{exc}")
            return self._json({"ok": False, "error": str(exc)}, 500)
        self._json({"ok": True, **data})

    def _extras(self) -> None:
        """把一只票能读到的所有指标一次给全（客户端优先，服务器协议补）。"""
        from urllib.parse import parse_qs, urlparse

        query = parse_qs(urlparse(self.path).query)
        code = (query.get("code") or [""])[0].strip()
        if not code:
            return self._json({"ok": False, "error": "要带 code"}, 400)
        try:
            data = feed.extras(code)
        except Exception as exc:
            log(f"取全字段失败（{code}）：{exc}")
            return self._json({"ok": False, "error": str(exc)}, 500)
        self._json({"ok": True, **data})

    def _formula(self) -> None:
        """跑通达信公式指标（228 个内置公式 + 自定义源码）。"""
        from urllib.parse import parse_qs, urlparse

        query = parse_qs(urlparse(self.path).query)
        code = (query.get("code") or [""])[0].strip()
        src = (query.get("src") or ["MA(C,5);"])[0].strip()
        period = (query.get("period") or ["1d"])[0].strip() or "1d"
        try:
            count = int((query.get("count") or ["120"])[0])
        except ValueError:
            count = 120
        try:
            rc = int((query.get("return_count") or ["3"])[0])
        except ValueError:
            rc = 3
        if not code:
            return self._json({"ok": False, "error": "要带 code"}, 400)
        try:
            data = feed.formula(code, src, period, max(10, min(2000, count)),
                                max(1, min(500, rc)))
        except Exception as exc:
            log(f"算公式失败（{code} {src}）：{exc}")
            return self._json({"ok": False, "error": str(exc)}, 500)
        self._json({"ok": True, **data})

    def _kline(self) -> None:
        from urllib.parse import parse_qs, urlparse

        query = parse_qs(urlparse(self.path).query)
        symbol = (query.get("symbol") or ["000001.SH"])[0]
        period = (query.get("period") or ["日线"])[0]
        try:
            count = int((query.get("count") or ["400"])[0])
        except ValueError:
            count = 400
        count = max(60, min(2000, count))
        try:
            data = feed.get_kline(symbol, period, count)
        except Exception as exc:
            log(f"取K线失败：{exc}")
            return self._json({"ok": False, "error": str(exc)}, 500)
        self._json({"ok": True, **data})


def pick_port(preferred: int) -> int:
    for port in range(preferred, preferred + 30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError("8765 之后的 30 个端口都被占用了，请用 --port 换一个")


def start_server(port: int) -> ThreadingHTTPServer:
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=httpd.serve_forever, name="web", daemon=True).start()
    return httpd


def wait_ready(url: str, timeout: float = 8.0) -> bool:
    # 本机地址必须绕开系统代理，否则开着 VPN/代理时会连不上自己
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with opener.open(url, timeout=1) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.15)
    return False


# ---------------------------------------------------------------- 虚拟桌面
# Windows 没有公开的“新建桌面”接口，最稳的做法是模拟 Win+Ctrl+D。
# 建完从注册表里对比 GUID 列表，确认真的多出来一个，再记下来。

VK_LWIN = 0x5B
VK_CONTROL = 0x11
VK_D = 0x44
KEYEVENTF_KEYUP = 0x0002

ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


def _send_keys(vk_list) -> None:
    user32 = ctypes.windll.user32
    for vk in vk_list:
        inp = INPUT(type=1, u=_INPUTUNION(ki=KEYBDINPUT(vk, 0, 0, 0, 0)))
        user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
        time.sleep(0.03)
    for vk in reversed(vk_list):
        inp = INPUT(type=1, u=_INPUTUNION(ki=KEYBDINPUT(vk, 0, KEYEVENTF_KEYUP, 0, 0)))
        user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
        time.sleep(0.03)


def read_desktop_ids() -> list[str]:
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\VirtualDesktops",
        ) as key:
            raw, _ = winreg.QueryValueEx(key, "VirtualDesktopIDs")
    except Exception:
        return []
    if not isinstance(raw, (bytes, bytearray)):
        return []
    return [bytes(raw[i : i + 16]).hex() for i in range(0, len(raw) - 15, 16)]


def load_state() -> dict:
    try:
        return json.loads(DESKTOP_STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(data: dict) -> None:
    RUNTIME.mkdir(parents=True, exist_ok=True)
    DESKTOP_STATE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def ensure_desktop(reuse: bool = False) -> str:
    """准备一个专属虚拟桌面。

    上次那个桌面还在就直接用，不新建；只有它没了才新建一个。
    reuse=True 时不管怎样都不新建（调试用）。
    """
    before = read_desktop_ids()
    saved = load_state().get("desktop_id")

    if saved and saved in before:
        return "上次那个专用虚拟桌面还在，直接用（没有新建）"
    if reuse:
        return "复用上次的专用虚拟桌面（记录已失效，留在当前桌面）"

    _send_keys([VK_LWIN, VK_CONTROL, VK_D])

    after = before
    for _ in range(20):  # 最多等 4 秒
        time.sleep(0.2)
        after = read_desktop_ids()
        if len(after) > len(before):
            break

    if len(after) <= len(before):        # 没成功就再试一次（有时第一次按键会被吞）
        time.sleep(0.6)
        _send_keys([VK_LWIN, VK_CONTROL, VK_D])
        for _ in range(20):
            time.sleep(0.2)
            after = read_desktop_ids()
            if len(after) > len(before):
                break

    new_ids = [g for g in after if g not in before]
    if not new_ids:
        return "没能新建虚拟桌面（锁屏状态下 Windows 不让模拟按键），仍在当前桌面打开"
    save_state({"desktop_id": new_ids[-1], "created_at": time.strftime("%Y-%m-%d %H:%M:%S")})
    return f"已新建专用虚拟桌面（现在一共 {len(after)} 个 · Ctrl+Win+←/→ 切换）"


# ---------------------------------------------------------------- 入口


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = argparse.ArgumentParser(description=f"{APP_NAME} 启动器")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--skip-desktop", action="store_true", help="不新建虚拟桌面")
    parser.add_argument("--skip-browser", action="store_true", help="只起服务，不打开浏览器")
    parser.add_argument("--window", action="store_true", help="以窗口模式启动（默认全屏）")
    parser.add_argument("--reuse-desktop", action="store_true", help="复用上次的虚拟桌面（调试用）")
    parser.add_argument("--watchdog", type=int, default=0, help="内部用：看着父进程，父进程一死就关浏览器")
    args = parser.parse_args()

    if args.watchdog:
        return run_watchdog(args.watchdog)


    RUNTIME.mkdir(parents=True, exist_ok=True)
    log("=" * 56)
    log(f"{APP_NAME} 启动")
    log("=" * 56)

    try:
        port = pick_port(args.port)
        httpd = start_server(port)
    except Exception as exc:
        log(f"起服务失败：{exc}")
        alert(f"网页服务起不来：{exc}")
        return 1

    url = f"http://127.0.0.1:{port}/"
    if not wait_ready(url):
        log("网页服务没有响应，停止启动")
        httpd.shutdown()
        return 1
    log(f"网页服务就绪：{url}")

    # 后台把通达信 + 两个行情服务拉起来（不挡界面）
    threading.Thread(target=start_tdx_stack, daemon=True).start()
    threading.Thread(target=service_watchdog, daemon=True).start()

    if not args.skip_desktop:
        log(ensure_desktop(reuse=args.reuse_desktop))

    if args.skip_browser:
        log("跳过浏览器。按 Ctrl+C 结束。")
        try:
            while True:
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        httpd.shutdown()
        return 0

    start_watchdog()

    mode = "window" if args.window else "full"
    proc = BROWSER.launch(url, mode)
    log("界面已打开。关程序用 Alt+F4；这里等它关闭。")

    # 把任务栏图标换成红点（Chromium 有时会改回去，所以后台一直补）
    threading.Thread(target=_icon_loop, daemon=True).start()

    # 判断“界面还在不在”：看窗口标题，比看进程靠谱（浏览器会转手给子进程）
    missing_since = None
    while True:
        alive = has_app_window() or (BROWSER.proc is not None and BROWSER.proc.poll() is None)
        if alive:
            missing_since = None
        else:
            if missing_since is None:
                missing_since = time.time()
            elif time.time() - missing_since > 3:
                break
        time.sleep(0.4)

    log("界面已关闭，程序退出")
    kill_profile_browsers()
    httpd.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
