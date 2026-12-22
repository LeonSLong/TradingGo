# -*- coding: utf-8 -*-
"""极简 Chrome DevTools Protocol 客户端（只用标准库）。

用途：我们自己开一个 Edge 窗口，通过它的调试端口跟页面"对话"——
读页面内容、读登录后的 cookie、看它请求了哪些接口。
不需要装任何第三方库。
"""

from __future__ import annotations

import base64
import json
import os
import socket
import struct
import time
import urllib.request


# ---------------------------------------------------------------- WebSocket


class WS:
    """够用就好的 WebSocket 客户端（只处理文本帧）。"""

    def __init__(self, url: str, timeout: float = 20.0):
        assert url.startswith("ws://"), url
        rest = url[5:]
        hostport, _, path = rest.partition("/")
        host, _, port = hostport.partition(":")
        self.sock = socket.create_connection((host, int(port or 80)), timeout=timeout)
        self.sock.settimeout(timeout)
        self._buf = b""

        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f"GET /{path} HTTP/1.1\r\n"
            f"Host: {hostport}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "\r\n"
        )
        self.sock.sendall(req.encode())

        while b"\r\n\r\n" not in self._buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("调试端口握手失败")
            self._buf += chunk
        head, _, self._buf = self._buf.partition(b"\r\n\r\n")
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise ConnectionError("调试端口拒绝连接：" + head.decode("latin-1")[:120])

    # -- 收 --

    def _read(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("连接已断开")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def _frame(self) -> tuple[int, bytes]:
        b1, b2 = self._read(2)
        opcode = b1 & 0x0F
        masked = b2 & 0x80
        length = b2 & 0x7F
        if length == 126:
            length = struct.unpack(">H", self._read(2))[0]
        elif length == 127:
            length = struct.unpack(">Q", self._read(8))[0]
        mask = self._read(4) if masked else b""
        payload = self._read(length)
        if masked:
            payload = bytes(c ^ mask[i % 4] for i, c in enumerate(payload))
        return opcode, payload

    def recv_text(self) -> str | None:
        while True:
            opcode, payload = self._frame()
            if opcode == 1:
                return payload.decode("utf-8", "replace")
            if opcode == 8:
                return None
            if opcode == 9:                    # ping -> pong
                self._send_frame(10, payload)

    # -- 发 --

    def _send_frame(self, opcode: int, data: bytes) -> None:
        mask = os.urandom(4)
        n = len(data)
        header = bytearray([0x80 | opcode])
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", n)
        header += mask
        masked = bytes(c ^ mask[i % 4] for i, c in enumerate(data))
        self.sock.sendall(bytes(header) + masked)

    def send_text(self, text: str) -> None:
        self._send_frame(1, text.encode("utf-8"))

    def close(self) -> None:
        try:
            self._send_frame(8, b"")
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass


# ---------------------------------------------------------------- CDP


def debug_port_alive(port: int = 9222) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1.5) as r:
            return r.status == 200
    except Exception:
        return False


def list_targets(port: int = 9222) -> list[dict]:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=3) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def wait_target(port: int = 9222, match: str = "", timeout: float = 15.0) -> dict | None:
    """等某个页面（按 url 关键字匹配）出现。"""
    end = time.time() + timeout
    while time.time() < end:
        try:
            for t in list_targets(port):
                if t.get("type") != "page":
                    continue
                if not match or match in (t.get("url") or ""):
                    return t
        except Exception:
            pass
        time.sleep(0.3)
    return None


def close_browser(port: int = 9222) -> bool:
    """把受我们控制的那个浏览器整体关掉（不影响用户自己开的 Edge）。"""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=2) as r:
            ws_url = json.loads(r.read().decode("utf-8", "replace")).get("webSocketDebuggerUrl")
        if not ws_url:
            return False
        ws = WS(ws_url, timeout=5)
        ws.send_text(json.dumps({"id": 1, "method": "Browser.close", "params": {}}))
        time.sleep(0.4)
        ws.close()
        return True
    except Exception:
        return False


class CDP:
    """挂在某个页面上的会话。call() 发命令并等结果，事件交给 on_event。"""

    def __init__(self, ws_url: str, on_event=None):
        self.ws = WS(ws_url)
        self._id = 0
        self.on_event = on_event

    def call(self, method: str, timeout: float = 20.0, **params):
        self._id += 1
        mid = self._id
        self.ws.send_text(json.dumps({"id": mid, "method": method, "params": params}))
        end = time.time() + timeout
        while time.time() < end:
            text = self.ws.recv_text()
            if text is None:
                raise ConnectionError("调试连接被关闭")
            data = json.loads(text)
            if data.get("id") == mid:
                if "error" in data:
                    raise RuntimeError(data["error"].get("message", "CDP 出错"))
                return data.get("result") or {}
            if "method" in data and self.on_event:
                self.on_event(data)
        raise TimeoutError(f"{method} 超时")

    def eval(self, expression: str, timeout: float = 20.0):
        """在页面里执行 JS 并拿回结果（按值返回）。"""
        res = self.call(
            "Runtime.evaluate",
            timeout=timeout,
            expression=expression,
            returnByValue=True,
            awaitPromise=True,
        )
        if res.get("exceptionDetails"):
            raise RuntimeError(str(res["exceptionDetails"])[:300])
        return (res.get("result") or {}).get("value")

    def cookies(self, url: str = "https://t.10jqka.com.cn/") -> dict:
        res = self.call("Network.getCookies", urls=[url])
        return {c["name"]: c["value"] for c in res.get("cookies", [])}

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:
            pass