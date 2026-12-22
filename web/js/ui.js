/* 界面接线：按钮、面板、菜单、提示。
   尽量只做“谁点了谁、显示什么”，具体画图在 chart.js，数据在 data.js。 */

(function () {
  /* ---------------------------------------------------------- 小工具 */
  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  let toastTimer = 0;
  function toast(text) {
    const el = $('#toast');
    el.textContent = text;
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.hidden = true; }, 1600);
  }

  /* ---------------------------------------------------------- 自选列表 */
  let watchItems = [];
  let activeCode = '000001.SH';
  let live = {};
  let watchLoadedOnce = false;      // 只有第一次才自动挑一只；以后删自选也不把图切走
  let lastView = null;              // 上次看的那只，下次打开接着看

  async function loadWatchlist() {
    try {
      const res = await fetch('/api/watchlist');
      const data = await res.json();
      watchItems = data.items || [];
    } catch (err) {
      watchItems = SYMBOLS.map(function (s) { return { code: s.code, name: s.name }; });
    }
    if (!watchLoadedOnce) {
      // 优先接着上次看的标的打开
      let pick = null;
      if (lastView && lastView.code) {
        const inList = watchItems.find(function (i) { return i.code === lastView.code; });
        pick = inList || { code: lastView.code, name: lastView.name || lastView.code };
      } else {
        const missing = !watchItems.some(function (i) { return i.code === activeCode; });
        if (missing && watchItems.length) pick = watchItems[0];
      }
      if (pick) {
        activeCode = pick.code;
        $('#symbolName').textContent = pick.name || pick.code;
        $('#symbolCode').textContent = pick.code;
        Chart.setSymbol(pick.code, pick.name || pick.code);
      }
    }
    watchLoadedOnce = true;
    const count = $('#watchCount');
    if (count) count.textContent = watchItems.length;
    renderWatchList($('#watchSearch').value);
    updateStar();
  }

  function renderWatchList(filter) {
    const list = $('#watchList');
    const keyword = (filter || '').trim().toLowerCase();
    const rows = watchItems.filter(function (s) {
      if (!keyword) return true;
      if (!keyword) return true;
      const name = (live[s.code] && live[s.code].name) || s.name || '';
      return s.code.toLowerCase().includes(keyword) || name.toLowerCase().includes(keyword);
    });

    list.innerHTML = rows.map(function (s) {
      const q = live[s.code];
      const price = q ? q.price : 0;
      const chg = q ? q.changePct : 0;
      const diff = q ? (q.change || 0) : 0;
      const name = (q && q.name) || s.name || s.code;
      const cls = chg > 0 ? 'up' : chg < 0 ? 'down' : 'flat';
      const sign = chg > 0 ? '+' : '';
      const dsign = diff > 0 ? '+' : '';
      return '<div class="wl-row' + (s.code === activeCode ? ' active' : '') + '" data-code="' + s.code + '"'
        + (q && q.conflict ? ' title="各家报价打架，已按多数取"' : '') + '>'
        + '<div class="wl-name">' + name + '<small>' + s.code + '</small></div>'
        + '<div class="wl-price ' + cls + '">' + (q ? fmtPrice(price) : '--') + '</div>'
        + '<div class="wl-chg ' + cls + '">' + (q ? sign + chg.toFixed(2) + '%' : '--') + '</div>'
        + '<div class="wl-chg ' + cls + '">' + (q ? dsign + fmtPrice(diff) : '--') + '</div>'
        + '<div class="wl-num">' + (q && q.turnover ? q.turnover.toFixed(2) + '%' : '--') + '</div>'
        + '<div class="wl-num">' + (q && q.amplitude ? q.amplitude.toFixed(2) + '%' : '--') + '</div>'
        + '</div>';
    }).join('') || '<div class="empty">没有匹配的品种<br>在上面输入 6 位代码回车就能加</div>';

    $$('.wl-row', list).forEach(function (row) {
      row.addEventListener('click', function () {
        selectSymbol(row.dataset.code);
      });
    });
  }

  async function addWatch(text) {
    const code = (text || '').trim();
    if (!code) { toast('输入代码再加，比如 600000'); return; }
    try {
      const res = await fetch('/api/watchlist/add?code=' + encodeURIComponent(code));
      const data = await res.json();
      if (!data.ok) { toast(data.error || '加不进去'); return; }
      const push = data.push || {};
      if (!push.skipped && !push.ok) syncState(push);   // 同花顺没加上才亮提示
      else setSyncState('');
      $('#watchSearch').value = '';
      await loadWatchlist();
      await refreshQuotes();
    } catch (err) {
      setSyncState('添加失败');
    }
  }

  async function removeWatch(code, alsoThs) {
    const index = watchItems.findIndex(function (i) { return i.code === code; });
    const row = index >= 0 ? watchItems[index] : null;
    try {
      // 先只删本地；同花顺那边等撤销窗口结束再一次性同步
      const res = await fetch('/api/watchlist/remove?code=' + encodeURIComponent(code));
      const data = await res.json();
      if (!data.ok) { syncState(data); return; }
      setSyncState('');
      undoStack.push({ code: code, name: row ? row.name : '', index: index });
      await loadWatchlist();
      startUndoWindow();
      setWatchOpen(true);          // 删完把自选抽屉弹出来，方便看结果/撤销
    } catch (err) { setSyncState('删除失败'); }
  }

  /* ---------------- 撤销删除（30 秒，连续删以最后一次为准） ---------------- */

  let undoStack = [];
  let undoTimer = null;
  let undoLeft = 0;
  const UNDO_SECONDS = 30;

  function renderUndo() {
    const chip = $('#undoChip');
    const text = $('#undoText');
    if (!chip) return;
    if (!undoStack.length) { chip.hidden = true; return; }
    chip.hidden = false;
    const n = undoStack.length;
    const last = undoStack[n - 1];
    chip.title = n > 1
      ? '点一下把刚才删掉的 ' + n + ' 只都加回来（同花顺一起）'
      : '点一下把「' + (last.name || last.code) + '」加回来（同花顺一起）';
    if (text) text.textContent = '撤销' + (n > 1 ? ' ' + n : '') + ' ' + undoLeft + 's';
  }

  function startUndoWindow() {
    undoLeft = UNDO_SECONDS;
    renderUndo();
    if (undoTimer) clearInterval(undoTimer);
    undoTimer = setInterval(function () {
      undoLeft -= 1;
      if (undoLeft <= 0) { closeUndoWindow(); return; }
      renderUndo();
    }, 1000);
  }

  /* 撤销窗口结束：这时候才把删除同步到同花顺（一次批量，不是每删一只发一次） */
  async function closeUndoWindow() {
    if (undoTimer) { clearInterval(undoTimer); undoTimer = null; }
    const batch = undoStack.slice();
    undoStack = [];
    renderUndo();
    if (!batch.length) return;
    const codes = batch.map(function (i) { return i.code; }).join(',');
    try {
      const res = await fetch('/api/watchlist/remove-remote?codes=' + encodeURIComponent(codes));
      const data = await res.json();
      if (data.failed && data.failed.length) setSyncState('同花顺没删掉');
    } catch (err) { setSyncState('同花顺没删掉'); }
  }

  async function doUndo() {
    const batch = undoStack.slice();
    undoStack = [];
    if (undoTimer) { clearInterval(undoTimer); undoTimer = null; }
    renderUndo();
    for (let k = batch.length - 1; k >= 0; k--) {   // 倒着加回，位置才准
      const item = batch[k];
      try {
        const res = await fetch('/api/watchlist/restore?code=' + encodeURIComponent(item.code)
          + '&name=' + encodeURIComponent(item.name || '')
          + '&index=' + (item.index == null ? -1 : item.index));
        const data = await res.json();
        if (!data.ok) setSyncState('撤销失败');
      } catch (err) { setSyncState('撤销失败'); }
    }
    await loadWatchlist();
    await refreshQuotes();
  }

  /* ---------------- 交易时段 / 开盘倒计时 ---------------- */

  function pad2(n) { return (n < 10 ? '0' : '') + n; }

  function marketState(now) {
    const day = now.getDay();
    const weekday = day >= 1 && day <= 5;
    const mins = now.getHours() * 60 + now.getMinutes();
    const inMorning = mins >= 9 * 60 + 30 && mins < 11 * 60 + 30;
    const inAfternoon = mins >= 13 * 60 && mins < 15 * 60;
    const open = weekday && (inMorning || inAfternoon);

    if (open) return { open: true, label: '交易中' };

    // 找下一个开盘时间点
    let target = new Date(now.getTime());
    target.setSeconds(0, 0);
    target.setHours(9, 30, 0, 0);
    const candidates = [];
    for (let d = 0; d < 8; d++) {
      const base = new Date(now.getTime());
      base.setDate(base.getDate() + d);
      base.setHours(9, 30, 0, 0);
      if (base.getDay() >= 1 && base.getDay() <= 5 && base > now) candidates.push(base);
      const pm = new Date(now.getTime());
      pm.setDate(pm.getDate() + d);
      pm.setHours(13, 0, 0, 0);
      if (pm.getDay() >= 1 && pm.getDay() <= 5 && pm > now && mins < 13 * 60) candidates.push(pm);
      if (candidates.length) break;
    }
    target = candidates.sort(function (a, b) { return a - b; })[0] || target;
    const left = Math.max(0, Math.floor((target - now) / 1000));
    const hh = Math.floor(left / 3600);
    const mm = Math.floor((left % 3600) / 60);
    const ss = left % 60;
    const tail = (hh ? hh + ':' : '') + pad2(mm) + ':' + pad2(ss);
    return {
      open: false,
      label: '已收盘 · 距开盘 ' + tail,
      beforeOpen: mins < 9 * 60 + 30,
    };
  }

  function tickClock() {
    const el = $('#marketClock');
    const now = new Date();
    const st = marketState(now);
    if (el) {
      const p2 = function (n) { return (n < 10 ? '0' : '') + n; };
      const week = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'][now.getDay()];
      const dateStr = now.getFullYear() + '-' + p2(now.getMonth() + 1) + '-' + p2(now.getDate());
      // 具体几点几分数据源那边已经有，这里只说日期、星期和开没开盘
      const state = st.open ? '交易中' : (st.beforeOpen ? '未开盘' : '已收盘');
      el.textContent = dateStr + ' ' + week + ' · ' + state;
      el.classList.toggle('closed', !st.open);
      el.title = st.open ? '正在交易' : '非交易时段，红色表示已收盘';
    }
    if (Chart.setMarketClosed) Chart.setMarketClosed(!st.open);
  }

  /* ---------------- 底栏指数条（同花顺全指 / 沪指 / 深指 / 科创综指 / 纳指） ---------------- */
  async function refreshIndices() {
    const bar = $('#indexBar');
    if (!bar) return;
    try {
      const res = await fetch('/api/indices');
      const data = await res.json();
      if (!data.ok) return;
      renderIndices(data.items || []);
    } catch (err) { /* 取不到就保持上一次的数字 */ }
  }

  function renderIndices(items) {
    const bar = $('#indexBar');
    if (!bar) return;
    // 只建一次骨架，之后只改数字（不然鼠标停上去会被重建冲掉）
    if (bar.children.length !== items.length) {
      bar.innerHTML = items.map(function (it) {
        return '<span class="idx-item" data-key="' + it.key + '">'
          + '<span class="idx-name"></span><b>--</b><em>--</em></span>';
      }).join('');
    }
    items.forEach(function (it, i) {
      const row = bar.children[i];
      if (!row) return;
      row.dataset.key = it.key;
      const has = it.price !== null && it.price !== undefined && isFinite(it.price);
      const pct = it.changePct === null || it.changePct === undefined ? 0 : Number(it.changePct);
      row.querySelector('.idx-name').textContent = it.name;
      row.querySelector('b').textContent = has ? fmtPrice(it.price) : '--';
      row.querySelector('em').textContent = has ? fmtPct(pct) : '--';
      row.classList.remove('up', 'down', 'flat');
      row.classList.add(has && pct > 0 ? 'up' : has && pct < 0 ? 'down' : 'flat');
    });
  }

  /* -------- 指数分时：鼠标停上去浮缩略图，点一下看今日分时 -------- */
  const idxCache = {};
  let idxTipTimer = null;

  async function fetchIntraday(key, maxAge) {
    const hit = idxCache[key];
    if (hit && Date.now() - hit.at < (maxAge || 15000)) return hit.data;
    const res = await fetch('/api/intraday?key=' + encodeURIComponent(key));
    const data = await res.json();
    if (!data.ok) throw new Error(data.error || '取不到分时');
    idxCache[key] = { at: Date.now(), data: data };
    return data;
  }

  function idxClass(data) {
    const pct = (data && data.changePct) || 0;
    return pct > 0 ? 'up' : pct < 0 ? 'down' : 'flat';
  }

  /* 涨跌停幅度：ST 5%，创业板/科创板 20%，北交所 30%，其余 10% */
  function limitPct(code, name) {
    const c = String(code || '');
    const n = String(name || '');
    if (/ST/i.test(n)) return 0.05;
    if (/^(300|301|688|689)/.test(c)) return 0.20;
    if (/^(43|83|87|92)/.test(c)) return 0.30;
    return 0.10;
  }

  /* 分时横轴固定是整天：09:30-11:30 加 13:00-15:00，一共 240 分钟。
     把 "HH:MM" 换成 0-240 的分钟数，午餐那一小时不算。 */
  const SESSION_MIN = 240;
  function minuteOffsetOf(t) {
    const m = /^(\d{1,2}):(\d{2})/.exec(String(t || ''));
    if (!m) return 0;
    const mins = +m[1] * 60 + +m[2];
    if (mins >= 13 * 60) return 120 + Math.max(0, Math.min(120, mins - 13 * 60));
    return Math.max(0, Math.min(120, mins - (9 * 60 + 30)));
  }

  /* 画分时：big=true 是主图那张（带左右刻度、十字光标），false 是浮窗里的缩略图 */
  function drawMinute(canvas, data, big, hover) {
    const dpr = window.devicePixelRatio || 1;
    const box = canvas.getBoundingClientRect();
    const w = Math.max(60, Math.round(box.width || canvas.clientWidth || (big ? 740 : 190)));
    const h = Math.max(40, Math.round(box.height || canvas.clientHeight || (big ? 330 : 58)));
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    const bars = (data && data.bars) || [];
    const prev = (data && data.prevClose) || (bars.length ? bars[0].c : 0);
    if (!bars.length || !prev) {
      ctx.fillStyle = '#78828f';
      ctx.font = '11px "Microsoft YaHei UI", sans-serif';
      ctx.textAlign = 'left';
      ctx.fillText('没有分时数据', 8, Math.round(h / 2));
      return;
    }

    // 主图：左边是涨跌幅刻度，右边是价格刻度
    const padL = big ? 54 : 2;
    const padR = big ? 58 : 2;
    const padT = big ? 12 : 4;
    const padB = big ? 20 : 4;
    const closes = bars.map(function (b) { return b.c; });
    const plotW = w - padL - padR;
    const plotH = h - padT - padB;

    // 主图的上下界以昨收为中心对称，左右两把尺子才对得上
    let top, bot;
    if (big) {
      const maxUp = Math.max.apply(null, closes) - prev;
      const maxDn = prev - Math.min.apply(null, closes);
      let span = Math.max(maxUp, maxDn, Math.abs(prev) * 0.002);
      if (Chart.state.settings.limit) {
        span = Math.max(span, prev * limitPct(Chart.state.code, Chart.state.name));
      }
      span = span * 1.08;
      top = prev + span;
      bot = prev - span;
    } else {
      const hi = Math.max(prev, Math.max.apply(null, closes));
      const lo = Math.min(prev, Math.min.apply(null, closes));
      const span = Math.max(hi - lo, Math.abs(prev) * 0.001, 0.01);
      top = hi + span * 0.08;
      bot = lo - span * 0.08;
    }

    const xOf = function (i) {
      const off = minuteOffsetOf(bars[i] && bars[i].t);
      return padL + plotW * Math.min(SESSION_MIN, Math.max(0, off)) / SESSION_MIN;
    };
    const yOf = function (v) { return padT + plotH * (1 - (v - bot) / (top - bot)); };
    const yPrev = yOf(prev);

    // 网格线（比之前亮一些，看得清）
    ctx.strokeStyle = big ? 'rgba(150,172,200,.17)' : 'rgba(255,255,255,.06)';
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (let g = 0; g <= 4; g++) {
      const gy = Math.round(padT + plotH * g / 4) + 0.5;
      ctx.moveTo(padL, gy);
      ctx.lineTo(w - padR, gy);
    }
    if (big && plotW > 240) {
      [60, 120, 180].forEach(function (off) {
        const gx = Math.round(padL + plotW * off / SESSION_MIN) + 0.5;
        ctx.moveTo(gx, padT);
        ctx.lineTo(gx, h - padB);
      });
    }
    ctx.stroke();

    // 昨收（也就是 0%）那条线：白色虚线
    ctx.save();
    ctx.setLineDash([4, 4]);
    ctx.strokeStyle = 'rgba(225,233,245,.6)';
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(padL, Math.round(yPrev) + 0.5);
    ctx.lineTo(w - padR, Math.round(yPrev) + 0.5);
    ctx.stroke();
    ctx.restore();

    // 缩略图才画底下那片淡淡的面积；主图不要阴影，也不画涨跌停线，直接把区间撑到涨跌停
    if (!big) {
      const rise = closes[closes.length - 1] >= prev;
      const grad = ctx.createLinearGradient(0, padT, 0, h - padB);
      grad.addColorStop(0, rise ? 'rgba(246,70,93,.30)' : 'rgba(14,203,129,.30)');
      grad.addColorStop(1, rise ? 'rgba(246,70,93,0)' : 'rgba(14,203,129,0)');
      ctx.beginPath();
      ctx.moveTo(xOf(0), yPrev);
      bars.forEach(function (b, i) { ctx.lineTo(xOf(i), yOf(b.c)); });
      ctx.lineTo(xOf(bars.length - 1), yPrev);
      ctx.closePath();
      ctx.fillStyle = grad;
      ctx.fill();
    }

    // 折线：0% 以上红、0% 以下绿（用 0 那条线分两次裁剪着画，交界处不会发暗）
    const path = new Path2D();
    bars.forEach(function (b, i) {
      const x = xOf(i), y = yOf(b.c);
      if (i === 0) path.moveTo(x, y); else path.lineTo(x, y);
    });
    const lw = big ? 1.5 : 1.2;
    ctx.save();
    ctx.beginPath();
    ctx.rect(padL - 2, padT - 2, plotW + 4, Math.max(0, yPrev - padT + 2));
    ctx.clip();
    ctx.strokeStyle = '#f6465d';
    ctx.lineWidth = lw;
    ctx.stroke(path);
    ctx.restore();
    ctx.save();
    ctx.beginPath();
    ctx.rect(padL - 2, yPrev, plotW + 4, Math.max(0, h - padB - yPrev + 2));
    ctx.clip();
    ctx.strokeStyle = '#0ecb81';
    ctx.lineWidth = lw;
    ctx.stroke(path);
    ctx.restore();

    // 均价线（用 收盘价×成交量 近似算 VWAP）
    const hasVol = bars.some(function (b) { return (b.v || 0) > 0; });
    if (hasVol) {
      let sumCV = 0, sumV = 0;
      const avgPts = bars.map(function (b) {
        const v = b.v || 0;
        sumCV += b.c * v;
        sumV += v;
        return sumV > 0 ? sumCV / sumV : b.c;
      });
      ctx.beginPath();
      avgPts.forEach(function (v, i) {
        const x = xOf(i), y = yOf(v);
        if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      });
      ctx.strokeStyle = '#e8b339';
      ctx.lineWidth = big ? 1.1 : 1;
      ctx.stroke();
    }

    // 现价线（最后一笔）
    if (big) {
      const yNow = yOf(closes[closes.length - 1]);
      ctx.save();
      ctx.setLineDash([2, 3]);
      ctx.strokeStyle = 'rgba(200,210,225,.55)';
      ctx.beginPath();
      ctx.moveTo(padL, yNow);
      ctx.lineTo(w - padR, yNow);
      ctx.stroke();
      ctx.restore();
    }

    if (!big) return;

    // 左右两把尺子：同一条横线，右边是价格，左边是对应的涨跌幅
    ctx.font = '11px "Microsoft YaHei UI", sans-serif';
    for (let g = 0; g <= 4; g++) {
      const p = top + (bot - top) * g / 4;
      const gy = Math.max(8, Math.min(h - 8, yOf(p)));
      const pct = (p - prev) / prev * 100;
      const zero = Math.abs(pct) < 0.0005;
      const col = zero ? '#ffffff' : (pct > 0 ? '#f6465d' : '#0ecb81');
      ctx.textAlign = 'left';
      ctx.textBaseline = 'middle';
      ctx.fillStyle = (g === 0 || g === 4) ? '#7d8899' : '#a3aebd';
      ctx.fillText(fmtPrice(p), w - padR + 6, gy);
      ctx.textAlign = 'right';
      ctx.fillStyle = col;
      ctx.fillText((pct > 0 ? '+' : '') + pct.toFixed(2) + '%', padL - 6, gy);
    }

    // 底部时间：固定标 09:30 / 10:30 / 11:30-13:00 / 14:00 / 15:00
    ctx.textAlign = 'left';
    ctx.textBaseline = 'alphabetic';
    ctx.fillStyle = '#78828f';
    const marks = [[0, '09:30'], [60, '10:30'], [120, '11:30'], [180, '14:00'], [240, '15:00']];
    marks.forEach(function (mk) {
      const text = mk[1];
      const tw = ctx.measureText(text).width;
      let tx = padL + plotW * mk[0] / SESSION_MIN - tw / 2;
      if (mk[0] === 0) tx = padL;
      if (mk[0] === SESSION_MIN) tx = padL + plotW - tw;
      ctx.fillText(text, tx, h - 5);
    });

    // 十字光标
    if (hover !== undefined && hover >= 0 && hover < bars.length) {
      const x = xOf(hover), y = yOf(bars[hover].c);
      const dotColor = bars[hover].c >= prev ? '#f6465d' : '#0ecb81';
      ctx.save();
      ctx.strokeStyle = 'rgba(200,210,225,.45)';
      ctx.setLineDash([3, 3]);
      ctx.beginPath();
      ctx.moveTo(x, padT);
      ctx.lineTo(x, h - padB);
      ctx.moveTo(padL, y);
      ctx.lineTo(w - padR, y);
      ctx.stroke();
      ctx.restore();

      // 右边的价格标签 + 底下的时间标签
      ctx.font = '11px "Microsoft YaHei UI", sans-serif';
      ctx.textAlign = 'left';
      ctx.textBaseline = 'middle';
      ctx.fillStyle = '#232c38';
      ctx.fillRect(w - padR + 2, Math.max(padT, Math.min(h - padB, y)) - 8, padR - 4, 16);
      ctx.fillStyle = '#e6ebf2';
      ctx.fillText(fmtPrice(bars[hover].c), w - padR + 6, Math.max(padT, Math.min(h - padB, y)));
      ctx.textAlign = 'center';
      ctx.textBaseline = 'alphabetic';
      const ttag = bars[hover].t;
      const ttw = ctx.measureText(ttag).width + 10;
      const ttx = Math.min(Math.max(x - ttw / 2, padL), w - padR - ttw);
      ctx.fillStyle = '#232c38';
      ctx.fillRect(ttx, h - padB + 2, ttw, 15);
      ctx.fillStyle = '#c9d1d9';
      ctx.fillText(ttag, ttx + ttw / 2, h - padB + 13);

      ctx.beginPath();
      ctx.arc(x, y, 3, 0, Math.PI * 2);
      ctx.fillStyle = dotColor;
      ctx.fill();

      const pct = (bars[hover].c - prev) / prev * 100;
      const tag = bars[hover].t + '  ' + fmtPrice(bars[hover].c) + '  ' + fmtPct(pct);
      ctx.font = '11px "Microsoft YaHei UI", sans-serif';
      ctx.textAlign = 'left';
      ctx.textBaseline = 'middle';
      const tw2 = ctx.measureText(tag).width + 12;
      const tx = Math.min(Math.max(padL, x - tw2 / 2), w - padR - tw2);
      ctx.fillStyle = 'rgba(22,28,37,.92)';
      ctx.fillRect(tx, padT, tw2, 18);
      ctx.fillStyle = pct >= 0 ? '#f6465d' : '#0ecb81';
      ctx.fillText(tag, tx + 6, padT + 9);
    }
  }

  function hideIdxTip() {
    const tip = $('#idxTip');
    if (tip) tip.hidden = true;
  }

  function placeIdxTip(row) {
    const tip = $('#idxTip');
    if (!tip || !row) return;
    const rect = row.getBoundingClientRect();
    const width = tip.offsetWidth || 212;
    const left = Math.max(8, Math.min(rect.left + rect.width / 2 - width / 2, window.innerWidth - width - 8));
    tip.style.left = Math.round(left) + 'px';
    tip.style.top = Math.round(Math.max(8, rect.top - tip.offsetHeight - 8)) + 'px';
  }

  async function showIdxTip(row) {
    const key = row.dataset.key;
    const tip = $('#idxTip');
    const canvas = $('#idxTipCanvas');
    if (!key || !tip || !canvas) return;
    $('#idxTipName').textContent = row.querySelector('.idx-name').textContent;
    $('#idxTipPrice').textContent = '…';
    $('#idxTipPct').textContent = '';
    tip.classList.remove('up', 'down', 'flat');
    tip.hidden = false;
    placeIdxTip(row);
    fillIdxBreadth(key, row);
    try {
      const data = await fetchIntraday(key, 15000);
      if (tip.hidden) return;
      $('#idxTipPrice').textContent = fmtPrice(data.price);
      $('#idxTipPct').textContent = fmtPct(data.changePct || 0);
      tip.classList.add(idxClass(data));
      drawMinute(canvas, data, false);
      placeIdxTip(row);
    } catch (err) {
      if (tip.hidden) return;
      $('#idxTipPrice').textContent = '--';
      $('#idxTipPct').textContent = '取不到';
    }
  }

  /* -------- 指数悬停时的涨跌家数柱状图 -------- */
  let breadthCache = null;

  async function fetchBreadth() {
    if (breadthCache && Date.now() - breadthCache.at < 15000) return breadthCache.data;
    const res = await fetch('/api/breadth');
    const data = await res.json();
    breadthCache = { at: Date.now(), data: data };
    return data;
  }

  function drawBreadthBars(canvas, item) {
    const w = 226, h = 44;
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    if (!item) return;
    // 全指给的是整条涨跌分布（-11%..+11%），其余三个只有 涨/平/跌 三根
    const series = (item.dist && item.dist.length)
      ? item.dist.map(function (d) {
        return { n: d.n, c: d.p > 0 ? '#f6465d' : (d.p < 0 ? '#0ecb81' : '#6b7785') };
      })
      : [
        { n: item.up, c: '#f6465d' },
        { n: item.flat, c: '#6b7785' },
        { n: item.down, c: '#0ecb81' },
      ];
    const max = Math.max.apply(null, series.map(function (s) { return s.n; })) || 1;
    const gap = series.length > 6 ? 1 : 8;
    const bw = Math.max(1, (w - gap * (series.length - 1)) / series.length);
    series.forEach(function (s, i) {
      const bh = Math.max(1, Math.round((s.n / max) * (h - 3)));
      ctx.fillStyle = s.c;
      ctx.fillRect(i * (bw + gap), h - bh, bw, bh);
    });
  }

  async function fillIdxBreadth(key, row) {
    const box = $('#idxTipBreadth');
    const canvas = $('#idxTipBars');
    const upEl = $('#idxTipUp');
    const flatEl = $('#idxTipFlat');
    const downEl = $('#idxTipDown');
    if (!box || !canvas) return;
    if (key === 'us') {                       // 纳指不看涨跌家数
      box.hidden = true;
      canvas.hidden = true;
      return;
    }
    box.hidden = false;
    canvas.hidden = false;
    upEl.textContent = '涨 --';
    flatEl.textContent = '平 --';
    downEl.textContent = '跌 --';
    drawBreadthBars(canvas, null);
    try {
      const data = await fetchBreadth();
      const item = (data.items || {})[key];
      if (!item) return;
      upEl.textContent = '涨 ' + item.up;
      flatEl.textContent = '平 ' + item.flat;
      downEl.textContent = '跌 ' + item.down;
      drawBreadthBars(canvas, item);
      if (row) placeIdxTip(row);
    } catch (err) { /* 取不到就留空 */ }
  }

  async function openIdx(key, name) {
    hideIdxTip();
    const overlay = $('#idxOverlay');
    const canvas = $('#idxCanvas');
    const quote = $('#idxQuote');
    if (!overlay || !canvas || !quote) return;
    $('#idxTitle').textContent = (name || '指数') + ' · 今日分时';
    quote.innerHTML = '<span>正在取数据…</span>';
    overlay.hidden = false;
    canvas._data = null;
    canvas._hover = -1;
    requestAnimationFrame(function () { drawMinute(canvas, { bars: [] }, true, -1); });
    try {
      const data = await fetchIntraday(key, 5000);
      const cls = idxClass(data);
      $('#idxTitle').textContent = data.name + ' · 今日分时';
      quote.innerHTML = '<b class="' + cls + '">' + fmtPrice(data.price) + '</b>'
        + '<span class="' + cls + '">' + fmtPct(data.changePct || 0) + '</span>'
        + '<span>昨收 ' + (data.prevClose ? fmtPrice(data.prevClose) : '--') + '</span>'
        + '<span>今天 ' + (data.count || 0) + ' 个点</span>';
      canvas._data = data;
      requestAnimationFrame(function () { drawMinute(canvas, data, true, -1); });
    } catch (err) {
      quote.innerHTML = '<span>分时取不到，过一会儿再点一次试试</span>';
    }
  }

  /* ---------------- 搜索（代码 / 名称 / 拼音） ---------------- */

  let searchTimer = null;
  let searchItems = [];
  let searchIdx = -1;

  function hideSearchDrop() {
    const el = $('#searchDrop');
    if (el) { el.hidden = true; el.innerHTML = ''; }
    searchItems = [];
    searchIdx = -1;
  }

  function renderSearchDrop(items, word) {
    const el = $('#searchDrop');
    if (!el) return;
    searchItems = items;
    searchIdx = items.length ? 0 : -1;
    if (!items.length) {
      el.innerHTML = '<div class="sd-empty">没找到「' + word + '」</div>';
      el.hidden = false;
      return;
    }
    el.innerHTML = items.map(function (it, i) {
      const on = watchItems.some(function (w) { return w.code === it.code; });
      return '<div class="sd-item' + (i === 0 ? ' active' : '') + '" data-i="' + i + '">'
        + '<span class="nm">' + it.name + '</span>'
        + (on ? '<span class="tag-on">★</span>' : '')
        + '<span class="cd">' + it.code + '</span></div>';
    }).join('');
    el.hidden = false;
    $$('.sd-item', el).forEach(function (row) {
      row.addEventListener('mousedown', function (ev) {
        ev.preventDefault();                       // 别让输入框先失焦
        pickSearch(parseInt(row.dataset.i, 10));
      });
    });
  }

  function pickSearch(i) {
    const it = searchItems[i];
    if (!it) return;
    hideSearchDrop();
    const input = $('#watchSearch');
    if (input) input.value = '';
    selectSymbol(it.code, it.name);
  }

  function highlightSearch(step) {
    const el = $('#searchDrop');
    if (!el || el.hidden || !searchItems.length) return;
    searchIdx = (searchIdx + step + searchItems.length) % searchItems.length;
    $$('.sd-item', el).forEach(function (row, i) {
      row.classList.toggle('active', i === searchIdx);
    });
  }

  async function doSearch(word) {
    try {
      const res = await fetch('/api/search?q=' + encodeURIComponent(word));
      const data = await res.json();
      const input = $('#watchSearch');
      if (!input || input.value.trim() !== word) return;   // 输入已经变了，丢掉旧结果
      renderSearchDrop(data.items || [], word);
    } catch (err) { hideSearchDrop(); }
  }

  /* ---------------- 退出确认 ---------------- */

  let quitOpen = false;

  function showQuit() {
    const el = $('#quitOverlay');
    if (!el) return;
    hideThsLogin();
    el.hidden = false;
    quitOpen = true;
  }

  function hideQuit() {
    const el = $('#quitOverlay');
    if (el) el.hidden = true;
    quitOpen = false;
  }

  async function doQuit() {
    hideQuit();
    try {
      await fetch('/api/quit');
    } catch (err) { /* 服务已经关了，正常 */ }
  }

  /* ---------------- 同花顺状态提示（就放在原来「同步同花顺」的位置） ---------------- */

  let syncHint = null;      // {text, needLogin}

  function setSyncState(text, needLogin) {
    syncHint = text ? { text: text, needLogin: !!needLogin } : null;
    const el = $('#syncState');
    if (!el) return;
    if (!text) { el.hidden = true; return; }
    el.hidden = false;
    el.textContent = text;
    el.classList.toggle('danger', true);
    el.title = needLogin ? '点这里登录同花顺' : '同花顺同步出问题了';
  }

  function syncState(data) {
    if (!data) { setSyncState(''); return; }
    if (data.needLogin) { setSyncState('登录过期', true); return; }
    setSyncState(String(data.error || '同步失败').slice(0, 14));
  }

  async function syncThs(opts) {
    const afterLogin = !!(opts && opts.afterLogin);
    try {
      const res = await fetch('/api/watchlist/sync');
      const data = await res.json();
      if (data.needLogin) {
        syncState(data);
        if (afterLogin) toast('登录了，但还是取不到自选');
        return;
      }
      if (!data.ok) { syncState(data); return; }
      setSyncState('');
      await loadWatchlist();
      await refreshQuotes();
    } catch (err) {
      setSyncState('同步失败');
    }
  }

  /* ---------------- 同花顺登录弹窗 ---------------- */

  let thsTimer = null;

  function hideThsLogin() {
    const el = $('#thsLoginOverlay');
    if (el) el.hidden = true;
    if (thsTimer) { clearInterval(thsTimer); thsTimer = null; }
  }

  function thsMsg(text) {
    const el = $('#thsLoginMsg');
    if (el) el.textContent = text;
  }

  async function openThsLogin() {
    const el = $('#thsLoginOverlay');
    if (el) el.hidden = false;
    thsMsg('同花顺登录已过期，正在打开登录窗口…');
    try {
      const res = await fetch('/api/ths/login');
      const d = await res.json();
      if (d.state === 'ok') { thsMsg('登录还有效，正在同步…'); await syncThs({ afterLogin: true }); return; }
      if (d.state === 'error') thsMsg(d.message || '登录窗口没打开');
    } catch (err) { }
    if (thsTimer) clearInterval(thsTimer);
    thsTimer = setInterval(pollThs, 2000);
    pollThs();
  }

  async function pollThs() {
    try {
      const res = await fetch('/api/ths/status');
      const d = await res.json();
      if (d.state === 'waiting') {
        thsMsg('请在弹出的同花顺窗口里登录（登录完这里会自动同步）');
      } else if (d.state === 'ok') {
        thsMsg('登录成功，正在同步…');
        if (thsTimer) { clearInterval(thsTimer); thsTimer = null; }
        await syncThs({ afterLogin: true });
      } else if (d.state === 'error' || d.state === 'timeout') {
        thsMsg(d.message || '登录没成功，可以点下面的「重新打开登录窗口」');
        if (thsTimer) { clearInterval(thsTimer); thsTimer = null; }
      }
    } catch (err) { /* 忽略 */ }
  }

  /* 每 1 秒拉一次行情，顺带把数据源状态写到状态栏 */
  let refreshing = false;
  let lastSources = [];
  async function refreshQuotes() {
    if (refreshing) return;
    refreshing = true;
    try {
      const codes = watchItems.map(function (s) { return s.code; });
      if (!codes.length) return;
      const res = await apiQuotes(codes);
      live = res.quotes || {};
      lastSources = res.sources || [];
      updateSourceState(res);
      renderWatchList($('#watchSearch').value);
    } catch (err) {
      const state = $('#dataState');
      if (state) state.textContent = '行情取不到';
    } finally {
      refreshing = false;
    }
  }
  /* 数据源浮层：鼠标放到状态栏那一块时显示 */
  function showSourcePop() {
    const pop = $('#srcPop');
    if (!pop) return;
    const rows = (lastSources || []).map(function (s) {
      const ok = s.state === 'ok';
      const skip = s.state === 'skip';
      const cls = ok ? 'ok' : skip ? 'skip' : 'fail';
      const label = ok ? '正常' : skip ? '不参与' : '失败';
      const extra = ok ? ' · ' + s.ms + 'ms · ' + s.count + ' 只' : '';
      return '<div class="row"><span>' + s.label + '</span>'
        + '<span class="' + cls + '">' + label + extra + '</span></div>';
    }).join('') || '<div class="row"><span>还没取到</span><span class="skip">—</span></div>';

    pop.innerHTML = '<div class="head">行情来源（通达信优先）</div>' + rows
      + '<div class="row"><span>刷新</span><span>每 1 秒</span></div>'
      + '<div class="row"><span>K线</span><span>通达信客户端 → 服务器协议</span></div>';
    pop.hidden = false;
    const rect = $('#srcZone').getBoundingClientRect();
    pop.style.left = Math.round(Math.min(rect.left, window.innerWidth - pop.offsetWidth - 12)) + 'px';
    pop.style.top = Math.round(rect.top - pop.offsetHeight - 8) + 'px';
  }

  function hideSourcePop() {
    const pop = $('#srcPop');
    if (pop) pop.hidden = true;
  }

  /* ---------------- 交易账户 ---------------- */
  function fmtMoney(v) {
    if (v === null || v === undefined || isNaN(v)) return '--';
    return Number(v).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  async function refreshTrade() {
    try {
      const res = await fetch('/api/trade/status');
      applyTrade(await res.json());
    } catch (err) { /* 后端没起来就不显示 */ }
  }

  function applyTrade(s) {
    const btn = $('#btnTrade');
    const box = $('#acctBox');
    if (!btn || !box) return;

    if (s.loggedIn) {
      btn.hidden = true;
      box.hidden = false;
      $('#acctAcc').textContent = s.brokerAccount || s.account || '';
      $('#acctCash').textContent = fmtMoney(s.cash);
      $('#acctMv').textContent = fmtMoney(s.marketValue);
      $('#acctPos').textContent = (s.positionPct || 0).toFixed(0) + '%';
      box.title = '资金账户 ' + (s.account || '--')
        + ' · 冻结 ' + fmtMoney(s.frozen)
        + ' · 总资产 ' + fmtMoney(s.total)
        + (s.locked ? ' · 已锁屏' : '');
    } else {
      btn.hidden = false;
      box.hidden = true;
      if (s.running) {
        btn.textContent = '等待登录';
        btn.classList.add('waiting');
      } else {
        btn.textContent = '未登录';
        btn.classList.remove('waiting');
      }
    }
  }

  async function doTradeLogin() {
    const btn = $('#btnTrade');
    if (btn) { btn.textContent = '打开中…'; btn.classList.add('waiting'); }
    try {
      const res = await fetch('/api/trade/launch');
      const data = await res.json();
      toast(data.reason || '已请求启动双子星');
    } catch (e) {
      toast('启动失败：' + e.message);
    }
    setTimeout(refreshTrade, 800);
  }
  /* 点账户信息：把双子星拉到前台；它没开就先拉起来 */
  async function focusTrade() {
    try {
      const res = await fetch('/api/trade/focus');
      const data = await res.json();
      if (!data.running) {
        await fetch('/api/trade/launch');
        toast('正在打开双子星');
      }
    } catch (e) { /* 忽略 */ }
    setTimeout(refreshTrade, 600);
  }

  function updateSourceState(res) {
    lastSources = res.sources || lastSources;
    const health = res.health || {};
    const names = { tdx: '通达信', tdxapi: '服务器协议', ths: '同花顺' };
    const all = Object.keys(health).filter(function (k) { return health[k] !== 'skip'; });
    const ok = all.filter(function (k) { return health[k] === 'ok'; });
    const bad = all.filter(function (k) { return health[k] === 'fail' && k !== 'tdx'; });
    const conflict = Object.keys(res.quotes || {}).some(function (k) { return res.quotes[k].conflict; });
    const tdxOk = health.tdx === 'ok';

    let text = tdxOk ? '通达信' : '通达信未连上·已切网页源';
    text += ' · 源 ' + ok.length + '/' + all.length + ' · 交叉' + (conflict ? '有异常' : '正常');
    if (bad.length) text += ' · ' + bad.map(function (k) { return names[k] || k; }).join('/') + '失败';
    if (res.at) text += ' · ' + res.at;

    const state = $('#dataState');
    if (state) {
      state.textContent = text;
      state.classList.toggle('warn', !tdxOk);
    }
    const dot = document.querySelector('#srcZone .dot');
    if (dot) {
      dot.classList.toggle('ok', tdxOk);
      dot.classList.toggle('fail', !tdxOk);
      dot.title = tdxOk ? '通达信行情正常' : '通达信没连上，正在用网页源兜底';
    }
  }
  function selectSymbol(code, name) {
    if (code !== activeCode) pushView();          // 换标的之前先把当前界面记下来
    const item = watchItems.find(function (s) { return s.code === code; })
      || { code: code, name: name || (live[code] && live[code].name) || code };
    activeCode = code;
    $('#symbolName').textContent = item.name;
    $('#symbolCode').textContent = code;
    lastView = { code: code, name: item.name };      // 记住最后看的那只
    postStore('view', lastView);
    renderWatchList($('#watchSearch').value);
    Chart.setSymbol(code, item.name);
    hideKlineTip();
    if (minuteMode) refreshMinute();
    refreshDepth();
    updateOhlc(Chart.state.bars[Chart.state.bars.length - 1], null);
    updateStar();
    toast('已切换到 ' + item.name);
    if (overlays.watch && !overlays.watch.hidden) setWatchOpen(false);
  }

  /* 左上角星号：在自选里是金黄，不在是灰色 */
  function updateStar() {
    const btn = $('#btnStar');
    if (!btn) return;
    const on = watchItems.some(function (i) { return i.code === activeCode; });
    btn.classList.toggle('starred', on);
    btn.title = on ? '已在自选里，点一下取消收藏' : '点一下加入自选';
  }

  async function toggleStar() {
    if (!activeCode) return;
    const on = watchItems.some(function (i) { return i.code === activeCode; });
    if (on) {
      removeWatch(activeCode, true);
    } else {
      try {
        const res = await fetch('/api/watchlist/add?code=' + encodeURIComponent(activeCode));
        const data = await res.json();
        if (!data.ok) { setSyncState('加入失败'); return; }
        if (data.push && !data.push.ok) syncState(data.push); else setSyncState('');
        await loadWatchlist();
        await refreshQuotes();
      } catch (err) { setSyncState('加入失败'); }
    }
    updateStar();
  }

  /* ---------------------------------------------------------- 顶部 OHLC */
  function updateOhlc(bar, prev) {
    const el = $('#ohlc');
    if (!bar) { el.innerHTML = ''; return; }
    const ref = prev || Chart.state.bars[Chart.state.bars.length - 2] || bar;
    const diff = bar.c - ref.c;
    const pct = (diff / ref.c) * 100;
    const cls = diff > 0 ? 'chg-up' : diff < 0 ? 'chg-down' : '';
    const arrow = diff > 0 ? '▲' : diff < 0 ? '▼' : '—';
    el.innerHTML =
      '<span>开 <b>' + fmtPrice(bar.o) + '</b></span>'
      + '<span>高 <b>' + fmtPrice(bar.h) + '</b></span>'
      + '<span>低 <b>' + fmtPrice(bar.l) + '</b></span>'
      + '<span>收 <b>' + fmtPrice(bar.c) + '</b></span>'
      + '<span class="' + cls + '">' + arrow + ' ' + (diff > 0 ? '+' : '') + fmtPrice(diff)
      + ' ' + fmtPct(pct) + '</span>';
  }

  /* ---------------------------------------------------------- K线跟随信息窗 */
  function fmtStamp(t) {
    if (!t) return '';
    const d = (t instanceof Date) ? t : new Date(t);
    if (isNaN(d.getTime())) return String(t);
    const p = function (n) { return (n < 10 ? '0' : '') + n; };
    const ymd = d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate());
    const period = Chart.state.period || '日线';
    if (period === '日线' || period === '周线' || period === '月线') return ymd;
    return ymd + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
  }

  function fmtLots(lots) {
    if (!isFinite(lots) || lots <= 0) return '--';
    if (lots >= 10000) return (lots / 10000).toFixed(2) + ' 万手';
    return Math.round(lots).toLocaleString('en-US') + ' 手';
  }

  function hideKlineTip() {
    const tip = $('#klineTip');
    if (tip) tip.hidden = true;
  }

  function placeKlineTip(pos) {
    const tip = $('#klineTip');
    if (!tip || !pos) return;
    const w = tip.offsetWidth || 200;
    const h = tip.offsetHeight || 220;
    let left = pos.x + 18;
    let top = pos.y + 18;
    if (left + w > window.innerWidth - 8) left = pos.x - w - 18;
    if (top + h > window.innerHeight - 8) top = pos.y - h - 18;
    left = Math.max(8, Math.min(left, window.innerWidth - w - 8));
    top = Math.max(8, Math.min(top, window.innerHeight - h - 8));
    tip.style.left = Math.round(left) + 'px';
    tip.style.top = Math.round(top) + 'px';
  }

  function showKlineTip(bar, prev, pos) {
    const tip = $('#klineTip');
    if (!tip || !bar) { hideKlineTip(); return; }
    const q = live[Chart.state.code] || {};
    const base = (prev && prev.c) || q.prevClose || bar.o;
    const diff = bar.c - base;
    const pct = base ? (diff / base) * 100 : 0;
    const cls = diff > 0 ? 'up' : diff < 0 ? 'down' : '';
    const amp = base ? ((bar.h - bar.l) / base) * 100 : 0;
    const posIn = bar.h > bar.l ? ((bar.c - bar.l) / (bar.h - bar.l)) * 100 : 0;
    // 流通股拿不到，用「今天成交量 ÷ 今天换手率」反推，再算这根K线的换手
    const floatShares = (q.volume > 0 && q.turnover > 0) ? q.volume / (q.turnover / 100) : 0;
    const turn = floatShares > 0 ? (bar.v / floatShares) * 100 : null;
    const row2 = function (k, v) {
      return '<div class="kt-row"><span>' + k + '</span><b>' + v + '</b></div>';
    };
    // 指标数值不放这里了：统一画在副图区顶部（chart.js 的 drawMainLegend / drawIndTag）

    tip.innerHTML =
      '<div class="kt-date"><span>' + fmtStamp(bar.t) + '</span><i>北京时间</i></div>'
      + row2('开', fmtPrice(bar.o))
      + row2('高', fmtPrice(bar.h))
      + row2('低', fmtPrice(bar.l))
      + row2('收', fmtPrice(bar.c))
      + '<div class="kt-row ' + cls + '"><span>涨跌</span><b>'
      + (diff > 0 ? '+' : '') + fmtPrice(diff) + ' (' + (pct > 0 ? '+' : '') + pct.toFixed(2) + '%)</b></div>'
      + row2('振幅', amp.toFixed(2) + '%')
      + row2('位置', posIn.toFixed(1) + '%')
      + row2('量', fmtLots(bar.v / 100))
      + row2('换手', turn === null ? '--' : turn.toFixed(2) + '%');
    tip.hidden = false;
    placeKlineTip(pos);
  }

  /* ---------------------------------------------------------- 分时图 + 五档明细 */
  let minuteMode = false;
  let minuteTimer = null;

  function renderDepth(d) {
    const asksEl = $('#depthAsks');
    const bidsEl = $('#depthBids');
    const ticks = $('#depthTicks');
    if (!asksEl || !bidsEl || !ticks) return;
    const q = live[Chart.state.code] || {};
    const prev = d.prevClose || q.prevClose || 0;
    const cls = function (p) { return prev && p ? (p > prev ? 'up' : (p < prev ? 'down' : '')) : ''; };
    const rowHtml = function (tag, price, lots, act) {
      return '<div class="dp-row" data-price="' + (price || '') + '" data-side="' + act + '">'
        + '<span class="k">' + tag + '</span>'
        + '<span class="p ' + cls(price) + '">' + (price ? fmtPrice(price) : '--') + '</span>'
        + '<span class="v">' + (lots ? Math.round(lots) : '--') + '</span></div>';
    };
    // 卖盘：卖五在最上、卖一在最下；双击卖价 = 我按这个价买入
    const asks = (d.asks || []).slice().reverse();
    asksEl.innerHTML = asks.map(function (a, i) {
      return rowHtml('卖' + (5 - i), a.price, a.lots, 'buy');
    }).join('');
    // 买盘：买一在最上；双击买一价 = 我按这个价卖出
    bidsEl.innerHTML = (d.bids || []).map(function (b, i) {
      return rowHtml('买' + (i + 1), b.price, b.lots, 'sell');
    }).join('');

    // 最顶上那一行：名称 现价 涨跌额 涨跌幅
    const price = q.price || (d.bids && d.bids[0] && d.bids[0].price) || 0;
    const diff = (typeof q.change === 'number' && q.change)
      ? q.change
      : (price && prev ? price - prev : 0);
    const pct = (typeof q.changePct === 'number' && q.changePct)
      ? q.changePct
      : (prev ? (diff / prev) * 100 : 0);
    const dd = price >= 100 ? 2 : 3;
    const nameEl = $('#depthName');
    const nowEl = $('#depthNow');
    const chgEl = $('#depthChg');
    if (nameEl) nameEl.textContent = q.name || Chart.state.name || Chart.state.code;
    if (nowEl) {
      nowEl.textContent = price ? fmtPrice(price) : '--';
      nowEl.className = 'dq-price ' + cls(price);
    }
    if (chgEl) {
      chgEl.textContent = (price && (prev || diff))
        ? (diff > 0 ? '+' : '') + diff.toFixed(dd)
          + '  ' + (pct > 0 ? '+' : '') + pct.toFixed(2) + '%'
        : '--';
      chgEl.className = 'dq-chg ' + cls(price);
    }

    $$('#depthAsks .dp-row, #depthBids .dp-row').forEach(function (row) {
      row.addEventListener('dblclick', function () {
        quickOrder(row.dataset.price, row.dataset.side);
      });
    });

    ticks.innerHTML = (d.ticks || []).map(function (t) {
      const side = t.side === 'B' ? 'up' : 'down';
      return '<div class="dp-row"><span class="k">' + t.t + '</span>'
        + '<span class="p ' + side + '">' + fmtPrice(t.price) + '</span>'
        + '<span class="v">' + Math.round(t.lots) + '</span></div>';
    }).join('') || '<div class="dp-row"><span class="p">取不到明细</span></div>';
  }

  /* 双击五档价位 → 填进双子星（不提交，等他自己点确认） */
  async function quickOrder(price, side) {
    const value = Number(price);
    if (!value) return;
    const code = Chart.state.code;
    try {
      const res = await fetch('/api/trade/fill?code=' + encodeURIComponent(code)
        + '&price=' + encodeURIComponent(value) + '&side=' + side);
      const data = await res.json();
      if (!data.ok) return;
      addBsPoint(side === 'buy' ? 'B' : 'S', data.price || value);
    } catch (err) { /* 不显示界面提示 */ }
  }

  async function refreshMinute() {
    if (!minuteMode) return;
    const code = Chart.state.code;
    const canvas = $('#minuteCanvas');
    try {
      const res = await fetch('/api/intraday?key=' + encodeURIComponent(code));
      const data = await res.json();
      if (!data.ok || !minuteMode || Chart.state.code !== code) return;
      canvas._data = data;
      if (canvas._hover === undefined) canvas._hover = -1;
      drawMinute(canvas, data, true, canvas._hover >= 0 ? canvas._hover : -1);
    } catch (err) { /* 保持上一次的图 */ }
  }

  /* 五档 + 成交明细：K线和分时都显示，5 秒刷一次 */
  async function refreshDepth() {
    const code = Chart.state.code;
    try {
      const res = await fetch('/api/depth?code=' + encodeURIComponent(code));
      const data = await res.json();
      if (!data.ok || Chart.state.code !== code) return;
      const quote = (live[code] || {});
      data.prevClose = data.prevClose || quote.prevClose || 0;
      renderDepth(data);
    } catch (err) { /* 忽略 */ }
  }

  function showDepth() {
    const pane = $('#depthPane');
    if (pane) pane.hidden = false;
    const cp = document.querySelector('.chart-pane');
    if (cp) cp.classList.add('with-depth');
    window.dispatchEvent(new Event('resize'));
  }

  function enterMinuteMode() {
    minuteMode = true;
    $('#chart').hidden = true;
    $('#minuteCanvas').hidden = false;
    hideKlineTip();
    refreshMinute();
    if (minuteTimer) clearInterval(minuteTimer);
    minuteTimer = setInterval(refreshMinute, 5000);
  }

  function leaveMinuteMode() {
    if (!minuteMode) return;
    minuteMode = false;
    $('#chart').hidden = false;
    $('#minuteCanvas').hidden = true;
    hideKlineTip();
    if (minuteTimer) { clearInterval(minuteTimer); minuteTimer = null; }
    window.dispatchEvent(new Event('resize'));
  }

  /* ---------------------------------------------------------- 分时跟随信息窗 */
  function showMinuteTip(data, i, pos) {
    const tip = $('#klineTip');
    const bars = (data && data.bars) || [];
    const bar = bars[i];
    if (!tip || !bar) return;
    const prev = data.prevClose || bars[0].c;
    const diff = bar.c - prev;
    const pct = prev ? (diff / prev) * 100 : 0;
    const cls = diff > 0 ? 'up' : diff < 0 ? 'down' : '';
    let sumCV = 0, sumV = 0;
    for (let k = 0; k <= i; k++) {
      const v = bars[k].v || 0;
      sumCV += bars[k].c * v;
      sumV += v;
    }
    const avg = sumV > 0 ? sumCV / sumV : bar.c;
    const row2 = function (k, v) {
      return '<div class="kt-row"><span>' + k + '</span><b>' + v + '</b></div>';
    };
    tip.innerHTML =
      '<div class="kt-date"><span>' + (data.day || '') + ' ' + bar.t + '</span><i>北京时间</i></div>'
      + row2('价', fmtPrice(bar.c))
      + '<div class="kt-row ' + cls + '"><span>涨跌</span><b>' + (diff > 0 ? '+' : '') + fmtPrice(diff)
      + ' (' + (pct > 0 ? '+' : '') + pct.toFixed(2) + '%)</b></div>'
      + row2('均价', fmtPrice(avg))
      + row2('较均价', ((bar.c - avg) / avg * 100).toFixed(2) + '%')
      + row2('量', fmtLots((bar.v || 0) / 100));
    tip.hidden = false;
    placeKlineTip(pos);
  }

  /* ---------------------------------------------------------- 周期 */
  /* 看过的界面记一份，退格键可以往回退 */
  const viewHistory = [];
  let goingBack = false;

  function currentPeriod() {
    const b = $('#periodSeg button.active');
    return b ? b.dataset.period : '1分';
  }

  function pushView() {
    if (goingBack) return;
    const cur = { code: activeCode, period: currentPeriod() };
    const last = viewHistory[viewHistory.length - 1];
    if (last && last.code === cur.code && last.period === cur.period) return;
    viewHistory.push(cur);
    if (viewHistory.length > 80) viewHistory.shift();
  }

  function applyPeriod(name) {
    $$('#periodSeg button').forEach(function (b) {
      b.classList.toggle('active', b.dataset.period === name);
    });
    hideKlineTip();
    if (name === '分时') { enterMinuteMode(); return; }
    leaveMinuteMode();
    Chart.setPeriod(name);
    updateOhlc(Chart.state.bars[Chart.state.bars.length - 1], null);
    updateZoomLabel();
  }

  function goBackView() {
    if (!viewHistory.length) { toast('已经是最前面了，没有更早的界面'); return; }
    const prev = viewHistory.pop();
    const name = (live[prev.code] && live[prev.code].name) || prev.code;
    goingBack = true;
    try {
      if (prev.code !== activeCode) selectSymbol(prev.code);
      if (prev.period !== currentPeriod()) applyPeriod(prev.period);
    } finally {
      goingBack = false;
    }
    toast('退回：' + name + ' · ' + prev.period);
  }

  $$('#periodSeg button[data-period]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      if (goingBack) return;
      pushView();
      applyPeriod(btn.dataset.period);
      toast(btn.dataset.period === '分时' ? '分时图 · 右侧是五档和成交明细' : '周期：' + btn.dataset.period);
    });
  });

  function updateZoomLabel() {
    const el = $('#zoomLabel');
    if (el) el.textContent = Chart.getViewLabel() + '%';    // 缩放显示已删，这里留个空跑
  }

  /* ---------------------------------------------------------- 浮层管理 */
  const overlays = {
    indicator: $('#indicatorOverlay'),
    manager: $('#drawManager'),
    idx: $('#idxOverlay'),
    watch: $('#watchDrawer'),
    menu: $('#mainMenu'),
  };

  // 标的框上的小箭头：抽屉开着的时候箭头朝上、框子高亮
  function syncChip() {
    const chip = $('#symbolChip');
    if (chip && overlays.watch) chip.classList.toggle('open', !overlays.watch.hidden);
  }

  // 左上角品牌：菜单开着的时候字变白（不加框、不加箭头）
  function syncBrand() {
    const brand = $('#brandBtn');
    if (brand && overlays.menu) brand.classList.toggle('open', !overlays.menu.hidden);
  }

  // 主菜单的两层：home = 一级，settings = 二级
  function showMmView(name) {
    const home = $('#mmHome');
    const set = $('#mmSettings');
    if (home) home.hidden = name !== 'home';
    if (set) set.hidden = name !== 'settings';
  }

  function setWatchOpen(open) {
    if (!overlays.watch) return;
    if (open) {
      closeAll('watch');
      overlays.watch.hidden = false;
      renderWatchList($('#watchSearch').value);
    } else {
      overlays.watch.hidden = true;
    }
    syncChip();
  }

  function setMenuOpen(open) {
    if (!overlays.menu) return;
    if (open) {
      closeAll('menu');
      overlays.menu.hidden = false;
      showMmView('home');
    } else {
      overlays.menu.hidden = true;
    }
    syncBrand();
  }

  function closeAll(except) {
    Object.keys(overlays).forEach(function (k) {
      if (k !== except) overlays[k].hidden = true;
    });
    $$('.popmenu').forEach(function (m) { m.hidden = true; });
    if (except !== 'thsLogin') hideThsLogin();
    syncChip();
    syncBrand();
  }

  function toggleOverlay(key) {
    const el = overlays[key];
    const willOpen = el.hidden;
    closeAll(willOpen ? key : null);
    el.hidden = !willOpen;
    syncChip();
    syncBrand();
  }

  /* ---------------------------------------------------------- 指标弹窗 */
  const INDICATORS = [
    { n: 'MA 移动平均', d: 'MA 一段时间内收盘价的算术平均', t: '主图', c: '趋势跟踪' },
    { n: 'EMA 指数移动平均', d: 'EMA 对近期价格赋予更高权重的均线', t: '主图', c: '趋势跟踪' },
    { n: 'BOLL 布林线', d: 'BOLL 上中下三条轨道', t: '主图', c: '经典标准' },
    { n: 'SAR 抛物线转向', d: 'SAR 跟踪趋势并提供止损位', t: '主图', c: '趋势跟踪' },
    { n: 'SuperTrend 超级趋势', d: '基于 ATR 构建的趋势跟踪指标', t: '主图', c: '专业进阶' },
    { n: 'MACD 指数平滑异同', d: '由快慢均线差值衍生的趋势动量指标', t: '副图', c: '动量震荡' },
    { n: 'KDJ 随机指标', d: '比较收盘价与一定时期最高最低价的位置', t: '副图', c: '动量震荡' },
    { n: 'RSI 相对强弱', d: '衡量价格涨跌幅度的动量震荡指标', t: '副图', c: '动量震荡' },
    { n: 'DMI 动向指标', d: '判断市场趋势方向和强度的指标', t: '副图', c: '动量震荡' },
    { n: 'VOL 成交量', d: '每根 K 线的成交数量，与成交量按钮是同一个开关', t: '副图', c: '成交量' },
    { n: 'VWMA 成交量加权均线', d: '以成交量为权重的移动平均', t: '主图', c: '成交量' },
    { n: '筹码分布', d: '每个价位累计成交了多少，横条越长成交越密（画在K线右边）', t: '主图', c: '成交量' },
    { n: 'ATR 真实波幅', d: '衡量波动大小的常用指标', t: '副图', c: '波动率' },
  ];

  const CATS = [
    { key: '全部', n: INDICATORS.length },
    { key: '常用', n: 0 },
    { key: '已启用', n: 0 },
    { key: '新手必备', n: 4 },
    { key: '经典标准', n: 7 },
    { key: '专业进阶', n: 5 },
    { key: '趋势跟踪', n: 5 },
    { key: '动量震荡', n: 6 },
    { key: '成交量', n: 4 },
    { key: '波动率', n: 2 },
    { key: '自定义', n: 0 },
  ];

  let indEnabled = [];
  try { indEnabled = JSON.parse(localStorage.getItem('tg.inds') || '[]') || []; } catch (e) { indEnabled = []; }

  function isOn(name) { return indEnabled.indexOf(name) >= 0; }

  function applyIndicators() {
    const main = [], subs = [];
    let volume = false;
    let profile = false;
    indEnabled.forEach(function (n) {
      if (n.indexOf('VOL') === 0) { volume = true; return; }
      if (n === '筹码分布') { profile = true; return; }   // 它是画在右边的横条，不是一条线
      const def = INDICATORS.find(function (i) { return i.n === n; });
      if (!def) return;
      if (def.t === '主图') main.push(n);
      else subs.push(n);
    });
    Chart.setIndicators(main, subs.slice(0, 2));
    const cb = $('#setVolume');
    if (cb && cb.checked !== volume) { cb.checked = volume; Chart.setSetting('volume', volume); }
    Chart.setSetting('profile', profile);
    try { localStorage.setItem('tg.inds', JSON.stringify(indEnabled)); } catch (e) { }
    postStore('inds', indEnabled);
  }

  function toggleIndicator(name) {
    const def = INDICATORS.find(function (i) { return i.n === name; });
    if (!def) return;
    const at = indEnabled.indexOf(name);
    if (at >= 0) {
      indEnabled.splice(at, 1);
      toast('已关闭：' + name.split(' ')[0]);
    } else {
      if (def.t === '副图') {
        const subCount = indEnabled.filter(function (n) {
          const d = INDICATORS.find(function (i) { return i.n === n; });
          return d && d.t === '副图';
        }).length;
        if (subCount >= 2) { toast('副图最多两个，先关一个再加'); return; }
      }
      indEnabled.push(name);
      toast('已开启：' + name.split(' ')[0]);
    }
    applyIndicators();
    renderIndicator($('#indCats').querySelector('.ind-cat.active').dataset.cat);
  }

  function renderIndicator(cat) {
    const catsEl = $('#indCats');
    const enabledCount = indEnabled.length;
    catsEl.innerHTML = CATS.map(function (c) {
      const n = c.key === '已启用' ? enabledCount : c.n;
      return '<div class="ind-cat' + (c.key === cat ? ' active' : '') + '" data-cat="' + c.key + '">'
        + '<span>' + c.key + '</span><span class="n">' + n + '</span></div>';
    }).join('');

    let items = INDICATORS;
    if (cat === '已启用') items = INDICATORS.filter(function (i) { return isOn(i.n); });
    else if (cat !== '全部') items = INDICATORS.filter(function (i) { return i.c === cat || (cat === '常用' && isOn(i.n)); });

    $('#indList').innerHTML = items.map(function (i) {
      const on = isOn(i.n);
      return '<div class="ind-item' + (on ? ' on' : '') + '" data-ind="' + i.n + '">'
        + '<div><div class="name">' + i.n + (on ? ' ✓' : '') + '</div>'
        + '<div class="desc">' + i.d + '</div></div>'
        + '<div class="tag">' + i.t + '</div></div>';
    }).join('') || '<div class="empty">这一组还没有指标</div>';

    $$('.ind-cat', catsEl).forEach(function (el) {
      el.addEventListener('click', function () { renderIndicator(el.dataset.cat); });
    });
    $$('#indList .ind-item').forEach(function (el) {
      el.addEventListener('click', function () { toggleIndicator(el.dataset.ind); });
    });
  }

  /* ---------------------------------------------------------- 图表设置 */
  /* 设置记在浏览器自己的小本子里（localStorage），重开界面、关掉程序再开都还在 */
  const SETTING_KEYS = ['grid', 'cross', 'float', 'axis', 'priceLine', 'countdown', 'highLow', 'gap', 'hollow', 'limit'];
  const SETTING_INPUT = {
    grid: 'setGrid', cross: 'setCross', float: 'setFloat', axis: 'setAxis',
    priceLine: 'setPriceLine', countdown: 'setCountdown', highLow: 'setHighLow',
    gap: 'setGap', hollow: 'setHollow', limit: 'setLimit',
  };
  let savedSettings = {};
  try { savedSettings = JSON.parse(localStorage.getItem('tg.settings') || '{}') || {}; } catch (e) { savedSettings = {}; }

  /* 存到本地服务那边。为什么不用浏览器自带的存储：程序退出时会把浏览器窗口
     强行关掉，那一下浏览器常常来不及落盘，下次打开就"设置又没了"。存成文件就没事。 */
  function postStore(name, value) {
    try {
      fetch('/api/store', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: name, value: value }),
      }).catch(function () { });
    } catch (e) { }
  }

  async function pullStores() {
    try {
      const res = await fetch('/api/store?name=settings');
      const data = await res.json();
      if (data && data.ok && data.value && typeof data.value === 'object') {
        savedSettings = data.value;                       // 文件里那份最准
      } else if (savedSettings && Object.keys(savedSettings).length) {
        postStore('settings', savedSettings);             // 文件还没建，用浏览器里旧的补一份
      }
    } catch (e) { }
    try {
      const res = await fetch('/api/store?name=inds');
      const data = await res.json();
      if (data && data.ok && Array.isArray(data.value)) {
        indEnabled = data.value;
        try { localStorage.setItem('tg.inds', JSON.stringify(indEnabled)); } catch (e) { }
      } else if (Array.isArray(indEnabled) && indEnabled.length) {
        postStore('inds', indEnabled);
      }
    } catch (e) { }
    try {
      const res = await fetch('/api/store?name=drawings');
      const data = await res.json();
      if (data && data.ok && data.value && typeof data.value === 'object') {
        drawStore = data.value;
      } else if (drawStore && Object.keys(drawStore).length) {
        postStore('drawings', drawStore);
      }
    } catch (e) { }
    try {
      const res = await fetch('/api/store?name=bs');
      const data = await res.json();
      if (data && data.ok && data.value && typeof data.value === 'object') {
        bsStore = data.value;
      }
    } catch (e) { }
    try {
      const res = await fetch('/api/store?name=view');
      const data = await res.json();
      if (data && data.ok && data.value && data.value.code) lastView = data.value;
    } catch (e) { }
  }

  function saveSettings() {
    const out = {};
    SETTING_KEYS.forEach(function (k) { out[k] = !!Chart.state.settings[k]; });
    out.scheme = Chart.state.settings.scheme;
    out.axisType = Chart.state.settings.axisType;
    try { localStorage.setItem('tg.settings', JSON.stringify(out)); } catch (e) { }
    postStore('settings', out);
  }

  function restoreSettings() {
    SETTING_KEYS.forEach(function (k) {
      const v = savedSettings[k];
      if (typeof v !== 'boolean') return;
      Chart.setSetting(k, v);
      const el = $('#' + SETTING_INPUT[k]);
      if (el) el.checked = v;
    });
    if (savedSettings.scheme) {
      Chart.setSetting('scheme', savedSettings.scheme);
      $$('#schemes .scheme').forEach(function (b) {
        b.classList.toggle('active', b.dataset.scheme === savedSettings.scheme);
      });
    }
    if (savedSettings.axisType) {
      Chart.setAxisType(savedSettings.axisType);
      $$('#axisSeg button').forEach(function (b) {
        b.classList.toggle('active', b.dataset.axis === savedSettings.axisType);
      });
    }
  }

  function bindCheck(id, key) {
    const el = $('#' + id);
    if (!el) return;
    Chart.setSetting(key, el.checked);
    el.addEventListener('change', function () {
      Chart.setSetting(key, el.checked);
      saveSettings();
      redrawMinute();
    });
  }

  /* 设置改完，分时图也要跟着重画（它不在 Chart 那套画布上） */
  function redrawMinute() {
    const c = $('#minuteCanvas');
    if (!c || !minuteMode || !c._data) return;
    drawMinute(c, c._data, true, c._hover >= 0 ? c._hover : -1);
  }

  /* ---------------------------------------------------------- 画线 */
  // 磁吸已经按用户要求删掉（Chart 里 setMagnet 还留着，但没人调）
  let continuous = false;
  let drawingsVisible = true;
  let drawTool = 'cursor';

  const DRAW_KEY = 'tg.drawings';
  let drawStore = {};
  try { drawStore = JSON.parse(localStorage.getItem(DRAW_KEY) || '{}') || {}; } catch (e) { drawStore = {}; }

  // 买卖点：{ "600519.SH": [{t: 毫秒时间, p: 价位, side: 'B'|'S'}] }
  let bsStore = {};
  function saveBs() { postStore('bs', bsStore); }

  function addBsPoint(side, price) {
    const code = Chart.state.code;
    const bars = Chart.state.bars;
    if (!bars.length || !price) return;
    const t = bars[bars.length - 1].t.getTime();     // 打在最新那根上
    if (!bsStore[code]) bsStore[code] = [];
    bsStore[code].push({ t: t, p: Number(price), side: side, at: Date.now() });
    if (bsStore[code].length > 200) bsStore[code] = bsStore[code].slice(-200);
    saveBs();
    Chart.setBsPoints(bsStore[code]);
    renderBsList();
  }

  function renderBsList() {
    const box = $('#bsList');
    if (!box) return;
    const list = bsStore[Chart.state.code] || [];
    const empty = $('#bsEmpty');
    if (empty) empty.hidden = !!list.length;
    box.innerHTML = list.slice().reverse().map(function (pt, i) {
      const isBuy = pt.side === 'B';
      const clock = new Date(pt.t);
      const pad = function (n) { return n < 10 ? '0' + n : '' + n; };
      return '<div class="draw-item bs-item"><span class="tag ' + (isBuy ? 'b' : 's') + '">'
        + (isBuy ? 'B' : 'S') + '</span>'
        + '<span class="p">' + fmtPrice(pt.p) + '</span>'
        + '<span class="t">' + pad(clock.getMonth() + 1) + '-' + pad(clock.getDate()) + '</span>'
        + '<button class="del" data-bs="' + (list.length - 1 - i) + '">删</button></div>';
    }).join('');
    $$('#bsList [data-bs]').forEach(function (btn) {
      btn.addEventListener('click', function (ev) {
        ev.stopPropagation();
        const list2 = bsStore[Chart.state.code] || [];
        list2.splice(Number(btn.dataset.bs), 1);
        saveBs();
        Chart.setBsPoints(list2);
        renderBsList();
      });
    });
  }

  function drawKey() { return Chart.state.code + '|' + Chart.state.period; }

  function saveDrawings() {
    if (!Chart.state.code) return;
    drawStore[drawKey()] = Chart.getDrawings();
    try { localStorage.setItem(DRAW_KEY, JSON.stringify(drawStore)); } catch (e) { }
    postStore('drawings', drawStore);
    renderDrawList();
  }

  function loadDrawings() {
    Chart.setDrawings(drawStore[drawKey()] || []);
    renderDrawList();
    Chart.setBsPoints(bsStore[Chart.state.code] || []);
    renderBsList();
  }

  function renderDrawList() {
    const box = $('#drawList');
    const empty = $('#drawEmpty');
    if (!box) return;
    const list = Chart.getDrawings();
    if (empty) empty.hidden = !!list.length;
    box.innerHTML = list.map(function (d, i) {
      return '<div class="draw-item" data-id="' + d.id + '">'
        + '<span class="idx">' + (i + 1) + '</span>'
        + '<span class="lbl">线段&nbsp; ' + fmtPrice(d.a.p) + ' → ' + fmtPrice(d.b.p) + '</span>'
        + '<button class="del" data-del="' + d.id + '">删除</button></div>';
    }).join('');
    $$('#drawList [data-del]').forEach(function (btn) {
      btn.addEventListener('click', function (ev) {
        ev.stopPropagation();
        Chart.removeDrawing(btn.dataset.del);
      });
    });
  }

  const TOOL_MAP = {
    cursor: null, trend: 'seg', channel: 'channel', fib: 'fib',
    shape: 'rect', brush: 'brush', text: 'text', measure: 'measure', pattern: 'poly',
  };
  const TOOL_NAMES = {
    cursor: '光标', trend: '线段', channel: '平行通道', fib: '斐波那契回撤',
    shape: '矩形', brush: '手绘', text: '文本', measure: '测量', pattern: '折线',
  };

  function setTool(tool, btn) {
    $$('#drawbar .draw-btn[data-tool]').forEach(function (b) { b.classList.remove('active'); });
    if (btn) btn.classList.add('active');
    drawTool = tool;
    const mapped = TOOL_MAP[tool];
    if (!mapped) {
      Chart.setDrawTool('seg');
      toast('光标模式（按住 Shift 依然能画线段）');
      return;
    }
    Chart.setDrawTool(mapped);
    const tips = {
      seg: 'Shift 拖一下',
      channel: '先 Shift 拖一条基准线，再点一下定宽度',
      fib: 'Shift 拖出高低两点',
      rect: 'Shift 拖一个框',
      brush: '按住 Shift 随便画',
      text: 'Shift 点一下位置，输入文字后回车',
      measure: 'Shift 拖一段，会显示价差和涨跌幅',
      poly: '按住 Shift 连续点几个点，回车结束',
    };
    toast('已选「' + TOOL_NAMES[tool] + '」：' + tips[mapped]);
  }

  /* Ctrl+Tab：按顺序滚动自选（不支持长按），过程中把自选浮窗亮出来 */
  let watchCycleTimer = null;
  function cycleWatch() {
    if (!watchItems.length) { toast('自选是空的'); return; }
    let i = watchItems.findIndex(function (w) { return w.code === activeCode; });
    if (i < 0) i = -1;
    const next = watchItems[(i + 1) % watchItems.length];
    selectSymbol(next.code, next.name);
    setWatchOpen(true);
    if (watchCycleTimer) clearTimeout(watchCycleTimer);
    watchCycleTimer = setTimeout(function () { setWatchOpen(false); }, 1600);
  }

  /* Shift+Tab：按工具条顺序换画线类型（不支持长按） */
  function cycleTool() {
    const btns = $$('#drawbar .draw-btn[data-tool]');
    if (!btns.length) return;
    const bar = $('#drawbar');
    if (bar && bar.hidden) {
      const toggle = $('#btnDrawToggle');
      if (toggle) toggle.click();               // 工具条收着就先展开，不然换了也看不见
    }
    let i = btns.findIndex(function (b) { return b.classList.contains('active'); });
    i = (i + 1) % btns.length;
    btns[i].click();
  }

  /* ---------------------------------------------------------- 菜单 */
  function openMenu(btn, menu) {
    const rect = btn.getBoundingClientRect();
    menu.hidden = false;
    menu.style.left = Math.round(rect.left) + 'px';
    menu.style.top = Math.round(rect.bottom + 6) + 'px';
  }

  /* ---------------------------------------------------------- 启动 */
  async function boot() {
    paintIcons(document);
    await pullStores();                     // 先把设置、指标、画线从本地文件读回来
    renderIndicator('全部');
    restoreSettings();                      // 再恢复上次的设置
    applyIndicators();

    Chart.init(function (bar, idx, pos) {
      const bars = Chart.state.bars;
      if (bar) {
        const at = Chart.state.start + idx;
        updateOhlc(bar, bars[at - 1] || null);
        showKlineTip(bar, bars[at - 1] || null, pos);
      } else {
        updateOhlc(bars[bars.length - 1], bars[bars.length - 2]);
        hideKlineTip();
      }
    });
    updateOhlc(Chart.state.bars[Chart.state.bars.length - 1], null);
    updateZoomLabel();

    // K线取回来后刷新顶部开高低收，并把这只票这个周期的画线调出来
    document.addEventListener('chart:loaded', function (ev) {
      hideKlineTip();
      loadDrawings();
      const bars = Chart.state.bars;
      if (bars.length) updateOhlc(bars[bars.length - 1], bars[bars.length - 2]);
      const state = $('#dataState');
      const meta = ev.detail || {};
      if (state && meta.live) {
        state.title = 'K线：' + (meta.checked || []).join(' / ') + (meta.conflict ? '（两家不一致）' : '');
      }
      const tag = $('#chartTag');
      if (tag) {
        tag.textContent = meta.live
          ? '实时 · ' + (meta.checked || []).join('/') + (meta.conflict ? ' · 两家不一致' : '')
          : '示意数据';
      }
    });

    // 自选 + 行情：清单从后端来，行情每 1 秒刷新
    loadWatchlist().then(refreshQuotes);
    setInterval(refreshQuotes, 1000);

    // 每次打开自动跟同花顺对一次（登录过期就亮提示，不弹窗）
    setTimeout(function () { syncThs(); }, 1500);

    // 交易时段 / 开盘倒计时，每秒走一次
    tickClock();
    setInterval(tickClock, 1000);

    // 底栏指数：5 秒刷一次（纳指不在刷新范围里，见后端）
    refreshIndices();
    setInterval(refreshIndices, 5000);

    // 五档 + 成交明细：K线图和分时图都常驻在右边
    showDepth();
    refreshDepth();
    setInterval(refreshDepth, 5000);

    // 底栏指数：鼠标停上去浮缩略图，点一下弹今日分时
    const idxBar = $('#indexBar');
    if (idxBar) {
      idxBar.addEventListener('mouseover', function (ev) {
        const row = ev.target.closest('.idx-item');
        if (!row || (ev.relatedTarget && row.contains(ev.relatedTarget))) return;
        clearTimeout(idxTipTimer);
        idxTipTimer = setTimeout(function () { showIdxTip(row); }, 200);
      });
      idxBar.addEventListener('mouseout', function (ev) {
        const row = ev.target.closest('.idx-item');
        if (!row || (ev.relatedTarget && row.contains(ev.relatedTarget))) return;
        clearTimeout(idxTipTimer);
        hideIdxTip();
      });
      idxBar.addEventListener('click', function (ev) {
        const row = ev.target.closest('.idx-item');
        if (!row) return;
        openIdx(row.dataset.key, row.querySelector('.idx-name').textContent);
      });
    }

    const idxCanvas = $('#idxCanvas');
    if (idxCanvas) {
      idxCanvas.addEventListener('mousemove', function (ev) {
        const data = idxCanvas._data;
        if (!data || !data.bars || !data.bars.length) return;
        const rect = idxCanvas.getBoundingClientRect();
        const plotW = Math.max(1, rect.width - 8 - 56);
        const ratio = Math.min(1, Math.max(0, (ev.clientX - rect.left - 8) / plotW));
        const at = Math.round(ratio * (data.bars.length - 1));
        if (at === idxCanvas._hover) return;
        idxCanvas._hover = at;
        drawMinute(idxCanvas, data, true, at);
      });
      idxCanvas.addEventListener('mouseleave', function () {
        if (!idxCanvas._data) return;
        idxCanvas._hover = -1;
        drawMinute(idxCanvas, idxCanvas._data, true, -1);
      });
    }

    // 自选：回车添加、+ 按钮聚焦、悬停显示删除
    const searchInput = $('#watchSearch');
    searchInput.addEventListener('input', function () {
      const word = searchInput.value.trim();
      if (searchTimer) clearTimeout(searchTimer);
      if (!word) { hideSearchDrop(); renderWatchList(''); return; }
      renderWatchList(word);
      searchTimer = setTimeout(function () { doSearch(word); }, 180);
    });
    searchInput.addEventListener('keydown', function (ev) {
      if (ev.key === 'ArrowDown') { ev.preventDefault(); highlightSearch(1); return; }
      if (ev.key === 'ArrowUp') { ev.preventDefault(); highlightSearch(-1); return; }
      if (ev.key === 'Escape') {
        ev.preventDefault();
        ev.stopPropagation();
        hideSearchDrop();
        return;
      }
      if (ev.key === 'Enter') {
        ev.preventDefault();
        const word = searchInput.value.trim();
        // 敲的是 6 位代码 → 加自选；敲的是名字/拼音 → 选中联想里的那只看图
        if (/^\d{6}$/.test(word)) {
          addWatch(word);
          return;
        }
        const drop = $('#searchDrop');
        if (drop && !drop.hidden && searchIdx >= 0 && searchItems[searchIdx]) {
          pickSearch(searchIdx);
        } else {
          addWatch(word);
        }
      }
    });
    searchInput.addEventListener('blur', function () { setTimeout(hideSearchDrop, 150); });
    const star = $('#btnStar');
    if (star) star.addEventListener('click', toggleStar);

    // 关窗口前把还没同步的删除发出去
    window.addEventListener('pagehide', function () {
      if (!undoStack.length) return;
      const codes = undoStack.map(function (i) { return i.code; }).join(',');
      try {
        fetch('/api/watchlist/remove-remote?codes=' + encodeURIComponent(codes), { keepalive: true });
      } catch (e) { }
    });

    // 退出确认
    const quitOk = $('#quitOk');
    if (quitOk) quitOk.addEventListener('click', doQuit);
    ['#quitCancel', '#quitCancel2'].forEach(function (sel) {
      const b = $(sel);
      if (b) b.addEventListener('click', hideQuit);
    });

    // 同花顺状态提示：登录过期时点一下就登录，其他问题点一下重试
    const undoBtn = $('#undoChip');
    if (undoBtn) undoBtn.addEventListener('click', doUndo);

    const stateBtn = $('#syncState');
    if (stateBtn) {
      stateBtn.addEventListener('click', function () {
        if (syncHint && syncHint.needLogin) openThsLogin();
        else syncThs();
      });
    }

    // 同花顺登录弹窗
    const thsClose = $('#thsLoginClose');
    if (thsClose) thsClose.addEventListener('click', hideThsLogin);
    const thsRetry = $('#thsLoginRetry');
    if (thsRetry) thsRetry.addEventListener('click', openThsLogin);
    const thsLocal = $('#thsUseLocal');
    if (thsLocal) thsLocal.addEventListener('click', function () { hideThsLogin(); });

    // 数据源：鼠标放上去浮出列表
    const zone = $('#srcZone');
    if (zone) {
      zone.addEventListener('mouseenter', showSourcePop);
      zone.addEventListener('mouseleave', hideSourcePop);
    }

    // 全屏 / 窗口切换（只有图标）
    fetch('/api/meta').then(function (r) { return r.json(); }).then(function (meta) {
      const isFull = (meta.window || 'full') === 'full';
      const btn = $('#btnFullscreen');
      if (btn) {
        btn.title = isFull ? '退出全屏' : '进入全屏';
        btn.addEventListener('click', function () {
          const next = isFull ? 'window' : 'full';
          toast(next === 'window' ? '切到窗口模式…' : '切回全屏…');
          fetch('/api/window?mode=' + next).catch(function () {});
        });
      }
      const state = $('#dataState');
      if (state && meta.data) state.textContent = '本地服务 · ' + meta.data;
    }).catch(function () { /* 用浏览器直接打开时没有接口，忽略 */ });

    // 交易状态：每 2 秒看一次双子星
    const tradeBtn = $('#btnTrade');
    if (tradeBtn) tradeBtn.addEventListener('click', doTradeLogin);
    const acctBox = $('#acctBox');
    if (acctBox) acctBox.addEventListener('click', focusTrade);
    refreshTrade();
    setInterval(refreshTrade, 2000);

    // 分时图：十字光标 + 跟随信息窗
    const minuteCanvas = $('#minuteCanvas');
    if (minuteCanvas) {
      minuteCanvas.addEventListener('mousemove', function (ev) {
        const data = minuteCanvas._data;
        if (!data || !data.bars || !data.bars.length) return;
        const rect = minuteCanvas.getBoundingClientRect();
        const padL = 54, padR = 58;
        const plotW = Math.max(1, rect.width - padL - padR);
        const ratio = Math.min(1, Math.max(0, (ev.clientX - rect.left - padL) / plotW));
        const targetOff = ratio * SESSION_MIN;
        // 横轴是固定的全天，找时间上最接近的那一根
        let at = 0, bestD = Infinity;
        data.bars.forEach(function (b, i) {
          const d0 = Math.abs(minuteOffsetOf(b.t) - targetOff);
          if (d0 < bestD) { bestD = d0; at = i; }
        });
        const pos = { x: ev.clientX, y: ev.clientY };
        if (at !== minuteCanvas._hover) {
          minuteCanvas._hover = at;
          drawMinute(minuteCanvas, data, true, at);
        }
        showMinuteTip(data, at, pos);
      });
      minuteCanvas.addEventListener('mouseleave', function () {
        if (!minuteCanvas._data) return;
        minuteCanvas._hover = -1;
        drawMinute(minuteCanvas, minuteCanvas._data, true, -1);
        hideKlineTip();
      });
    }

    // 自选搜索
    $('#watchSearch').addEventListener('input', function (ev) { renderWatchList(ev.target.value); });

    // 指标
    $('#btnIndicator').addEventListener('click', function () {
      closeAll('indicator');
      overlays.indicator.hidden = !overlays.indicator.hidden;
    });

    // 绘图管理
    $('#btnDrawManager').addEventListener('click', function () {
      closeAll('manager');
      overlays.manager.hidden = !overlays.manager.hidden;
      renderDrawList();
    });

    // 画线画好 / 删掉之后：存起来 + 刷新清单
    document.addEventListener('chart:drawings', function (ev) {
      const action = (ev.detail || {}).action;
      saveDrawings();
      if (action === 'add') toast('画好了。右键点这条线可以删掉');
      if (action === 'delete') toast('删掉一条线');
    });

    const drawClear = $('#drawClear');
    if (drawClear) drawClear.addEventListener('click', function () {
      if (!Chart.getDrawings().length) { toast('这张图上还没有画线'); return; }
      Chart.clearDrawings();
      toast('这张图的画线都清掉了');
    });

    // 买卖点：按用户要求去掉了"一键清空"，只能逐条删

    // 左上角品牌：点一下展开 / 收起主菜单
    const brandBtn = $('#brandBtn');
    if (brandBtn) brandBtn.addEventListener('click', function (ev) {
      ev.stopPropagation();
      setMenuOpen(overlays.menu.hidden);
    });

    // 主菜单一级：进二级
    $$('#mainMenu [data-mm]').forEach(function (btn) {
      btn.addEventListener('click', function (ev) {
        ev.stopPropagation();
        if (btn.dataset.mm === 'settings') showMmView('settings');
      });
    });
    const mmBack = $('#mmBack');
    if (mmBack) mmBack.addEventListener('click', function (ev) {
      ev.stopPropagation();
      showMmView('home');
    });
    const mmReload = $('#mmReload');
    if (mmReload) mmReload.addEventListener('click', function (ev) {
      ev.stopPropagation();
      location.reload();
    });
    const mmQuit = $('#mmQuit');
    if (mmQuit) mmQuit.addEventListener('click', function (ev) {
      ev.stopPropagation();
      setMenuOpen(false);
      showQuit();
    });

    // 标的框（星标左边那个）：点一下展开 / 收起自选抽屉
    const chipBtn = $('#symbolChip');
    if (chipBtn) chipBtn.addEventListener('click', function (ev) {
      ev.stopPropagation();
      setWatchOpen(overlays.watch.hidden);
    });

    // 关闭按钮 / 遮罩
    $$('[data-close]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        const overlay = btn.closest('.overlay, .drawer');
        if (overlay) overlay.hidden = true;
      });
    });
    $('#indicatorOverlay').addEventListener('click', function (ev) {
      if (ev.target === this) this.hidden = true;
    });

    // 设置项
    bindCheck('setGrid', 'grid');
    bindCheck('setCross', 'cross');
    bindCheck('setFloat', 'float');
    // 成交量：跟指标清单里的「VOL」是同一个开关
    (function () {
      const cb = $('#setVolume');
      if (!cb) return;
      cb.addEventListener('change', function () {
        const name = 'VOL 成交量';
        const at = indEnabled.indexOf(name);
        if (cb.checked && at < 0) indEnabled.push(name);
        if (!cb.checked && at >= 0) indEnabled.splice(at, 1);
        try { localStorage.setItem('tg.inds', JSON.stringify(indEnabled)); } catch (e) { }
        postStore('inds', indEnabled);
        Chart.setSetting('volume', cb.checked);
      });
    })();
    bindCheck('setAxis', 'axis');
    bindCheck('setPriceLine', 'priceLine');
    bindCheck('setCountdown', 'countdown');
    bindCheck('setHighLow', 'highLow');
    bindCheck('setGap', 'gap');
    bindCheck('setHollow', 'hollow');
    bindCheck('setLimit', 'limit');

    $$('#axisSeg button').forEach(function (btn) {
      btn.addEventListener('click', function () {
        $$('#axisSeg button').forEach(function (b) { b.classList.remove('active'); });
        btn.classList.add('active');
        Chart.setAxisType(btn.dataset.axis);
        saveSettings();
      });
    });

    $$('#schemes .scheme').forEach(function (btn) {
      btn.addEventListener('click', function () {
        $$('#schemes .scheme').forEach(function (b) { b.classList.remove('active'); });
        btn.classList.add('active');
        Chart.setSetting('scheme', btn.dataset.scheme);
        saveSettings();
      });
    });

    // 左下角那个按钮：展开 / 收起画图工具条（展开时才能 Shift 拖动画线）
    const drawToggle = $('#btnDrawToggle');
    if (drawToggle) drawToggle.addEventListener('click', function () {
      const bar = $('#drawbar');
      if (!bar) return;
      const open = bar.hidden;
      bar.hidden = !open;
      drawToggle.classList.toggle('active', open);
      drawToggle.title = open ? '收起画图工具' : '画图工具';
      Chart.setDrawEnabled(open);
      if (open) toast('画图工具已展开：按住 Shift 在图上一拖就是一条线段');
      window.dispatchEvent(new Event('resize'));
    });
    if (drawToggle) {
      drawToggle.classList.toggle('active', !$('#drawbar').hidden);
      Chart.setDrawEnabled(!$('#drawbar').hidden);
    }

    // 画图工具
    $$('#drawbar .draw-btn[data-tool]').forEach(function (btn) {
      btn.addEventListener('click', function () { setTool(btn.dataset.tool, btn); });
      btn.addEventListener('dblclick', function () {
        continuous = !continuous;
        toast('连续绘制：' + (continuous ? '开' : '关'));
      });
    });

    $$('[data-toggle="drawings"]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        drawingsVisible = !drawingsVisible;
        Chart.setDrawingsVisible(drawingsVisible);
        toast('绘图：' + (drawingsVisible ? '显示' : '隐藏'));
      });
    });

    // 全站“还没有”的提示
    $$('[data-toast]').forEach(function (el) {
      el.addEventListener('click', function (ev) {
        if (el.dataset.menu) return;
        ev.stopPropagation();
        toast(el.dataset.toast);
      });
    });

    // 点空白处收起
    document.addEventListener('click', function (ev) {
      if (overlays.watch && !overlays.watch.hidden
        && !ev.target.closest('#watchDrawer') && !ev.target.closest('#symbolChip')) {
        setWatchOpen(false);
      }
      if (overlays.menu && !overlays.menu.hidden
        && !ev.target.closest('#mainMenu') && !ev.target.closest('#brandBtn')) {
        setMenuOpen(false);
      }
    });
    document.addEventListener('click', function (ev) {
      if (ev.target.closest('.popmenu') || ev.target.closest('[data-menu]')) return;
      $$('.popmenu').forEach(function (m) { m.hidden = true; });
    });

    // 把浏览器自己的功能键全部吃掉（这些键以后是程序自己的快捷键）
    const BROWSER_KEYS = {
      F1: 1, F2: 1, F3: 1, F4: 1, F5: 1, F6: 1, F7: 1, F8: 1, F9: 1, F10: 1, F11: 1, F12: 1,
      BrowserBack: 1, BrowserForward: 1, BrowserRefresh: 1, BrowserStop: 1,
      BrowserSearch: 1, BrowserHome: 1, ContextMenu: 1,
    };
    window.addEventListener('keydown', function (ev) {
      // Alt+F4：不直接退，先弹确认；回车才算退
      if (ev.altKey && ev.key === 'F4') {
        ev.preventDefault();
        ev.stopPropagation();
        if (!quitOpen) showQuit();
        return;
      }
      if (quitOpen) {
        if (ev.key === 'Enter') {
          ev.preventDefault();
          ev.stopPropagation();
          doQuit();
          return;
        }
        if (ev.key === 'Escape') {
          ev.preventDefault();
          ev.stopPropagation();
          hideQuit();
          return;
        }
      }
      if (BROWSER_KEYS[ev.key]) {
        ev.preventDefault();
        ev.stopPropagation();
        return;
      }
      // Alt+左右（后退/前进）、Alt+D（地址栏）
      if (ev.altKey && (ev.key === 'ArrowLeft' || ev.key === 'ArrowRight'
        || String(ev.key).toLowerCase() === 'd')) {
        ev.preventDefault();
        ev.stopPropagation();
        return;
      }
      // Ctrl 组合：新标签/关标签/打印/保存/书签/下载/查找/地址栏/缩放
      if ((ev.ctrlKey || ev.metaKey) && !ev.altKey) {
        const k = String(ev.key).toLowerCase();
        if ('twnprsodbfljju+-=_0'.indexOf(k) >= 0) {
          ev.preventDefault();
          ev.stopPropagation();
          return;
        }
      }
    }, true);

    // 关掉浏览器自带的手势：双指捏合不要缩放整个页面、Ctrl+滚轮不要放大
    // 注意：只拦浏览器的默认行为，不能 stopPropagation，否则图表自己也收不到捏合事件
    window.addEventListener('wheel', function (ev) {
      if (ev.ctrlKey || ev.metaKey) ev.preventDefault();
    }, { passive: false, capture: true });
    document.addEventListener('keydown', function (ev) {
      if (!(ev.ctrlKey || ev.metaKey)) return;
      if (['+', '-', '=', '_', '0'].indexOf(ev.key) >= 0) { ev.preventDefault(); }
    }, { passive: false });

    // ESC：只关浮层，不退出全屏（kiosk 模式下本来就退不出去）
    document.addEventListener('keydown', function (ev) {
      if (ev.key === 'Escape') {
        ev.preventDefault();
        closeAll();
        toast('ESC：已关闭浮层');
      }
    });

    // Ctrl+Z：撤回刚刚画的那条线（删错了也能退回来）
    document.addEventListener('keydown', function (ev) {
      if (!(ev.ctrlKey || ev.metaKey) || ev.shiftKey || ev.altKey) return;
      if (String(ev.key).toLowerCase() !== 'z') return;
      const t = ev.target;
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable)) return;
      ev.preventDefault();
      ev.stopPropagation();
      if (Chart.undoDrawing()) toast('已撤回上一条画线');
      else toast('没有可以撤回的画线');
    }, true);

    // 退格键（退回键）：先收起当前面板，没面板就退回上一个界面
    document.addEventListener('keydown', function (ev) {
      if (ev.key !== 'Backspace') return;
      const t = ev.target;
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable)) return;
      ev.preventDefault();
      ev.stopPropagation();
      const openNow = ['watch', 'menu', 'indicator', 'manager'].some(function (k) {
        return overlays[k] && !overlays[k].hidden;
      }) || $$('.popmenu').some(function (m) { return !m.hidden; });
      if (openNow) {
        closeAll();
        toast('退回：已收起当前面板');
        return;
      }
      goBackView();
    }, true);

    // Ctrl+Tab 滚动自选 / Shift+Tab 切换画线类型（都不支持长按）
    document.addEventListener('keydown', function (ev) {
      if (ev.key !== 'Tab') return;
      const ctrl = ev.ctrlKey || ev.metaKey;
      if (!ctrl && !ev.shiftKey) return;
      const t = ev.target;
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable)) return;
      ev.preventDefault();
      ev.stopPropagation();
      if (ev.repeat) return;                    // 长按不连发
      if (ctrl && !ev.shiftKey) cycleWatch();
      else if (ev.shiftKey && !ctrl) cycleTool();
    }, true);

    // 浏览器强行退出全屏时给个提示（正常用不到）
    document.addEventListener('fullscreenchange', function () {
      if (!document.fullscreenElement) document.title = 'TradingGo（窗口模式）';
    });
  }

  document.addEventListener('DOMContentLoaded', boot);
})();
