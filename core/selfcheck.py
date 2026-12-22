# -*- coding: utf-8 -*-
"""体检：一条命令把配置、标的、策略、行情源、目录全查一遍。"""
from __future__ import annotations

import time
import unicodedata
from datetime import datetime
from pathlib import Path

from .market import describe_market, instrument_type, min_unit
from .quotes import FETCHERS, SOURCE_NAMES, fetch_all


def _width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def _pad(text: str, width: int) -> str:
    return text + " " * max(0, width - _width(text))


def _clip(text: str, width: int) -> str:
    """按显示宽度截断，中文算两个格。"""
    if _width(text) <= width:
        return text
    out, used = "", 0
    for ch in text:
        step = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        if used + step > width - 1:
            break
        out += ch
        used += step
    return out + "…"


def _wrap(text: str, width: int) -> list[str]:
    """按显示宽度折行（中文算两格）。宁可折成两行，也不把内容切掉。"""
    if width <= 0:
        return [text]
    out: list[str] = []
    cur, used = "", 0
    for ch in text:
        step = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        if used + step > width and cur:
            out.append(cur)
            cur, used = "", 0
        cur += ch
        used += step
    if cur or not out:
        out.append(cur)
    return out


def _line(char: str = "-", width: int = 78) -> str:
    return char * width


def run_check(cfg, symbols, strategy, logger, root: Path) -> bool:
    codes = list(symbols)
    print()
    print(_line("="))
    print("  自检报告")
    print(_line("="))

    ok = True

    # 1 配置
    print("[1] 配置文件：通过")
    print(f"    刷新间隔 {cfg.interval_sec:g} 秒 | 每笔佣金 {cfg.commission_per_trade} 元 "
          f"| 每次 {cfg.order_qty} 张 | 单只上限 {cfg.max_position}")
    print(f"    数据源：{'、'.join(SOURCE_NAMES.get(n, n) for n in cfg.sources)}"
          f" | 打架阈值 {cfg.price_deviation_pct}%")
    # 2 标的
    if not codes:
        print("[2] 标的清单：空的 —— 请打开 标的.txt 把代码填进去")
        ok = False
    else:
        print(f"[2] 标的清单：{len(codes)} 只 —— {' '.join(codes)}")
        kinds = {"bond": "可转债", "etf": "基金", "stock": "股票", "other": "其他"}
        for code in codes:
            lots = symbols.get(code) or cfg.order_qty
            unit = min_unit(code)
            hint = f"每次 {lots}"
            if symbols.get(code):
                hint += "（清单里定的）"
            if lots < unit:
                hint += f"  ← 注意：最小单位是 {unit}，这样下单会被券商拒"
                ok = False
            elif lots % unit:
                hint += f"  ← 注意：必须是 {unit} 的整数倍"
                ok = False
            print(f"    {_pad(code, 8)}{_pad(kinds.get(instrument_type(code), '其他'), 8)}{hint}")

    # 3 策略
    params = []
    for name in ("固定手数", "持仓最多秒", "星体比例", "长实体比例", "要求跳空",
                 "窗口秒", "涨幅阈值", "跌幅阈值"):
        if hasattr(strategy, name):
            params.append(f"{name}={getattr(strategy, name)}")
    看K = "，看 1 分钟K线" if getattr(strategy, "需要K线", False) else ""
    print(f"[3] 策略文件：已加载{看K}（{'，'.join(params) or '无参数'}）")

    if not codes:
        print(_line())
        print("结论：先把标的填好再来。")
        return False

    # 4 行情源（逐个测，看谁慢谁挂）
    print("[4] 行情源：")
    for name in cfg.sources:
        fetcher = FETCHERS.get(name)
        start = time.perf_counter()
        try:
            data = fetcher(codes, cfg.request_timeout)  # type: ignore[misc]
            elapsed = time.perf_counter() - start
            got = sum(1 for c in codes if data.get(c, {}).get("price", 0) > 0)
            mark = "正常" if got == len(codes) else f"只拿到 {got}/{len(codes)}"
            print(f"    {_pad(name, 12)}{mark:<16}耗时 {elapsed:.2f} 秒")
            if got == 0:
                ok = False
        except Exception as exc:  # noqa: BLE001 - 体检就要把所有错都抓出来
            elapsed = time.perf_counter() - start
            print(f"    {_pad(name, 12)}失败：{type(exc).__name__}: {exc}（{elapsed:.2f} 秒）")
            ok = False

    # 5 各家交叉核对
    print("[5] 各家交叉核对：")
    quotes, errors = fetch_all(
        codes, cfg.sources, cfg.request_timeout, cfg.price_deviation_pct, logger
    )
    header = (
        f"    {_pad('代码', 8)}{_pad('名称', 12)}{_pad('现价', 10)}"
        f"{_pad('涨跌%', 9)}{_pad('买一', 10)}{_pad('卖一', 10)}源  偏差"
    )
    print(header)
    for code in codes:
        q = quotes.get(code)
        if q is None or q.price <= 0:
            print(f"    {_pad(code, 8)}拿不到价格（停牌？代码错？三家都空）")
            ok = False
            continue
        flag = "打架!" if q.conflict else "一致"
        print(
            f"    {_pad(code, 8)}{_pad(_clip(q.name or '-', 11), 12)}{_pad(f'{q.price:.3f}', 10)}"
            f"{_pad(f'{q.pct_change:+.2f}', 9)}{_pad(f'{q.best_bid:.3f}', 10)}"
            f"{_pad(f'{q.best_ask:.3f}', 10)}{len(q.per_source)}  "
            f"{q.deviation_pct:.3f}% {flag}"
        )
    if errors:
        print(f"    有源报错：{errors}")

    # 6 时间
    now = datetime.now()
    print(f"[6] 现在时间：{now:%Y-%m-%d %H:%M:%S}（{describe_market(now)}）")

    # 7 目录
    print("[7] 目录：")
    for folder in (cfg.log_dir, cfg.signal_dir, "state"):
        path = root / folder
        try:
            path.mkdir(parents=True, exist_ok=True)
            probe = path / ".写入测试"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            print(f"    {_pad(folder + '/', 14)}可写")
        except Exception as exc:  # noqa: BLE001
            print(f"    {_pad(folder + '/', 14)}写不了：{exc}")
            ok = False

    print(_line())
    if ok:
        print("结论：一切正常，可以开跑。命令：python run.py")
        print("      （周末/收盘也想看效果，用：python run.py --测试）")
    else:
        print("结论：上面标了问题，先按提示处理。")
    return ok