/* 技术指标：纯计算，不碰画布。
   输入是 K 线数组 [{t,o,h,l,c,v}, ...]，输出是"怎么画"的描述，
   由 chart.js 统一画到主图或副图上。 */

const Indicators = (function () {
  const C = {
    a: '#e8c46a', b: '#6fb3ff', c: '#f08fb0', d: '#7fd1ae',
    e: '#c9a0ff', f: '#ff9f6b',
  };

  /* ------------------------------------------------------------ 基础 */

  function ma(values, n) {
    const out = new Array(values.length).fill(null);
    let sum = 0, cnt = 0;
    for (let i = 0; i < values.length; i++) {
      const v = values[i];
      if (v == null) { sum = 0; cnt = 0; continue; }
      sum += v; cnt++;
      if (cnt > n) { sum -= values[i - n]; cnt = n; }
      if (cnt === n) out[i] = sum / n;
    }
    return out;
  }

  function ema(values, n) {
    const out = new Array(values.length).fill(null);
    const k = 2 / (n + 1);
    let prev = null, sum = 0, cnt = 0;
    for (let i = 0; i < values.length; i++) {
      const v = values[i];
      if (v == null) continue;
      if (prev == null) {
        sum += v; cnt++;
        if (cnt === n) { prev = sum / n; out[i] = prev; }
      } else {
        prev = v * k + prev * (1 - k);
        out[i] = prev;
      }
    }
    return out;
  }

  /* Wilder 平滑（RSI / ATR / DMI 用） */
  function rma(values, n) {
    const out = new Array(values.length).fill(null);
    let prev = null, sum = 0, cnt = 0;
    for (let i = 0; i < values.length; i++) {
      const v = values[i];
      if (v == null) continue;
      if (prev == null) {
        sum += v; cnt++;
        if (cnt === n) { prev = sum / n; out[i] = prev; }
      } else {
        prev = (prev * (n - 1) + v) / n;
        out[i] = prev;
      }
    }
    return out;
  }

  function stdev(values, n, mean) {
    const out = new Array(values.length).fill(null);
    for (let i = n - 1; i < values.length; i++) {
      const m = mean[i];
      if (m == null) continue;
      let s = 0;
      for (let j = i - n + 1; j <= i; j++) s += (values[j] - m) * (values[j] - m);
      out[i] = Math.sqrt(s / n);
    }
    return out;
  }

  function closes(bars) { return bars.map(function (b) { return b.c; }); }

  function trueRange(bars) {
    return bars.map(function (b, i) {
      if (!i) return b.h - b.l;
      const pc = bars[i - 1].c;
      return Math.max(b.h - b.l, Math.abs(b.h - pc), Math.abs(b.l - pc));
    });
  }

  /* ------------------------------------------------------------ 主图指标 */

  function calcMA(bars) {
    const c = closes(bars);
    return {
      kind: 'main', name: 'MA', label: 'MA 移动平均',
      lines: [
        { values: ma(c, 5), color: C.a, width: 1.2, title: 'MA5' },
        { values: ma(c, 10), color: C.b, width: 1.2, title: 'MA10' },
        { values: ma(c, 20), color: C.c, width: 1.2, title: 'MA20' },
        { values: ma(c, 60), color: C.d, width: 1.2, title: 'MA60' },
      ],
    };
  }

  function calcEMA(bars) {
    const c = closes(bars);
    return {
      kind: 'main', name: 'EMA', label: 'EMA 指数移动平均',
      lines: [
        { values: ema(c, 12), color: C.a, width: 1.2, title: 'EMA12' },
        { values: ema(c, 26), color: C.b, width: 1.2, title: 'EMA26' },
      ],
    };
  }

  function calcBOLL(bars) {
    const c = closes(bars);
    const mid = ma(c, 20);
    const sd = stdev(c, 20, mid);
    const up = mid.map(function (m, i) { return m == null || sd[i] == null ? null : m + 2 * sd[i]; });
    const low = mid.map(function (m, i) { return m == null || sd[i] == null ? null : m - 2 * sd[i]; });
    return {
      kind: 'main', name: 'BOLL', label: 'BOLL 布林线',
      band: { upper: up, lower: low, color: 'rgba(111,179,255,.10)' },
      lines: [
        { values: up, color: C.b, width: 1, title: 'UP' },
        { values: mid, color: C.a, width: 1.2, title: 'MID' },
        { values: low, color: C.b, width: 1, title: 'LOW' },
      ],
    };
  }

  function calcVWMA(bars) {
    const out = new Array(bars.length).fill(null);
    const n = 20;
    let pv = 0, vv = 0;
    for (let i = 0; i < bars.length; i++) {
      pv += bars[i].c * bars[i].v;
      vv += bars[i].v;
      if (i >= n) { pv -= bars[i - n].c * bars[i - n].v; vv -= bars[i - n].v; }
      if (i >= n - 1 && vv > 0) out[i] = pv / vv;
    }
    return {
      kind: 'main', name: 'VWMA', label: 'VWMA 成交量加权均线',
      lines: [{ values: out, color: C.e, width: 1.4, title: 'VWMA20' }],
    };
  }

  function calcSAR(bars) {
    const out = new Array(bars.length).fill(null);
    let af = 0.02, ep = bars[0].h, trendUp = true, sar = bars[0].l;
    for (let i = 1; i < bars.length; i++) {
      sar = sar + af * (ep - sar);
      if (trendUp) {
        if (bars[i].l < sar) {
          trendUp = false; sar = ep; ep = bars[i].l; af = 0.02;
        } else if (bars[i].h > ep) { ep = bars[i].h; af = Math.min(0.2, af + 0.02); }
      } else {
        if (bars[i].h > sar) {
          trendUp = true; sar = ep; ep = bars[i].h; af = 0.02;
        } else if (bars[i].l < ep) { ep = bars[i].l; af = Math.min(0.2, af + 0.02); }
      }
      out[i] = sar;
    }
    return {
      kind: 'main', name: 'SAR', label: 'SAR 抛物线转向',
      dots: [{ values: out, color: C.f, size: 2 }],
    };
  }

  function calcSuperTrend(bars) {
    const atr = rma(trueRange(bars), 10);
    const mult = 3;
    const up = new Array(bars.length).fill(null);
    const dn = new Array(bars.length).fill(null);
    let fUp = null, fDn = null, trend = 1;
    for (let i = 0; i < bars.length; i++) {
      if (atr[i] == null) continue;
      const mid = (bars[i].h + bars[i].l) / 2;
      let bu = mid + mult * atr[i];
      let bl = mid - mult * atr[i];
      if (fUp != null) {
        if (bu < fUp || bars[i - 1].c > fUp) bu = bu; else bu = fUp;
      }
      if (fDn != null) {
        if (bl > fDn || bars[i - 1].c < fDn) bl = bl; else bl = fDn;
      }
      fUp = bu; fDn = bl;
      if (bars[i].c > fUp) trend = 1;
      else if (bars[i].c < fDn) trend = -1;
      if (trend > 0) { dn[i] = fDn; } else { up[i] = fUp; }
    }
    return {
      kind: 'main', name: 'SuperTrend', label: 'SuperTrend 超级趋势',
      lines: [
        { values: dn, color: '#0ecb81', width: 1.6, title: '多头' },
        { values: up, color: '#f6465d', width: 1.6, title: '空头' },
      ],
    };
  }

  /* ------------------------------------------------------------ 副图指标 */

  function calcMACD(bars) {
    const c = closes(bars);
    const e12 = ema(c, 12), e26 = ema(c, 26);
    const dif = c.map(function (_, i) {
      return e12[i] == null || e26[i] == null ? null : e12[i] - e26[i];
    });
    const dea = ema(dif, 9);
    const hist = dif.map(function (d, i) {
      return d == null || dea[i] == null ? null : (d - dea[i]) * 2;
    });
    return {
      kind: 'sub', name: 'MACD', label: 'MACD 指数平滑异同', zero: true,
      hist: { values: hist },
      lines: [
        { values: dif, color: C.a, width: 1.1, title: 'DIF' },
        { values: dea, color: C.b, width: 1.1, title: 'DEA' },
      ],
    };
  }

  function calcKDJ(bars) {
    const n = 9;
    const rsv = new Array(bars.length).fill(null);
    for (let i = n - 1; i < bars.length; i++) {
      let hh = -Infinity, ll = Infinity;
      for (let j = i - n + 1; j <= i; j++) {
        if (bars[j].h > hh) hh = bars[j].h;
        if (bars[j].l < ll) ll = bars[j].l;
      }
      rsv[i] = hh === ll ? 50 : ((bars[i].c - ll) / (hh - ll)) * 100;
    }
    const k = new Array(bars.length).fill(null);
    const d = new Array(bars.length).fill(null);
    const j = new Array(bars.length).fill(null);
    let pk = 50, pd = 50;
    for (let i = 0; i < bars.length; i++) {
      if (rsv[i] == null) continue;
      pk = (2 * pk + rsv[i]) / 3;
      pd = (2 * pd + pk) / 3;
      k[i] = pk; d[i] = pd; j[i] = 3 * pk - 2 * pd;
    }
    return {
      kind: 'sub', name: 'KDJ', label: 'KDJ 随机指标', guides: [20, 80], range: [0, 100],
      lines: [
        { values: k, color: C.a, width: 1.1, title: 'K' },
        { values: d, color: C.b, width: 1.1, title: 'D' },
        { values: j, color: C.c, width: 1.1, title: 'J' },
      ],
    };
  }

  function calcRSI(bars) {
    const c = closes(bars);
    function one(n) {
      const gain = new Array(c.length).fill(null);
      const loss = new Array(c.length).fill(null);
      for (let i = 1; i < c.length; i++) {
        const d = c[i] - c[i - 1];
        gain[i] = Math.max(0, d);
        loss[i] = Math.max(0, -d);
      }
      const ag = rma(gain, n), al = rma(loss, n);
      return c.map(function (_, i) {
        if (ag[i] == null || al[i] == null) return null;
        if (al[i] === 0) return 100;
        return 100 - 100 / (1 + ag[i] / al[i]);
      });
    }
    return {
      kind: 'sub', name: 'RSI', label: 'RSI 相对强弱', guides: [30, 70], range: [0, 100],
      lines: [
        { values: one(6), color: C.a, width: 1.1, title: 'RSI6' },
        { values: one(12), color: C.b, width: 1.1, title: 'RSI12' },
        { values: one(24), color: C.c, width: 1.1, title: 'RSI24' },
      ],
    };
  }

  function calcDMI(bars) {
    const n = 14;
    const plus = new Array(bars.length).fill(null);
    const minus = new Array(bars.length).fill(null);
    for (let i = 1; i < bars.length; i++) {
      const upMove = bars[i].h - bars[i - 1].h;
      const dnMove = bars[i - 1].l - bars[i].l;
      plus[i] = upMove > dnMove && upMove > 0 ? upMove : 0;
      minus[i] = dnMove > upMove && dnMove > 0 ? dnMove : 0;
    }
    const tr = rma(trueRange(bars), n);
    const sp = rma(plus, n), sm = rma(minus, n);
    const pdi = tr.map(function (t, i) {
      return t == null || sp[i] == null || !t ? null : (sp[i] / t) * 100;
    });
    const mdi = tr.map(function (t, i) {
      return t == null || sm[i] == null || !t ? null : (sm[i] / t) * 100;
    });
    const dx = pdi.map(function (p, i) {
      if (p == null || mdi[i] == null || p + mdi[i] === 0) return null;
      return (Math.abs(p - mdi[i]) / (p + mdi[i])) * 100;
    });
    const adx = rma(dx, 6);
    return {
      kind: 'sub', name: 'DMI', label: 'DMI 动向指标',
      lines: [
        { values: pdi, color: C.a, width: 1.1, title: 'PDI' },
        { values: mdi, color: C.b, width: 1.1, title: 'MDI' },
        { values: adx, color: C.c, width: 1.1, title: 'ADX' },
      ],
    };
  }

  function calcATR(bars) {
    return {
      kind: 'sub', name: 'ATR', label: 'ATR 真实波幅',
      lines: [{ values: rma(trueRange(bars), 14), color: C.f, width: 1.3, title: 'ATR14' }],
    };
  }

  function calcVOL(bars) {
    return {
      kind: 'sub', name: 'VOL', label: '成交量', isVolume: true,
      hist: { values: bars.map(function (b) { return b.v; }), byCandle: true },
    };
  }

  const CALC = {
    'MA 移动平均': calcMA,
    'EMA 指数移动平均': calcEMA,
    'BOLL 布林线': calcBOLL,
    'VWMA 成交量加权均线': calcVWMA,
    'SAR 抛物线转向': calcSAR,
    'SuperTrend 超级趋势': calcSuperTrend,
    'MACD 指数平滑异同': calcMACD,
    'KDJ 随机指标': calcKDJ,
    'RSI 相对强弱': calcRSI,
    'DMI 动向指标': calcDMI,
    'ATR 真实波幅': calcATR,
    'VOL 成交量': calcVOL,
  };

  function compute(name, bars) {
    const fn = CALC[name];
    if (!fn || !bars || !bars.length) return null;
    try { return fn(bars); } catch (e) { return null; }
  }

  return { compute: compute, names: Object.keys(CALC) };
})();