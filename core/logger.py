# -*- coding: utf-8 -*-
"""日志：屏幕上看简版，文件里存详版。

文件按月分开：logs/运行-2026-11.log
**不自动删除**，留着慢慢查。想清理请手动删，程序不碰。

2026-11-02 事故：午休时某个等待循环一秒写几百行，一小时写了 320 万行、
日志文件涨到 390 MB。根因（next_open 返回当前时刻）已经修好，但这类事故
不能只靠"根因别复发"——所以加了 同类消息抑制：同一句话短时间里疯狂重复时，
只留前几条，之后每分钟汇总一次"又重复了多少次"，日志照样看得懂，但涨不起来。
"""
from __future__ import annotations

import logging
import sys
from datetime import datetime
from pathlib import Path

FORMAT_FILE = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
FORMAT_SCREEN = "%(asctime)s %(message)s"


class 同类消息抑制(logging.Filter):
    """同一句话在短时间内重复太多次时，中间那些不再逐条写。

    * 一轮重复里最多留前 5 条；
    * 之后每分钟补一条"这句话又重复了 N 次"，次数不丢，但文件不涨；
    * 十分钟没再出现就当这一轮结束，下次从头算；
    * 只有"完全相同的模板 + 完全相同的参数"才算同一句，不同代码/不同价格照常记。
    """

    def __init__(self, 窗口秒: float = 60.0, 允许条数: int = 5) -> None:
        super().__init__()
        self.窗口秒 = float(窗口秒)
        self.允许条数 = int(允许条数)
        self._key = None
        self._起点 = 0.0
        self._次数 = 0
        self._上次 = 0.0

    @staticmethod
    def _key_of(record: logging.LogRecord):
        return (record.levelno, record.msg, repr(record.args))

    def filter(self, record: logging.LogRecord) -> bool:  # noqa: A003 - logging 的约定名
        key = self._key_of(record)
        now = float(record.created)

        if key != self._key or now - self._上次 > self.窗口秒 * 10:
            self._key = key
            self._起点 = now
            self._次数 = 1
            self._上次 = now
            return True

        self._次数 += 1
        if self._次数 <= self.允许条数:
            self._上次 = now
            return True
        if now - self._上次 < self.窗口秒:
            return False

        self._上次 = now
        try:
            text = record.getMessage()
        except Exception:  # noqa: BLE001 - 格式化失败也不能让日志炸掉
            text = str(record.msg)
        record.msg = "%s　（同一句 %.0f 秒内重复了 %d 次，中间的不再逐条记）"
        record.args = (text, now - self._起点, self._次数)
        return True


class MonthlyFileHandler(logging.Handler):
    """按月写文件：跨月了自动换一个新文件，不删旧的。"""

    def __init__(self, log_dir: Path, encoding: str = "utf-8") -> None:
        super().__init__()
        self.log_dir = Path(log_dir)
        self.encoding = encoding
        self._stream = None
        self._month = ""

    def _ensure_stream(self) -> None:
        month = datetime.now().strftime("%Y-%m")
        if self._stream is not None and self._month == month:
            return
        if self._stream is not None:
            self._stream.close()
        self.log_dir.mkdir(parents=True, exist_ok=True)
        path = self.log_dir / f"运行-{month}.log"
        self._stream = open(path, "a", encoding=self.encoding)
        self._month = month

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._ensure_stream()
            self._stream.write(self.format(record) + "\n")
            self._stream.flush()
        except Exception:  # noqa: BLE001 - 日志写不进去也不能让程序崩
            self.handleError(record)

    def close(self) -> None:
        if self._stream is not None:
            self._stream.close()
            self._stream = None
        super().close()


def setup(log_dir: Path, level: str = "INFO") -> logging.Logger:
    logger = logging.getLogger("quant")
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
    for flt in list(logger.filters):
        logger.removeFilter(flt)

    logger.addFilter(同类消息抑制())

    file_handler = MonthlyFileHandler(log_dir)
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(logging.Formatter(FORMAT_FILE))
    logger.addHandler(file_handler)

    screen = logging.StreamHandler(stream=sys.stdout)
    screen.setLevel(getattr(logging, level.upper(), logging.INFO))
    screen.setFormatter(logging.Formatter(FORMAT_SCREEN))
    logger.addHandler(screen)

    return logger


def screen_level(logger: logging.Logger, level: str) -> None:
    for handler in logger.handlers:
        if isinstance(handler, logging.StreamHandler) and not isinstance(
            handler, logging.FileHandler
        ):
            handler.setLevel(getattr(logging, level.upper(), logging.INFO))