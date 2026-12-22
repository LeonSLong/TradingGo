# -*- coding: utf-8 -*-
"""交易时段判断、代码属于哪个市场、最小交易单位。"""
from __future__ import annotations

from datetime import datetime, time, timedelta

SH_PREFIXES = ("11", "13", "18", "50", "51", "52", "56", "58", "60", "65", "68", "90")
SZ_PREFIXES = ("12", "15", "16", "00", "30", "20")
BJ_PREFIXES = ("43", "83", "87", "92")

# 国债逆回购：这两个前缀跟上面的"两位前缀"冲突，必须先单独认
#   沪市 GC001-GC182   204001 这种
#   深市 R-001-R-182   131810 这种（1318 打头，会被 "13" 误认成沪市）
SH_REPO_PREFIX = "204"
SZ_REPO_PREFIX = "1318"

MORNING = (time(9, 15), time(11, 30))
AFTERNOON = (time(13, 0), time(15, 0))


def market_of(code: str) -> str | None:
    """6 位代码 -> sh / sz / bj / None（不认识）

    注意逆回购要先判断：131810（深市 R-001）头两位是 13、204001（沪市 GC001）
    头两位是 20，用两位前缀判断会正好判反，逆回购就永远取不到价。
    """
    if not (len(code) == 6 and code.isdigit()):
        return None
    if code.startswith(SZ_REPO_PREFIX):
        return "sz"
    if code.startswith(SH_REPO_PREFIX):
        return "sh"
    prefix = code[:2]
    if prefix in SH_PREFIXES:
        return "sh"
    if prefix in SZ_PREFIXES:
        return "sz"
    if prefix in BJ_PREFIXES:
        return "bj"
    return None


def is_repo(code: str) -> bool:
    """是不是国债逆回购。"""
    return code.startswith(SZ_REPO_PREFIX) or code.startswith(SH_REPO_PREFIX)


def repo_lots_for_cash(code: str, cash: float) -> int:
    """这点钱能买多少张逆回购。

    逆回购一张 100 元面值：深市（R-00x）10 张起、按 10 张递增（1000 元一档）；
    沪市（GC00x）要 10 万元起。算出来 0 就是钱不够，别硬下单。
    """
    if cash <= 0:
        return 0
    lots = int(cash // 100)                  # 100 元一张
    step = 10 if code.startswith(SZ_REPO_PREFIX) else 1000
    lots = lots // step * step
    if code.startswith(SH_REPO_PREFIX) and lots < 1000:
        return 0                              # 沪市 10 万起，够不着就是不够
    return lots


def instrument_type(code: str) -> str:
    """粗分品种：repo 逆回购 / bond 债券 / etf 基金 / stock 股票 / other。"""
    if is_repo(code):
        return "repo"
    prefix = code[:2]
    if prefix in ("11", "12", "13"):
        return "bond"
    if prefix in ("15", "16", "50", "51", "52", "56", "58"):
        return "etf"
    if prefix in ("00", "20", "30", "60", "68"):
        return "stock"
    return "other"


def min_unit(code: str) -> int:
    """最小交易单位：逆回购 深市 10 张 / 沪市 1000 张，可转债 10 张，ETF / 股票 100 份。"""
    if code.startswith(SH_REPO_PREFIX):
        return 1000
    if code.startswith(SZ_REPO_PREFIX):
        return 10
    return 10 if instrument_type(code) == "bond" else 100


def is_trading_time(moment: datetime) -> bool:
    if moment.weekday() >= 5:
        return False
    now = moment.time()
    return MORNING[0] <= now <= MORNING[1] or AFTERNOON[0] <= now <= AFTERNOON[1]


def is_after_close(moment: datetime) -> bool:
    return moment.weekday() < 5 and moment.time() > AFTERNOON[1]


def next_open(moment: datetime) -> datetime:
    """下一次能交易的时间。

    注意别写成"返回今天"：午休（11:30-13:00）和收盘后如果返回当前时刻，
    主循环会一边算"还有 0 秒"一边原地重画，屏幕狂刷、日志一秒几千行。
    所以：盘中返回它自己，午休返回 13:00，收盘后返回下个工作日 9:15。
    """
    for _ in range(12):
        if is_trading_time(moment):
            return moment
        if moment.weekday() >= 5:
            moment = (moment + timedelta(days=1)).replace(
                hour=9, minute=15, second=0, microsecond=0
            )
            continue
        today = moment.replace(hour=0, minute=0, second=0, microsecond=0)
        if moment.time() < MORNING[0]:
            return today.replace(hour=9, minute=15)
        if MORNING[1] < moment.time() < AFTERNOON[0]:
            return today.replace(hour=13, minute=0)
        moment = (moment + timedelta(days=1)).replace(
            hour=9, minute=15, second=0, microsecond=0
        )
    return moment


def describe_market(moment: datetime) -> str:
    if is_trading_time(moment):
        return "交易中"
    if is_after_close(moment):
        return "已收盘"
    if moment.weekday() >= 5:
        return "周末休市"
    return "未开盘"