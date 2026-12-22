# -*- coding: utf-8 -*-
"""界面上的小东西（图表设置、画线）存成文件。

为什么不用浏览器自己的存储：
    程序退出时会把浏览器窗口强行关掉（为了不留后台进程），
    那一下浏览器经常来不及把刚写的东西放到硬盘上，
    下次打开就成了「设置又没保存」。所以改存到本地服务这边：
    点一下就落盘，程序关得多快都不会丢。
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STORE_DIR = ROOT / ".runtime" / "store"

# 界面可能连着改好几项，读写排队，别互相盖掉
LOCK = threading.RLock()


def _path(name: str) -> Path:
    safe = "".join(ch for ch in str(name) if ch.isalnum() or ch in "-_.")
    return STORE_DIR / (safe + ".json")


def load(name: str):
    """读回来；没存过或文件坏了就返回 None（界面用自己的默认值）。"""
    path = _path(name)
    with LOCK:
        try:
            with path.open("r", encoding="utf-8") as fh:
                return json.load(fh)
        except Exception:
            return None


def save(name: str, value) -> None:
    path = _path(name)
    with LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(value, fh, ensure_ascii=False)
            os.replace(tmp, path)          # 先写临时文件再整体换掉，断电也不会写坏
        except Exception:
            try:
                os.unlink(tmp)
            except Exception:
                pass
            raise