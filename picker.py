"""AI 選股：規則評分 + 投資組合回測（研究與實盤共用）。

只用日 K（開高低收量）計算因子，每個再平衡日以收盤資料打分數、隔天開盤成交，避免偷看未來。
策略 = 篩選條件 + 排序分數 + 持股檔數 + 再平衡頻率 + 停損 + 大盤濾網。
"""
import math

# ---------------- 因子 ----------------


def _sma(a, n):
    out, s = [None] * len(a), 0.0
    for i, v in enumerate(a):
        s += v
        if i >= n:
            s -= a[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def _rsi(c, n=14):
    out, g, l = [None] * len(c), 0.0, 0.0
    for i in range(1, len(c)):
        d = c[i] - c[i - 1]
        up, dn = max(d, 0), max(-d, 0)
        if i <= n:
            g += up / n; l += dn / n
        else:
            g = (g * (n - 1) + up) / n; l = (l * (n - 1) + dn) / n
        if i >= n:
            out[i] = 100 - 100 / (1 + g / l) if l else 100
    return out


def features(bars):
    """回傳每一天的因子 dict 陣列（資料不足的天數為 None）。"""
    c = [b["c"] for b in bars]; h = [b["h"] for b in bars]; lo = [b["l"] for b in bars]; v = [b.get("v") or 0 for b in bars]
    n = len(c)
    ma5, ma10 = _sma(c, 5), _sma(c, 10)
    ma20, ma50, ma60, ma120, ma150, ma200 = _sma(c, 20), _sma(c, 50), _sma(c, 60), _sma(c, 120), _sma(c, 150), _sma(c, 200)
    v5, v50, v60 = _sma(v, 5), _sma(v, 50), _sma(v, 60)
    tr = [h[0] - lo[0]] + [max(h[i], c[i - 1]) - min(lo[i], c[i - 1]) for i in range(1, n)]
    atr = _sma(tr, 14)
    rsi, rsi2 = _rsi(c), _rsi(c, 2)
    rets = [0.0] + [(c[i] / c[i - 1] - 1) if c[i - 1] else 0 for i in range(1, n)]
    out = [None] * n
    for i in range(n):
        if i < 250:
            continue
        r = lambda k: c[i] / c[i - k] - 1 if c[i - k] else 0
        win = rets[i - 59:i + 1]
        m = sum(win) / 60
        vol = math.sqrt(sum((x - m) ** 2 for x in win) / 60) * math.sqrt(252)
        hi250 = max(h[i - 249:i + 1]); lo250 = min(lo[i - 249:i + 1])
        out[i] = {
            "c": c[i], "r5": r(5), "r20": r(20), "r60": r(60), "r120": r(120), "r250": r(250),
            "mom121": (c[i - 20] / c[i - 250] - 1) if c[i - 250] else 0,
            "ma20": ma20[i], "ma50": ma50[i], "ma60": ma60[i], "ma120": ma120[i], "ma150": ma150[i], "ma200": ma200[i],
            "ma200_ago": ma200[i - 21], "lo": c[i] / lo250 if lo250 else 0,
            "vr": (v5[i] / v60[i]) if v60[i] else 1, "vol": vol or 1e-9, "rsi": rsi[i],
            "hi": c[i] / hi250 if hi250 else 0, "liq": (v60[i] or 0) * c[i],
            # 短線用：5、10 日線、2 日 RSI、前 20 天最高價（不含今天）
            "ma5": ma5[i], "ma10": ma10[i], "rsi2": rsi2[i], "h20": max(h[i - 20:i]),
            # 短線用：今天高低、ATR（佔股價比例）、今天量 ÷ 50 日均量、收盤在當天區間的位置（IBS）、
            # 前 10 天高點與區間寬度（盤整有多緊）、昨天高點、5 天前的 20 日報酬與 20 日線（看動能與均線方向）
            "h": h[i], "l": lo[i], "atr": (atr[i] / c[i]) if c[i] and atr[i] else 0.02,
            "vd": (v[i] / v50[i]) if v50[i] else 1, "ibs": (c[i] - lo[i]) / (h[i] - lo[i]) if h[i] > lo[i] else 0.5,
            "h10": max(h[i - 10:i]), "rng10": max(h[i - 10:i]) / min(lo[i - 10:i]) - 1 if min(lo[i - 10:i]) else 1,
            "ph": h[i - 1], "r20_5": (c[i - 5] / c[i - 25] - 1) if c[i - 25] else 0, "ma20_5": ma20[i - 5],
            # 跳空（今天開盤 ÷ 昨天收盤）、昨天的 2 日 RSI、前一年最高價（不含今天，用來判斷收盤創一年新高）
            "gap": (bars[i]["o"] / c[i - 1] - 1) if c[i - 1] and bars[i].get("o") else 0, "rsi2p": rsi2[i - 1],
            "h250p": max(h[i - 250:i]),
            # 7 日收盤最低／最高（Connors Double 7s）、連續幾天高點與低點都比前一天低（3 日高低點法，最多算到 5）
            "cmin7": min(c[i - 6:i + 1]), "cmax7": max(c[i - 6:i + 1]),
            "lower": next((k for k in range(5) if not (h[i - k] < h[i - k - 1] and lo[i - k] < lo[i - k - 1])), 5),
        }
    return out


# ---------------- 候選策略 ----------------
# 每個策略：filt(f) 決定能不能入選，score(f) 越大越好
def _up(f):
    return f["c"] > f["ma60"] > f["ma120"]


def _stage2(f):
    """Minervini 趨勢模板：股價 > 50 > 150 > 200 日線、200 日線一個月來上升、比一年低點高 30% 以上、距一年高點 25% 以內。"""
    return (f["c"] > f["ma50"] > f["ma150"] > f["ma200"] and f["ma200_ago"] and f["ma200"] > f["ma200_ago"]
            and f["lo"] >= 1.3 and f["hi"] >= 0.75)


STRATS = {
    "mom6": {"name": "半年動能", "desc": "過去 120 天漲最多", "filt": lambda f: True, "score": lambda f: f["r120"]},
    "mom12": {"name": "12-1 動能", "desc": "過去一年（扣掉最近一個月）漲最多", "filt": lambda f: True, "score": lambda f: f["mom121"]},
    "trend_mom": {"name": "多頭排列＋季動能", "desc": "股價 > 季線 > 半年線，挑近 60 天最強", "filt": _up, "score": lambda f: f["r60"]},
    "breakout": {"name": "一年新高突破", "desc": "距一年高點 3% 內且量增，挑近 20 天最強", "filt": lambda f: f["hi"] >= 0.97 and f["vr"] > 1.2, "score": lambda f: f["r20"]},
    "lowvol_mom": {"name": "低波動動能", "desc": "半年報酬 ÷ 波動度，漲得穩的優先", "filt": lambda f: f["r120"] > 0, "score": lambda f: f["r120"] / f["vol"]},
    "pullback": {"name": "多頭拉回", "desc": "長期多頭中 RSI 跌到 45 以下，挑短線跌最多", "filt": lambda f: _up(f) and (f["rsi"] or 50) < 45, "score": lambda f: -f["r5"]},
    "reversal": {"name": "短線反轉", "desc": "近 5 天跌最多（均值回歸）", "filt": lambda f: True, "score": lambda f: -f["r5"]},
    "vol_surge": {"name": "量增轉強", "desc": "5 日均量 > 60 日均量 1.5 倍且上漲，挑近 20 天最強", "filt": lambda f: f["vr"] > 1.5 and f["r5"] > 0, "score": lambda f: f["r20"]},
    "near_high": {"name": "貼近新高", "desc": "離一年高點最近、且在多頭排列", "filt": _up, "score": lambda f: f["hi"]},
    "stage2": {"name": "第二階段趨勢模板", "desc": "Minervini 趨勢模板（均線多頭排列、200 日線上升、離低點遠、近高點），挑相對強度最高",
               "filt": _stage2, "score": lambda f: 0.4 * f["r60"] + 0.3 * f["r120"] + 0.3 * f["r250"]},
    "composite": {"name": "綜合評分", "desc": "半年動能 + 月動能 + 多頭排列 − 波動度（各自排名後加總）", "filt": lambda f: f["c"] > f["ma200"], "score": None},
}


def rs_score(f):
    """相對強度原始分數（IBD 式：近 3 個月權重較高的多期間報酬）。"""
    return 0.4 * f["r60"] + 0.3 * f["r120"] + 0.3 * f["r250"]


def rank_rs(feats_today):
    """同一天所有股票的相對強度排名（0～100，100 最強），寫進 f["rs"]。"""
    fs = [f for f in feats_today.values() if f]
    for k, f in enumerate(sorted(fs, key=rs_score)):
        f["rs"] = 100 * k / max(1, len(fs) - 1)


def bench_r5_map(bench):
    """大盤（基準 ETF）每天的近 5 日報酬：{日: 報酬}，短線規則判斷「大盤是不是在回檔」用。"""
    c = [b["c"] for b in bench or []]
    return {b["t"] // 86400: c[i] / c[i - 5] - 1 for i, b in enumerate(bench or []) if i >= 5 and c[i - 5]}


def add_rs(data, feats, bench=None):
    """回測用：每個交易日各算一次全股票池的相對強度排名；有給大盤時順便標上當天大盤近 5 日報酬（mr5）。"""
    mr = bench_r5_map(bench) if bench else {}
    by_day = {}
    for c, bars in data.items():
        for i, b in enumerate(bars):
            f = feats[c][i]
            if f:
                if mr:
                    f["mr5"] = mr.get(b["t"] // 86400)
                by_day.setdefault(b["t"] // 86400, {})[c] = f
    for d in by_day.values():
        rank_rs(d)


def _rank_pct(vals):
    order = sorted(range(len(vals)), key=lambda i: vals[i])
    out = [0.0] * len(vals)
    for r, i in enumerate(order):
        out[i] = r / max(1, len(vals) - 1)
    return out


def pick(feats_today, strat_key, top, min_liq=0):
    """feats_today: {code: f}。回傳依分數排序的 [(code, score)]。"""
    st = STRATS[strat_key]
    cand = [(c, f) for c, f in feats_today.items() if f and f["liq"] >= min_liq and f["ma200"] and st["filt"](f)]
    if not cand:
        return []
    if st["score"] is None:  # 綜合評分：排名加總
        a = _rank_pct([f["r120"] for _, f in cand]); b = _rank_pct([f["r20"] for _, f in cand])
        t = [1.0 if _up(f) else 0.0 for _, f in cand]; v = _rank_pct([f["vol"] for _, f in cand])
        sc = [a[i] + 0.5 * b[i] + 0.5 * t[i] - 0.5 * v[i] for i in range(len(cand))]
    else:
        sc = [st["score"](f) for _, f in cand]
    ranked = sorted(zip([c for c, _ in cand], sc), key=lambda x: -x[1])
    return ranked[:top] if top else ranked


# ---------------- 大盤濾網 ----------------
REGIMES = {
    "none": "不看大盤",
    "ma200": "大盤跌破 200 日線就空手",
    "breadth": "股票池站上 50、200 日線的比例平均低於 40% 就空手",
    "ftd": "大盤跌破 200 日線就空手，但出現追蹤日（底部確認）就提早進場",
}
FTD_GAIN = 0.0125  # 追蹤日：反彈第 4～10 天、漲 1.25% 以上且量比前一天大


def regime_mode(v):
    if v is True:
        return "ma200"
    if not v:
        return "none"
    return v if v in REGIMES else "ma200"


def market_state(bench):
    """逐日的大盤狀態。回傳 list，每天 {below, ftd_off, label, day1, ftd}。
    追蹤日（O'Neil Follow-Through Day）：跌破 200 日線後進入修正；修正中第一個收漲的日子是反彈第 1 天，
    第 4～10 天出現大漲（≥1.25%）且量增就是追蹤日，確認底部、可以提早進場；之後跌破修正低點代表反彈失敗，重新空手。"""
    c = [b["c"] for b in bench]; l = [b["l"] for b in bench]; v = [b.get("v") or 0 for b in bench]
    ma = _sma(c, 200)
    out, corr, low, day1, ftd = [], False, None, None, None
    for i in range(len(c)):
        if ma[i] is None or i == 0:
            out.append({"below": False, "ftd_off": False, "label": "資料不足"}); continue
        below = c[i] < ma[i]
        if not below:
            corr, low, day1, ftd = False, None, None, None
            label = "多頭：大盤在 200 日線之上"
        else:
            if not corr:
                corr, low, day1, ftd = True, l[i], None, None
            if l[i] < low:  # 破修正低點：反彈嘗試或追蹤日都失效
                low, day1 = l[i], None
                if ftd is not None:
                    ftd = None
            if ftd is None:
                if day1 is None and c[i] > c[i - 1]:
                    day1 = i
                elif day1 is not None and 3 <= i - day1 <= 9 and c[i - 1] and c[i] / c[i - 1] - 1 >= FTD_GAIN and v[i] > v[i - 1] > 0:
                    ftd = i
                elif day1 is not None and i - day1 > 9:
                    day1 = None if c[i] <= c[i - 1] else i  # 超過第 10 天還沒追蹤日：重新計算反彈
            if ftd is not None:
                label = f"修正中，但已出現追蹤日（第 {ftd - day1 + 1} 天），底部確認"
            elif day1 is not None:
                label = f"修正中：反彈嘗試第 {i - day1 + 1} 天，等待追蹤日（第 4～10 天大漲 1.25% 以上且量增）"
            else:
                label = "修正中：大盤在 200 日線之下，還沒有反彈嘗試"
        out.append({"below": below, "ftd_off": below and ftd is None, "label": label, "day1": day1, "ftd": ftd})
    return out


def breadth_map(data, feats):
    """每天股票池站上 50 日線、200 日線的比例：{day: (p50, p200)}。"""
    cnt = {}
    for code, bars in data.items():
        fs = feats[code]
        for b, f in zip(bars, fs):
            if not f or not f.get("ma50") or not f.get("ma200"):
                continue
            d = b["t"] // 86400
            x = cnt.setdefault(d, [0, 0, 0])
            x[0] += f["c"] > f["ma50"]; x[1] += f["c"] > f["ma200"]; x[2] += 1
    return {d: (a / n, b / n) for d, (a, b, n) in cnt.items() if n >= 10}


def breadth_off(p):
    return p is not None and (p[0] + p[1]) / 2 < 0.4


def risk_off(mode, st, br):
    """st: market_state 當天、br: 廣度 (p50, p200)。"""
    if mode == "ma200":
        return bool(st and st["below"])
    if mode == "ftd":
        return bool(st and st["ftd_off"])
    if mode == "breadth":
        return breadth_off(br)
    return False


_ctx_cache = {}


def _ctx(data, feats, bench):
    """同一份資料重複回測時共用的索引與大盤狀態（研究會跑幾萬次回測）。"""
    key = (id(data), id(feats), id(bench))
    if key not in _ctx_cache:
        _ctx_cache.clear()
        _ctx_cache[key] = {
            "idx": {c: {b["t"] // 86400: i for i, b in enumerate(bars)} for c, bars in data.items()},
            "bidx": {b["t"] // 86400: i for i, b in enumerate(bench)},
            "ms": market_state(bench), "br": breadth_map(data, feats),
        }
    return _ctx_cache[key]


def reasons(f):
    """給人看的入選理由。"""
    out = []
    if f["c"] > f["ma60"] > f["ma120"]:
        out.append("多頭排列（股價 > 季線 > 半年線）")
    out.append(f"半年 {f['r120'] * 100:+.1f}%、近一月 {f['r20'] * 100:+.1f}%")
    if f["hi"] >= 0.97:
        out.append("貼近一年新高")
    if f["vr"] > 1.3:
        out.append(f"量能放大 {f['vr']:.1f} 倍")
    if f["rsi"] is not None:
        out.append(f"RSI {f['rsi']:.0f}")
    out.append(f"年化波動 {f['vol'] * 100:.0f}%")
    return "、".join(out)


# ---------------- 投資組合回測 ----------------
def tw_cost(code):
    etf = code.startswith("0")
    return 0.001425, 0.001425 + (0.001 if etf else 0.003)


def portfolio_backtest(data, feats, bench, cfg, start_t, end_t=None, capital=1_000_000):
    """data: {code: bars}（日 K），feats: {code: features}，bench: 大盤日 K。
    cfg: strat, top, keep（排名掉出前 top×keep 名才賣）, stop（%，0 不用）, regime（大盤濾網）, mkt。
    長線倉不固定調倉：每天收盤檢查，不再符合條件（掉出名次、大盤轉空）就隔天賣，有空位就補進前幾名。
    rebal 只留給舊設定相容（預設 1＝每天）。"""
    days = sorted({b["t"] // 86400 for bars in data.values() for b in bars if b["t"] >= start_t and (end_t is None or b["t"] <= end_t)})
    if len(days) < 10:
        return None
    ctx = _ctx(data, feats, bench)
    idx, bidx, ms, br = ctx["idx"], ctx["bidx"], ctx["ms"], ctx["br"]
    mode = regime_mode(cfg.get("regime"))
    slip = cfg.get("slip", 0.001)  # 每邊滑價（預設 0.1%；壓力測試會加大）
    cash, pos = float(capital), {}  # pos: code -> {qty, entry}
    pending, eq, trades, n_trades = None, [], [], 0
    stop = (cfg.get("stop") or 0) / 100
    top, rebal, keep = cfg["top"], cfg.get("rebal") or 1, cfg.get("keep") or 2
    tw = cfg.get("mkt", "tw") == "tw"
    for k, d in enumerate(days):
        # 1) 開盤執行前一天的調整
        if pending is not None:
            target = pending
            for code in list(pos):
                if code not in target:
                    i = idx[code].get(d)
                    if i is None:
                        continue
                    px = data[code][i]["o"]; p = pos.pop(code)
                    fee = (tw_cost(code)[1] if tw else 0) + slip
                    cash += p["qty"] * px * (1 - fee); n_trades += 1
                    trades.append((p["qty"] * px * (1 - fee)) / p["cost"] - 1)
            new = [c for c in target if c not in pos and idx[c].get(d) is not None]
            if new:
                val = cash + sum(p["qty"] * data[c][idx[c][d]]["o"] for c, p in pos.items() if idx[c].get(d) is not None)
                slot = val / top
                for code in new:
                    px = data[code][idx[code][d]]["o"]
                    fee = (tw_cost(code)[0] if tw else 0) + slip
                    amt = min(slot, cash)
                    qty = amt / (px * (1 + fee))  # 研究用：允許零股，避免高價股買不到
                    if qty * px < 1:
                        continue
                    cash -= qty * px * (1 + fee); pos[code] = {"qty": qty, "entry": px, "cost": qty * px * (1 + fee)}
                    n_trades += 1
            pending = None
        # 2) 盤中停損
        if stop:
            for code in list(pos):
                i = idx[code].get(d)
                if i is None:
                    continue
                b = data[code][i]; p = pos[code]
                if b["l"] <= p["entry"] * (1 - stop):
                    px = min(b["o"], p["entry"] * (1 - stop)); fee = (tw_cost(code)[1] if tw else 0) + slip
                    cash += p["qty"] * px * (1 - fee); pos.pop(code); n_trades += 1
                    trades.append((p["qty"] * px * (1 - fee)) / p["cost"] - 1)
        # 3) 收盤市值
        val = cash
        for code, p in pos.items():
            i = idx[code].get(d)
            if i is None:  # 當天沒資料（停牌）用最近一筆
                i = max((j for dd, j in idx[code].items() if dd <= d), default=None)
            if i is not None:
                val += p["qty"] * data[code][i]["c"]
        eq.append((d * 86400, val))
        # 4) 再平衡日：收盤打分數，隔天執行
        if k % rebal == 0 and k < len(days) - 1:
            bi = bidx.get(d)
            if mode != "none" and risk_off(mode, ms[bi] if bi is not None else None, br.get(d)):
                pending = []
            else:
                today = {c: feats[c][idx[c][d]] for c in data if idx[c].get(d) is not None}
                ranked = pick(today, cfg["strat"], 0, cfg.get("min_liq", 0))
                keep_zone = {c for c, _ in ranked[:top * keep]}  # 緩衝區：還在前 top×keep 名就續抱，減少換手
                hold = [c for c in pos if c in keep_zone][:top]
                pending = hold + [c for c, _ in ranked if c not in hold][:top - len(hold)]
    return {"equity": eq, "trades": n_trades, "closed": trades}


# ---------------- 短線（波段）：符合條件就進場，出場看訊號、停損、停利、最長持有天數 ----------------
# entry(f)：收盤符合就隔天開盤買；score(f)：同時太多檔符合時先買分數高的；exit(f)：收盤符合就隔天開盤賣
SWING = {
    "rsi2": {"name": "強勢股急跌", "desc": "股價在 200 日線上、2 日 RSI 跌到 10 以下（短線超賣）；收盤站回 5 日線就賣",
             "entry": lambda f: f["c"] > f["ma200"] and f["rsi2"] is not None and f["rsi2"] < 10, "score": lambda f: -f["rsi2"],
             "exit": lambda f: f["c"] > f["ma5"]},
    "pullback": {"name": "多頭拉回", "desc": "股價 > 季線 > 半年線、14 日 RSI 跌到 40 以下；RSI 回到 55 以上就賣",
                 "entry": lambda f: _up(f) and (f["rsi"] or 50) < 40, "score": lambda f: -f["r5"],
                 "exit": lambda f: (f["rsi"] or 0) > 55},
    "breakout": {"name": "20 日新高突破", "desc": "收盤突破前 20 天最高價、5 日均量是 60 日均量 1.5 倍以上、在 50 日線上；跌破 10 日線就賣",
                 "entry": lambda f: f["c"] > f["h20"] and f["vr"] > 1.5 and f["c"] > f["ma50"], "score": lambda f: f["r20"],
                 "exit": lambda f: f["c"] < f["ma10"]},
    "combo": {"name": "突破＋拉回", "desc": "20 日新高突破或多頭拉回任一成立就買（閒置資金比較少）；突破的跌破 10 日線賣、拉回的 RSI 回到 55 以上賣",
              "entry": lambda f: SWING["breakout"]["entry"](f) or SWING["pullback"]["entry"](f),
              "score": lambda f: f["r20"] if SWING["breakout"]["entry"](f) else -f["r5"] - 1,
              "exit": None},  # 依進場時符合的是哪一種，用那一種的出場條件
    # 以下參考公開的波段策略整理（Minervini、Kullamägi、Connors、George & Hwang 52 週高點研究等），用相對強度排名過濾
    "rs_break": {"name": "強勢股突破抱波段", "desc": "相對強度前 15%、收盤突破前 20 天最高價、當天量是 50 日均量 1.4 倍以上、在 50 日線上；抱到跌破 50 日線才賣（讓賺錢的部位跑）",
                 "entry": lambda f: f.get("rs", 0) >= 85 and f["c"] > f["h20"] and f["vd"] >= 1.4 and f["c"] > f["ma50"],
                 "score": lambda f: f.get("rs", 0), "exit": lambda f: f["c"] < f["ma50"]},
    "tight_break": {"name": "盤整收斂後突破", "desc": "均線多頭（股價 > 50 > 200 日線）、相對強度前 15%、前 10 天高低區間不到 4 倍 ATR，收盤帶量突破這段高點；抱到跌破 50 日線才賣",
                    "entry": lambda f: (f.get("rs", 0) >= 85 and f["c"] > f["ma50"] > f["ma200"] and f["rng10"] <= 4 * f["atr"]
                                        and f["c"] > f["h10"] and f["vd"] >= 1.3),
                    "score": lambda f: f.get("rs", 0), "exit": lambda f: f["c"] < f["ma50"]},
    "trend_pull": {"name": "強勢股回測月線", "desc": "相對強度前 15%、20 日線在 50 日線上且上升，拉回到 20 日線 1 個 ATR 內、收在當天區間上半部；跌破 50 日線就賣",
                   "entry": lambda f: (f.get("rs", 0) >= 85 and f["c"] > f["ma50"] and f["ma20"] > f["ma50"] and f["ma20_5"] and f["ma20"] > f["ma20_5"]
                                       and f["l"] <= f["ma20"] * (1 + f["atr"]) and f["c"] >= f["ma20"] and f["ibs"] >= 0.5),
                   "score": lambda f: f.get("rs", 0), "exit": lambda f: f["c"] < f["ma50"]},
    "rs_rsi2": {"name": "強勢股超賣反彈", "desc": "相對強度前 30%、在 200 日線上、2 日 RSI 跌到 10 以下；收盤高過前一天高點就賣（Connors 短線均值回歸，只做強勢股）",
                "entry": lambda f: f.get("rs", 0) >= 70 and f["c"] > f["ma200"] and f["rsi2"] is not None and f["rsi2"] < 10,
                "score": lambda f: f.get("rs", 0), "exit": lambda f: f["c"] > f["ph"]},
    "rs_rsi2_mkt": {"name": "大盤回檔買強勢股", "desc": "大盤（SPY）近 5 天是跌的，而且相對強度前 30%、在 200 日線上、2 日 RSI 跌到 10 以下；收盤高過前一天高點就賣（大家一起跌時，強勢股的超賣多半是被錯殺，比個股自己出事的急跌容易反彈）",
                    "entry": lambda f: f.get("rs", 0) >= 70 and f["c"] > f["ma200"] and f["rsi2"] is not None and f["rsi2"] < 10 and (f.get("mr5") is not None and f["mr5"] < 0),
                    "score": lambda f: f.get("rs", 0), "exit": lambda f: f["c"] > f["ph"]},
    "dip_buy": {"name": "多頭急跌買進", "desc": "股價在 200 日線上、5 天跌超過 8%（多頭中的恐慌賣壓）；收盤高過前一天高點就賣（同時有多檔時先買跌最多的）",
                "entry": lambda f: f["c"] > f["ma200"] and f["r5"] < -0.08,
                "score": lambda f: -f["r5"], "exit": lambda f: f["c"] > f["ph"]},
}


def stop_pct(v, f):
    """停損／移動停利距離：數字是 %，"a2" 這種是 2 倍 ATR（依進場前一天的波動，波動大的股票給比較寬的空間）。"""
    if not v:
        return 0
    try:
        if isinstance(v, str) and v.startswith("a"):
            return float(v[1:]) * ((f or {}).get("atr") or 0.02)
        return float(v) / 100
    except (TypeError, ValueError):
        return 0


def _swing_exit(rule_key, kind, f):
    if rule_key == "combo":
        return SWING[kind]["exit"](f)
    return SWING[rule_key]["exit"](f)


def _swing_kind(rule_key, f):
    if rule_key == "combo":
        return "breakout" if SWING["breakout"]["entry"](f) else "pullback"
    return rule_key


def swing_backtest(data, feats, bench, cfg, start_t, end_t=None, capital=1_000_000):
    """cfg: entry（SWING 的 key）, top（最多同時持有幾檔）, sl（停損 %）, tp（停利 %，0 不用）, hold（最多持有幾個交易日）,
    regime（大盤濾網：只擋新進場，已持有的照自己的條件出場）, mkt, slip。
    收盤判斷、隔天開盤成交；停損停利盤中觸價成交（同一天兩個都碰到當作先停損，保守估計）。"""
    days = sorted({b["t"] // 86400 for bars in data.values() for b in bars if b["t"] >= start_t and (end_t is None or b["t"] <= end_t)})
    if len(days) < 10:
        return None
    ctx = _ctx(data, feats, bench)
    idx, bidx, ms, br = ctx["idx"], ctx["bidx"], ctx["ms"], ctx["br"]
    rule = SWING[cfg["entry"]]
    mode = regime_mode(cfg.get("regime"))
    slip = cfg.get("slip", 0.001)
    tp, top, hold = (cfg.get("tp") or 0) / 100, cfg["top"], cfg["hold"]
    # 停損、移動停利（從進場後最高價回落這麼多就賣）：% 或 ATR 倍數，進場時依前一天的 ATR 決定每檔的距離
    sl_v, tr_v = cfg.get("sl") or 0, cfg.get("trail") or 0
    held_days = 0
    tw = cfg.get("mkt", "tw") == "tw"
    cash, pos, eq, closed, n_trades = float(capital), {}, [], [], 0
    sells, buys = [], []
    # park：閒置資金停在大盤 ETF（台股 0050、美股 SPY），要買股票時再賣掉；大盤濾網轉空時改拿現金
    park, pk, ro, last_bc = bool(cfg.get("park")), 0.0, False, None
    etf_buy = (0.001425 if tw else 0) + slip / 2
    etf_sell = (0.001425 + 0.001 if tw else 0) + slip / 2

    def sell(code, px):
        nonlocal cash, n_trades
        p = pos.pop(code); fee = (tw_cost(code)[1] if tw else 0) + slip
        cash += p["qty"] * px * (1 - fee); n_trades += 1
        closed.append((p["qty"] * px * (1 - fee)) / p["cost"] - 1)

    for d in days:
        # 1) 開盤：先賣後買
        for code in sells:
            i = idx[code].get(d)
            if code in pos and i is not None:
                sell(code, data[code][i]["o"])
        sells = []
        bi = bidx.get(d)
        bpx = bench[bi]["o"] if park and bi is not None else None
        if bpx:  # 先把 ETF 當現金用（不收費），買完股票後只對 ETF 的淨增減收手續費
            old_park = pk * bpx; cash += old_park; pk = 0.0
        if buys:
            val = cash + sum(p["qty"] * data[c][idx[c][d]]["o"] for c, p in pos.items() if idx[c].get(d) is not None)
            for code, kind, sf in buys:
                i = idx[code].get(d)
                if i is None or code in pos or len(pos) >= top:
                    continue
                px = data[code][i]["o"]; fee = (tw_cost(code)[0] if tw else 0) + slip
                amt = min(val / top, cash)
                qty = amt / (px * (1 + fee))
                if qty * px < 1:
                    continue
                cash -= qty * px * (1 + fee); pos[code] = {"qty": qty, "entry": px, "cost": qty * px * (1 + fee), "n": 0, "peak": px, "kind": kind,
                             "sl": stop_pct(sl_v, sf), "tr": stop_pct(tr_v, sf)}
                n_trades += 1
            buys = []
        if bpx:
            target = 0.0 if ro else cash
            delta = target - old_park
            fee = abs(delta) * (etf_buy if delta > 0 else etf_sell)
            pk = max(0.0, target - fee) / bpx
            cash -= target if target else 0.0
            if not target:
                cash -= fee
        # 2) 盤中停損、停利
        for code in list(pos):
            i = idx[code].get(d)
            if i is None:
                continue
            b, p = data[code][i], pos[code]
            sl, trail = p["sl"], p["tr"]
            if sl and b["l"] <= p["entry"] * (1 - sl):
                sell(code, min(b["o"], p["entry"] * (1 - sl)))
            elif trail and p["peak"] > p["entry"] and b["l"] <= p["peak"] * (1 - trail):  # 有賺過才啟動移動停利
                sell(code, min(b["o"], p["peak"] * (1 - trail)))
            elif tp and b["h"] >= p["entry"] * (1 + tp):
                sell(code, max(b["o"], p["entry"] * (1 + tp)))
            else:
                p["peak"] = max(p["peak"], b["h"])
        # 3) 收盤市值
        val = cash
        for code, p in pos.items():
            i = idx[code].get(d)
            if i is None:
                i = max((j for dd, j in idx[code].items() if dd <= d), default=None)
            if i is not None:
                val += p["qty"] * data[code][i]["c"]
        if park:
            bi = bidx.get(d)
            last_bc = bench[bi]["c"] if bi is not None else last_bc
            val += pk * (last_bc or 0)
        eq.append((d * 86400, val))
        held_days += len(pos) / top
        # 4) 收盤判斷：出場訊號、持有天數到了；有空位就找新的進場訊號
        for code, p in pos.items():
            i = idx[code].get(d)
            if i is None:
                continue
            p["n"] += 1
            f = feats[code][i]
            if p["n"] >= hold or (f and _swing_exit(cfg["entry"], p["kind"], f)):
                sells.append(code)
        free = top - (len(pos) - len(sells))
        bi = bidx.get(d)
        ro = mode != "none" and risk_off(mode, ms[bi] if bi is not None else None, br.get(d))
        if free > 0:
            if not ro:
                cand = []
                for code in data:
                    i = idx[code].get(d)
                    if i is None or code in pos:
                        continue
                    f = feats[code][i]
                    if f and f["ma200"] and f["liq"] >= cfg.get("min_liq", 0) and rule["entry"](f):
                        cand.append((rule["score"](f), code, _swing_kind(cfg["entry"], f), f))
                cand.sort(key=lambda x: (-x[0], x[1]))
                buys = [(c, k, f) for _, c, k, f in cand[:free]]
    # expo：平均資金使用率（%），短線常常空手，用來解釋為什麼多頭時跟不上全買
    return {"equity": eq, "trades": n_trades, "closed": closed, "expo": held_days / len(days) * 100}


def swing_signals(feats_today, cfg):
    """今天收盤符合進場條件的股票，依分數排序：[(code, score)]。"""
    rule = SWING[cfg["entry"]]
    cand = [(c, rule["score"](f)) for c, f in feats_today.items() if f and f["ma200"] and rule["entry"](f)]
    return sorted(cand, key=lambda x: -x[1])


def stats(eq, closed=None):
    if not eq or len(eq) < 2:
        return {}
    v = [x[1] for x in eq]
    rets = [v[i] / v[i - 1] - 1 for i in range(1, len(v)) if v[i - 1]]
    m = sum(rets) / len(rets); sd = math.sqrt(sum((r - m) ** 2 for r in rets) / len(rets)) or 1e-9
    peak, mdd = v[0], 0.0
    for x in v:
        peak = max(peak, x); mdd = min(mdd, x / peak - 1)
    yrs = max((eq[-1][0] - eq[0][0]) / 86400 / 365.25, 1 / 365)
    out = {"ret": (v[-1] / v[0] - 1) * 100, "cagr": ((v[-1] / v[0]) ** (1 / yrs) - 1) * 100, "mdd": mdd * 100, "sharpe": m / sd * math.sqrt(252)}
    if closed:
        out["win"] = sum(1 for r in closed if r > 0) / len(closed) * 100
    return out


def bench_equity(bench, start_t, end_t=None):
    pts = [(b["t"] // 86400 * 86400, b["c"]) for b in bench if b["t"] >= start_t and (end_t is None or b["t"] <= end_t)]
    return pts


def ew_equity(data, start_t, end_t=None):
    """等權重持有整個股票池（買進持有）：用來判斷選股有沒有比「隨便全買」好。"""
    days = sorted({b["t"] // 86400 for bars in data.values() for b in bars if b["t"] >= start_t and (end_t is None or b["t"] <= end_t)})
    base, last = {}, {}
    for c, bars in data.items():
        for b in bars:
            if b["t"] >= start_t:
                base[c] = b["c"]; break
    series = {c: {b["t"] // 86400: b["c"] for b in bars} for c, bars in data.items()}
    out = []
    for d in days:
        tot, n = 0.0, 0
        for c in base:
            px = series[c].get(d, last.get(c))
            if px:
                last[c] = px; tot += px / base[c]; n += 1
        out.append((d * 86400, tot / n if n else 1))
    return out
