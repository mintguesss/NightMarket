/* 使用統計（只在公開體驗版與分享連結開啟；自己電腦上的完整版完全不送）。
   記錄：隨機訪客編號（存在瀏覽器）、看了哪些頁面與股票、按了哪些按鈕、回測／選股、被擋的功能、前端錯誤。
   不記錄：姓名、帳號、輸入的內容（搜尋字除外）、持股與策略內容。資料只送回這台伺服器，不給第三方。 */
(() => {
  if (!(window.NM_PUBLIC || window.NM_TRACK) || navigator.doNotTrack === '1' || window.globalPrivacyControl) return;
  const rid = () => Math.random().toString(36).slice(2, 10) + Date.now().toString(36).slice(-4);
  const ls = (k, f) => { try { return localStorage.getItem(k) ?? f; } catch { return f; } };
  let vid = ls('nm.vid', null), first = false;
  if (!vid) { vid = rid(); first = true; try { localStorage.setItem('nm.vid', vid); } catch {} }
  let sid; try { sid = sessionStorage.getItem('nm.sid') || rid(); sessionStorage.setItem('nm.sid', sid); } catch { sid = rid(); }
  const q = [], t0 = Date.now(), origFetch = window.fetch.bind(window);
  let active = 0, shownAt = document.visibilityState === 'visible' ? Date.now() : 0, lastClick = '';
  const clip = (s, n = 60) => String(s ?? '').replace(/\s+/g, ' ').trim().slice(0, n);

  function track(e, p = {}) {
    if (q.length >= 200) return;
    q.push({ t: Date.now(), e, p, v: state?.view, m: state?.mkt });
    if (q.length >= 30) flush();
  }
  function flush(final) {
    if (!q.length) return;
    const body = JSON.stringify({ vid, sid, ev: q.splice(0, 50) });
    if (final && navigator.sendBeacon) { navigator.sendBeacon('/api/track', new Blob([body], { type: 'application/json' })); return; }
    origFetch('/api/track', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body, keepalive: true }).catch(() => {});
  }
  window.nmTrack = track;

  // 進站：從哪裡來、什麼裝置
  const u = new URL(location.href), ref = document.referrer && !document.referrer.startsWith(location.origin) ? new URL(document.referrer).hostname : '';
  track('session.start', {
    first, ref, utm: clip(u.searchParams.get('utm_source') || u.searchParams.get('ref') || '', 30), mobile: matchMedia('(max-width: 760px)').matches,
    w: innerWidth, h: innerHeight, lang: navigator.language, ui: ls('tw.lang', '"zh"').replace(/"/g, ''), pwa: matchMedia('(display-mode: standalone)').matches,
    share: !window.NM_PUBLIC, code: state?.code,
  });

  // 主要操作：包住原本的函式（都是全域 function，換成包過的版本，其他檔案呼叫時也會經過）
  const wrap = (name, fn) => { const o = window[name]; if (typeof o !== 'function') return; window[name] = function (...a) { try { fn(...a); } catch {} return o.apply(this, a); }; };
  wrap('setView', (v) => track('view', { to: v }));
  wrap('selectCode', (c) => track('code', { code: clip(c, 24) }));
  wrap('switchMarket', (m) => track('market', { to: m }));
  wrap('setPeriod', (p) => track('period', { to: clip(p, 8) }));
  wrap('toggleSub', (k) => track('ind.sub', { k: clip(k, 16) }));
  wrap('pubBlock', () => track('pub.block', { from: lastClick }));
  wrap('downloadPanel', () => track('dl.panel', { from: lastClick }));
  wrap('shareCard', () => track('share.card', { code: state?.code }));
  wrap('setLang', (l) => track('lang', { to: clip(l, 8) }));
  wrap('toggleTheme', () => track('theme', {}));

  // 按鈕：記下按了什麼（id、data-* 或按鈕上的字），不記輸入框內容
  document.addEventListener('click', (ev) => {
    const el = ev.target.closest('button, a, [data-view], [data-tpl], [data-l], [data-tab], [role="button"], .chip, .preset, summary');
    if (!el) return;
    const ds = Object.entries(el.dataset || {}).slice(0, 2).map(([k, v]) => `${k}=${clip(v, 20)}`).join('&');
    const label = el.id ? '#' + el.id : ds ? '[' + ds + ']' : clip(el.getAttribute('aria-label') || el.title || el.textContent, 24);
    if (!label) return;
    lastClick = label;
    const p = { el: label };
    if (el.dataset.tpl != null && typeof STRAT_TEMPLATES !== 'undefined') p.tpl = STRAT_TEMPLATES[+el.dataset.tpl]?.name;
    if (el.tagName === 'A' && el.href && !el.href.startsWith(location.origin)) p.out = clip(new URL(el.href).hostname, 40);
    track('click', p);
  }, true);

  // 搜尋：按 Enter 或點選結果時記下搜尋字（最多 20 字）
  const si = document.getElementById('searchInput');
  const logSearch = () => { const v = clip(si?.value, 20); if (v) track('search', { q: v }); };
  si?.addEventListener('keydown', (e) => { if (e.key === 'Enter') logSearch(); }, true); // capture：搶在原本的 Enter 處理（會清空輸入框）之前
  document.getElementById('searchDrop')?.addEventListener('mousedown', logSearch, true);

  // 回測、選股：花多久、成功或錯誤（看回應，不送策略內容）
  window.fetch = function (input, init) {
    const url = typeof input === 'string' ? input : input?.url || '';
    const heavy = /\/api\/(backtest|screener)$/.test(url.split('?')[0]) ? url.split('?')[0].slice(5) : '';
    const st = Date.now(), pr = origFetch(input, init);
    if (heavy) {
      let meta = {};
      try { const b = JSON.parse(init?.body || '{}'); meta = { n: (b.strategy?.universe || b.universe || []).length || undefined, years: b.years, tpl: b.strategy?.name ? clip(b.strategy.name, 30) : undefined }; } catch {}
      pr.then((r) => r.clone().json().then((d) => track(heavy, { ...meta, ms: Date.now() - st, status: r.status, err: d?.error ? clip(d.error, 60) : undefined,
        trades: d?.metrics?.trades, ret: d?.metrics?.total_return != null ? Math.round(d.metrics.total_return) : undefined, hits: Array.isArray(d?.rows) ? d.rows.length : undefined }))).catch(() => {});
    }
    return pr;
  };

  // 前端錯誤
  let errs = 0;
  const logErr = (msg, src) => { if (errs++ < 10) track('js.error', { msg: clip(msg, 120), src: clip(src, 60) }); };
  addEventListener('error', (e) => logErr(e.message, (e.filename || '').split('/').pop() + ':' + e.lineno));
  addEventListener('unhandledrejection', (e) => logErr(e.reason?.message || e.reason, 'promise'));

  // 停留時間：只算畫面在前景的時間；離開或切到背景時送出
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') { shownAt = Date.now(); return; }
    if (shownAt) active += Date.now() - shownAt; shownAt = 0;
    track('session.hide', { active: Math.round(active / 1000), total: Math.round((Date.now() - t0) / 1000) });
    flush(true);
  });
  setInterval(() => flush(), 20000);
})();
