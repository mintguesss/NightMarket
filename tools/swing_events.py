"""短線進場規則的事件研究：每個訊號各自模擬一筆交易（不限持股數，消掉「先買到哪檔」的運氣），
扣成本後跟「同樣天數隨便持有股票池」比，看規則本身有沒有優勢。資料切成前後兩半：前半找、後半驗證。
同一檔股票上一筆還沒出場前不重複進場（避免同一段行情重複計算）。

投資組合回測只持有 5～10 檔，挑到哪一檔有很大的運氣成分，參數小改結果就差很多；
事件研究用的是全部訊號的平均，比較能看出規則有沒有真的優勢。新的進場規則先在這裡過關，再放進 pick_research 的網格。

用法：py tools/swing_events.py [tw|us] [規則,規則...]
"""
import itertools
import math
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import picker as PK  # noqa: E402
import pick_research as R  # noqa: E402

COST = {"tw": 0.00785, "us": 0.002}  # 來回成本：台股手續費 ×2 + 證交稅 0.3% + 滑價；美股只算滑價
EXITS = [(sl, h) for sl, h in itertools.product((0, 8, "a2"), (5, 20, 60))]  # (停損, 最長持有天數)；出場訊號用規則自己的


def load(mkt):
    data, bench = R.load_data(mkt, R.universe(mkt))
    feats = {c: PK.features(b) for c, b in data.items()}
    PK.add_rs(data, feats, bench)
    return data, feats


def drift_by_half(data, mid):
    """股票池每天平均報酬（開盤到開盤），前後兩半各算一個，當作「隨便持有」的基準。"""
    out = {}
    for half in (0, 1):
        tot = cnt = 0
        for bars in data.values():
            for i in range(261, len(bars)):
                if (bars[i]["t"] // 86400 >= mid) == bool(half) and bars[i - 1]["o"]:
                    tot += bars[i]["o"] / bars[i - 1]["o"] - 1; cnt += 1
        out[half] = tot / cnt if cnt else 0
    return out


def simulate(data, feats, sigs, rule_key, sl, hold, cost, mid):
    """訊號隔天開盤買；盤中停損；收盤出場訊號或持有滿 hold 天就隔天開盤賣。回傳 [(淨報酬, 持有天數, 屬於哪一半)]。"""
    out, busy = [], {}
    for c, i in sigs:
        if busy.get(c, -1) >= i:
            continue
        bars, fs = data[c], feats[c]
        if i + 1 >= len(bars):
            continue
        e = bars[i + 1]["o"]; slp = PK.stop_pct(sl, fs[i]); kind = PK._swing_kind(rule_key, fs[i]); res = None
        for k in range(i + 1, min(len(bars), i + 1 + 250)):
            b = bars[k]
            if slp and b["l"] <= e * (1 - slp):
                res = (min(b["o"], e * (1 - slp)) / e - 1, k - i, k); break
            f = fs[k]
            if k - i >= hold or (f and PK._swing_exit(rule_key, kind, f)):
                if k + 1 < len(bars):
                    res = (bars[k + 1]["o"] / e - 1, k - i + 1, k + 1)
                break
        if res:
            busy[c] = res[2]
            out.append((res[0] - cost, res[1], int(bars[i]["t"] // 86400 >= mid)))
    return out


def summarize(trades, drift, half):
    t = [(r, n) for r, n, h in trades if h == half]
    if len(t) < 15:
        return None
    ex = [r - drift[half] * n for r, n in t]
    m = sum(ex) / len(ex); sd = math.sqrt(sum((x - m) ** 2 for x in ex) / len(ex)) or 1e-9
    return {"n": len(t), "excess": m * 100, "t": m / sd * math.sqrt(len(t)), "days": sum(n for _, n in t) / len(t),
            "win": sum(1 for r, _ in t if r > 0) / len(t) * 100}


def run(mkt, rules=None):
    data, feats = load(mkt)
    ts = sorted({b["t"] // 86400 for bars in data.values() for b in bars[260:]})
    mid = ts[len(ts) // 2]
    drift = drift_by_half(data, mid)
    print(f"[{mkt}] 前後切點 {time.strftime('%Y-%m-%d', time.gmtime(mid * 86400))}，股票池每天平均 前 {drift[0] * 100:.3f}% 後 {drift[1] * 100:.3f}%，來回成本 {COST[mkt] * 100:.2f}%")
    rows = []
    for key in rules or list(PK.SWING):
        rule = PK.SWING[key]
        sigs = sorted(((c, i) for c, bars in data.items() for i in range(260, len(bars))
                       if feats[c][i] and feats[c][i]["ma200"] and rule["entry"](feats[c][i])), key=lambda x: (x[1], x[0]))
        for sl, hold in EXITS:
            tr = simulate(data, feats, sigs, key, sl, hold, COST[mkt], mid)
            a, b = summarize(tr, drift, 0), summarize(tr, drift, 1)
            if not a or not b:
                continue
            rows.append((key, sl, hold, a, b))
            print(f"  {rule['name']:10s} 停損{sl!s:3s} 最多{hold:2d}天 | 前半 {a['n']:4d} 筆 每筆超額 {a['excess']:+5.2f}% (t {a['t']:+4.1f}) | "
                  f"後半 {b['n']:4d} 筆 每筆超額 {b['excess']:+5.2f}% (t {b['t']:+4.1f}) 平均 {b['days']:.0f} 天 勝率 {b['win']:.0f}%", flush=True)
    ok = [r for r in rows if r[3]["excess"] > 0 and r[4]["excess"] > 0]
    print(f"[{mkt}] 前後兩半都有正超額的設定：{len(ok)} / {len(rows)}")
    for key, sl, hold, a, b in sorted(ok, key=lambda r: -min(r[3]["t"], r[4]["t"]))[:10]:
        print(f"  {PK.SWING[key]['name']:10s} 停損{sl!s:3s} 最多{hold:2d}天  前半 {a['excess']:+.2f}%  後半 {b['excess']:+.2f}%")
    return rows


if __name__ == "__main__":
    for m in ([sys.argv[1]] if len(sys.argv) > 1 else ["tw", "us"]):
        run(m, sys.argv[2].split(",") if len(sys.argv) > 2 else None)
