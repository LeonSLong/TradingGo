# -*- coding: utf-8 -*-
"""每天收尾时落盘两样东西，都放在 state 目录里：

1. `日报-YYYY-MM-DD.txt` —— 给人看的当天小结（成交、盈亏、持仓、收工做了什么），
   关了窗口也还能翻出来看。用记事本直接打开。
2. `累计.csv` —— 一天一行，攒成一张流水表，用 Excel 打开就能看"这个月一共赚了多少"。
   （存的是带 BOM 的 UTF-8，不然 Excel 打开中文会乱码。）

日报每天都重写一次（同一天跑几次都只有一份，内容以最后一次为准），
累计表同一天也只留一行。
"""
from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

日报前缀 = "日报-"
累计文件名 = "累计.csv"
累计表头 = ["日期", "模式", "成交笔数", "已实现盈亏", "手续费", "净盈亏",
            "可用资金", "持仓市值", "收工"]


def 日报路径(状态目录, 日期: str | None = None) -> Path:
    day = 日期 or datetime.now().strftime("%Y-%m-%d")
    return Path(状态目录) / f"{日报前缀}{day}.txt"


def 写日报(状态目录, ledger, *, 收工=None, 配置=None, 行情=None,
           备注: str | None = None, 日期: str | None = None) -> Path:
    """把当天的情况写成一份 txt。返回文件路径。写不进去也不抛异常给主流程。"""
    day = 日期 or getattr(ledger, "date", None) or datetime.now().strftime("%Y-%m-%d")
    path = 日报路径(状态目录, day)
    真实 = bool(getattr(配置, "real_order", False)) if 配置 is not None else False

    持仓市值, 浮动盈亏 = _算持仓(ledger, 行情)
    净盈亏 = float(ledger.realized) - float(ledger.fees)

    lines = [
        "=" * 58,
        f"  LQmt 当日小结　{day}",
        "=" * 58,
        f"  运行模式：{'真实下单' if 真实 else '模拟（没动真账户）'}",
        f"  成交笔数：{ledger.trades}",
        f"  已实现盈亏：{ledger.realized:+,.2f} 元（未扣手续费）",
        f"  手续费合计：{ledger.fees:,.2f} 元",
        f"  净盈亏：{净盈亏:+,.2f} 元",
        f"  可用资金：{ledger.cash:,.2f} 元",
        f"  持仓市值：{持仓市值:,.2f} 元",
        f"  浮动盈亏：{浮动盈亏:+,.2f} 元",
    ]
    if ledger.positions:
        lines.append("  持仓明细：")
        for code, pos in ledger.positions.items():
            价格 = _现价({**pos, "code": code}, 行情)
            lines.append(
                f"    {code} {pos.get('name', '')}  {pos.get('qty')}  "
                f"成本 {float(pos.get('cost', 0)):.3f}  现价 {价格:.3f}  "
                f"浮动 {(价格 - float(pos.get('cost', 0))) * int(pos.get('qty', 0)):+,.2f}"
            )
    else:
        lines.append("  持仓明细：空仓")

    if 收工 is not None:
        lines.append("-" * 58)
        lines.append("  收工流程：")
        for item in 收工.lines():
            lines.append(f"    {item}")

    if 备注:
        lines.append("-" * 58)
        lines.append(f"  {备注}")

    lines.append("=" * 58)
    text = "\n".join(lines) + "\n"

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    except Exception:  # noqa: BLE001 - 写不进日报不能影响收尾
        return path
    return path


def 记累计(状态目录, ledger, *, 收工=None, 配置=None, 行情=None,
           日期: str | None = None) -> Path:
    """往 state/累计.csv 里记一行（同一天覆盖上一次）。"""
    day = 日期 or getattr(ledger, "date", None) or datetime.now().strftime("%Y-%m-%d")
    path = Path(状态目录) / 累计文件名
    持仓市值, _ = _算持仓(ledger, 行情)
    行 = {
        "日期": day,
        "模式": "真实" if getattr(配置, "real_order", False) else "模拟",
        "成交笔数": str(ledger.trades),
        "已实现盈亏": f"{float(ledger.realized):.2f}",
        "手续费": f"{float(ledger.fees):.2f}",
        "净盈亏": f"{float(ledger.realized) - float(ledger.fees):.2f}",
        "可用资金": f"{float(ledger.cash):.2f}",
        "持仓市值": f"{持仓市值:.2f}",
        "收工": (收工.summary() if 收工 is not None else ""),
    }

    rows: dict[str, dict] = {}
    try:
        if path.exists():
            with path.open("r", encoding="utf-8-sig", newline="") as fh:
                for old in csv.DictReader(fh):
                    key = (old.get("日期") or "").strip()
                    if key:
                        rows[key] = old
    except Exception:  # noqa: BLE001 - 旧表坏了就从今天重新记
        rows = {}
    rows[day] = 行

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=累计表头, extrasaction="ignore")
            writer.writeheader()
            for key in sorted(rows):
                writer.writerow(rows[key])
    except Exception:  # noqa: BLE001
        pass
    return path


def 落盘(状态目录, ledger, *, 收工=None, 配置=None, 行情=None,
         备注: str | None = None, 日期: str | None = None) -> tuple[Path, Path]:
    """日报 + 累计一起写。调用方不需要关心异常。"""
    日报 = 写日报(状态目录, ledger, 收工=收工, 配置=配置, 行情=行情,
                  备注=备注, 日期=日期)
    累计 = 记累计(状态目录, ledger, 收工=收工, 配置=配置, 行情=行情, 日期=日期)
    return 日报, 累计


# ---------------------------------------------------------------- 内部
def _现价(pos: dict, 行情) -> float:
    code = pos.get("code")
    价格 = 0.0
    if 行情 and code:
        quote = (行情 or {}).get(code)
        if quote is not None and getattr(quote, "price", 0) > 0:
            价格 = float(quote.price)
    return 价格 or float(pos.get("cost", 0) or 0)


def _算持仓(ledger, 行情) -> tuple[float, float]:
    市值 = 0.0
    浮动 = 0.0
    for code, pos in (ledger.positions or {}).items():
        数量 = int(pos.get("qty", 0) or 0)
        成本 = float(pos.get("cost", 0) or 0)
        价格 = _现价({**pos, "code": code}, 行情)
        市值 += 价格 * 数量
        浮动 += (价格 - 成本) * 数量
    return 市值, 浮动
