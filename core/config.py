# -*- coding: utf-8 -*-
"""读配置。配置写错了就报一句人话，不要让程序带着错值跑。"""
from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

KNOWN_SOURCES = ("sina", "tencent", "eastmoney", "ths")


class ConfigError(Exception):
    """配置有问题，消息直接给人看。"""


@dataclass
class Config:
    interval_sec: float = 3.0
    trade_hours_only: bool = True
    request_timeout: float = 5.0
    symbols_file: str = "标的.txt"
    commission_per_trade: float = 0.1
    stamp_tax_rate: float = 0.0
    order_qty: int = 10
    max_position: int = 30
    initial_cash: float = 100000.0
    sources: tuple[str, ...] = KNOWN_SOURCES
    price_deviation_pct: float = 0.5
    block_on_conflict: bool = True
    signal_dir: str = "signals"
    webhook_url: str = ""
    log_dir: str = "logs"
    cooldown_sec: float = 60.0
    real_order: bool = False
    max_price_slip_pct: float = 1.0
    ui_color: bool = True
    ui_sound: bool = True
    close_out_enabled: bool = True
    close_out_time: str = "14:00"
    repo_enabled: bool = True
    repo_code: str = "131810"


def _num(raw, key, default, minimum=None, label=""):
    value = raw.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"配置项 {key} 必须是数字（{label}），现在写的是 {value!r}")
    value = float(value)
    if minimum is not None and value < minimum:
        raise ConfigError(f"配置项 {key} 不能小于 {minimum}（{label}），现在是 {value}")
    return value


def _int(raw, key, default, minimum=1, label=""):
    return int(_num(raw, key, default, minimum, label))


def _bool(raw, key, default):
    value = raw.get(key, default)
    if not isinstance(value, bool):
        raise ConfigError(f"配置项 {key} 只能写 true 或 false，现在写的是 {value!r}")
    return value


def _text(raw, key, default):
    value = raw.get(key, default)
    if not isinstance(value, str):
        raise ConfigError(f"配置项 {key} 必须带引号，例如 \"{default}\"")
    return value


def _clock(raw, key, default):
    """时间写成 "14:00" 这种样子。写错了当场报，别等到 14 点才发现没动。"""
    value = _text(raw, key, default)
    try:
        hour, minute = value.split(":")
        hour, minute = int(hour), int(minute)
    except (ValueError, AttributeError):
        raise ConfigError(f"配置项 {key} 必须写成 \"14:00\" 这样，现在写的是 {value!r}") from None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ConfigError(f"配置项 {key} 的时间不对：{value}（小时 0-23，分钟 0-59）")
    return f"{hour:02d}:{minute:02d}"


def load_config(path: Path) -> Config:
    if not path.exists():
        raise ConfigError(f"找不到配置文件：{path}")
    try:
        with open(path, "rb") as fh:
            raw = tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"配置文件格式不对，第 {getattr(exc, 'lineno', '?')} 行附近：{exc}") from exc

    sources = raw.get("sources", list(KNOWN_SOURCES))
    if not isinstance(sources, list) or not sources:
        raise ConfigError("配置项 sources 至少填一家，例如 [\"sina\", \"tencent\"]")
    bad = [s for s in sources if s not in KNOWN_SOURCES]
    if bad:
        raise ConfigError(
            f"配置项 sources 里有不认识的名字：{bad}；只能填 {list(KNOWN_SOURCES)}"
        )

    cfg = Config(
        interval_sec=_num(raw, "interval_sec", 3, 1, "刷新间隔，秒"),
        trade_hours_only=_bool(raw, "trade_hours_only", True),
        request_timeout=_num(raw, "request_timeout", 5, 1, "联网超时，秒"),
        symbols_file=_text(raw, "symbols_file", "标的.txt"),
        commission_per_trade=_num(raw, "commission_per_trade", 0.1, 0, "每笔佣金，元"),
        stamp_tax_rate=_num(raw, "stamp_tax_rate", 0.0, 0, "卖出印花税，百分比"),
        order_qty=_int(raw, "order_qty", 10, 1, "每次数量"),
        max_position=_int(raw, "max_position", 30, 1, "单只最大持仓"),
        initial_cash=_num(raw, "initial_cash", 100000, 0, "初始资金，元"),
        sources=tuple(sources),
        price_deviation_pct=_num(raw, "price_deviation_pct", 0.5, 0, "价格偏差报警线，百分比"),
        block_on_conflict=_bool(raw, "block_on_conflict", True),
        signal_dir=_text(raw, "signal_dir", "signals"),
        webhook_url=_text(raw, "webhook_url", ""),
        log_dir=_text(raw, "log_dir", "logs"),
        cooldown_sec=_num(raw, "cooldown_sec", 60, 0, "防重复冷却，秒"),
        real_order=_bool(raw, "real_order", False),
        max_price_slip_pct=_num(raw, "max_price_slip_pct", 1.0, 0, "能接受的价格偏离，百分比"),
        ui_color=_bool(raw, "ui_color", True),
        ui_sound=_bool(raw, "ui_sound", True),
        close_out_enabled=_bool(raw, "close_out_enabled", True),
        close_out_time=_clock(raw, "close_out_time", "14:00"),
        repo_enabled=_bool(raw, "repo_enabled", True),
        repo_code=_text(raw, "repo_code", "131810"),
    )
    if cfg.order_qty > cfg.max_position:
        raise ConfigError(
            f"order_qty（{cfg.order_qty}）不能大于 max_position（{cfg.max_position}），"
            "否则一买就超上限"
        )
    if not (len(cfg.repo_code) == 6 and cfg.repo_code.isdigit()):
        raise ConfigError(
            f"配置项 repo_code 必须是 6 位代码（深市 1 天期逆回购是 131810），"
            f"现在写的是 {cfg.repo_code!r}"
        )
    return cfg


def load_symbols(path: Path) -> dict[str, int | None]:
    """读标的清单：一行一个，可带数量；支持 # 注释，自动去掉 sh/sz 前缀。

    两种写法都行：
        111012          —— 用配置里的 order_qty
        111012 20       —— 这一只每次 20 张
    """
    if not path.exists():
        raise ConfigError(f"找不到标的清单：{path}")
    codes: dict[str, int | None] = {}
    for lineno, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        text = line.split("#", 1)[0].strip()
        if not text:
            continue
        parts = text.split()
        token = parts[0].replace(" ", "").upper()
        for prefix in ("SH", "SZ"):
            if token.startswith(prefix) and token[2:].isdigit():
                token = token[2:]
                break
        if not (len(token) == 6 and token.isdigit()):
            raise ConfigError(
                f"标的清单第 {lineno} 行「{line.strip()}」不是 6 位代码，"
                "应该写成 113050 这样的数字"
            )
        lots: int | None = None
        if len(parts) >= 2:
            raw_lots = parts[1]
            if not raw_lots.isdigit() or int(raw_lots) <= 0:
                raise ConfigError(
                    f"标的清单第 {lineno} 行的数量「{raw_lots}」不对，"
                    f"应该写正整数，例如 {token} 20"
                )
            lots = int(raw_lots)
        codes.setdefault(token, lots)
    return codes