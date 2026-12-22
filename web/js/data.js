/* 数据层：现在全是「示意数据」，只为把界面撑起来。
   以后接真实行情，只改 makeBars() 和 SYMBOLS 两处，别的文件不用动。 */

const SYMBOLS = [
  { code: '000001.SH', name: '上证指数', base: 3634.35 },
  { code: '399001.SZ', name: '深证成指', base: 11280.6 },
  { code: '399006.SZ', name: '创业板指', base: 2318.4 },
  { code: '000300.SH', name: '沪深300',  base: 4236.9 },
];

const PERIODS = {
  '15分':  { kind: 'min', minutes: 15, bars: 380, vol: 0.0022 },
  '1小时': { kind: 'min', minutes: 60, bars: 380, vol: 0.0038 },
  '日线':  { kind: 'day', bars: 420, vol: 0.011 },
  '周线':  { kind: 'week', bars: 260, vol: 0.019 },
};

/* 固定种子的伪随机，保证同一只票每次打开长得一样 */
function hashSeed(text){
  let h = 2166136261;
  for (let i = 0; i < text.length; i++) { h ^= text.charCodeAt(i); h = Math.imul(h, 16777619); }
  return h >>> 0;
}
function rng(seed){
  let s = seed >>> 0;
  return function(){
    s ^= s << 13; s >>>= 0;
    s ^= s >> 17;
    s ^= s << 5;  s >>>= 0;
    return s / 4294967296;
  };
}

function isWeekend(d){ const w = d.getDay(); return w === 0 || w === 6; }

/* 从最后一个交易日往前，倒推 n 个时间点（升序返回） */
function buildStamps(period, n){
  const cfg = PERIODS[period] || PERIODS['日线'];
  const out = [];

  if (cfg.kind === 'day' || cfg.kind === 'week'){
    const step = cfg.kind === 'week' ? 7 : 1;
    const d = new Date();
    d.setHours(15, 0, 0, 0);
    while (out.length < n){
      if (step === 7 || !isWeekend(d)) out.push(new Date(d));
      d.setDate(d.getDate() - step);
    }
    return out.reverse();
  }

  // 分时：9:30-11:30、13:00-15:00
  const d = new Date();
  d.setHours(15, 0, 0, 0);
  while (out.length < n){
    if (isWeekend(d)){ d.setDate(d.getDate() - 1); continue; }
    const dayEnd = 11 * 60 + 30;   // 上午收
    const dayEnd2 = 15 * 60;       // 下午收
    let cur = dayEnd2;
    while (cur >= 9 * 60 + 30 && out.length < n){
      const stamp = new Date(d);
      stamp.setHours(Math.floor(cur / 60), cur % 60, 0, 0);
      out.push(stamp);
      cur -= cfg.minutes;
      // 跳过午休
      if (cur < 13 * 60 && cur > dayEnd) cur = dayEnd;
    }
    d.setDate(d.getDate() - 1);
  }
  return out.reverse();
}

const barCache = new Map();

function makeBars(code, period){
  const key = code + '|' + period;
  if (barCache.has(key)) return barCache.get(key);

  const cfg = PERIODS[period] || PERIODS['日线'];
  const sym = SYMBOLS.find(s => s.code === code) || SYMBOLS[0];
  const rand = rng(hashSeed(key));
  const stamps = buildStamps(period, cfg.bars);

  // 先倒着生成一条“历史走势”，再整体缩放到合理价位
  const bars = [];
  let price = 1;
  for (let i = 0; i < stamps.length; i++){
    const drift = (rand() - 0.5) * cfg.vol;
    const open = price;
    const close = Math.max(0.2, open * (1 + drift));
    const hi = Math.max(open, close) * (1 + rand() * cfg.vol * 0.55);
    const lo = Math.min(open, close) * (1 - rand() * cfg.vol * 0.55);
    price = close;
    bars.push({ t: stamps[i], o: open, h: hi, l: lo, c: close, v: Math.round(1e6 * (0.4 + rand())) });
  }

  const scale = sym.base / bars[bars.length - 1].c;
  bars.forEach(b => { b.o *= scale; b.h *= scale; b.l *= scale; b.c *= scale; });

  // 最后一根保持“当前价”贴近基准价
  barCache.set(key, bars);
  return bars;
}

function fmtPrice(v){
  if (!isFinite(v)) return '--';
  const abs = Math.abs(v);
  const digits = abs >= 1000 ? 2 : abs >= 100 ? 2 : 3;
  return v.toFixed(digits);
}

function fmtPct(v){ return (v >= 0 ? '+' : '') + v.toFixed(2) + '%'; }

function fmtVolume(v){
  if (v >= 1e8) return (v / 1e8).toFixed(2) + '亿';
  if (v >= 1e4) return (v / 1e4).toFixed(1) + '万';
  return String(Math.round(v));
}

function movingAverage(bars, n){
  const out = new Array(bars.length).fill(null);
  let sum = 0;
  for (let i = 0; i < bars.length; i++){
    sum += bars[i].c;
    if (i >= n) sum -= bars[i - n].c;
    if (i >= n - 1) out[i] = sum / n;
  }
  return out;
}

/* 自选列表里那几行用的快照（数字同样是示意） */
const WATCH_SNAPSHOT = {
  '000001.SH': { date: '2026/11/12', price: 3634.35, chg: -0.59 },
  '399001.SZ': { date: '2026/11/12', price: 11280.60, chg: -1.12 },
  '399006.SZ': { date: '2026/11/12', price: 2318.40, chg: -1.85 },
  '000300.SH': { date: '2026/11/12', price: 4236.90, chg: -0.94 },
};
/* ------------------------------------------------------------------ 接口
   后端在 main.py 里提供 /api/quotes 和 /api/kline。
   取不到（比如直接用文件打开页面）就退回示意数据。 */

async function apiQuotes(codes){
  const res = await fetch('/api/quotes?symbols=' + codes.join(','));
  if (!res.ok) throw new Error('quotes ' + res.status);
  return res.json();
}

async function apiKline(symbol, period, count){
  const url = '/api/kline?symbol=' + encodeURIComponent(symbol)
            + '&period=' + encodeURIComponent(period)
            + '&count=' + (count || 400);
  const res = await fetch(url);
  if (!res.ok) throw new Error('kline ' + res.status);
  return res.json();
}

/* "2026-11-16" / "2026-11-16 15:00:00" -> Date（按本地时间） */
function parseStamp(text){
  const m = String(text).match(/(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2}))?/);
  if (!m) return new Date(text);
  return new Date(+m[1], +m[2] - 1, +m[3], m[4] ? +m[4] : 15, m[5] ? +m[5] : 0);
}
