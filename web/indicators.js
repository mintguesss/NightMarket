/* 技術指標：計算函式與註冊表 */
const IND = (() => {
  const C = ['#f5a524', '#3d8bfd', '#d65bd6', '#26c6da', '#ef6c5a', '#7cb342'];
  const nul = (n) => new Array(n).fill(null);
  function sma(a, n) { const o = nul(a.length); let s = 0, k = 0; for (let i = 0; i < a.length; i++) { if (a[i] != null) { s += a[i]; k++; } if (i >= n && a[i - n] != null) { s -= a[i - n]; k--; } if (i >= n - 1 && k === n) o[i] = s / n; } return o; }
  function ema(a, n) { const o = nul(a.length), k = 2 / (n + 1); let p = null; for (let i = 0; i < a.length; i++) { if (a[i] == null) continue; p = p == null ? a[i] : a[i] * k + p * (1 - k); o[i] = p; } return o; }
  function smma(a, n) { const o = nul(a.length); let p = null, s = 0, c = 0; for (let i = 0; i < a.length; i++) { if (a[i] == null) continue; if (p == null) { s += a[i]; c++; if (c === n) { p = s / n; o[i] = p; } } else { p = (p * (n - 1) + a[i]) / n; o[i] = p; } } return o; }
  function std(a, n, mid) { return a.map((_, i) => { if (mid[i] == null) return null; let s = 0; for (let j = i - n + 1; j <= i; j++) s += (a[j] - mid[i]) ** 2; return Math.sqrt(s / n); }); }
  const hh = (b, i, n) => { let m = -Infinity; for (let j = Math.max(0, i - n + 1); j <= i; j++) m = Math.max(m, b[j].h); return m; };
  const ll = (b, i, n) => { let m = Infinity; for (let j = Math.max(0, i - n + 1); j <= i; j++) m = Math.min(m, b[j].l); return m; };
  const tr = (b) => b.map((x, i) => (i ? Math.max(x.h - x.l, Math.abs(x.h - b[i - 1].c), Math.abs(x.l - b[i - 1].c)) : x.h - x.l));
  function wma(a, n) { const o = nul(a.length), d = (n * (n + 1)) / 2; for (let i = n - 1; i < a.length; i++) { let s = 0, ok = true; for (let j = 0; j < n; j++) { const v = a[i - n + 1 + j]; if (v == null) { ok = false; break; } s += v * (j + 1); } if (ok) o[i] = s / d; } return o; }
  const mid = (b, i, n) => (i >= n - 1 ? (hh(b, i, n) + ll(b, i, n)) / 2 : null);
  // 把一條線依條件拆成兩條（例如超級趨勢的多方／空方），轉折處斷開、不畫斜線相連
  const split = (vals, isA) => { const a = nul(vals.length), z = nul(vals.length); vals.forEach((v, i) => { if (v != null) (isA[i] ? a : z)[i] = v; }); return [a, z]; };

  // 主圖疊加
  const MAIN = {
    MA: { name: 'MA', params: [{ k: 'periods', label: '週期（逗號分隔）', v: '5,10,20,60,120,240' }],
      calc(b, p) { const c = b.map((x) => x.c); return { lines: String(p.periods).split(',').map((s) => +s).filter((n) => n > 0).map((n, i) => ({ name: 'MA' + n, color: C[i % 6], vals: sma(c, n) })) }; } },
    EMA: { name: 'EMA', params: [{ k: 'periods', label: '週期（逗號分隔）', v: '12,26,50' }],
      calc(b, p) { const c = b.map((x) => x.c); return { lines: String(p.periods).split(',').map((s) => +s).filter((n) => n > 0).map((n, i) => ({ name: 'EMA' + n, color: ['#ff9f43', '#54a0ff', '#ee5253', '#10ac84'][i % 4], vals: ema(c, n), dash: true })) }; } },
    BOLL: { name: 'BOLL', params: [{ k: 'n', label: '週期', v: 20 }, { k: 'm', label: '標準差倍數', v: 2 }],
      calc(b, p) { const c = b.map((x) => x.c), mid = sma(c, +p.n), sd = std(c, +p.n, mid);
        return { lines: [{ name: 'MID', color: '#f5a524', vals: mid }, { name: 'UP', color: '#d65bd6', vals: mid.map((v, i) => (v == null ? null : v + p.m * sd[i])) }, { name: 'DN', color: '#3d8bfd', vals: mid.map((v, i) => (v == null ? null : v - p.m * sd[i])) }] }; } },
    SAR: { name: 'SAR', params: [{ k: 'step', label: '加速因子', v: 0.02 }, { k: 'max', label: '最大值', v: 0.2 }],
      calc(b, p) {
        const o = nul(b.length); if (b.length < 3) return { dots: [] };
        let up = b[1].c >= b[0].c, af = +p.step, ep = up ? b[0].h : b[0].l, sar = up ? b[0].l : b[0].h;
        for (let i = 1; i < b.length; i++) {
          sar = sar + af * (ep - sar);
          if (up) { sar = Math.min(sar, b[i - 1].l, b[Math.max(0, i - 2)].l); if (b[i].l < sar) { up = false; sar = ep; ep = b[i].l; af = +p.step; } else if (b[i].h > ep) { ep = b[i].h; af = Math.min(af + +p.step, +p.max); } }
          else { sar = Math.max(sar, b[i - 1].h, b[Math.max(0, i - 2)].h); if (b[i].h > sar) { up = true; sar = ep; ep = b[i].h; af = +p.step; } else if (b[i].l < ep) { ep = b[i].l; af = Math.min(af + +p.step, +p.max); } }
          o[i] = sar;
        }
        return { lines: [{ name: 'SAR', color: '#c9ccd3', vals: o, dots: true }] };
      } },
    ENV: { name: '包絡線', params: [{ k: 'n', label: '週期', v: 20 }, { k: 'pct', label: '寬度%', v: 5 }],
      calc(b, p) { const m = sma(b.map((x) => x.c), +p.n); return { lines: [{ name: 'ENV', color: '#f5a524', vals: m }, { name: '+', color: '#26c6da', vals: m.map((v) => (v == null ? null : v * (1 + p.pct / 100))) }, { name: '-', color: '#26c6da', vals: m.map((v) => (v == null ? null : v * (1 - p.pct / 100))) }] }; } },
    ST: { name: '超級趨勢', params: [{ k: 'n', label: 'ATR 週期', v: 10 }, { k: 'm', label: 'ATR 倍數', v: 3 }],
      calc(b, p) {
        const atr = smma(tr(b), +p.n), m = +p.m, o = nul(b.length), up = nul(b.length);
        let fu = null, fl = null, bull = true;
        b.forEach((x, i) => {
          if (atr[i] == null) return;
          const hl = (x.h + x.l) / 2, bu = hl + m * atr[i], bl = hl - m * atr[i], pc = i ? b[i - 1].c : x.c;
          fu = fu == null || bu < fu || pc > fu ? bu : fu; fl = fl == null || bl > fl || pc < fl ? bl : fl;
          if (bull && x.c < fl) bull = false; else if (!bull && x.c > fu) bull = true;
          o[i] = bull ? fl : fu; up[i] = bull;
        });
        const [a, z] = split(o, up);
        return { lines: [{ name: '多', color: '#26a69a', vals: a }, { name: '空', color: '#ef5350', vals: z }] };
      } },
    ICHI: { name: '一目均衡', params: [{ k: 't', label: '轉換線', v: 9 }, { k: 'k', label: '基準線', v: 26 }, { k: 's', label: '先行帶 B', v: 52 }],
      calc(b, p) {
        const t = +p.t, k = +p.k, s = +p.s, n = b.length;
        const ten = b.map((_, i) => mid(b, i, t)), kij = b.map((_, i) => mid(b, i, k));
        // 先行帶往後推 k 根：只畫到最後一根K棒（圖上沒有未來的時間格）
        const sa = nul(n), sb = nul(n), lag = nul(n);
        for (let i = k; i < n; i++) { const j = i - k; if (ten[j] != null && kij[j] != null) sa[i] = (ten[j] + kij[j]) / 2; sb[i] = mid(b, j, s); }
        for (let i = 0; i + k < n; i++) lag[i] = b[i + k].c;
        return { lines: [{ name: '轉換', color: '#3d8bfd', vals: ten }, { name: '基準', color: '#ef6c5a', vals: kij }, { name: '先行A', color: '#26a69a', vals: sa }, { name: '先行B', color: '#d65bd6', vals: sb }, { name: '延遲', color: '#7d8494', vals: lag, dash: true }] };
      } },
    VWAP: { name: 'VWAP', params: [],
      calc(b) { // 每天重新累計（日K以上就是當根的均價）
        let pv = 0, vv = 0; const day = (t) => Math.floor((t + 8 * 3600) / 86400);
        return { lines: [{ name: 'VWAP', color: '#f5a524', vals: b.map((x, i) => { if (i && day(x.t) !== day(b[i - 1].t)) { pv = 0; vv = 0; } pv += ((x.h + x.l + x.c) / 3) * x.v; vv += x.v; return vv ? pv / vv : null; }) }] };
      } },
    DC: { name: '唐奇安', params: [{ k: 'n', label: '週期', v: 20 }],
      calc(b, p) { const n = +p.n, u = b.map((_, i) => (i >= n - 1 ? hh(b, i, n) : null)), d = b.map((_, i) => (i >= n - 1 ? ll(b, i, n) : null));
        return { lines: [{ name: '上', color: '#26c6da', vals: u }, { name: '中', color: '#7d8494', vals: u.map((v, i) => (v == null ? null : (v + d[i]) / 2)), dash: true }, { name: '下', color: '#26c6da', vals: d }] }; } },
    KC: { name: '肯特納', params: [{ k: 'n', label: '週期', v: 20 }, { k: 'm', label: 'ATR 倍數', v: 2 }],
      calc(b, p) { const m = ema(b.map((x) => x.c), +p.n), a = smma(tr(b), +p.n);
        return { lines: [{ name: 'KC', color: '#f5a524', vals: m }, { name: '+', color: '#d65bd6', vals: m.map((v, i) => (v == null || a[i] == null ? null : v + p.m * a[i])) }, { name: '-', color: '#3d8bfd', vals: m.map((v, i) => (v == null || a[i] == null ? null : v - p.m * a[i])) }] }; } },
    HMA: { name: 'HMA', params: [{ k: 'n', label: '週期', v: 21 }],
      calc(b, p) { const n = +p.n, c = b.map((x) => x.c), w1 = wma(c, Math.max(1, Math.round(n / 2))), w2 = wma(c, n);
        return { lines: [{ name: 'HMA' + n, color: '#ee5253', vals: wma(w1.map((v, i) => (v == null || w2[i] == null ? null : 2 * v - w2[i])), Math.max(1, Math.round(Math.sqrt(n)))) }] }; } },
    ENGULF: { name: '吞噬K', params: [{ k: 'trend', label: '前面要有幾根同方向（0=不限）', v: 3 }],
      calc(b, p) { // 多頭吞噬：前一根黑K，這根紅K的實體整個包住它；空頭吞噬反過來
        const n = +p.trend, marks = [];
        for (let i = 1; i < b.length; i++) {
          const x = b[i], y = b[i - 1], up = x.c > x.o && y.c < y.o && x.c >= y.o && x.o <= y.c && x.c - x.o > y.o - y.c;
          const dn = x.c < x.o && y.c > y.o && x.o >= y.c && x.c <= y.o && x.o - x.c > y.c - y.o;
          if (!up && !dn) continue;
          if (n > 0 && i > n) { const ch = b[i - 1].c - b[i - 1 - n].c; if ((up && ch >= 0) || (dn && ch <= 0)) continue; } // 跌一段後的多頭吞噬、漲一段後的空頭吞噬才算
          marks.push({ i, up });
        }
        return { lines: [], marks };
      } },
    VPVR: { name: '量分布', params: [{ k: 'rows', label: '分幾格', v: 40 }, { k: 'va', label: '價值區 %', v: 70 }],
      calc() { return { lines: [], profile: true }; } },
  };

  // 成交量分布：畫面上這段K棒，每個價位區間累積多少量（K棒的量平均分到它的高低區間）
  function profile(b, rows, vaPct) {
    if (!b.length) return null;
    let lo = Infinity, hi = -Infinity; b.forEach((x) => { lo = Math.min(lo, x.l); hi = Math.max(hi, x.h); });
    if (!(hi > lo)) return null;
    const step = (hi - lo) / rows, up = new Array(rows).fill(0), dn = new Array(rows).fill(0);
    b.forEach((x) => {
      const a = Math.max(0, Math.min(rows - 1, Math.floor((x.l - lo) / step))), z = Math.max(0, Math.min(rows - 1, Math.floor((x.h - lo) / step))), v = x.v / (z - a + 1);
      for (let k = a; k <= z; k++) (x.c >= x.o ? up : dn)[k] += v;
    });
    const tot = up.map((v, k) => v + dn[k]), sum = tot.reduce((s, v) => s + v, 0); if (!sum) return null;
    const poc = tot.indexOf(Math.max(...tot)); let a = poc, z = poc, acc = tot[poc];
    while (acc < (sum * vaPct) / 100 && (a > 0 || z < rows - 1)) { const na = a > 0 ? tot[a - 1] : -1, nz = z < rows - 1 ? tot[z + 1] : -1; if (nz >= na) acc += tot[++z]; else acc += tot[--a]; }
    return { lo, step, up, dn, tot, poc, va: [a, z], max: tot[poc] };
  }

  // 波動範圍（扇形）：用過去報酬的波動度估算未來 h 根 K 棒的可能區間。漂移設為 0，只畫範圍、不猜方向
  function fan(b, h, look) {
    const c = b.map((x) => x.c), n = Math.min(look, c.length - 1);
    if (n < 30) return null;
    const r = []; for (let i = c.length - n; i < c.length; i++) if (c[i - 1] > 0 && c[i] > 0) r.push(Math.log(c[i] / c[i - 1]));
    const m = r.reduce((s, x) => s + x, 0) / r.length, sd = Math.sqrt(r.reduce((s, x) => s + (x - m) ** 2, 0) / (r.length - 1));
    const p0 = c[c.length - 1], at = (z) => Array.from({ length: h + 1 }, (_, k) => p0 * Math.exp(z * sd * Math.sqrt(k)));
    return { sd, p0, n: r.length, bands: [{ z: 1.645, p: 95 }, { z: 0.674, p: 75 }, { z: 0, p: 50 }, { z: -0.674, p: 25 }, { z: -1.645, p: 5 }].map((x) => ({ ...x, vals: at(x.z) })) };
  }

  // 副圖指標
  const SUB = {
    VOL: { name: 'VOL', params: [{ k: 'm1', label: '均量1', v: 5 }, { k: 'm2', label: '均量2', v: 10 }],
      calc(b, p, ctx) { const v = b.map((x) => x.v / ctx.volDiv); return { hist: v.map((x, i) => ({ v: x, up: b[i].c >= b[i].o })), volume: true, lines: [{ name: 'MA' + p.m1, color: C[0], vals: sma(v, +p.m1) }, { name: 'MA' + p.m2, color: C[1], vals: sma(v, +p.m2) }], label: ctx.volDiv > 1 ? '量(張)' : '量' }; } },
    MACD: { name: 'MACD', params: [{ k: 'f', label: '快線', v: 12 }, { k: 's', label: '慢線', v: 26 }, { k: 'sig', label: '訊號', v: 9 }],
      calc(b, p) { const c = b.map((x) => x.c), f = ema(c, +p.f), s = ema(c, +p.s), dif = c.map((_, i) => f[i] - s[i]), dea = ema(dif, +p.sig), h = dif.map((v, i) => (v - dea[i]) * 2);
        return { hist: h.map((v) => ({ v, up: v >= 0 })), lines: [{ name: 'DIF', color: C[0], vals: dif }, { name: 'DEA', color: C[1], vals: dea }], label: 'OSC' }; } },
    KD: { name: 'KD', params: [{ k: 'n', label: 'RSV週期', v: 9 }, { k: 'k', label: 'K平滑', v: 3 }, { k: 'd', label: 'D平滑', v: 3 }],
      calc(b, p) { const n = +p.n; let k = 50, d = 50; const K = [], D = [], J = [];
        b.forEach((x, i) => { const H = hh(b, i, n), L = ll(b, i, n), rsv = H === L ? 50 : ((x.c - L) / (H - L)) * 100; k = ((p.k - 1) * k + rsv) / p.k; d = ((p.d - 1) * d + k) / p.d; const ok = i >= n - 1; K.push(ok ? k : null); D.push(ok ? d : null); J.push(ok ? 3 * k - 2 * d : null); });
        return { lines: [{ name: 'K', color: C[0], vals: K }, { name: 'D', color: C[1], vals: D }, { name: 'J', color: C[2], vals: J }], guides: [80, 20] }; } },
    RSI: { name: 'RSI', params: [{ k: 'periods', label: '週期（逗號分隔）', v: '6,12,24' }],
      calc(b, p) { const c = b.map((x) => x.c);
        const one = (n) => { const up = c.map((v, i) => (i ? Math.max(v - c[i - 1], 0) : null)), dn = c.map((v, i) => (i ? Math.max(c[i - 1] - v, 0) : null)), su = smma(up, n), sd = smma(dn, n); return su.map((u, i) => (u == null ? null : sd[i] === 0 ? 100 : 100 - 100 / (1 + u / sd[i]))); };
        return { lines: String(p.periods).split(',').map((s) => +s).filter((n) => n > 0).map((n, i) => ({ name: 'RSI' + n, color: C[i], vals: one(n) })), guides: [70, 30] }; } },
    BIAS: { name: 'BIAS', params: [{ k: 'periods', label: '週期', v: '6,12,24' }],
      calc(b, p) { const c = b.map((x) => x.c); return { lines: String(p.periods).split(',').map((s) => +s).map((n, i) => { const m = sma(c, n); return { name: 'BIAS' + n, color: C[i], vals: m.map((v, j) => (v == null ? null : ((c[j] - v) / v) * 100)) }; }), guides: [0] }; } },
    WR: { name: 'W%R', params: [{ k: 'periods', label: '週期', v: '10,6' }],
      calc(b, p) { return { lines: String(p.periods).split(',').map((s) => +s).map((n, i) => ({ name: 'WR' + n, color: C[i], vals: b.map((x, j) => { if (j < n - 1) return null; const H = hh(b, j, n), L = ll(b, j, n); return H === L ? -50 : ((H - x.c) / (H - L)) * -100; }) })), guides: [-20, -80] }; } },
    CCI: { name: 'CCI', params: [{ k: 'n', label: '週期', v: 14 }],
      calc(b, p) { const n = +p.n, tp = b.map((x) => (x.h + x.l + x.c) / 3), m = sma(tp, n);
        return { lines: [{ name: 'CCI', color: C[0], vals: tp.map((v, i) => { if (m[i] == null) return null; let md = 0; for (let j = i - n + 1; j <= i; j++) md += Math.abs(tp[j] - m[i]); md /= n; return md ? (v - m[i]) / (0.015 * md) : 0; }) }], guides: [100, -100] }; } },
    DMI: { name: 'DMI', params: [{ k: 'n', label: '週期', v: 14 }, { k: 'adx', label: 'ADX平滑', v: 6 }],
      calc(b, p) { const n = +p.n, T = smma(tr(b), n);
        const pdm = b.map((x, i) => (i ? ((x.h - b[i - 1].h > b[i - 1].l - x.l && x.h - b[i - 1].h > 0) ? x.h - b[i - 1].h : 0) : 0));
        const mdm = b.map((x, i) => (i ? ((b[i - 1].l - x.l > x.h - b[i - 1].h && b[i - 1].l - x.l > 0) ? b[i - 1].l - x.l : 0) : 0));
        const P = smma(pdm, n), M = smma(mdm, n), pdi = P.map((v, i) => (v == null || !T[i] ? null : (v / T[i]) * 100)), mdi = M.map((v, i) => (v == null || !T[i] ? null : (v / T[i]) * 100));
        const dx = pdi.map((v, i) => (v == null || mdi[i] == null || v + mdi[i] === 0 ? null : (Math.abs(v - mdi[i]) / (v + mdi[i])) * 100));
        return { lines: [{ name: '+DI', color: C[0], vals: pdi }, { name: '-DI', color: C[1], vals: mdi }, { name: 'ADX', color: C[2], vals: smma(dx, +p.adx) }] }; } },
    OBV: { name: 'OBV', params: [{ k: 'm', label: '均線', v: 30 }],
      calc(b, p) { let s = 0; const o = b.map((x, i) => (s += i ? Math.sign(x.c - b[i - 1].c) * x.v : 0)); return { lines: [{ name: 'OBV', color: C[0], vals: o }, { name: 'MA' + p.m, color: C[1], vals: sma(o, +p.m) }], volume: true }; } },
    ATR: { name: 'ATR', params: [{ k: 'n', label: '週期', v: 14 }], calc(b, p) { return { lines: [{ name: 'ATR', color: C[0], vals: smma(tr(b), +p.n) }] }; } },
    ROC: { name: 'ROC', params: [{ k: 'n', label: '週期', v: 12 }, { k: 'm', label: '均線', v: 6 }],
      calc(b, p) { const n = +p.n, r = b.map((x, i) => (i >= n ? ((x.c - b[i - n].c) / b[i - n].c) * 100 : null)); return { lines: [{ name: 'ROC', color: C[0], vals: r }, { name: 'MA', color: C[1], vals: sma(r, +p.m) }], guides: [0] }; } },
    MTM: { name: 'MTM', params: [{ k: 'n', label: '週期', v: 12 }, { k: 'm', label: '均線', v: 6 }],
      calc(b, p) { const n = +p.n, r = b.map((x, i) => (i >= n ? x.c - b[i - n].c : null)); return { lines: [{ name: 'MTM', color: C[0], vals: r }, { name: 'MA', color: C[1], vals: sma(r, +p.m) }], guides: [0] }; } },
    PSY: { name: 'PSY', params: [{ k: 'n', label: '週期', v: 12 }],
      calc(b, p) { const n = +p.n, up = b.map((x, i) => (i && x.c > b[i - 1].c ? 1 : 0)); return { lines: [{ name: 'PSY', color: C[0], vals: b.map((_, i) => { if (i < n) return null; let s = 0; for (let j = i - n + 1; j <= i; j++) s += up[j]; return (s / n) * 100; }) }], guides: [75, 25] }; } },
    TRIX: { name: 'TRIX', params: [{ k: 'n', label: '週期', v: 12 }, { k: 'm', label: '均線', v: 9 }],
      calc(b, p) { const e = ema(ema(ema(b.map((x) => x.c), +p.n), +p.n), +p.n), t = e.map((v, i) => (i && e[i - 1] ? ((v - e[i - 1]) / e[i - 1]) * 100 : null)); return { lines: [{ name: 'TRIX', color: C[0], vals: t }, { name: 'MA', color: C[1], vals: sma(t, +p.m) }], guides: [0] }; } },
    DMA: { name: 'DMA', params: [{ k: 's', label: '短', v: 10 }, { k: 'l', label: '長', v: 50 }, { k: 'm', label: '均線', v: 10 }],
      calc(b, p) { const c = b.map((x) => x.c), s = sma(c, +p.s), l = sma(c, +p.l), d = s.map((v, i) => (v == null || l[i] == null ? null : v - l[i])); return { lines: [{ name: 'DDD', color: C[0], vals: d }, { name: 'AMA', color: C[1], vals: sma(d, +p.m) }], guides: [0] }; } },
    STRSI: { name: 'StochRSI', params: [{ k: 'r', label: 'RSI 週期', v: 14 }, { k: 's', label: '隨機週期', v: 14 }, { k: 'k', label: 'K 平滑', v: 3 }, { k: 'd', label: 'D 平滑', v: 3 }],
      calc(b, p) { const c = b.map((x) => x.c), r = +p.r, s = +p.s;
        const up = c.map((v, i) => (i ? Math.max(v - c[i - 1], 0) : null)), dn = c.map((v, i) => (i ? Math.max(c[i - 1] - v, 0) : null)), su = smma(up, r), sd = smma(dn, r);
        const rsi = su.map((u, i) => (u == null ? null : sd[i] === 0 ? 100 : 100 - 100 / (1 + u / sd[i])));
        const st = rsi.map((v, i) => { if (v == null || i < s - 1 || rsi[i - s + 1] == null) return null; let H = -Infinity, L = Infinity; for (let j = i - s + 1; j <= i; j++) { H = Math.max(H, rsi[j]); L = Math.min(L, rsi[j]); } return H === L ? 50 : ((v - L) / (H - L)) * 100; });
        const K = sma(st, +p.k); return { lines: [{ name: 'K', color: C[0], vals: K }, { name: 'D', color: C[1], vals: sma(K, +p.d) }], guides: [80, 20] }; } },
    MFI: { name: 'MFI', params: [{ k: 'n', label: '週期', v: 14 }],
      calc(b, p) { const n = +p.n, tp = b.map((x) => (x.h + x.l + x.c) / 3);
        return { lines: [{ name: 'MFI', color: C[0], vals: b.map((_, i) => { if (i < n) return null; let pos = 0, neg = 0; for (let j = i - n + 1; j <= i; j++) { const f = tp[j] * b[j].v; if (tp[j] > tp[j - 1]) pos += f; else if (tp[j] < tp[j - 1]) neg += f; } return neg ? 100 - 100 / (1 + pos / neg) : 100; }) }], guides: [80, 20] }; } },
    VR: { name: 'VR', params: [{ k: 'n', label: '週期', v: 26 }],
      calc(b, p) { const n = +p.n; return { lines: [{ name: 'VR', color: C[0], vals: b.map((_, i) => { if (i < n) return null; let u = 0, d = 0, f = 0; for (let j = i - n + 1; j <= i; j++) { const ch = b[j].c - b[j - 1].c; if (ch > 0) u += b[j].v; else if (ch < 0) d += b[j].v; else f += b[j].v; } return d + f / 2 ? ((u + f / 2) / (d + f / 2)) * 100 : null; }) }], guides: [150, 70] }; } },
  };

  // 參數（存在 localStorage）
  let params = {};
  try { params = JSON.parse(localStorage.getItem('tw.indParams') || '{}'); } catch {}
  function get(kind, key) {
    const def = (kind === 'main' ? MAIN : SUB)[key]; const o = {};
    def.params.forEach((x) => (o[x.k] = params[key]?.[x.k] ?? x.v)); return o;
  }
  function set(key, obj) { params[key] = obj; try { localStorage.setItem('tw.indParams', JSON.stringify(params)); } catch {} }
  function reset(key) { delete params[key]; try { localStorage.setItem('tw.indParams', JSON.stringify(params)); } catch {} }
  return { MAIN, SUB, fan, profile, get, set, reset, sma, ema };
})();
