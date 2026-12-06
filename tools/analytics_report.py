"""公開站／分享連結的使用統計報表。

資料來自 server.py 寫在 資料夾/analytics/ 的 req-*.jsonl（請求）、ev-*.jsonl（網頁操作事件）、agg-*.jsonl（高頻請求次數）。
執行：
    python tools/analytics_report.py              # 最近 7 天，印在畫面上
    python tools/analytics_report.py --days 30 --out analytics_report.md
    python tools/analytics_report.py --data D:/其他資料夾   # 資料夾不是預設位置時
    python tools/analytics_report.py --csv events.csv     # 另外把事件匯出成 CSV，丟進 Excel／pandas 自己分析
"""
import argparse
import collections
import csv
import datetime as dt
import glob
import gzip
import json
import os
import statistics
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def load(folder, kind, since):
    out = []
    for f in sorted(glob.glob(os.path.join(folder, f"{kind}-*.jsonl")) + glob.glob(os.path.join(folder, f"{kind}-*.jsonl.gz"))):
        day = os.path.basename(f)[len(kind) + 1:len(kind) + 11]
        if day < since:
            continue
        with (gzip.open(f, "rt", encoding="utf-8") if f.endswith(".gz") else open(f, encoding="utf-8")) as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                    r["_day"] = day
                    out.append(r)
                except ValueError:
                    pass
    return out


def pct(a, b):
    return f"{a / b * 100:.0f}%" if b else "-"


def table(rows, head):
    if not rows:
        return "（沒有資料）\n"
    s = "| " + " | ".join(head) + " |\n|" + "---|" * len(head) + "\n"
    for r in rows:
        s += "| " + " | ".join(str(x) for x in r) + " |\n"
    return s


def q(xs, p):
    """百分位數（xs 要先排序）"""
    return xs[min(len(xs) - 1, round(p * (len(xs) - 1)))] if xs else 0


def top(counter, n=15):
    return counter.most_common(n)


def main():
    ap = argparse.ArgumentParser(description="NightMarket 使用統計報表")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--data", default=os.environ.get("TWSTOCK_DATA", ROOT), help="server.py 的資料夾（預設跟 server.py 同一層）")
    ap.add_argument("--out", help="輸出成 Markdown 檔")
    ap.add_argument("--csv", help="另外把操作事件匯出成 CSV")
    ap.add_argument("--mode", choices=["all", "pub", "share"], default="all", help="只看公開版或分享連結")
    a = ap.parse_args()
    folder = os.path.join(a.data, "analytics")
    since = (dt.date.today() - dt.timedelta(days=a.days - 1)).isoformat()
    req, ev, agg = load(folder, "req", since), load(folder, "ev", since), load(folder, "agg", since)
    if a.mode != "all":
        req = [r for r in req if r.get("mode") == a.mode]
        ev = [e for e in ev if e.get("mode") == a.mode]
    if not (req or ev):
        print(f"{folder} 裡沒有 {since} 之後的資料（伺服器要用 --share-port 或 --public-port 啟動才會記）")
        return

    humans = [r for r in req if not str(r.get("ua", "")).startswith("bot:")]
    bots = [r for r in req if str(r.get("ua", "")).startswith("bot:")]
    o = [f"# NightMarket 使用統計（{since} ～ {dt.date.today().isoformat()}，{'全部' if a.mode == 'all' else a.mode}）\n"]

    # ---- 每日概況 ----
    days = sorted({r["_day"] for r in req} | {e["_day"] for e in ev})
    first_seen = {}
    for e in sorted(ev, key=lambda e: e["t"]):
        first_seen.setdefault(e["vid"], e["_day"])
    rows = []
    for d in days:
        rq = [r for r in humans if r["_day"] == d]
        evd = [e for e in ev if e["_day"] == d]
        vids = {e["vid"] for e in evd}
        sids = {e["sid"] for e in evd}
        new = sum(1 for v in vids if first_seen.get(v) == d)
        pages = sum(1 for r in rq if r["p"] in ("/", "/index.html"))
        act = collections.defaultdict(int)
        for e in evd:
            if e["e"] == "session.hide":
                act[e["sid"]] = max(act[e["sid"]], e["p"].get("active") or 0)
        med = statistics.median(act.values()) if act else 0
        mob = sum(1 for e in evd if e["e"] == "session.start" and e["p"].get("mobile"))
        starts = sum(1 for e in evd if e["e"] == "session.start")
        rows.append([d, len(vids), new, len(sids), pages, len({r["ip"] for r in rq}), f"{med / 60:.1f} 分", pct(mob, starts),
                     sum(1 for e in evd if e["e"] in ("backtest", "screener")), sum(1 for r in bots if r["_day"] == d)])
    o.append("## 每日概況\n")
    o.append("訪客＝瀏覽器裡的隨機編號（清掉瀏覽器資料會變新訪客）；IP 數是當天不同 IP（每天換鹽，跨天不能比）；停留是畫面在前景的時間中位數。\n\n")
    o.append(table(rows, ["日期", "訪客", "新訪客", "工作階段", "開首頁", "IP 數", "停留中位數", "手機比例", "回測＋選股", "機器人請求"]))

    allv = {e["vid"] for e in ev}
    ret = sum(1 for v in allv if len({e["_day"] for e in ev if e["vid"] == v}) > 1)
    o.append(f"\n期間共 {len(allv)} 位訪客，其中 {ret} 位（{pct(ret, len(allv))}）不只來一天。\n")

    # ---- 來源與裝置 ----
    st = [e for e in ev if e["e"] == "session.start"]
    o.append("\n## 從哪裡來\n")
    o.append(table(top(collections.Counter(e["p"].get("ref") or "（直接開啟／App 內）" for e in st)), ["來源網站", "工作階段"]))
    utm = collections.Counter(e["p"].get("utm") for e in st if e["p"].get("utm"))
    if utm:
        o.append("\n網址參數（?utm_source= 或 ?ref=）：\n\n" + table(top(utm), ["參數", "工作階段"]))
    o.append("\n連結預覽／機器人（有人把網址貼到社群時，平台會先來抓預覽）：\n\n")
    o.append(table(top(collections.Counter(r["ua"][4:] for r in bots)), ["來源", "請求數"]))
    o.append("\n## 裝置與瀏覽器\n")
    ua = collections.Counter()
    seen = set()
    for e in ev:
        if e["sid"] not in seen:
            seen.add(e["sid"])
            ua[e["ua"]] += 1
    o.append(table(top(ua, 12), ["裝置/系統/瀏覽器", "工作階段"]))
    o.append("\n介面語言：" + "、".join(f"{k} {v}" for k, v in collections.Counter(e["p"].get("ui") for e in st).most_common()) + "\n")
    o.append("\n加入主畫面（PWA）開啟：" + str(sum(1 for e in st if e["p"].get("pwa"))) + " 次\n")

    # ---- 用了哪些功能 ----
    o.append("\n## 頁面\n")
    o.append(table(top(collections.Counter(e["p"].get("to") for e in ev if e["e"] == "view"), 20), ["頁面", "切換次數"]))
    o.append("\n市場切換：" + "、".join(f"{k} {v}" for k, v in collections.Counter(e["p"].get("to") for e in ev if e["e"] == "market").most_common()) + "\n")
    o.append("\n## 看最多的股票／商品\n")
    code_v = collections.defaultdict(set)
    for e in ev:
        if e["e"] == "code":
            code_v[e["p"].get("code")].add(e["vid"])
    o.append(table(sorted(((c, len(v)) for c, v in code_v.items()), key=lambda x: -x[1])[:25], ["代號", "看過的訪客數"]))
    o.append("\n## 搜尋字\n")
    o.append(table(top(collections.Counter(e["p"].get("q") for e in ev if e["e"] == "search"), 20), ["搜尋", "次數"]))
    o.append("\n## 最常按的按鈕\n")
    o.append(table(top(collections.Counter(e["p"].get("el") for e in ev if e["e"] == "click"), 30), ["按鈕", "次數"]))
    o.append("\n週期：" + "、".join(f"{k} {v}" for k, v in collections.Counter(e["p"].get("to") for e in ev if e["e"] == "period").most_common(10)) + "\n")
    o.append("\n副圖指標：" + "、".join(f"{k} {v}" for k, v in collections.Counter(e["p"].get("k") for e in ev if e["e"] == "ind.sub").most_common(10)) + "\n")

    # ---- 回測與選股 ----
    o.append("\n## 回測與選股\n")
    rows = []
    for kind in ("backtest", "screener"):
        xs = [e for e in ev if e["e"] == kind]
        ms = sorted(e["p"].get("ms") for e in xs if isinstance(e["p"].get("ms"), (int, float)))
        errs = collections.Counter(e["p"].get("err") for e in xs if e["p"].get("err"))
        rows.append([kind, len(xs), len({e["vid"] for e in xs}), f"{statistics.median(ms) / 1000:.1f}s" if ms else "-",
                     f"{q(ms, .95) / 1000:.1f}s" if len(ms) >= 20 else "-", sum(errs.values()),
                     "；".join(f"{k}×{v}" for k, v in errs.most_common(3))])
    o.append(table(rows, ["", "次數", "訪客", "耗時中位數", "耗時 p95", "錯誤", "常見錯誤"]))
    tpl = collections.Counter(e["p"].get("tpl") for e in ev if e["e"] == "click" and e["p"].get("tpl"))
    if tpl:
        o.append("\n套用的策略範本：\n\n" + table(top(tpl), ["範本", "次數"]))

    # ---- 想要但被擋的功能、下載意願 ----
    o.append("\n## 轉換：想用完整版功能\n")
    blk = [e for e in ev if e["e"] == "pub.block"]
    dl = [e for e in ev if e["e"] == "dl.panel"]
    gh = [e for e in ev if e["e"] == "click" and "github.com" in str(e["p"].get("out", "") or e["p"].get("el", ""))]
    o.append(f"- 碰到公開版擋住的功能：{len(blk)} 次（{len({e['vid'] for e in blk})} 位訪客）\n")
    o.append(f"- 打開「下載完整版」說明：{len(dl)} 次（{len({e['vid'] for e in dl})} 位訪客）；按去 GitHub 的連結：{len(gh)} 次\n\n")
    o.append(table(top(collections.Counter(e["p"].get("from") for e in blk + dl)), ["從哪個按鈕觸發", "次數"]))

    # ---- 伺服器健康 ----
    o.append("\n## 伺服器\n")
    by = collections.defaultdict(list)
    for r in humans:
        by[r["p"]].append(r)
    rows = []
    for p, rs in sorted(by.items(), key=lambda x: -len(x[1]))[:20]:
        ms = sorted(r["ms"] for r in rs)
        rows.append([p, len(rs), f"{q(ms, .5)} ms", f"{q(ms, .95)} ms", sum(1 for r in rs if r["s"] == 429),
                     sum(1 for r in rs if r["s"] >= 500)])
    o.append(table(rows, ["API", "次數", "中位數", "p95", "429 限流", "5xx"]))
    poll = collections.Counter()
    for r in agg:
        poll[r["p"]] += r["n"]
    if poll:
        o.append("\n高頻請求（只記次數）：" + "、".join(f"{k} {v:,}" for k, v in poll.most_common()) + "\n")
    load_h = collections.Counter()
    for r in agg:
        load_h[int(r["hour"][-2:])] += r["n"]
    for r in humans:
        load_h[dt.datetime.fromtimestamp(r["t"]).hour] += 1
    if load_h:
        mx = max(load_h.values())
        o.append("\n### 每小時請求量（伺服器電腦的時區，全部日子加總）\n\n```\n" + "\n".join(
            f"{h:02d} {'█' * round(load_h.get(h, 0) / mx * 40):<40} {load_h.get(h, 0):,}" for h in range(24)) + "\n```\n")
    jse = collections.Counter(f"{e['p'].get('msg')} @ {e['p'].get('src')}" for e in ev if e["e"] == "js.error")
    o.append("\n## 網頁錯誤（訪客瀏覽器裡發生的）\n")
    o.append(table(top(jse, 15), ["錯誤", "次數"]))

    text = "".join(o)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(text)
        print("已寫到", a.out)
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        print(text)
    if a.csv:
        keys = sorted({k for e in ev for k in e["p"]})
        with open(a.csv, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["time", "day", "mode", "vid", "sid", "ip", "ua", "event", "view", "mkt"] + keys)
            for e in ev:
                w.writerow([dt.datetime.fromtimestamp(e["t"]).isoformat(sep=" "), e["_day"], e.get("mode"), e["vid"], e["sid"], e.get("ip"), e.get("ua"),
                            e["e"], e.get("v"), e.get("m")] + [e["p"].get(k, "") for k in keys])
        print("事件已匯出到", a.csv)


if __name__ == "__main__":
    main()
