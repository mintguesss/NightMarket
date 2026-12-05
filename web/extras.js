/* 總經儀表板、真實持股記帳 */

/* ---------- 總經 ---------- */
const MACRO_GROUPS = [
  ['利率', ['DFEDTARU', 'DFF', 'DGS2', 'DGS10']],
  ['利差', ['T10Y2Y', 'T10Y3M', 'BAMLH0A0HYM2'], '負值代表殖利率倒掛；高收益債利差變大代表市場更怕違約'],
  ['通膨・就業', ['CPIAUCSL', 'UNRATE']],
];
const MACRO_QUOTES = [['FX.USDTWD', '美元/台幣'], ['Y.DX-Y.NYB', '美元指數'], ['Y.^VIX', 'VIX 恐慌指數'], ['Y.GC=F', '黃金']];
const SENTI_PART = {
  mom: ['股市動能', (v) => `SPY 距 125 日線 ${sign(v)}${(v * 100).toFixed(1)}%`],
  vix: ['波動率', (v) => `VIX 比 50 日均值 ${sign(v)}${(v * 100).toFixed(1)}%`],
  safe: ['避險需求', (v) => `股票減公債 20 日報酬 ${sign(v)}${(v * 100).toFixed(1)}%`],
  junk: ['垃圾債需求', (v) => `高收益債利差 ${v.toFixed(2)}%`],
  tmom: ['股市動能', (v) => `加權指數距 125 日線 ${sign(v)}${(v * 100).toFixed(1)}%`],
  tvol: ['波動', (v) => `20 日波動度（年化）${(v * 100).toFixed(1)}%`],
  fx: ['資金流向', (v) => `美元兌台幣 20 日 ${sign(v)}${(v * 100).toFixed(2)}%`],
  pos: ['52 週位置', (v) => `在一年高低區間的 ${(v * 100).toFixed(0)}% 處`],
};
// 市場情緒：美股、台股是自己算的；加密用 alternative.me 的公開指數
const SENTI_MKT = [['us', '美股', 'sentiment'], ['tw', '台股', 'sentiment_tw'], ['crypto', '加密', 'sentiment_crypto']];
const SENTI_NOTE = {
  us: '四個指標各自跟過去一年比較後平均：股市動能、VIX 波動率、股票對公債的避險需求、高收益債利差。',
  tw: '四個指標平均：加權指數動能、波動度、美元兌台幣（台幣貶值代表資金流出）各自跟過去一年比的百分位，加上指數在 52 週高低區間的位置。',
  crypto: '來源：alternative.me 的加密貨幣恐懼貪婪指數（綜合波動、交易量、社群熱度、比特幣市占、搜尋趨勢），每天更新一次。',
};
let sentiMkt = store.get('tw.sentiMkt', 'us');
const sentiLabel = (s) => (s == null ? ['--', ''] : s < 25 ? ['極度恐慌', 'down'] : s < 45 ? ['恐慌', 'down'] : s <= 55 ? ['中性', 'flat'] : s <= 75 ? ['貪婪', 'up'] : ['極度貪婪', 'up']);

PAGES.macro = {
  data: null, t: 0,
  async load() {
    if (!this.data) $('#macroBody').innerHTML = '<div class="empty">載入總經資料…</div>';
    else this.render();
    await this.refresh();
  },
  async refresh() {
    const codes = MACRO_QUOTES.map(([c]) => c);
    try {
      const [m, q, sp] = await Promise.all([
        !this.data || Date.now() - this.t > 10 * 60000 ? api('/api/macro') : Promise.resolve(this.data),
        api('/api/quote?codes=' + codes.map(encodeURIComponent).join(',')), api('/api/spark?codes=' + codes.map(encodeURIComponent).join(',')),
      ]);
      if (m !== this.data) { this.data = m; this.t = Date.now(); }
      Object.assign(state.quotes, q); Object.assign(state.sparks, sp);
      $('#macroUpd').textContent = '更新於 ' + new Date().toTimeString().slice(0, 8);
    } catch (e) { if (!this.data) { $('#macroBody').innerHTML = `<div class="empty">載入失敗：${esc(e.message)}</div>`; return; } }
    if (state.view === 'macro') this.render();
  },
  tick() { if (!this.qt || Date.now() - this.qt > 30000) { this.qt = Date.now(); this.refresh(); } },
  render() {
    const d = this.data; if (!d) return;
    if (!SENTI_MKT.some(([k]) => k === sentiMkt)) sentiMkt = 'us';
    const [, mktName, skey] = SENTI_MKT.find(([k]) => k === sentiMkt), S = d[skey], [lbl, lc] = sentiLabel(S?.score), f1 = (v) => (v == null ? '--' : Math.round(v));
    const chg = (a, b) => (a == null || b == null ? '--' : `${sign(a - b)}${(a - b).toFixed(2)}`);
    const fredCard = (id) => {
      const x = d.series[id]; if (!x) return '';
      const val = id === 'DFEDTARU' ? `${(x.last - 0.25).toFixed(2)}–${x.last.toFixed(2)}%` : `${x.last.toFixed(2)}%`;
      return `<div class="card" data-fred="${id}"><div class="k"><span>${esc(id === 'DFEDTARU' ? 'Fed 目標利率' : x.name)}</span><span>${esc(x.date)}</span></div>
        <div class="v num">${val}</div><div class="s num">1 個月 ${chg(x.last, x.m1)}　1 年 ${chg(x.last, x.y1)}</div><canvas></canvas></div>`;
    };
    const quoteCard = ([c, n]) => {
      const q = state.quotes[c], { d: dd, pct } = chgOf(q), k = cls(dd), dp = c.startsWith('FX.') || c.includes('=X') ? 3 : 2;
      return `<div class="card click" data-code="${esc(c)}"><div class="k"><span>${esc(n)}</span><span>${esc(showCode(c))}</span></div>
        <div class="v num ${k}">${fmtP(q?.price, dp)}</div><div class="s num ${k}">${q ? `${sign(dd)}${fmtP(dd, dp)}　${sign(pct)}${pct.toFixed(2)}%` : '--'}</div><canvas></canvas></div>`;
    };
    $('#macroBody').innerHTML = `
      <div class="sec-title"><b>市場情緒</b><span class="seg senti-tabs">${SENTI_MKT.map(([k, n]) => `<button data-sm="${k}" class="${k === sentiMkt ? 'active' : ''}">${n}</button>`).join('')}</span><span>${sentiMkt === 'crypto' ? '加密恐懼貪婪指數' : '自己算的，不是 CNN 恐懼貪婪指數'}</span></div>
      ${S ? `<div class="senti-wrap">
        <div class="card senti"><div class="k"><span>${mktName}市場情緒（0–100）</span><span>${esc(S.date)}</span></div>
          <div class="senti-v"><b class="num">${f1(S.score)}</b><span class="${lc}">${lbl}</span></div>
          <div class="senti-bar"><i style="left:${Math.max(0, Math.min(100, S.score))}%"></i></div>
          <div class="senti-scale"><span>極度恐慌</span><span>中性</span><span>極度貪婪</span></div>
          <div class="s num">一週前 ${f1(S.w1)}　一個月前 ${f1(S.m1)}　一年前 ${f1(S.y1)}</div></div>
        <div class="card senti-parts"><div class="k"><span>${S.parts.length ? '組成（各自跟過去一年比的百分位）' : '說明'}</span></div>
          ${S.parts.length ? '' : `<div class="hint" style="padding:6px 2px">${SENTI_NOTE.crypto}</div>`}
          ${S.parts.map((p) => { const [n, fx] = SENTI_PART[p.key] || [p.key, String]; const [pl, pc] = sentiLabel(p.score);
            return `<div class="sp-row"><span class="sp-n">${n}</span><span class="sp-bar"><i class="${pc}" style="width:${p.score ?? 0}%"></i></span><b class="num ${pc}">${f1(p.score)}</b><small class="muted">${p.value == null ? '--' : esc(fx(p.value))}</small></div>`; }).join('')}</div>
        <div class="card senti-hist"><div class="k"><span>近一年</span><span>${esc(S.hist_dates?.[0] || '')} ～ ${esc(S.hist_dates?.[1] || '')}</span></div><canvas id="sentiCv"></canvas></div>
      </div><div class="hint" style="padding:4px 2px 0">${SENTI_NOTE[sentiMkt]}它描述的是現在市場有多緊張，不是漲跌預測。</div>` : '<div class="empty">市場情緒暫時算不出來（行情資料不足）</div>'}
      ${MACRO_GROUPS.map(([t, ids, note]) => `<div class="sec-title"><b>${t}</b>${note ? `<span>${note}</span>` : ''}</div><div class="cards">${ids.map(fredCard).join('')}</div>`).join('')}
      <div class="sec-title"><b>匯率・避險</b><span>點卡片可以開走勢圖</span></div><div class="cards">${MACRO_QUOTES.map(quoteCard).join('')}</div>
      <div class="hint" style="padding:16px">利率、利差、通膨、就業來自美國聖路易聯準銀行（FRED）公開資料，通常落後 1 個交易日，CPI、失業率是每月公布。
        市場情緒的算法寫在上面各市場的說明裡。</div>`;
    $$('#macroBody [data-fred]').forEach((el) => { const x = d.series[el.dataset.fred]; drawSpark(el.querySelector('canvas'), { c: x.spark, prev: x.spark[0] }, 80, 32); });
    $$('#macroBody .card.click').forEach((el) => { if (state.sparks[el.dataset.code]) drawSpark(el.querySelector('canvas'), state.sparks[el.dataset.code], 80, 32, el.dataset.code); });
    if (S) this.drawHist($('#sentiCv'), S.hist);
  },
  drawHist(cv, h) {
    if (!cv || !h?.length) return;
    const W = cv.clientWidth || 300, H = cv.clientHeight || 110, ctx = cv.getContext('2d'), dpr = devicePixelRatio || 1;
    cv.width = W * dpr; cv.height = H * dpr; ctx.scale(dpr, dpr);
    const x = (i) => (i / (h.length - 1)) * (W - 4) + 2, y = (v) => H - 4 - (v / 100) * (H - 8);
    ctx.font = '10px sans-serif'; ctx.fillStyle = CT.guide; ctx.strokeStyle = CT.guide; ctx.setLineDash([2, 3]);
    [25, 50, 75].forEach((g) => { ctx.beginPath(); ctx.moveTo(0, y(g)); ctx.lineTo(W, y(g)); ctx.stroke(); });
    ctx.setLineDash([]);
    ctx.beginPath(); h.forEach((v, i) => (i ? ctx.lineTo(x(i), y(v)) : ctx.moveTo(x(i), y(v)))); ctx.strokeStyle = '#f5a524'; ctx.lineWidth = 1.4; ctx.stroke();
  },
};
$('#macroBody').addEventListener('click', (e) => { const c = e.target.closest('.card.click'); if (c) { selectCode(c.dataset.code); setView('chart'); } });
window.addEventListener('resize', () => { const S = PAGES.macro.data?.[SENTI_MKT.find(([k]) => k === sentiMkt)?.[2]]; if (state.view === 'macro' && S) PAGES.macro.drawHist($('#sentiCv'), S.hist); });
$('#macroBody').addEventListener('click', (e) => { const b = e.target.closest('[data-sm]'); if (!b) return; sentiMkt = b.dataset.sm; store.set('tw.sentiMkt', sentiMkt); PAGES.macro.render(); });

/* ---------- 真實持股記帳 ---------- */
// 資料存在伺服器這台電腦的 holdings.json（不進 git）；從分享連結連進來的人一律看不到
const holdState = { data: null, share: false, err: null };
const holdCcy = (c) => {
  if (isTW(c)) return 'TWD';
  if (isUS(c)) return 'USD';
  const cur = state.quotes[c]?.currency || 'USD';
  return cur === 'GBp' ? 'GBP' : cur === 'ILA' ? 'ILS' : cur === 'USDT' ? 'USD' : cur; // USDT 當美元換算
};
const holdPx = (c) => { const q = state.quotes[c]; if (!q?.price) return null; return q.currency === 'GBp' || q.currency === 'ILA' ? q.price / 100 : q.price; };
const fxCode = (cur) => (cur === 'USD' ? 'FX.USDTWD' : `Y.${cur}TWD=X`);
const fxRate = (cur) => (cur === 'TWD' ? 1 : state.quotes[fxCode(cur)]?.price || null);
function normCode(s) {
  s = String(s || '').trim().toUpperCase();
  if (!s) return '';
  if (/^(US|G|Y|C)\./.test(s)) return s;
  const cm = /^([A-Z0-9]{2,15})(?:[\/\-]?USDT)$/.exec(s); if (cm) return 'C.' + cm[1] + 'USDT'; // 加密：BTC/USDT、BTCUSDT
  if (/^\d{4,6}[A-Z]?$/.test(s)) return s; // 台股：2330、0050、00631L
  if (/^[A-Z][A-Z.\-]{0,6}$/.test(s) && !/\.[A-Z]{1,2}$/.test(s)) return 'US.' + s;
  return 'G.' + s; // 其他市場：7203.T、0700.HK、005930.KS
}

PAGES.holdings = {
  async load() {
    try { holdState.data = await api('/api/holdings'); holdState.share = false; holdState.err = null; }
    catch (e) { holdState.share = /403/.test(e.message); holdState.err = e.message; holdState.data = null; }
    this.render(); await this.refresh();
  },
  codes() {
    const d = holdState.data; if (!d) return [];
    const cs = d.positions.map((p) => p.code);
    const curs = new Set([...d.positions.map((p) => holdCcy(p.code)), ...Object.keys(d.cash || {})]);
    curs.add('USD');
    return [...cs, ...[...curs].filter((c) => c !== 'TWD').map(fxCode)];
  },
  async refresh() {
    const cs = this.codes(); if (!cs.length) return;
    try { Object.assign(state.quotes, await api('/api/quote?codes=' + cs.map(encodeURIComponent).join(','))); } catch {}
    // 新冒出來的幣別（例如剛加了日股）要再補抓一次匯率
    const more = this.codes().filter((c) => !state.quotes[c]);
    if (more.length) { try { Object.assign(state.quotes, await api('/api/quote?codes=' + more.map(encodeURIComponent).join(','))); } catch {} }
    holdState.data?.positions.forEach((p) => rememberName(p.code, state.quotes[p.code]?.name));
    if (state.view === 'holdings') this.render();
  },
  tick() { if (!this.t || Date.now() - this.t > 15000) { this.t = Date.now(); this.refresh(); } },
  async save() {
    const r = await post('/api/holdings', holdState.data);
    if (r.error || r.ok === false) { toast('儲存失敗：' + (r.error || r.msg)); return; }
    holdState.data = r; this.render(); this.refresh();
  },
  rows() {
    const d = holdState.data;
    const pos = d.positions.map((p, i) => {
      const cur = holdCcy(p.code), px = holdPx(p.code), fx = fxRate(cur), q = state.quotes[p.code];
      const mv = px != null ? px * p.shares : null, twd = mv != null && fx ? mv * fx : null, cost = p.cost * p.shares;
      const day = q?.prev && px != null && fx ? (px - (q.currency === 'GBp' || q.currency === 'ILA' ? q.prev / 100 : q.prev)) * p.shares * fx : 0;
      return { ...p, i, cur, px, fx, mv, twd, pnl: mv != null && p.cost ? mv - cost : null, pnlTwd: mv != null && p.cost && fx ? (mv - cost) * fx : 0, day };
    });
    const cash = Object.entries(d.cash || {}).map(([cur, amt]) => ({ cur, amt, fx: fxRate(cur), twd: fxRate(cur) ? amt * fxRate(cur) : null }));
    const stock = pos.reduce((s, p) => s + (p.twd || 0), 0), cashT = cash.reduce((s, c) => s + (c.twd || 0), 0);
    return { pos, cash, stock, cashT, total: stock + cashT };
  },
  render() {
    const el = $('#holdBody');
    if (holdState.share) { el.innerHTML = '<div class="empty">這是分享連結：真實持股只有在主人自己的電腦上看得到。</div>'; return; }
    if (!holdState.data) { el.innerHTML = holdState.err ? `<div class="empty">載入失敗：${esc(holdState.err)}</div>` : '<div class="empty">載入中…</div>'; return; }
    const d = holdState.data, { pos, cash, stock, cashT, total } = this.rows();
    const nt = (v) => (v == null ? '--' : fmtInt(v)), pctOf = (v) => (total > 0 && v != null ? (v / total) * 100 : null);
    const unreal = pos.reduce((s, p) => s + p.pnlTwd, 0), day = pos.reduce((s, p) => s + p.day, 0), missing = pos.filter((p) => p.twd == null).length;
    const tSum = pos.reduce((s, p) => s + (p.target || 0), 0), hasT = pos.some((p) => p.target != null) || d.cashTarget != null;
    const keep = pos.filter((p) => p.target == null).reduce((s, p) => s + (pctOf(p.twd) || 0), 0); // 沒填目標的持股維持現狀
    const cashTarget = d.cashTarget != null ? d.cashTarget : Math.max(0, 100 - tSum - keep);
    const rebal = (cur, target, px, fx, lot) => {
      if (target == null || !(total > 0)) return '';
      const diff = (target / 100) * total - (cur || 0);
      if (Math.abs(diff) < total * 0.005) return '<span class="muted">—</span>';
      if (!px || !fx) return `<span class="${diff > 0 ? 'up' : 'down'}">${diff > 0 ? '加' : '減'} NT$${fmtInt(Math.abs(diff))}</span>`;
      const n = Math.floor(Math.abs(diff) / (px * fx) / lot) * lot;
      if (!n) return '<span class="muted">不到 1 股</span>';
      return `<span class="${diff > 0 ? 'up' : 'down'}">${diff > 0 ? '買' : '賣'} ${fmtInt(n)} 股</span><small class="muted"> ≈ NT$${fmtInt(n * px * fx)}</small>`;
    };
    const cashRebal = (cur, target) => {
      if (!(total > 0)) return '';
      const diff = (target / 100) * total - cur;
      return Math.abs(diff) < total * 0.005 ? '<span class="muted">—</span>' : `<span class="${diff > 0 ? 'up' : 'down'}">${diff > 0 ? '增加' : '減少'} NT$${fmtInt(Math.abs(diff))}</span>`;
    };
    const card = (k, v, s, c = '') => `<div class="card"><div class="k">${k}</div><div class="v num ${c}">${v}</div><div class="s num">${s}</div></div>`;
    const usd = fxRate('USD');
    el.innerHTML = `
      <div class="cards">
        ${card('總資產（台幣）', nt(total), `股票 ${nt(stock)}　現金 ${nt(cashT)}`)}
        ${card('今日損益（台幣）', sign(day) + nt(day), `持股 ${pos.length} 檔`, cls(day))}
        ${card('未實現損益（台幣）', sign(unreal) + nt(unreal), '只算有填成本的持股', cls(unreal))}
        ${card('匯率', usd ? fmtP(usd, 3) : '--', '美元/台幣，其他幣別也換算成台幣')}
      </div>
      ${missing ? `<div class="hint" style="padding:4px 16px">有 ${missing} 檔還沒抓到報價或匯率，暫時不算進總資產。</div>` : ''}
      <div class="sec-title"><b>股票</b><span>點一列可以編輯；點名稱開走勢圖</span></div>
      ${pos.length ? `<table class="tbl"><thead><tr><th class="l">名稱</th><th>股數</th><th>成本</th><th>現價</th><th>市值（原幣）</th><th>市值（台幣）</th><th>未實現損益</th><th>報酬率</th><th>占比</th><th>目標</th><th>再平衡</th></tr></thead><tbody>
        ${pos.map((p) => `<tr data-hi="${p.i}"><td class="l"><span data-open="${esc(p.code)}">${nmCell(p.code, state.quotes[p.code]?.name)}</span>${p.note ? `<small class="muted"> ${esc(p.note)}</small>` : ''}</td>
          <td class="num">${fmtP(p.shares, p.shares % 1 ? 4 : 0)}</td><td class="num">${p.cost ? fmtP(p.cost) : '--'}</td><td class="num">${fmtP(p.px, pxDp(p.px))} <small class="muted">${p.cur}</small></td>
          <td class="num">${fmtP(p.mv)}</td><td class="num">${nt(p.twd)}</td><td class="num ${cls(p.pnl || 0)}">${p.pnl == null ? '--' : sign(p.pnl) + fmtP(p.pnl)}</td>
          <td class="num ${cls(p.pnl || 0)}">${p.pnl == null ? '--' : `${sign(p.pnl)}${((p.pnl / (p.cost * p.shares)) * 100).toFixed(2)}%`}</td>
          <td class="num">${pctOf(p.twd) == null ? '--' : pctOf(p.twd).toFixed(1) + '%'}</td><td class="num">${p.target != null ? p.target + '%' : '<span class="muted">--</span>'}</td>
          <td class="num">${rebal(p.twd, p.target, p.px, p.fx, 1)}</td></tr>`).join('')}</tbody></table>`
        : '<div class="empty">還沒有持股。按右上角「新增持股」，輸入代號、股數和平均成本。</div>'}
      <div class="sec-title"><b>現金</b><span>點一列可以修改金額</span></div>
      <table class="tbl"><thead><tr><th class="l">幣別</th><th>金額</th><th>匯率</th><th>台幣</th><th>占比</th><th>目標</th><th>再平衡</th></tr></thead><tbody>
        ${(cash.length ? cash : [{ cur: 'TWD', amt: 0, fx: 1, twd: 0 }]).map((c) => `<tr data-cash="${c.cur}"><td class="l">${c.cur}</td><td class="num">${fmtP(c.amt)}</td><td class="num">${c.cur === 'TWD' ? '1' : fmtP(c.fx, 3)}</td><td class="num">${nt(c.twd)}</td>
          <td class="num">${pctOf(c.twd) == null ? '--' : pctOf(c.twd).toFixed(1) + '%'}</td><td class="num" colspan="2"></td></tr>`).join('')}
        ${hasT ? `<tr class="hold-ct"><td class="l muted">現金合計</td><td></td><td></td><td class="num">${nt(cashT)}</td><td class="num">${pctOf(cashT) == null ? '--' : pctOf(cashT).toFixed(1) + '%'}</td><td class="num">${cashTarget.toFixed(1)}%${d.cashTarget == null ? '<small class="muted">（剩餘）</small>' : ''}</td><td class="num">${cashRebal(cashT, cashTarget)}</td></tr>` : ''}
      </tbody></table>
      <div class="hint" style="padding:12px 16px">${hasT ? `目標占比合計 ${(tSum + (d.cashTarget || 0)).toFixed(1)}%${tSum + (d.cashTarget || 0) > 100.05 ? '，<span class="down">超過 100%，請調低</span>' : d.cashTarget == null ? '，沒分配的部分當作現金目標' : ''}${keep > 0 ? `；沒填目標的持股（${keep.toFixed(1)}%）維持現狀` : ''}。再平衡依現價估算要買賣幾股，沒算手續費和稅，零股與美股碎股以整股計。` : '在持股裡填「目標占比」，這裡會算出要買賣幾股才能回到目標配置。'}
        資料只存在這台電腦（holdings.json），不會上傳，用分享連結連進來的人看不到。</div>`;
  },
  edit(i) {
    const d = holdState.data, p = i == null ? { code: '', shares: '', cost: '', target: null, note: '' } : d.positions[i];
    const m = openModal(i == null ? '新增持股' : '編輯持股', `
      <div class="fld"><label>代號</label><input id="hdCode" value="${esc(p.code ? showCode(p.code) : '')}" placeholder="台股 2330、美股 AAPL、日股 7203.T、幣 BTC/USDT" ${i == null ? '' : 'disabled'}></div>
      <div class="fld"><label>股數</label><input id="hdShares" value="${esc(p.shares)}" inputmode="decimal" placeholder="台股 1 張請填 1000"></div>
      <div class="fld"><label>平均成本（每股，原幣）</label><input id="hdCost" value="${esc(p.cost || '')}" inputmode="decimal" placeholder="不填就不算損益"></div>
      <div class="fld"><label>目標占比 %（再平衡用，可不填）</label><input id="hdTarget" value="${p.target ?? ''}" inputmode="decimal"></div>
      <div class="fld"><label>備註</label><input id="hdNote" value="${esc(p.note || '')}" maxlength="60"></div>`,
    [...(i == null ? [] : [{ label: '刪除', cls: 'danger', act: () => { d.positions.splice(i, 1); this.save(); } }]), { label: '取消' }, { label: '儲存', act: async (mm) => {
      const code = i == null ? normCode(mm.querySelector('#hdCode').value) : p.code;
      const shares = parseFloat(mm.querySelector('#hdShares').value), cost = parseFloat(mm.querySelector('#hdCost').value), tv = mm.querySelector('#hdTarget').value.trim();
      if (!code) { toast('請輸入代號'); return false; }
      if (!(shares > 0)) { toast('股數要大於 0'); return false; }
      if (i == null) {
        let q = null; try { q = (await api('/api/quote?codes=' + encodeURIComponent(code)))[code]; } catch {}
        if (!q?.price) { toast(`找不到 ${showCode(code)} 的報價，請確認代號`); return false; }
        state.quotes[code] = q; rememberName(code, q.name);
      }
      const row = { code, shares, cost: cost > 0 ? cost : 0, target: tv === '' ? null : Math.max(0, Math.min(100, parseFloat(tv) || 0)), note: mm.querySelector('#hdNote').value.trim() };
      if (i == null) { const j = d.positions.findIndex((x) => x.code === code); if (j >= 0) d.positions[j] = row; else d.positions.push(row); } else d.positions[i] = row;
      await this.save();
    } }]);
    return m;
  },
  editCash() {
    const d = holdState.data, cash = { TWD: 0, USD: 0, ...(d.cash || {}) };
    const curs = Object.keys(cash);
    openModal('現金', curs.map((c) => `<div class="fld"><label>${c}</label><input data-cur="${c}" value="${cash[c] || ''}" inputmode="decimal" placeholder="0"></div>`).join('') +
      `<div class="fld"><label>新增其他幣別（例如 JPY）</label><input id="hdNewCur" maxlength="3" placeholder="三個英文字母"></div>
       <div class="fld"><label>現金目標占比 %（不填＝100% 減掉股票目標）</label><input id="hdCashT" value="${d.cashTarget ?? ''}" inputmode="decimal"></div>`,
    [{ label: '取消' }, { label: '儲存', act: async (m) => {
      const out = {}; m.querySelectorAll('[data-cur]').forEach((x) => { const v = parseFloat(x.value); if (v || x.dataset.cur === 'TWD') out[x.dataset.cur] = v || 0; });
      const nc = m.querySelector('#hdNewCur').value.trim().toUpperCase(); if (/^[A-Z]{3}$/.test(nc) && !(nc in out)) out[nc] = 0;
      const ct = m.querySelector('#hdCashT').value.trim();
      d.cash = out; d.cashTarget = ct === '' ? null : Math.max(0, Math.min(100, parseFloat(ct) || 0));
      await this.save();
      if (/^[A-Z]{3}$/.test(nc)) setTimeout(() => this.editCash(), 50);
    } }]);
  },
};
$('#holdBody').addEventListener('click', (e) => {
  const o = e.target.closest('[data-open]'); if (o) { selectCode(o.dataset.open); setView('chart'); return; }
  const r = e.target.closest('tr[data-hi]'); if (r) { PAGES.holdings.edit(+r.dataset.hi); return; }
  if (e.target.closest('tr[data-cash], tr.hold-ct')) PAGES.holdings.editCash();
});
$('#holdAdd').addEventListener('click', () => { if (holdState.data) PAGES.holdings.edit(null); else toast(holdState.share ? '分享連結不能編輯持股' : '持股資料還沒載入'); });
$('#holdCash').addEventListener('click', () => { if (holdState.data) PAGES.holdings.editCash(); else toast(holdState.share ? '分享連結不能編輯持股' : '持股資料還沒載入'); });
