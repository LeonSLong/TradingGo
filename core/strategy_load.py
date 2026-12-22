# -*- coding: utf-8 -*-
"""加载用户自己的 策略.py。

**故意不用 importlib**：它会把编译结果缓存成 .pyc，而缓存只按"修改时间（秒）+ 文件大小"
判断新不新。用户把 0.20 改成 0.80（长度不变）又恰好在同一秒内保存，就会读到旧规则——
这种"改了没生效"的锅最难查。这里每次直接读源码、当场编译，慢不了几毫秒，但绝对不会骗人。
"""
from __future__ import annotations

from pathlib import Path
from types import ModuleType


class StrategyError(Exception):
    pass


def load_strategy(path: Path) -> ModuleType:
    path = Path(path)
    if not path.exists():
        raise StrategyError(f"找不到策略文件：{path}")
    try:
        source = path.read_text(encoding="utf-8-sig")     # 带 BOM 也能读
    except UnicodeDecodeError as exc:
        raise StrategyError("策略文件不是 UTF-8 编码，请用记事本另存为 UTF-8") from exc
    except OSError as exc:
        raise StrategyError(f"策略文件读不了：{path}（{exc}）") from exc

    try:
        code = compile(source, str(path), "exec")
    except SyntaxError as exc:
        raise StrategyError(f"策略文件有语法错（第 {exc.lineno} 行）：{exc.msg}") from exc

    module = ModuleType("用户策略")
    module.__file__ = str(path)
    try:
        exec(code, module.__dict__)  # noqa: S102 - 这是用户自己的策略文件，本来就要执行
    except Exception as exc:  # noqa: BLE001 - 运行期报错也要给人话
        raise StrategyError(f"策略文件一加载就出错：{exc}") from exc

    if not hasattr(module, "判断"):
        raise StrategyError("策略文件里缺少 判断() 函数，别把它删了")
    return module


class 策略监视器:
    """盯着 策略.py：文件一改就重新加载，不用重启程序。

    改坏了（语法错、函数被删）不要紧：**继续用旧的策略**，把错误写进日志，
    等用户改回来再说。绝不能因为一个写了一半的文件就让程序停手。
    """

    def __init__(self, path: Path, logger=None) -> None:
        self.path = Path(path)
        self.logger = logger
        self._stamp = self._stat()

    def _stat(self):
        try:
            info = self.path.stat()
            return (info.st_mtime_ns, info.st_size)
        except OSError:
            return None

    def 检查(self, 当前):
        """返回 (策略, 是否换了新的)。文件没动就原样返回，几乎不花时间。"""
        stamp = self._stat()
        if stamp == self._stamp:
            return 当前, False
        self._stamp = stamp
        try:
            module = load_strategy(self.path)
        except StrategyError as exc:
            if self.logger is not None:
                self.logger.error("策略改坏了，先继续用旧规则：%s", exc)
            return 当前, False
        if self.logger is not None:
            self.logger.info("策略文件改了，新规则已生效（不用重启）")
        return module, True