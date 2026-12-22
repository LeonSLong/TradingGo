/* K线绘制（canvas）。
   只管画：数据、状态、缩放都在这里，跟界面交互的连线在 ui.js。
   要加新东西（比如成交量、更多均线、画线），都在 render() 里按顺序加。 */

const Chart = (function () {
  const canvas = document.getElementById('chart');
  const ctx = canvas.getContext('2d');

  const state = {
    code: '000001.SH',
    name: '上证指数',
    period: '1分',      // 每次打开默认分钟K（用户要求）
    bars: [],
    start: 0,          // 可视区第一根的下标
    count: 110,        // 可视区根数
    cursor: null,      // {x, y, index}
    bs: [],            // 买卖点：{t, p, side}（触发交易时由 ui.js 存进来）
    mainInds: [],      // 主图叠加的指标名
    subs: [],          // 副图指标名（最多两个）
    indCache: {},
    marketClosed: false,
    settings: {
      grid: true, cross: true, float: true, axis: true, priceLine: true,
      countdown: true, highLow: true, gap: false, watermark: true,
      volume: false, hollow: false, profile: false, scheme: 'cn', axisType: 'linear',
    },
  };

  const SCHEMES = {
    cn:   { up: '#f6465d', down: '#0ecb81' },
    intl: { up: '#0ecb81', down: '#f6465d' },
    blue: { up: '#4f8cff', down: '#f0a23c' },
  };

  let dpr = 1;
  let onHover = null;

  /* ---------------------------------------------------------- 尺寸 */
  function resize() {
    dpr = Math.max(1, window.devicePixelRatio || 1);
    const w = canvas.clientWidth || canvas.parentElement.clientWidth;
    const h = canvas.clientHeight || canvas.parentElement.clientHeight;
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    render();
  }

  function layout() {
    const w = canvas.clientWidth;
    const h = canvas.clientHeight;
    const volH = state.settings.volume ? Math.round(h * 0.14) : 0;
    const subCount = state.subs.length;
    const subH = subCount ? Math.round(h * 0.14) : 0;
    const left = 8, right = 66, top = 30, bottom = 26;
    const plotH = Math.max(90, h - top - bottom - volH - subH * subCount);
    return {
      w, h, left, right, top, bottom, volH, subH, subCount,
      plotW: w - left - right, plotH,
      axisY: top + plotH + volH + subH * subCount,
    };
  }

  /* ---------------------------------------------------------- 坐标 */
  function visibleBars() {
    return state.bars.slice(state.start, state.start + state.count);
  }

  /* 往右最多能拖多远：数据末尾之外再留出约 3/4 屏的空白，方便画线和看"未来" */
  function futureMaxStart() {
    const base = Math.max(0, state.bars.length - state.count);
    return base + Math.round(state.count * 0.75);
  }

  function priceRange(bars) {
    let min = Infinity, max = -Infinity;
    for (const b of bars) { if (b.l < min) min = b.l; if (b.h > max) max = b.h; }
    if (!isFinite(min) || !isFinite(max)) return { min: 0, max: 1 };
    const pad = (max - min) * 0.08 || max * 0.01;
    return { min: min - pad, max: max + pad };
  }

  /* 可视区的价格范围。往右拖到"还没有数据的未来"时，
     可视区里一根K线都没有了，就用最后一屏的高度撑着，图不会塌掉。 */
  function viewRange() {
    const vis = visibleBars();
    if (vis.length) return priceRange(vis);
    const tail = state.bars.slice(Math.max(0, state.bars.length - state.count));
    if (tail.length) return priceRange(tail);
    return { min: 0, max: 1 };
  }

  function makeY(geom, range) {
    const log = state.settings.axisType === 'log' && range.min > 0;
    const lo = log ? Math.log(range.min) : range.min;
    const hi = log ? Math.log(range.max) : range.max;
    return function (price) {
      const v = log ? Math.log(Math.max(price, 1e-6)) : price;
      const t = (v - lo) / (hi - lo || 1);
      return geom.top + (1 - t) * geom.plotH;
    };
  }

  function makeX(geom) {
    const slot = geom.plotW / state.count;
    return function (i) { return geom.left + (i - state.start + 0.5) * slot; };
  }

  /* ---------------------------------------------------------- 主绘制 */
  function render() {
    if (!state.bars.length) return;
    const geom = layout();
    const bars = visibleBars();

    const range = viewRange();
    const y = makeY(geom, range);
    const x = makeX(geom);
    const scheme = SCHEMES[state.settings.scheme] || SCHEMES.cn;

    ctx.clearRect(0, 0, geom.w, geom.h);
    ctx.fillStyle = '#0a0d12';
    ctx.fillRect(0, 0, geom.w, geom.h);

    drawGrid(geom, range, y, x);
    if (bars.length) {
      drawCandles(geom, bars, x, y, scheme);
      if (state.settings.profile) drawVolumeProfile(geom, bars, y, range);
      if (state.settings.volume) drawVolume(geom, bars, x, scheme);
      if (state.settings.highLow) drawHighLow(geom, bars, x, y);
    }
    drawMAs(geom, x, y);
    drawMainIndicators(geom, bars, x, y, scheme);
    drawSubPanels(geom, bars, x, scheme);
    drawMainLegend(geom);
    drawAxisLabels(geom, range, y, bars, x);
    if (state.settings.priceLine) drawLastPrice(geom, y, scheme);
    drawBsPoints(geom, x, y, scheme);
    drawDrawings(geom, y);
    if (state.settings.cross && state.cursor) drawCrosshair(geom, range, y, bars, x);
  }

  /* ---------------------------------------------------------- 网格 */
  function niceStep(raw) {
    const pow = Math.pow(10, Math.floor(Math.log10(raw || 1)));
    const n = raw / pow;
    const m = n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10;
    return m * pow;
  }

  function gridStep(range) {
    return niceStep((range.max - range.min) / 8);
  }

  function drawGrid(geom, range, y, x) {
    if (!state.settings.grid) return;
    const step = gridStep(range);
    ctx.save();
    ctx.strokeStyle = '#263241';
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (let p = Math.ceil(range.min / step) * step; p <= range.max; p += step) {
      const py = Math.round(y(p)) + 0.5;
      ctx.moveTo(geom.left, py);
      ctx.lineTo(geom.left + geom.plotW, py);
    }
    timeTicks().forEach(function (absIdx) {
      const px = Math.round(x(absIdx)) + 0.5;
      ctx.moveTo(px, geom.top);
      ctx.lineTo(px, geom.top + geom.plotH + geom.volH);
    });
    ctx.stroke();
    ctx.restore();
  }

  /* 横轴时间刻度：可视区里均匀取 6 个，返回“绝对下标”。
     最后一根（最新那根，通常是 15:00 收盘）一定要标出来。 */
  function timeTicks() {
    const out = [];
    const n = 6;
    for (let k = 1; k <= n; k++) {
      let idx = Math.round(k * (state.count - 1) / (n + 1));
      idx = Math.min(state.count - 1, Math.max(0, idx));
      out.push(state.start + idx);
    }
    const last = state.start + state.count - 1;
    if (last < state.bars.length && out.indexOf(last) < 0) out.push(last);
    return out;
  }

  /* ---------------------------------------------------------- K线 */
  function drawCandles(geom, bars, x, y, scheme) {
    const slot = geom.plotW / state.count;
    // 相邻两根之间永远留 4 像素：放大缩小，柱体跟着变粗变细，空隙不变
    const bodyW = Math.max(1, Math.round(slot - 4));

    ctx.save();
    ctx.beginPath();
    ctx.rect(geom.left, geom.top, geom.plotW, geom.plotH);
    ctx.clip();

    for (let i = 0; i < bars.length; i++) {
      const b = bars[i];
      const cx = x(state.start + i);
      const up = b.c >= b.o;
      const color = up ? scheme.up : scheme.down;
      const yo = y(b.o), yc = y(b.c), yh = y(b.h), yl = y(b.l);

      const top = Math.min(yo, yc);
      const hgt = Math.max(1, Math.abs(yc - yo));
      const topR = Math.round(top);
      const botR = Math.max(topR + 1, Math.round(top + hgt));
      const bx = Math.round(cx - bodyW / 2);
      const hollow = state.settings.hollow && (botR - topR) >= 3 && bodyW >= 3;
      const wickX = Math.round(cx) + 0.5;

      ctx.strokeStyle = color;
      ctx.fillStyle = color;
      ctx.lineWidth = 1;

      // 影线：空心的时候拆成上下两截，绝对不穿过柱体
      ctx.beginPath();
      if (hollow) {
        ctx.moveTo(wickX, yh); ctx.lineTo(wickX, topR);
        ctx.moveTo(wickX, botR); ctx.lineTo(wickX, yl);
      } else {
        ctx.moveTo(wickX, yh); ctx.lineTo(wickX, yl);
      }
      ctx.stroke();

      if (hollow) {
        // 空心：只描一圈边
        ctx.strokeRect(bx + 0.5, topR + 0.5, Math.max(1, bodyW - 1), Math.max(1, botR - topR - 1));
      } else {
        ctx.fillRect(bx, topR, bodyW, botR - topR);
      }
    }
    ctx.restore();
  }

  /* ---------------------------------------------------------- 筹码分布
     把每根K线的成交量摊到它的最高价和最低价之间，横着画出来：
     某个价位累计成交得越多，那条横杠就越长。 */
  function drawVolumeProfile(geom, bars, y, range) {
    if (!bars.length) return;
    const bins = 46;
    const top = range.max, bot = range.min;
    const step = (top - bot) / bins;
    if (!(step > 0)) return;

    const hist = new Array(bins).fill(0);
    bars.forEach(function (b) {
      const lo = Math.max(bot, Math.min(b.l, b.h));
      const hi = Math.min(top, Math.max(b.l, b.h));
      if (!(hi >= lo)) return;
      const i0 = Math.min(bins - 1, Math.max(0, Math.floor((lo - bot) / step)));
      const i1 = Math.min(bins - 1, Math.max(0, Math.floor((hi - bot) / step)));
      const n = Math.max(1, i1 - i0 + 1);
      const each = (b.v || 0) / n;
      for (let i = i0; i <= i1; i++) hist[i] += each;
    });
    const maxV = Math.max.apply(null, hist) || 1;
    const maxW = Math.max(36, geom.plotW * 0.2);
    const bh = Math.max(1, geom.plotH / bins - 1);

    ctx.save();
    ctx.beginPath();
    ctx.rect(geom.left, geom.top, geom.plotW, geom.plotH);
    ctx.clip();
    for (let i = 0; i < bins; i++) {
      if (!hist[i]) continue;
      const w = Math.max(1, (hist[i] / maxV) * maxW);
      const py = y(bot + (i + 0.5) * step) - bh / 2;
      ctx.fillStyle = hist[i] >= maxV * 0.98
        ? 'rgba(232,179,57,.42)' : 'rgba(120,160,230,.26)';
      ctx.fillRect(geom.left + geom.plotW - w, py, w, bh);
    }
    ctx.restore();
  }

  /* ---------------------------------------------------------- 均线 */
  function drawMAs(geom, x, y) {
    const defs = [
      { n: 5, color: '#e8b339' },
      { n: 10, color: '#4a9eff' },
      { n: 20, color: '#b56bff' },
    ];
    ctx.save();
    ctx.beginPath();
    ctx.rect(geom.left, geom.top, geom.plotW, geom.plotH);
    ctx.clip();
    ctx.lineWidth = 1;
    ctx.globalAlpha = 0.85;
    defs.forEach(function (d) {
      const ma = movingAverage(state.bars, d.n);
      ctx.strokeStyle = d.color;
      ctx.beginPath();
      let started = false;
      for (let i = state.start; i < state.start + state.count && i < ma.length; i++) {
        if (ma[i] == null) continue;
        const px = x(i), py = y(ma[i]);
        if (!started) { ctx.moveTo(px, py); started = true; } else ctx.lineTo(px, py);
      }
      if (started) ctx.stroke();
    });
    ctx.restore();
  }

  /* ---------------------------------------------------------- 指标线 */
  function ind(name) {
    if (!(name in state.indCache)) {
      state.indCache[name] = (typeof Indicators !== 'undefined')
        ? Indicators.compute(name, state.bars) : null;
    }
    return state.indCache[name];
  }

  function drawSeries(geom, values, x, y, color, width, dash) {
    if (!values) return;
    ctx.save();
    ctx.strokeStyle = color;
    ctx.lineWidth = width || 1;
    if (dash) ctx.setLineDash(dash);
    ctx.beginPath();
    let on = false;
    const end = Math.min(state.start + state.count, values.length);
    for (let gi = state.start; gi < end; gi++) {
      const v = values[gi];
      if (v == null || !isFinite(v)) { on = false; continue; }
      const px = x(gi), py = y(v);
      if (!on) { ctx.moveTo(px, py); on = true; } else ctx.lineTo(px, py);
    }
    ctx.stroke();
    ctx.restore();
  }

  function drawDots(values, x, y, color, size) {
    if (!values) return;
    ctx.save();
    ctx.fillStyle = color;
    const end = Math.min(state.start + state.count, values.length);
    for (let gi = state.start; gi < end; gi++) {
      const v = values[gi];
      if (v == null || !isFinite(v)) continue;
      ctx.fillRect(x(gi) - size / 2, y(v) - size / 2, size, size);
    }
    ctx.restore();
  }

  function lastValue(values) {
    for (let i = Math.min(values.length, state.start + state.count) - 1; i >= state.start; i--) {
      if (values[i] != null && isFinite(values[i])) return values[i];
    }
    return null;
  }

  /* ---------------------------------------------------------- 指标图例
     图例统一放在副图区顶部（不在主图上铺，免得挡K线），数值跟着十字准星走 */
  function legendIdx() {
    const c = state.cursor;
    if (c && typeof c.index === 'number' && c.index >= 0) {
      const gi = state.start + c.index;
      if (gi >= 0 && gi < state.bars.length) return gi;
    }
    return Math.max(0, state.bars.length - 1);
  }

  function valueAt(values, gi) {
    if (!values) return null;
    const v = values[gi];
    return (v == null || !isFinite(v)) ? null : v;
  }

  function fmtIndValue(v) {
    return Math.abs(v) < 10 ? v.toFixed(3) : v.toFixed(2);
  }

  function drawLegendLine(geom, items, top) {
    if (!items.length) return;
    ctx.save();
    ctx.font = '10px "Microsoft YaHei UI", sans-serif';
    ctx.textAlign = 'left';
    ctx.textBaseline = 'top';
    let px = geom.left + 4;
    const limit = geom.left + geom.plotW - 4;
    items.forEach(function (it) {
      const text = it.title + (it.value == null ? ' --' : ' ' + fmtIndValue(it.value));
      const w = ctx.measureText(text).width;
      if (px + w > limit) return;
      ctx.fillStyle = it.color;
      ctx.fillText(text, px, top);
      px += w + 10;
    });
    ctx.restore();
  }

  function mainLegendItems() {
    const gi = legendIdx();
    const items = [];
    state.mainInds.forEach(function (name) {
      const d = ind(name);
      if (!d) return;
      (d.lines || []).forEach(function (ln) {
        items.push({ title: ln.title || name, color: ln.color, value: valueAt(ln.values, gi) });
      });
    });
    return items;
  }

  function drawMainLegend(geom) {
    const items = mainLegendItems();
    if (!items.length) return;
    const top = geom.top + geom.plotH + (state.settings.volume ? geom.volH : 0) + 3;
    drawLegendLine(geom, items, top);
  }

  /* 主图指标图例占了副图顶部一行时，副图自己的名字往下让一让 */
  function legendOffset() {
    return state.mainInds.length ? 12 : 0;
  }

  function drawIndTag(geom, d, top) {
    ctx.save();
    ctx.font = '10px "Microsoft YaHei UI", sans-serif';
    ctx.textAlign = 'left';
    ctx.textBaseline = 'top';
    let px = geom.left + 4;
    const py = (top == null ? geom.top - 14 : top) + 2;
    (d.lines || []).forEach(function (ln) {
      const v = valueAt(ln.values, legendIdx());
      const text = (ln.title || '') + (v == null ? '' : ' ' + fmtIndValue(v));
      ctx.fillStyle = ln.color;
      ctx.fillText(text, px, py);
      px += ctx.measureText(text).width + 10;
    });
    ctx.restore();
  }

  function drawMainIndicators(geom, bars, x, y, scheme) {
    state.mainInds.forEach(function (name) {
      const d = ind(name);
      if (!d) return;
      if (d.band) {
        ctx.save();
        ctx.fillStyle = d.band.color;
        ctx.beginPath();
        let started = false;
        const end = Math.min(state.start + state.count, bars.length + state.start);
        for (let gi = state.start; gi < end; gi++) {
          const v = d.band.upper[gi];
          if (v == null) continue;
          const px = x(gi), py = y(v);
          if (!started) { ctx.moveTo(px, py); started = true; } else ctx.lineTo(px, py);
        }
        for (let gi = end - 1; gi >= state.start; gi--) {
          const v = d.band.lower[gi];
          if (v == null) continue;
          ctx.lineTo(x(gi), y(v));
        }
        ctx.closePath();
        ctx.fill();
        ctx.restore();
      }
      (d.lines || []).forEach(function (ln) {
        drawSeries(geom, ln.values, x, y, ln.color, ln.width, ln.dash);
      });
      (d.dots || []).forEach(function (dt) {
        drawDots(dt.values, x, y, dt.color, dt.size || 2);
      });
    });
  }

  /* ---------------------------------------------------------- 副图 */
  function drawSubPanels(geom, bars, x, scheme) {
    if (!state.subs.length) return;
    const baseTop = geom.top + geom.plotH + geom.volH;

    state.subs.forEach(function (name, k) {
      const d = ind(name);
      const top = baseTop + k * geom.subH;
      const h = geom.subH - 12;
      if (h < 20) return;

      // 分隔线
      ctx.save();
      ctx.strokeStyle = 'rgba(255,255,255,.06)';
      ctx.beginPath();
      ctx.moveTo(geom.left, top + 0.5);
      ctx.lineTo(geom.left + geom.plotW, top + 0.5);
      ctx.stroke();
      ctx.restore();

      if (!d) return;
      // 注意：这里的 gi 是「全局下标」，bars 传进来的是可见区切片，
      // 所以上界要用完整数据长度，取 K 线也要用 state.bars（以前这里写错，副图一直画不出来）
      const end = Math.min(state.start + state.count, state.bars.length);

      // 成交量型：直接用 K 线的量
      if (d.isVolume) {
        let maxV = 0;
        for (let gi = state.start; gi < end; gi++) if (state.bars[gi].v > maxV) maxV = state.bars[gi].v;
        const slot = geom.plotW / state.count;
        const w = Math.max(1, Math.min(10, slot * 0.5));
        ctx.save();
        ctx.globalAlpha = .75;
        for (let gi = state.start; gi < end; gi++) {
          const b = state.bars[gi];
          const bh = (b.v / (maxV || 1)) * h;
          ctx.fillStyle = b.c >= b.o ? scheme.up : scheme.down;
          ctx.fillRect(x(gi) - w / 2, top + 8 + h - bh, w, bh);
        }
        ctx.restore();
        drawIndTag(geom, { lines: [] }, top - 2 + legendOffset());
        return;
      }

      // 取值范围
      let min = Infinity, max = -Infinity;
      function scan(vals) {
        if (!vals) return;
        for (let gi = state.start; gi < end; gi++) {
          const v = vals[gi];
          if (v == null || !isFinite(v)) continue;
          if (v < min) min = v;
          if (v > max) max = v;
        }
      }
      (d.lines || []).forEach(function (ln) { scan(ln.values); });
      if (d.hist) scan(d.hist.values);
      if (d.zero) { if (min > 0) min = 0; if (max < 0) max = 0; }
      if (d.range) { min = d.range[0]; max = d.range[1]; }
      if (!isFinite(min) || !isFinite(max) || min === max) return;
      const pad = (max - min) * 0.08;
      min -= pad; max += pad;

      const y2 = function (v) { return top + 8 + (1 - (v - min) / (max - min)) * h; };

      // 参考线
      (d.guides || []).forEach(function (g) {
        ctx.save();
        ctx.strokeStyle = 'rgba(255,255,255,.12)';
        ctx.setLineDash([3, 4]);
        ctx.beginPath();
        ctx.moveTo(geom.left, y2(g));
        ctx.lineTo(geom.left + geom.plotW, y2(g));
        ctx.stroke();
        ctx.restore();
      });
      if (d.zero) {
        ctx.save();
        ctx.strokeStyle = 'rgba(255,255,255,.18)';
        ctx.beginPath();
        ctx.moveTo(geom.left, y2(0));
        ctx.lineTo(geom.left + geom.plotW, y2(0));
        ctx.stroke();
        ctx.restore();
      }

      // 柱状
      if (d.hist) {
        const slot = geom.plotW / state.count;
        const w = Math.max(1, Math.min(8, slot * 0.6));
        const zeroY = y2(0);
        for (let gi = state.start; gi < end; gi++) {
          const v = d.hist.values[gi];
          if (v == null || !isFinite(v)) continue;
          ctx.fillStyle = v >= 0 ? scheme.up : scheme.down;
          const py = y2(v);
          ctx.fillRect(x(gi) - w / 2, Math.min(py, zeroY), w, Math.max(1, Math.abs(py - zeroY)));
        }
      }

      (d.lines || []).forEach(function (ln) {
        drawSeries(geom, ln.values, x, y2, ln.color, ln.width, ln.dash);
      });
      drawIndTag(geom, d, top - 2 + legendOffset());
    });
  }

  /* ---------------------------------------------------------- 成交量 */
  function drawVolume(geom, bars, x, scheme) {
    const top = geom.top + geom.plotH + 8;
    const h = geom.volH - 8;
    let maxV = 0;
    bars.forEach(function (b) { if (b.v > maxV) maxV = b.v; });
    const slot = geom.plotW / state.count;
    const w = Math.max(1, Math.min(10, slot * 0.5));
    ctx.save();
    ctx.globalAlpha = 0.75;
    bars.forEach(function (b, i) {
      const bh = (b.v / (maxV || 1)) * h;
      ctx.fillStyle = b.c >= b.o ? scheme.up : scheme.down;
      ctx.fillRect(x(state.start + i) - w / 2, top + h - bh, w, bh);
    });
    ctx.restore();
  }

  /* ---------------------------------------------------------- 最高/最低 */
  function drawHighLow(geom, bars, x, y) {
    let hiIdx = 0, loIdx = 0;
    bars.forEach(function (b, i) {
      if (b.h > bars[hiIdx].h) hiIdx = i;
      if (b.l < bars[loIdx].l) loIdx = i;
    });
    ctx.save();
    ctx.font = '11px "Microsoft YaHei UI", sans-serif';
    ctx.fillStyle = '#78828f';
    ctx.strokeStyle = 'rgba(120,130,143,.35)';
    ctx.setLineDash([2, 3]);

    const hiY = y(bars[hiIdx].h);
    ctx.beginPath(); ctx.moveTo(geom.left, hiY + 0.5); ctx.lineTo(geom.left + geom.plotW, hiY + 0.5); ctx.stroke();
    ctx.fillText(fmtPrice(bars[hiIdx].h), x(state.start + hiIdx) + 6, hiY - 5);

    const loY = y(bars[loIdx].l);
    ctx.beginPath(); ctx.moveTo(geom.left, loY + 0.5); ctx.lineTo(geom.left + geom.plotW, loY + 0.5); ctx.stroke();
    ctx.fillText(fmtPrice(bars[loIdx].l), x(state.start + loIdx) + 6, loY + 13);
    ctx.restore();
  }

  /* ---------------------------------------------------------- 现价 */
  function drawLastPrice(geom, y, scheme) {
    // 永远取「整段行情里最新那根」，不随左右平移而改变
    const last = state.bars[state.bars.length - 1];
    if (!last) return;
    const py0 = y(last.c);
    // 现价跑到画面外时，把线贴在上/下边缘，标签照样显示真实最新价
    const py = Math.min(Math.max(py0, geom.top + 1), geom.top + geom.plotH - 1);
    const outside = (py !== py0);
    const right = geom.left + geom.plotW;
    const lineY = Math.round(py) + 0.5;      // 取整半像素，线才又细又亮
    const color = '#eef3f9';          // 现价线固定灰白，不跟涨跌变色

    ctx.save();
    ctx.strokeStyle = color;
    ctx.globalAlpha = 0.9;
    ctx.setLineDash([4, 4]);
    ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(geom.left, lineY); ctx.lineTo(right, lineY); ctx.stroke();
    ctx.setLineDash([]);
    ctx.globalAlpha = 1;

    // 右侧价格标签：实底色 + 描边，盖住下面的刻度，不透明
    const label = fmtPrice(last.c);
    ctx.font = '11px "Microsoft YaHei UI", sans-serif';
    const tw = ctx.measureText(label).width;
    const boxW = Math.max(46, tw + 12);
    const boxY = py - 8;
    ctx.fillStyle = color;
    ctx.beginPath();
    roundRect(ctx, right + 2, boxY, boxW, 16, 3);
    ctx.fill();
    ctx.strokeStyle = '#7d8a9a';
    ctx.lineWidth = 1;
    ctx.stroke();
    if (outside) {                     // 加了小三角，提示现价其实在画面外
      ctx.beginPath();
      const ax = right - 6, dir = py0 < py ? -1 : 1;
      ctx.moveTo(ax - 4, py + dir * 6);
      ctx.lineTo(ax + 4, py + dir * 6);
      ctx.lineTo(ax, py + dir * 12);
      ctx.closePath();
      ctx.fill();
    }
    ctx.fillStyle = '#0a0d12';
    ctx.fillText(label, right + 8, py + 3.5);
    ctx.restore();
  }

  /* ---------------------------------------------------------- 坐标轴 */
  function drawAxisLabels(geom, range, y, bars, x) {
    ctx.save();
    ctx.font = '11px "Microsoft YaHei UI", sans-serif';
    ctx.fillStyle = '#5f6977';
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';

    if (state.settings.axis) {
      const step = gridStep(range);
      // 现价那个标签框会挡住右侧刻度，先算出它占的高度，重叠的刻度就不画了
      let lastLabelY = null;
      const lastBar = state.bars[state.bars.length - 1];
      if (state.settings.priceLine && lastBar) {
        lastLabelY = Math.min(Math.max(y(lastBar.c), geom.top + 1), geom.top + geom.plotH - 1);
      }
      for (let p = Math.ceil(range.min / step) * step; p <= range.max; p += step) {
        const py = y(p);
        if (py < geom.top - 2 || py > geom.top + geom.plotH + 2) continue;
        if (lastLabelY !== null && Math.abs(py - lastLabelY) < 11) continue;
        let text;
        if (state.settings.axisType === 'pct') {
          const base = (bars[0] || state.bars[0]).c || 1;
          text = ((p / base - 1) * 100).toFixed(1) + '%';
        } else {
          text = fmtPrice(p);
        }
        ctx.fillText(text, geom.left + geom.plotW + 4, py);
      }
    }

    // 时间
    ctx.textAlign = 'center';
    ctx.textBaseline = 'top';
    const tickIdx = timeTicks();
    const fmt = timeFormatter();
    // 最后一根是贴右边缘画的，先算出它占的位置，别让前面的刻度压上去
    const lastAbsIdx = state.start + state.count - 1;
    const lastTickBar = bars[lastAbsIdx - state.start];
    let lastLeft = null;
    if (lastTickBar) lastLeft = geom.left + geom.plotW - ctx.measureText(fmt(lastTickBar.t)).width;
    let prevRight = null;
    tickIdx.forEach(function (absIdx) {
      const px = x(absIdx);
      const isLast = (absIdx === lastAbsIdx);
      const bar = bars[absIdx - state.start];
      // 拖到"还没数据的未来"时，那几格没有K线，时间按步长算出来
      const when = bar ? bar.t : new Date(timeOfIndex(absIdx));
      const text = fmt(when);
      if (isLast) {
        // 最新那根（收盘 15:00）贴右边缘，右对齐画，避免被滤掉；收盘后标红
        ctx.textAlign = 'right';
        ctx.fillStyle = state.marketClosed ? '#f6465d' : '#5f6977';
        ctx.fillText(text, geom.left + geom.plotW, geom.axisY + 8);
        ctx.fillStyle = '#5f6977';
        return;
      }
      if (px < geom.left + 24 || px > geom.left + geom.plotW - 12) return;
      const tw = ctx.measureText(text).width;
      const left = px - tw / 2;
      if (prevRight !== null && left < prevRight + 12) return;   // 和上一个刻度挤在一起就不画
      if (lastLeft !== null && left + tw > lastLeft - 12) return; // 和最后一根贴边的刻度挤在一起也不画
      ctx.textAlign = 'center';
      ctx.fillText(text, px, geom.axisY + 8);
      prevRight = left + tw;
    });
    ctx.restore();
  }

  function timeFormatter() {
    if (['1分', '5分', '15分', '1小时'].indexOf(state.period) >= 0) {
      return function (t) {
        return String(t.getHours()).padStart(2, '0') + ':' + String(t.getMinutes()).padStart(2, '0');
      };
    }
    if (state.period === '周线') {
      return function (t) { return t.getFullYear() + '/' + String(t.getMonth() + 1).padStart(2, '0'); };
    }
    return function (t) {
      return t.getFullYear() + '/' + String(t.getMonth() + 1).padStart(2, '0') + '/' + String(t.getDate()).padStart(2, '0');
    };
  }

  /* ---------------------------------------------------------- 水印 */
  function drawWatermark(geom) {
    ctx.save();
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillStyle = 'rgba(255,255,255,.035)';
    ctx.font = '700 42px "Microsoft YaHei UI", sans-serif';
    const cx = geom.left + geom.plotW / 2;
    const cy = geom.top + geom.plotH / 2;
    ctx.fillText(state.code, cx, cy - 14);   // 只留代码，不显示名字
    ctx.restore();
  }

  /* ---------------------------------------------------------- 十字光标 */
  function drawCrosshair(geom, range, y, bars, x) {
    const c = state.cursor;
    if (!c) return;
    const inX = Math.min(Math.max(c.x, geom.left), geom.left + geom.plotW);
    const inY = Math.min(Math.max(c.y, geom.top), geom.top + geom.plotH);

    ctx.save();
    ctx.strokeStyle = 'rgba(160,172,188,.45)';
    ctx.lineWidth = 1;
    ctx.setLineDash([3, 3]);
    ctx.beginPath();
    ctx.moveTo(inX + 0.5, geom.top);
    ctx.lineTo(inX + 0.5, geom.top + geom.plotH + geom.volH);
    ctx.moveTo(geom.left, inY + 0.5);
    ctx.lineTo(geom.left + geom.plotW, inY + 0.5);
    ctx.stroke();
    ctx.setLineDash([]);

    // 时间标签
    const idx = Math.min(bars.length - 1, Math.max(0, Math.round((inX - geom.left) / (geom.plotW / state.count) - 0.5)));
    const bar = bars[idx];
    if (bar) {
      const fmt = timeFormatter();
      const text = fmt(bar.t);
      ctx.font = '11px "Microsoft YaHei UI", sans-serif';
      const tw = ctx.measureText(text).width + 12;
      const tx = Math.min(Math.max(inX - tw / 2, geom.left), geom.left + geom.plotW - tw);
      ctx.fillStyle = '#232c38';
      ctx.beginPath(); roundRect(ctx, tx, geom.top + geom.plotH + 4, tw, 16, 3); ctx.fill();
      ctx.fillStyle = '#c9d1d9';
      ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.fillText(text, tx + tw / 2, geom.top + geom.plotH + 12);
    }

    // 价格标签
    const price = priceAt(geom, range, inY);
    const label = fmtPrice(price);
    ctx.font = '11px "Microsoft YaHei UI", sans-serif';
    ctx.fillStyle = '#232c38';
    const w = 60;
    ctx.beginPath(); roundRect(ctx, geom.left + geom.plotW + 2, inY - 8, w, 16, 3); ctx.fill();
    ctx.fillStyle = '#e6ebf2';
    ctx.textAlign = 'left'; ctx.textBaseline = 'middle';
    ctx.fillText(label, geom.left + geom.plotW + 7, inY);
    ctx.restore();
  }

  function priceAt(geom, range, py) {
    const log = state.settings.axisType === 'log' && range.min > 0;
    const t = 1 - (py - geom.top) / geom.plotH;
    if (log) {
      const lo = Math.log(range.min), hi = Math.log(range.max);
      return Math.exp(lo + t * (hi - lo));
    }
    return range.min + t * (range.max - range.min);
  }

  function roundRect(c, x, y, w, h, r) {
    c.beginPath();
    c.moveTo(x + r, y);
    c.arcTo(x + w, y, x + w, y + h, r);
    c.arcTo(x + w, y + h, x, y + h, r);
    c.arcTo(x, y + h, x, y, r);
    c.arcTo(x, y, x + w, y, r);
    c.closePath();
  }

/* ---------------------------------------------------------- 画线
     一条线存的是「时间 + 价格」，不存"第几根"，所以缩放、左右拖、换周期、
     关掉再开都对得上；K线后面那块还没数据的空白区也能画。 */

  const draw = {
    list: [],
    visible: true,
    enabled: false,   // 画图工具条展开时才允许 Shift 拖动
    magnet: false,    // 磁吸：贴到那根K线的开高低收
    tool: 'seg',      // 当前工具：seg/channel/fib/rect/brush/text/measure/poly
    draft: null,      // 正在画的那一笔
    pending: null,    // 第一笔画完、等第二下（通道定宽度）
    undo: [],
  };

  const DRAW_COLOR = '#4d8cff';
  const DRAW_COLOR_DRAFT = '#9db8ff';

  /* 一根K线代表多长时间（毫秒）：拿最后两根算 */
  function stepMs() {
    const b = state.bars;
    if (b.length < 2) return 24 * 3600 * 1000;
    const d = b[b.length - 1].t.getTime() - b[b.length - 2].t.getTime();
    return d > 0 ? d : 24 * 3600 * 1000;
  }

  /* 时间 → 第几根（可以是小数）。超过最后一根＝画在未来那块空白上，按步长外推 */
  function indexOfTime(t) {
    const bars = state.bars;
    if (!bars.length) return 0;
    const n = bars.length, st = stepMs();
    const t0 = bars[0].t.getTime(), tn = bars[n - 1].t.getTime();
    if (t <= t0) return (t - t0) / st;
    if (t >= tn) return (n - 1) + (t - tn) / st;
    let lo = 0, hi = n - 1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      const v = bars[mid].t.getTime();
      if (v === t) return mid;
      if (v < t) lo = mid + 1; else hi = mid - 1;
    }
    const before = bars[lo - 1].t.getTime(), after = bars[lo].t.getTime();
    return (lo - 1) + (t - before) / ((after - before) || 1);
  }

  /* 第几根（允许超出数据）→ 时间 */
  function timeOfIndex(idx) {
    const bars = state.bars;
    if (!bars.length) return Date.now();
    const n = bars.length, st = stepMs();
    if (idx <= 0) return bars[0].t.getTime() + idx * st;
    if (idx >= n - 1) return bars[n - 1].t.getTime() + (idx - (n - 1)) * st;
    const i = Math.floor(idx);
    const a = bars[i].t.getTime(), b = bars[i + 1].t.getTime();
    return a + (b - a) * (idx - i);
  }

  function makeXIndex(geom) {
    const slot = geom.plotW / state.count;
    return function (idx) { return geom.left + (idx - state.start + 0.5) * slot; };
  }

  function lineYAt(x1, y1, x2, y2, px) {
    if (Math.abs(x2 - x1) < 0.01) return y1;
    return y1 + ((y2 - y1) / (x2 - x1)) * (px - x1);
  }

  function drawLabelBox(text, cx, cy, geom) {
    ctx.font = '11px "Microsoft YaHei UI", sans-serif';
    const tw = ctx.measureText(text).width + 12;
    const bx = Math.min(Math.max(cx - tw / 2, geom.left + 2), geom.left + geom.plotW - tw - 2);
    const by = Math.min(Math.max(cy - 9, geom.top + 2), geom.top + geom.plotH - 20);
    ctx.fillStyle = 'rgba(20,26,36,.92)';
    ctx.strokeStyle = 'rgba(120,150,190,.45)';
    ctx.lineWidth = 1;
    ctx.beginPath();
    roundRect(ctx, bx, by, tw, 18, 3);
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = '#e6ebf2';
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    ctx.fillText(text, bx + 6, by + 9);
  }

  /* 画一条线（draft 是半透明虚线） */
  function drawShape(geom, y, xi, d, isDraft) {
    const color = isDraft ? DRAW_COLOR_DRAFT : DRAW_COLOR;
    const xa = xi(indexOfTime(d.a.t)), ya = y(d.a.p);
    const xb = xi(indexOfTime(d.b.t)), yb = y(d.b.p);
    ctx.save();
    ctx.lineWidth = isDraft ? 1.3 : 1.6;
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.setLineDash(isDraft ? [5, 4] : []);

    if (d.type === 'channel') {
      const dy = d.off || 0;
      ctx.beginPath(); ctx.moveTo(xa, ya); ctx.lineTo(xb, yb); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(xa, ya + dy); ctx.lineTo(xb, yb + dy); ctx.stroke();
      ctx.globalAlpha = 0.09;
      ctx.beginPath();
      ctx.moveTo(xa, ya); ctx.lineTo(xb, yb);
      ctx.lineTo(xb, yb + dy); ctx.lineTo(xa, ya + dy);
      ctx.closePath();
      ctx.fill();
      ctx.globalAlpha = 1;
      ctx.restore();
      return;
    }

    if (d.type === 'fib') {
      const right = geom.left + geom.plotW;
      const x1 = Math.min(xa, xb);
      const levels = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1];
      ctx.font = '10px "Microsoft YaHei UI", sans-serif';
      ctx.textAlign = 'left';
      ctx.textBaseline = 'middle';
      levels.forEach(function (lv) {
        const p = d.a.p + (d.b.p - d.a.p) * lv;
        const py = y(p);
        ctx.globalAlpha = (lv === 0 || lv === 1) ? 0.95 : 0.6;
        ctx.setLineDash((lv === 0 || lv === 1) ? [] : [4, 3]);
        ctx.beginPath(); ctx.moveTo(x1, py); ctx.lineTo(right, py); ctx.stroke();
        ctx.setLineDash([]);
        ctx.globalAlpha = 1;
        ctx.fillStyle = color;
        ctx.fillText((lv * 100).toFixed(1) + '%  ' + fmtPrice(p), x1 + 4, py - 7);
      });
      ctx.restore();
      return;
    }

    if (d.type === 'rect') {
      const x1 = Math.min(xa, xb), y1 = Math.min(ya, yb);
      const w = Math.abs(xb - xa), h = Math.abs(yb - ya);
      ctx.globalAlpha = 0.10;
      ctx.fillRect(x1, y1, w, h);
      ctx.globalAlpha = 1;
      ctx.strokeRect(x1 + 0.5, y1 + 0.5, w, h);
      ctx.restore();
      return;
    }

    if (d.type === 'measure') {
      ctx.beginPath(); ctx.moveTo(xa, ya); ctx.lineTo(xb, yb); ctx.stroke();
      ctx.setLineDash([]);
      [[xa, ya], [xb, yb]].forEach(function (pt) {
        ctx.beginPath(); ctx.arc(pt[0], pt[1], 3, 0, Math.PI * 2); ctx.fill();
      });
      const dp = d.b.p - d.a.p;
      const pct = d.a.p ? (dp / d.a.p) * 100 : 0;
      const n = Math.round(Math.abs(indexOfTime(d.b.t) - indexOfTime(d.a.t)));
      const head = (dp > 0 ? '+' : '') + fmtPrice(dp) + '  ' + (pct > 0 ? '+' : '') + pct.toFixed(2) + '%';
      drawLabelBox(head + '  ' + n + '根', (xa + xb) / 2, Math.min(ya, yb) - 12, geom);
      ctx.restore();
      return;
    }

    if (d.type === 'brush' || d.type === 'poly') {
      const arr = (d.pts && d.pts.length) ? d.pts : [d.a, d.b];
      ctx.beginPath();
      arr.forEach(function (pt, i) {
        const px = xi(indexOfTime(pt.t)), py = y(pt.p);
        if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
      });
      ctx.stroke();
      if (d.type === 'poly') {
        ctx.fillStyle = color;
        arr.forEach(function (pt) {
          ctx.fillRect(xi(indexOfTime(pt.t)) - 2.5, y(pt.p) - 2.5, 5, 5);
        });
      }
      ctx.restore();
      return;
    }

    if (d.type === 'text') {
      ctx.setLineDash([]);
      ctx.font = '12px "Microsoft YaHei UI", sans-serif';
      ctx.textAlign = 'left';
      ctx.textBaseline = 'middle';
      const tw = ctx.measureText(d.text || '').width + 10;
      ctx.fillStyle = 'rgba(20,26,36,.8)';
      ctx.fillRect(xa - 2, ya - 10, tw, 20);
      ctx.fillStyle = isDraft ? DRAW_COLOR_DRAFT : '#e6ebf2';
      ctx.fillText(d.text || '', xa + 3, ya);
      ctx.restore();
      return;
    }

    // 默认：线段
    ctx.beginPath(); ctx.moveTo(xa, ya); ctx.lineTo(xb, yb); ctx.stroke();
    ctx.setLineDash([]);
    [[xa, ya], [xb, yb]].forEach(function (pt) {
      ctx.beginPath(); ctx.arc(pt[0], pt[1], 3, 0, Math.PI * 2); ctx.fill();
    });
    ctx.restore();
  }

  /* 买卖点：触发交易（填单）时在本地点打一个 B / S 标记 */
  function drawBsPoints(geom, x, y, scheme) {
    if (!state.bs.length) return;
    const right = geom.left + geom.plotW - 10;
    const bottom = geom.top + geom.plotH - 8;
    const top = geom.top + 8;
    ctx.save();
    ctx.beginPath();
    ctx.rect(geom.left, geom.top, geom.plotW, geom.plotH);
    ctx.clip();
    ctx.font = 'bold 11px "Microsoft YaHei UI", sans-serif';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    const last = state.start + state.count;
    state.bs.forEach(function (pt) {
      const idx = indexOfTime(pt.t);
      if (idx < state.start - 1 || idx > last + 1) return;
      let py = y(pt.p);
      if (!isFinite(py)) return;
      // 贴着边界时往里面挪一点，别被裁掉
      const px = Math.min(Math.max(x(idx), geom.left + 9), right);
      py = Math.min(Math.max(py, top + 16), bottom - 16);
      const buy = pt.side === 'B';
      const color = buy ? scheme.up : scheme.down;
      const h = 7;
      ctx.fillStyle = color;
      ctx.beginPath();
      if (buy) {
        ctx.moveTo(px, py + 2);
        ctx.lineTo(px - h, py + h + 2);
        ctx.lineTo(px + h, py + h + 2);
      } else {
        ctx.moveTo(px, py - 2);
        ctx.lineTo(px - h, py - h - 2);
        ctx.lineTo(px + h, py - h - 2);
      }
      ctx.closePath();
      ctx.fill();
      const ty = buy ? py + h * 2.6 : py - h * 2.6;
      ctx.fillStyle = 'rgba(10,13,18,.75)';
      ctx.fillRect(px - 6, ty - 7, 12, 14);
      ctx.fillStyle = color;
      ctx.fillText(buy ? 'B' : 'S', px, ty);
    });
    ctx.restore();
  }

  /* 十字准星停在第 gi 根上时，各个指标在这一根上的数值 */
  function indicatorsAt(gi) {
    const out = [];
    state.mainInds.concat(state.subs).forEach(function (name) {
      const d = ind(name);
      if (!d) return;
      const row = { name: name, lines: [] };
      (d.lines || []).forEach(function (ln) {
        const v = ln.values ? ln.values[gi] : null;
        row.lines.push({
          title: ln.title || name,
          value: (v == null || !isFinite(v)) ? null : v,
          color: ln.color,
        });
      });
      if (d.hist && d.hist.values) {
        const hv = d.hist.values[gi];
        if (hv != null && isFinite(hv)) row.hist = hv;
      }
      out.push(row);
    });
    return out;
  }

  function drawDrawings(geom, y) {
    const items = [];
    if (draw.visible) draw.list.forEach(function (d) { items.push({ d: d, draft: false }); });
    if (draw.draft) items.push({ d: draw.draft, draft: true });
    if (draw.pending) items.push({ d: draw.pending, draft: true });
    if (!items.length) return;

    const xi = makeXIndex(geom);
    ctx.save();
    ctx.beginPath();
    ctx.rect(geom.left, geom.top, geom.plotW, geom.plotH);
    ctx.clip();
    items.forEach(function (it) { drawShape(geom, y, xi, it.d, it.draft); });
    ctx.restore();

    // 拖着的时候，在指针旁边提示价格
    const active = draw.draft || draw.pending;
    if (active && active.b) {
      const bx0 = xi(indexOfTime(active.b.t)), by0 = y(active.b.p);
      drawLabelBox(fmtPrice(active.b.p), bx0 + 36, by0 - 14, geom);
    }
  }

  /* 鼠标位置 → {t, p}：有数据的地方贴到最近的K线，空白区按步长外推 */
  function pointAt(geom, ev) {
    const rect = canvas.getBoundingClientRect();
    const px = ev.clientX - rect.left;
    const py = ev.clientY - rect.top;
    if (px < geom.left - 6 || px > geom.left + geom.plotW + 6) return null;
    if (py < geom.top || py > geom.top + geom.plotH) return null;
    const range = viewRange();
    if (!range) return null;

    const slot = geom.plotW / state.count;
    let idx = (px - geom.left) / slot - 0.5 + state.start;
    const lastIdx = state.bars.length - 1;
    if (lastIdx >= 0 && idx <= lastIdx) idx = Math.round(Math.max(0, idx));
    else idx = Math.max(0, idx);

    const t = timeOfIndex(idx);
    const raw = priceAt(geom, range, py);
    let price = raw;
    if (draw.magnet && state.bars.length) {
      const y0 = makeY(geom, range);
      const bar = state.bars[Math.min(lastIdx, Math.max(0, Math.round(idx)))];
      let best = bar.c, bestD = Infinity;
      [bar.o, bar.h, bar.l, bar.c].forEach(function (c) {
        const dd = Math.abs(y0(c) - py);
        if (dd < bestD) { bestD = dd; best = c; }
      });
      price = best;
    } else {
      const step = raw >= 100 ? 0.01 : 0.001;
      price = Math.round(raw / step) * step;
    }
    return { t: t, p: price };
  }

  function distToSeg(px, py, x1, y1, x2, y2) {
    const dx = x2 - x1, dy = y2 - y1;
    const len = dx * dx + dy * dy;
    let t = len ? ((px - x1) * dx + (py - y1) * dy) / len : 0;
    t = Math.max(0, Math.min(1, t));
    const cx = x1 + t * dx, cy = y1 + t * dy;
    return Math.hypot(px - cx, py - cy);
  }

  function shapeDistance(geom, y, xi, d, px, py) {
    const xa = xi(indexOfTime(d.a.t)), ya = y(d.a.p);
    const xb = xi(indexOfTime(d.b.t)), yb = y(d.b.p);

    if (d.type === 'text') return Math.hypot(px - xa, py - ya);
    if (d.type === 'rect') {
      const x1 = Math.min(xa, xb), x2 = Math.max(xa, xb);
      const y1 = Math.min(ya, yb), y2 = Math.max(ya, yb);
      return Math.min(
        distToSeg(px, py, x1, y1, x2, y1), distToSeg(px, py, x2, y1, x2, y2),
        distToSeg(px, py, x2, y2, x1, y2), distToSeg(px, py, x1, y2, x1, y1)
      );
    }
    if (d.type === 'fib') {
      let best = Infinity;
      [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1].forEach(function (lv) {
        const py2 = y(d.a.p + (d.b.p - d.a.p) * lv);
        best = Math.min(best, Math.abs(py - py2));
      });
      return best;
    }
    if (d.type === 'channel') {
      const dy = d.off || 0;
      return Math.min(
        distToSeg(px, py, xa, ya, xb, yb),
        distToSeg(px, py, xa, ya + dy, xb, yb + dy)
      );
    }
    if (d.type === 'brush' || d.type === 'poly') {
      const arr = (d.pts && d.pts.length) ? d.pts : [];
      let best = Infinity;
      for (let i = 1; i < arr.length; i++) {
        best = Math.min(best, distToSeg(px, py,
          xi(indexOfTime(arr[i - 1].t)), y(arr[i - 1].p),
          xi(indexOfTime(arr[i].t)), y(arr[i].p)));
      }
      if (best === Infinity && arr.length) {
        best = Math.hypot(px - xi(indexOfTime(arr[0].t)), py - y(arr[0].p));
      }
      return best;
    }
    return distToSeg(px, py, xa, ya, xb, yb);
  }

  function hitDrawing(geom, px, py) {
    if (!state.bars.length) return null;
    const y0 = makeY(geom, viewRange());
    const xi = makeXIndex(geom);
    for (let k = draw.list.length - 1; k >= 0; k--) {
      const d = draw.list[k];
      if (shapeDistance(geom, y0, xi, d, px, py) <= 7) return d;
    }
    return null;
  }

  function emitDrawings(action) {
    document.dispatchEvent(new CustomEvent('chart:drawings', {
      detail: { action: action || 'change', list: draw.list.slice() },
    }));
  }

  /* 改动之前先记一份，Ctrl+Z 就退回上一份 */
  function snapDrawings() {
    draw.undo.push(draw.list.slice());
    if (draw.undo.length > 80) draw.undo.shift();
  }

  function newId() {
    return 'dw' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
  }

  function commitShape(d) {
    if (!d) return;
    const item = {
      id: newId(),
      type: d.type,
      a: { t: d.a.t, p: d.a.p },
      b: { t: d.b.t, p: d.b.p },
    };
    if (d.off) item.off = d.off;
    if (d.pts && d.pts.length) item.pts = d.pts.slice();
    if (d.text) item.text = d.text;
    snapDrawings();
    draw.list.push(item);
    emitDrawings('add');
  }

  /* 文字工具：在鼠标位置弹一个输入框 */
  function askText(geom, pt, ev) {
    const pane = canvas.parentElement;
    const rect = canvas.getBoundingClientRect();
    const box = document.createElement('input');
    box.className = 'draw-text-input';
    box.type = 'text';
    box.placeholder = '输入文字，回车确定';
    box.style.left = Math.round(ev.clientX - rect.left) + 'px';
    box.style.top = Math.round(ev.clientY - rect.top) + 'px';
    pane.appendChild(box);
    box.focus();

    let done = false;
    function finish(ok) {
      if (done) return;
      done = true;
      const text = box.value.trim();
      if (box.parentNode) box.parentNode.removeChild(box);
      if (ok && text) {
        commitShape({ type: 'text', a: pt, b: pt, text: text });
      }
      render();
    }
    box.addEventListener('keydown', function (e) {
      e.stopPropagation();
      if (e.key === 'Enter') { e.preventDefault(); finish(true); }
      else if (e.key === 'Escape') { e.preventDefault(); finish(false); }
    });
    box.addEventListener('blur', function () { finish(true); });
  }

  let drawingNow = false;

  function onDown(ev) {
    if (ev.button !== 0) return;
    const geom = layout();

    // 平行通道：第二下点击（不按 Shift 也行）定宽度
    if (draw.pending && draw.pending.type === 'channel') {
      ev.preventDefault();
      const xi = makeXIndex(geom);
      const y0 = makeY(geom, viewRange());
      const rect = canvas.getBoundingClientRect();
      const px = ev.clientX - rect.left, py = ev.clientY - rect.top;
      const x1 = xi(indexOfTime(draw.pending.a.t)), y1 = y0(draw.pending.a.p);
      const x2 = xi(indexOfTime(draw.pending.b.t)), y2 = y0(draw.pending.b.p);
      draw.pending.off = Math.round(py - lineYAt(x1, y1, x2, y2, px));
      commitShape(draw.pending);
      draw.pending = null;
      render();
      return;
    }

    // 按住左键拖动不平移（早就去掉了，容易和画线打架）；平移用触控板左右滑 / Shift+滚轮
    if (!ev.shiftKey) return;

    if (!draw.enabled) return;
    const pt = pointAt(geom, ev);
    if (!pt) return;

    ev.preventDefault();

    if (draw.tool === 'text') { askText(geom, pt, ev); return; }

    if (draw.tool === 'poly') {
      if (draw.draft && draw.draft.type === 'poly') {
        draw.draft.pts.push(pt);
        draw.draft.b = pt;
      } else {
        draw.draft = { type: 'poly', a: pt, b: pt, pts: [pt], off: 0 };
      }
      render();
      return;
    }

    draw.draft = { type: draw.tool, a: pt, b: pt, pts: [pt], off: 0 };
    drawingNow = true;
    canvas.style.cursor = 'crosshair';
    render();
  }

  function onUp() {
    if (!drawingNow) return;
    drawingNow = false;
    canvas.style.cursor = '';
    const d = draw.draft;
    draw.draft = null;
    if (!d) { render(); return; }

    if (d.type === 'brush') {
      if ((d.pts || []).length >= 2) commitShape(d);
      render();
      return;
    }

    const geom = layout();
    const xi = makeXIndex(geom);
    const y0 = makeY(geom, viewRange());
    const dx = Math.abs(xi(indexOfTime(d.b.t)) - xi(indexOfTime(d.a.t)));
    const dy = Math.abs(y0(d.b.p) - y0(d.a.p));
    if (dx > 4 || dy > 4) {
      if (d.type === 'channel') draw.pending = d;   // 还要点一下定宽度
      else commitShape(d);
    }
    render();
  }

  function onContext(ev) {
    if (!draw.enabled || !draw.list.length) return;
    const geom = layout();
    const rect = canvas.getBoundingClientRect();
    const hit = hitDrawing(geom, ev.clientX - rect.left, ev.clientY - rect.top);
    if (!hit) return;
    ev.preventDefault();
    snapDrawings();
    draw.list = draw.list.filter(function (d) { return d.id !== hit.id; });
    emitDrawings('delete');
    render();
  }

  document.addEventListener('keydown', function (ev) {
    if (ev.key === 'Shift' && draw.enabled) canvas.style.cursor = 'crosshair';
    if (ev.key === 'Enter' && draw.draft && draw.draft.type === 'poly') {
      if (draw.draft.pts.length >= 2) commitShape(draw.draft);
      draw.draft = null;
      render();
    }
    if (ev.key === 'Escape' && (draw.draft || draw.pending)) {
      draw.draft = null;
      draw.pending = null;
      drawingNow = false;
      render();
    }
  });
  document.addEventListener('keyup', function (ev) {
    if (ev.key === 'Shift' && !drawingNow) canvas.style.cursor = '';
  });

  /* ---------------------------------------------------------- 交互 */
  function indexAt(geom, clientX) {
    const rect = canvas.getBoundingClientRect();
    const px = clientX - rect.left;
    const slot = geom.plotW / state.count;
    return Math.round((px - geom.left) / slot - 0.5);
  }

  function onMove(ev) {
    const geom = layout();
    const rect = canvas.getBoundingClientRect();
    state.cursor = { x: ev.clientX - rect.left, y: ev.clientY - rect.top };

    // 通道等第二下的时候，跟着鼠标预览宽度
    if (draw.pending && draw.pending.type === 'channel') {
      const xi = makeXIndex(geom);
      const y0 = makeY(geom, viewRange());
      const px = ev.clientX - rect.left, py = ev.clientY - rect.top;
      const x1 = xi(indexOfTime(draw.pending.a.t)), y1 = y0(draw.pending.a.p);
      const x2 = xi(indexOfTime(draw.pending.b.t)), y2 = y0(draw.pending.b.p);
      draw.pending.off = Math.round(py - lineYAt(x1, y1, x2, y2, px));
      if (onHover) onHover(null, -1);
      render();
      return;
    }

    // 正在画线：只更新线段的另一头，不弹K线提示、不平移
    if (drawingNow && draw.draft) {
      const p = pointAt(geom, ev);
      if (p) {
        if (draw.draft.type === 'brush') {
          const last = draw.draft.pts[draw.draft.pts.length - 1];
          if (!last || Math.abs(p.t - last.t) > stepMs() * 0.02) draw.draft.pts.push(p);
        }
        draw.draft.b = p;
      }
      if (onHover) onHover(null, -1);
      render();
      return;
    }

    const idx = indexAt(geom, ev.clientX);
    if (state.cursor) state.cursor.index = idx;      // 副图图例跟着准星走
    const bar = state.bars[state.start + idx];
    if (onHover) onHover(bar || null, idx, { x: ev.clientX, y: ev.clientY });
    render();
  }

  function onLeave() {
    state.cursor = null;
    if (onHover) onHover(null, -1);
    render();
  }

  /* 触控板：
     · 双指左右滑 = 平移
     · 双指捏合（浏览器会给 ctrlKey）= 缩放，且不做惯性累加
     · 双指上下滑 = 什么都不做（不再用来缩放） */
  let zoomGateAt = 0;
  let zoomAcc = 0;

  function onWheel(ev) {
    ev.preventDefault();
    const geom = layout();
    const slot = geom.plotW / state.count;
    const maxStart = futureMaxStart();

    let dx = ev.deltaX || 0;
    let dy = ev.deltaY || 0;
    // 有些触控板/鼠标横滚发的是 shift+上下滚
    if (ev.shiftKey && Math.abs(dx) < Math.abs(dy)) { dx = dy; dy = 0; }

    // 左右滑 -> 平移（到边界就停住，不抖动）
    if (Math.abs(dx) > 0 && Math.abs(dx) >= Math.abs(dy) * 0.8) {
      state.dragAcc = (state.dragAcc || 0) + dx;
      const step = Math.trunc(state.dragAcc / slot);
      if (!step) return;
      state.dragAcc -= step * slot;
      const next = Math.max(0, Math.min(maxStart, state.start + step));
      if (next === state.start) { state.dragAcc = 0; return; }
      state.start = next;
      render();
      return;
    }

    // 只有捏合（浏览器会给 ctrlKey）才缩放；双指上下滑不缩放
    if (!ev.ctrlKey) return;

    // 限速：每 45ms 最多走一步，避免惯性连发导致"抽搐"
    const now = Date.now();
    zoomAcc += ev.deltaY;
    if (now - zoomGateAt < 45) return;
    if (Math.abs(zoomAcc) < 4) return;
    const dir = zoomAcc > 0 ? 1 : -1;
    zoomAcc = 0;
    zoomGateAt = now;

    const rect = canvas.getBoundingClientRect();
    const mouseX = ev.clientX - rect.left;
    const ratio = Math.min(1, Math.max(0, (mouseX - geom.left) / geom.plotW));
    const anchor = state.start + ratio * state.count;

    const factor = dir > 0 ? 1.12 : 0.89;
    let next = Math.round(state.count * factor);
    next = Math.max(30, Math.min(state.bars.length, next));
    if (next === state.count) return;

    const start = Math.round(anchor - ratio * next);
    state.count = next;
    state.start = Math.max(0, Math.min(state.bars.length - next, start));
    render();
  }

  function zoom(dir) {
    const factor = dir > 0 ? 0.85 : 1.18;
    let next = Math.round(state.count * factor);
    next = Math.max(30, Math.min(state.bars.length, next));
    const anchor = state.start + state.count / 2;
    state.count = next;
    state.start = Math.max(0, Math.min(state.bars.length - next, Math.round(anchor - next / 2)));
    render();
  }

  /* 取真实K线；取不到就退回示意数据，界面不会空着 */
  function load() {
    const code = state.code;
    const period = state.period;
    state.loading = true;
    apiKline(code, period, 400).then(function (res) {
      if (state.code !== code || state.period !== period) return;
      if (!res || !res.bars || !res.bars.length) throw new Error('empty');
      state.bars = res.bars.map(function (b) {
        return { t: parseStamp(b.t), o: b.o, h: b.h, l: b.l, c: b.c, v: b.v };
      });
      state.meta = {
        live: true,
        source: res.source,
        checked: res.checked || [],
        conflict: !!res.conflict,
      };
      afterLoad();
    }).catch(function () {
      if (state.code !== code || state.period !== period) return;
      state.bars = makeBars(code, period);
      state.meta = { live: false, source: 'mock', checked: [], conflict: false };
      afterLoad();
    });
  }

  function afterLoad() {
    state.loading = false;
    state.indCache = {};
    state.count = Math.min(110, state.bars.length);
    state.start = Math.max(0, state.bars.length - state.count);
    render();
    document.dispatchEvent(new CustomEvent('chart:loaded', { detail: state.meta }));
  }

  function init(hoverCb) {
    onHover = hoverCb;
    canvas.addEventListener('mousemove', onMove);
    canvas.addEventListener('mouseleave', onLeave);
    canvas.addEventListener('wheel', onWheel, { passive: false });
    canvas.addEventListener('mousedown', onDown);
    canvas.addEventListener('contextmenu', onContext);
    window.addEventListener('mouseup', onUp);
    // 鼠标按住拖动平移暂时关掉（改用触控板双指左右滑）
    window.addEventListener('resize', resize);
    if (window.ResizeObserver) new ResizeObserver(resize).observe(canvas.parentElement);
    load();
    resize();
  }

  return {
    state: state,
    init: init,
    zoom: zoom,
    setSymbol: function (code, name) { state.code = code; state.name = name; load(); },
    setPeriod: function (period) { state.period = period; load(); },
    setSetting: function (key, value) { state.settings[key] = value; render(); },
    setAxisType: function (type) { state.settings.axisType = type; render(); },
    setMarketClosed: function (closed) {
      if (state.marketClosed === !!closed) return;
      state.marketClosed = !!closed;
      render();
    },
    getIndicators: function () { return { main: state.mainInds.slice(), subs: state.subs.slice() }; },
    setIndicators: function (main, subs) {
      state.mainInds = (main || []).slice();
      state.subs = (subs || []).slice();
      state.indCache = {};
      render();
    },
    getViewLabel: function () { return Math.round((110 / state.count) * 100); },
    redraw: render,
    /* ---- 买卖点 ---- */
    setBsPoints: function (list) {
      state.bs = (Array.isArray(list) ? list : []).slice(-200);
      render();
    },
    getBsPoints: function () { return state.bs.slice(); },
    indicatorsAt: indicatorsAt,
    /* ---- 画线 ---- */
    setDrawEnabled: function (on) {
      draw.enabled = !!on;
      if (!draw.enabled) { draw.draft = null; draw.pending = null; drawingNow = false; canvas.style.cursor = ''; }
      render();
    },
    setDrawTool: function (tool) {
      draw.tool = tool || 'seg';
      draw.draft = null;
      draw.pending = null;
      drawingNow = false;
      render();
    },
    setDrawingsVisible: function (on) { draw.visible = !!on; render(); },
    setMagnet: function (on) { draw.magnet = !!on; },
    setDrawings: function (list) {
      draw.list = Array.isArray(list) ? list.slice(0, 300) : [];
      draw.undo = [];
      render();
    },
    getDrawings: function () { return draw.list.slice(); },
    removeDrawing: function (id) {
      const before = draw.list.length;
      const keep = draw.list.filter(function (d) { return d.id !== id; });
      if (keep.length === before) return false;
      snapDrawings();
      draw.list = keep;
      emitDrawings('delete');
      render();
      return true;
    },
    clearDrawings: function () {
      if (!draw.list.length) return false;
      snapDrawings();
      draw.list = [];
      emitDrawings('clear');
      render();
      return true;
    },
    /* Ctrl+Z：退回上一次画线/删线的样子 */
    undoDrawing: function () {
      if (!draw.undo.length) return false;
      draw.list = draw.undo.pop();
      emitDrawings('undo');
      render();
      return true;
    },
  };
})();