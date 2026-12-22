# TradingGo

**中文** ｜ [English](#english)

> **中文：这是一个在空闲时间随手做的 A 股看盘与图表小项目，现已停止维护，后续不再更新。** 它最初只是个人练习和界面实验，现在以“现状”分享出来，供学习或参考。不保证继续修复问题，也不接收功能请求。

> **English:** This is a spare-time, casual project for viewing A-share market data and experimenting with a charting interface. **It is no longer maintained and will not receive further updates.** It started as a personal learning exercise and UI experiment and is shared as-is for learning or reference. There is no promise of fixes, and feature requests are not accepted.

![TradingGo 界面预览](docs/screenshot.png)

## 中文说明

### 这是什么

一个在 Windows 本机运行的小型 A 股行情与图表界面。后端用 Python 标准库提供本地网页服务，前端是原生 HTML、CSS、JavaScript 和 Canvas。主要功能：

- K 线：1 分、5 分、15 分、1 小时、日线、周线；另有分时图
- 技术指标：MA、EMA、BOLL、SAR、SuperTrend、VWMA、MACD、KDJ、RSI、DMI、ATR、VOL、筹码分布
- 画线：趋势线、通道、斐波那契、矩形、笔刷、文本、测量、折线，支持撤销和按标的保存
- 自选清单（支持同花顺自选同步）、指数条、五档盘口与成交明细
- 图表设置、三套配色、全屏/窗口模式、记住上次查看的标的
- 界面里的“示意数据”兜底：数据源暂时不可用时，图表仍能打开

> 这个项目只用于学习和界面实验，不构成投资建议。行情可能延迟、缺失或出错，请不要把它当作唯一的判断依据。

### 同花顺自选同步

自选清单可以和同花顺同步：程序启动时会自动读取同花顺自选并更新本地清单，之后增删标的也会尝试写回；网页版数据取不到时，会退回读取本机同花顺缓存。同步沿用项目原本的筛选规则，本地清单保存在 `.runtime/watchlist.json`。

### 运行环境

- Windows 10 / 11
- Python 3.12 或更新版本（只使用 Python 自带的库，不用另外装 Python 包）
- Microsoft Edge 或 Google Chrome
- 可选：本机安装了通达信客户端，可提供更完整的行情字段
- 可选：Go 1.27.4，用来构建下文的行情辅助程序

### 开始使用

先下载或克隆这个项目，然后在本机打开命令行：

```powershell
git clone https://github.com/LeonSLong/TradingGo.git
cd TradingGo
python main.py --window --skip-desktop
```

也可以在资源管理器里双击 `start.bat`。它默认用窗口模式打开（不会新建虚拟桌面）。不加参数直接运行 `python main.py` 时，程序会尝试新建一个专用虚拟桌面并全屏打开；可以按 `Ctrl + Win + ← / →` 切回原来的桌面。按 `Alt + F4` 并确认即可退出。

只想启动本地服务、不自动打开浏览器时，用：

```powershell
python main.py --skip-browser --skip-desktop --port 8765
```

然后手动访问 `http://127.0.0.1:8765/`。

### 行情数据与可选组件

程序按“本机通达信客户端 → 通达信服务器协议辅助程序 → 同花顺公开页面”的顺序尝试读取行情：

- **本机通达信客户端**：`tdx_service.py` 读取它的本地行情接口。默认会在 `D:\tdx\PYPlugins\sys` 找接口文件，也可以用 `TDX_HOME` 或 `TDX_PY_DIR` 指向自己的安装位置。
- **行情辅助程序**：仓库附带一个已编译的 `bin\tdxapi.exe`，由 `tools\tdxapi` 里的 Go 源码构建，用了 `github.com/injoyai/tdx`（MIT 许可）。第三方说明见 `THIRD_PARTY_NOTICES.md`。如果想自行构建，可执行：

  ```powershell
  Push-Location tools\tdxapi
  go build -trimpath -ldflags "-s -w" -o ..\..\bin\tdxapi.exe .
  Pop-Location
  ```

  构建后重新启动程序即可。辅助程序首次运行会把一个公开代码表生成到 `data/database/codes.db`。删掉 `bin\tdxapi.exe` 后程序仍可打开，但部分行情字段可能不可用。构建会下载 Go 模块，请自行确认这些第三方组件的许可和来源。
- **同花顺公开页面**：前两者取不到时，程序会读取同花顺公开页面作为兜底来源。

这些页面和接口由第三方提供，可能随时变化、限制访问或停止。本项目不保证行情的准确性、完整性或持续性，也不代表数据提供方的立场。使用时请遵守来源方的条款。

### 数据保存在哪里

运行时会自动建立 `.runtime/`，把界面设置、画线、自选清单和日志写进去；辅助程序生成的代码表放在 `data/`。这两处都已写进 `.gitignore`，**不会进入 Git 仓库**。删除对应目录只会重置本地设置或备份，重新启动会再次生成。

如果以后要参与或转载这个项目，请不要把 `.runtime/`、`data/`、日志、截图或自己的账号记录提交上去。这个仓库本身没有附带任何个人运行数据。

### 项目结构

```text
TradingGo/
├─ main.py                 本地网页服务、浏览器窗口和接口
├─ tdx_service.py          读取本机通达信客户端行情（可选）
├─ core/
│  ├─ feed.py              合并行情、指数、分时和盘口数据
│  ├─ tdxfeed.py           本机通达信行情客户端
│  ├─ tdxapi.py            辅助程序客户端
│  ├─ watchlist.py         本地自选清单
│  └─ blobstore.py         设置和画线的本地存储
├─ web/
│  ├─ index.html
│  ├─ css/app.css
│  └─ js/{chart,ui,data,indicators,icons}.js
├─ tools/tdxapi/           可选的 Go 行情辅助程序源码
├─ bin/tdxapi.exe           已编译的行情辅助程序
├─ THIRD_PARTY_NOTICES.md  第三方许可说明
├─ docs/screenshot.png     界面预览
├─ start.bat               用窗口模式启动
├─ LICENSE                 MIT 许可
└─ README.md
```

### 许可

本仓库里由项目作者编写的代码使用 [MIT 许可](LICENSE)。可选的 `github.com/injoyai/tdx` 使用 MIT 许可；它依赖的其他 Go 模块在构建时会从上游下载，请自行确认各自的许可。行情数据的权利归相应提供方所有，本项目不包含数据文件。

---

## English

### What this is

A small, local Windows interface for viewing A-share market data and charts. The backend is a local web server built with the Python standard library; the frontend uses plain HTML, CSS, JavaScript and Canvas. It includes:

- Candlestick charts for 1m, 5m, 15m, 1h, daily and weekly intervals, plus an intraday chart
- Technical indicators: MA, EMA, BOLL, SAR, SuperTrend, VWMA, MACD, KDJ, RSI, DMI, ATR, VOL and a chip-distribution view
- Drawing tools: trend line, channel, Fibonacci retracement, rectangle, brush, text, measurement and polyline; undo and per-symbol saving
- A local watchlist with THS watchlist sync, an index strip, a five-level quote book and time-and-sales detail
- Chart settings, three colour schemes, full-screen/windowed modes and remembering the last viewed symbol
- A built-in sample-data fallback so the interface still opens when a data source is unavailable

This is a learning and interface experiment, not investment advice. Quotes may be delayed, incomplete or wrong; do not rely on them as your only source of information.

### THS watchlist sync

The watchlist can sync with THS: the program reads the THS watchlist at startup to refresh the local list, and additions or removals are sent back when available. If the online data cannot be fetched, it falls back to the local THS cache. The existing filter rules still apply, and the local copy is stored at `.runtime/watchlist.json`.

### Requirements

- Windows 10 or 11
- Python 3.12 or newer (standard library only; no extra Python packages are needed)
- Microsoft Edge or Google Chrome
- Optional: a locally installed TDX client for additional quote fields
- Optional: Go 1.27.4 to build the quote helper described below

### Quick start

Clone or download the repository, then run:

```powershell
git clone https://github.com/LeonSLong/TradingGo.git
cd TradingGo
python main.py --window --skip-desktop
```

You can also double-click `start.bat` in File Explorer. It opens in a normal window by default (no extra virtual desktop is created). Running `python main.py` without arguments attempts to create a dedicated virtual desktop and open full-screen; use `Ctrl + Win + ← / →` to switch back. Press `Alt + F4` and confirm to quit.

To only start the local server without opening a browser:

```powershell
python main.py --skip-browser --skip-desktop --port 8765
```

Then visit `http://127.0.0.1:8765/` manually.

### Market data and the optional helper

The program tries its sources in this sequence: the local TDX client, the TDX server-protocol helper, then public THS pages.

- **Local TDX client**: `tdx_service.py` reads its local quote interface. It looks for the interface files under `D:\tdx\PYPlugins\sys` by default; point `TDX_HOME` or `TDX_PY_DIR` at your own installation if it is elsewhere.
- **Quote helper**: the repository includes a compiled `bin\tdxapi.exe`, built from the small Go entry point in `tools\tdxapi` using `github.com/injoyai/tdx` (MIT). See `THIRD_PARTY_NOTICES.md` for third-party details. To build it yourself:

  ```powershell
  Push-Location tools\tdxapi
  go build -trimpath -ldflags "-s -w" -o ..\..\bin\tdxapi.exe .
  Pop-Location
  ```

  Restart the app afterwards. On first run the helper generates a public symbol lookup table at `data/database/codes.db`. If you remove `bin\tdxapi.exe`, the interface can still open, but some quote fields may be unavailable. The build downloads Go modules; check those third-party components' licences and sources yourself.
- **Public THS pages**: when the first two sources are unavailable, the program reads public THS pages as a fallback.

These pages and endpoints belong to third parties and may change, limit access or disappear. No guarantee is made about the accuracy, completeness or availability of quotes, and this project does not represent the data providers. Follow their terms when using the data.

### Where data is stored

At runtime the app creates `.runtime/` for settings, drawings, the watchlist and logs; the helper generates its symbol table in `data/`. Both are listed in `.gitignore` and **are not part of the Git repository**. Removing those folders only resets local settings or caches; they are created again on the next run.

If you fork or repost the project, do not commit `.runtime/`, `data/`, logs, screenshots of your own workspace or your personal records. This repository includes no personal runtime data.

### Project layout

```text
TradingGo/
├─ main.py                 local web server, browser window and routes
├─ tdx_service.py          local TDX client quote reader (optional)
├─ core/
│  ├─ feed.py              combines quote, index, intraday and depth data
│  ├─ tdxfeed.py           local TDX client adapter
│  ├─ tdxapi.py            quote-helper client
│  ├─ watchlist.py         local watchlist storage
│  └─ blobstore.py         settings and drawing storage
├─ web/
│  ├─ index.html
│  ├─ css/app.css
│  └─ js/{chart,ui,data,indicators,icons}.js
├─ tools/tdxapi/           optional Go quote-helper source
├─ bin/tdxapi.exe           compiled quote helper
├─ THIRD_PARTY_NOTICES.md  third-party licence notice
├─ docs/screenshot.png     interface preview
├─ start.bat               windowed start shortcut
├─ LICENSE                 MIT licence
└─ README.md
```

### Licence

Original code in this repository is released under the [MIT License](LICENSE). The bundled helper includes the Go runtime and third-party Go modules; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Some transitive modules did not include a licence file in the local module cache, so verify their terms before redistributing a build. Market data belongs to the relevant providers, and no market-data files are included in this repository.
