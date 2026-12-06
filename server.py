"""台股＋美股看盤 - 本機後端
啟動: py server.py  然後打開 http://localhost:8765  （或執行 台股看盤.bat 開獨立視窗）
資料來源:
  台股 即時報價/五檔/排行: 證交所 MIS      K線: Yahoo Finance
  台股 股票清單: 證交所/櫃買 OpenAPI       三大法人: 證交所 T86
  美股 報價/K線/搜尋/排行: Yahoo Finance
只用 Python 標準函式庫。
"""
import atexit
import json
import math
import os
import re
import socket
import ssl
import subprocess
import sys
import threading
import time
import uuid
import strategy as S
import urllib.parse
import urllib.request
import urllib.error
import http.cookiejar
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler

# 英文版 Windows 等非 UTF-8 主控台印中文會直接當掉，統一改用 UTF-8 輸出
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

import base64
import hmac
import io

PORT = int(os.environ.get("PORT", "8765"))
HOST = os.environ.get("HOST", "127.0.0.1")          # 0.0.0.0 = 讓同網路的手機連得到
PASSWORD = os.environ.get("TWSTOCK_PASSWORD", "")   # 設定後非本機連線要輸入密碼
FROZEN = getattr(sys, "frozen", False)
ROOT = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DATA = (os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "NightMarket")
                if FROZEN else os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.environ.get("TWSTOCK_DATA", DEFAULT_DATA)
PAPER_FILE = os.path.join(DATA_DIR, "paper.json")
PAPER_AI_FILE = os.path.join(DATA_DIR, "paper_ai.json")  # AI 長線倉，跟使用者的分開
PAPER_AI_S_FILE = os.path.join(DATA_DIR, "paper_ai_s.json")  # AI 短線倉
TW = timezone(timedelta(hours=8))
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"
POOL = ThreadPoolExecutor(24, thread_name_prefix="nm-pool")        # 即時報價、走勢圖等短工作
HEAVY = ThreadPoolExecutor(8, thread_name_prefix="nm-heavy")       # 回測、選股抓多年歷史 K 線，不跟報價搶


def pmap(fn, items, pool=None):
    """平行執行；如果自己已經在池子的執行緒裡，就直接依序執行。
    池子裡的工作再把工作丟回池子並等待，池子滿的時候會互等、整個卡死（百人壓力測試踩到過）。"""
    items = list(items)
    if len(items) <= 1 or threading.current_thread().name.startswith(("nm-pool", "nm-heavy")):
        return [fn(x) for x in items]
    return list((pool or POOL).map(fn, items))

# 證交所/櫃買的憑證缺少 Subject Key Identifier，Python 3.13+ 的嚴格模式會拒絕。
# 仍然完整驗證憑證，只關閉 X509 嚴格檢查。
SSL_CTX = ssl.create_default_context()
if hasattr(ssl, "VERIFY_X509_STRICT"):
    SSL_CTX.verify_flags &= ~ssl.VERIFY_X509_STRICT

_cache = {}
_cache_lock = threading.Lock()
CACHE_MAX = 6000


_inflight = {}  # 正在抓的快取鍵 -> Event
_cache_fail = {}  # 剛失敗的快取鍵 -> (時間, 錯誤)
FAIL_TTL, STALE_MAX = 5, 600


def cached(key, ttl, fn):
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
        f = _cache_fail.get(key)
        if f and now - f[0] < FAIL_TTL:  # 上游剛失敗（例如被限流）：幾秒內不再打，給舊資料或直接回錯
            if hit and now - hit[0] < STALE_MAX:
                return hit[1]
            raise f[1]
        ev = _inflight.get(key)
        mine = ev is None
        if mine:
            ev = _inflight[key] = threading.Event()
    if not mine:  # 別人正在抓同一個：等他抓完直接用（一百個人同時要同一檔，只向上游抓一次）
        ev.wait(30)
        with _cache_lock:
            hit, f = _cache.get(key), _cache_fail.get(key)
        if hit and hit[1] is not None and hit[0] >= now - 1:
            return hit[1]
        if f and f[0] >= now - 1:  # 他失敗了：不要每個人再各打一次上游
            if hit and now - hit[0] < STALE_MAX:
                return hit[1]
            raise f[1]
        return fn()
    try:
        val = fn()
    except Exception as e:
        with _cache_lock:
            _cache_fail[key] = (time.time(), e)
            hit = _cache.get(key)
        if hit and now - hit[0] < STALE_MAX:
            return hit[1]
        raise
    finally:
        with _cache_lock:
            _inflight.pop(key, None)
        ev.set()
    with _cache_lock:
        _cache[key] = (now, val)
        _cache_fail.pop(key, None)
        if len(_cache) > CACHE_MAX:  # 不要無限長大（公開版每個人查的代號都不一樣）：先丟 6 小時前的，還太多就丟最舊的一半
            for k in [k for k, v in _cache.items() if now - v[0] > 6 * 3600]:
                _cache.pop(k, None)
            if len(_cache) > CACHE_MAX:
                for k, _ in sorted(_cache.items(), key=lambda kv: kv[1][0])[:len(_cache) // 2]:
                    _cache.pop(k, None)
            _cache_fail.clear()
    return val


def fetch(url, timeout=12, ua=None):
    req = urllib.request.Request(url, headers={"User-Agent": ua or UA, "Accept": "application/json,*/*"})
    with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as r:
        return r.read().decode("utf-8", errors="replace")


def fetch_json(url, timeout=12):
    return json.loads(fetch(url, timeout))


def _num(v):
    try:
        if v in (None, "", "-"):
            return None
        return float(v)
    except (ValueError, TypeError):
        return None


def is_tw(code):
    return not ("." in code or code.startswith("^"))


def tw_open(now=None):
    n = now or datetime.now(TW)
    m = n.hour * 60 + n.minute
    return n.weekday() < 5 and 9 * 60 <= m <= 13 * 60 + 30


# ---------------- 台股清單 ----------------
STOCK_RE = re.compile(r"^(\d{4}|00\d{2,4}[A-Z]?)$")  # 一般股票(4碼)與 ETF，排除權證等


def _load_list():
    out = {}
    try:
        for r in fetch_json("https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL", 20):
            if STOCK_RE.match(r["Code"]):
                out[r["Code"]] = {"code": r["Code"], "name": r["Name"], "mkt": "tse"}
    except Exception as e:
        print("TWSE list error:", e, file=sys.stderr)
    try:
        for r in fetch_json("https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes", 20):
            c = r.get("SecuritiesCompanyCode")
            if c and c not in out and STOCK_RE.match(c):
                out[c] = {"code": c, "name": r.get("CompanyName", c), "mkt": "otc"}
    except Exception as e:
        print("TPEx list error:", e, file=sys.stderr)
    return out


def stock_list():
    lst = cached("list", 6 * 3600, _load_list)
    if not lst:  # 抓失敗不要快取空清單太久
        with _cache_lock:
            _cache.pop("list", None)
    return lst


def market_of(code):
    s = stock_list().get(code)
    return s["mkt"] if s else None


def yahoo_symbol(code):
    """內部代碼 -> Yahoo 代碼。台股: 2330 / 美股: US.AAPL / 指數: US.^DJI / 匯率: FX.USDTWD"""
    if code == "t00":
        return "^TWII"
    if code.startswith("US."):
        return code[3:]
    if code.startswith("FX."):
        return code[3:] + "=X"
    if code.startswith("Y.") or code.startswith("G."):  # G. = 其他股市個股（日韓港陸歐…），後面直接是 Yahoo 代碼
        return code[2:]
    if code.startswith("OPT.US:"):
        return code[7:]
    return f"{code}.TWO" if market_of(code) == "otc" else f"{code}.TW"


# ---------------- 台股即時報價 (MIS) ----------------
def _levels(s):
    return [_num(x) for x in (s or "").split("_") if x != ""]


def parse_mis(m):
    asks, bids = _levels(m.get("a")), _levels(m.get("b"))
    askv, bidv = _levels(m.get("f")), _levels(m.get("g"))
    # 價格 0 是「市價」委託、"-" 是沒有掛單，五檔裡都不算
    ab = [(p, v) for p, v in zip(asks, askv) if p]
    bb = [(p, v) for p, v in zip(bids, bidv) if p]
    up, dn = _num(m.get("u")), _num(m.get("w"))
    last = _num(m.get("z"))
    if last is None:  # 這幾秒沒有成交（跌停/漲停鎖住時 z 也會是 "-"）
        last = _num((m.get("trade") or {}).get("z")) or _num(m.get("pz"))
    if last is None:
        if not bb and dn and (0.0 in asks[:1] or (ab and ab[0][0] == dn)):
            last = dn  # 跌停鎖死：只剩賣單（市價賣）
        elif not ab and up and (0.0 in bids[:1] or (bb and bb[0][0] == up)):
            last = up  # 漲停鎖死
        else:
            last = (bb[0][0] if bb else None) or (ab[0][0] if ab else None) or _num(m.get("y"))
    asks, askv = [p for p, _ in ab], [v for _, v in ab]
    bids, bidv = [p for p, _ in bb], [v for _, v in bb]
    tl = _num(m.get("tlong"))
    return {
        "code": m.get("c"), "name": m.get("n"), "fullName": m.get("nf"), "mkt": m.get("ex"),
        "price": last, "prev": _num(m.get("y")), "open": _num(m.get("o")),
        "high": _num(m.get("h")), "low": _num(m.get("l")),
        "limitUp": _num(m.get("u")), "limitDown": _num(m.get("w")),
        "volume": _num(m.get("v")),  # 張 (指數為成交金額百萬)
        "amount": _num(m.get("m")),
        "time": m.get("t") or m.get("%"), "date": m.get("d"),
        "ts": int(tl / 1000) if tl else None,
        "asks": [{"p": p, "v": v} for p, v in zip(asks, askv)],
        "bids": [{"p": p, "v": v} for p, v in zip(bids, bidv)],
        "currency": "TWD", "isOpen": tw_open(),
    }


_mis_lock = threading.Lock()
_mis_last = [0.0]


def mis_batch(chans):
    """證交所 MIS：請求排隊（不同時發送、間隔至少 0.3 秒），失敗先重試一次。"""
    with _mis_lock:
        for attempt in (0, 1):
            wait = 0.3 - (time.time() - _mis_last[0])
            if wait > 0:
                time.sleep(wait)
            _mis_last[0] = time.time()
            try:
                return _mis_fetch(chans)
            except Exception:
                if attempt:
                    raise
                time.sleep(0.8)


def _mis_fetch(chans):
    url = ("https://mis.twse.com.tw/stock/api/getStockInfo.jsp?json=1&delay=0&ex_ch="
           + urllib.parse.quote("|".join(chans), safe="|_.") + f"&_={int(time.time()*1000)}")
    data = fetch_json(url, 15)
    return [parse_mis(m) for m in data.get("msgArray", [])]


_mis_down_until = 0.0
_mis_fails = [0]


_twq = {}                     # 代號 -> (時間, 報價)
_twq_lock = threading.Lock()  # 同一時間只有一個請求去抓證交所（MIS 本來就要排隊），其他人等完直接用快取


def tw_quotes(codes):
    """台股報價：開盤時每檔快取 3 秒、收盤後 30 秒。百人同時看盤，對證交所的請求數跟一個人差不多。"""
    ttl = 3 if tw_open() else 30
    def fresh():
        now = time.time()
        hit = {c: _twq[c][1] for c in codes if c in _twq and now - _twq[c][0] < ttl}
        return {c: q for c, q in hit.items() if q is not None}, [c for c in dict.fromkeys(codes) if c not in hit]
    out, need = fresh()
    if not need:
        return out
    with _twq_lock:
        out, need = fresh()  # 排隊時別人可能已經抓好了
        if need:
            got = _tw_quotes_fetch(need)
            if not tw_open():
                _safe(_fix_rolled, got, None)
            now = time.time()
            for c in need:  # 查不到的代號也記下來（None），不然亂打代號的人每次都會讓伺服器去問證交所
                _twq[c] = (now, got.get(c))
            if len(_twq) > 5000:
                for c in [c for c, v in _twq.items() if now - v[0] > 600]:
                    _twq.pop(c, None)
            out.update({c: got[c] for c in need if got.get(c) is not None})
    return out


def _last_session():
    """證交所／櫃買每天收盤後公布的全市場收盤價與漲跌（伺服器本來就有快取，跟選股快照共用）"""
    def load():
        out = {}
        for r in _open_data("https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL", 1800) or []:
            out[str(r.get("Code", "")).strip()] = (_num(r.get("ClosingPrice")), _num(r.get("Change")), (_num(r.get("TradeVolume")) or 0) / 1000)
        for r in _open_data("https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes", 1800) or []:
            out[str(r.get("SecuritiesCompanyCode", "")).strip()] = (_num(r.get("Close")), _num(str(r.get("Change") or "").strip()), (_num(r.get("TradingShares")) or 0) / 1000)
        return out
    return cached("twlast", 1800, load)


def _fix_rolled(qs):
    """週末、假日、開盤前：證交所即時報價已經換成「新的一天」，昨收＝最後收盤價、沒有成交，漲跌全變 0。
    這時改用最近一個交易日的漲跌（個股用收盤公告，指數用日 K），畫面才跟看盤軟體一樣顯示上個交易日的漲跌。"""
    last = None
    for c, q in qs.items():
        if not q or q.get("source") == "yahoo" or q.get("price") is None:
            continue
        if c == "o00":  # 櫃買指數 Yahoo 沒有，用櫃買中心公布的每日收盤；即時報價日期比公告新、價格又差不多＝已換日
            rows = _open_data("https://www.tpex.org.tw/openapi/v1/tpex_index", 1800) or []
            r = max(rows, key=lambda x: str(x.get("Date", "")), default=None)
            px, chg = (_num(r.get("Close")), _num(r.get("Change"))) if r else (None, None)
            if px is not None and chg is not None and str(q.get("date") or "") > str(r.get("Date")) and abs(px - q["price"]) < 0.5:
                q["price"], q["prev"] = px, round(px - chg, 2)
            continue
        if c == "t00":  # 指數換日後昨收會有一點小誤差，所以看「今天成交金額是 0」
            if q.get("amount"):
                continue
            bars = (kline(c, "1d", "1mo") or {}).get("bars") or []
            if len(bars) >= 2 and abs(bars[-1]["c"] - q["price"]) < 0.5:
                q["prev"] = bars[-2]["c"]
            continue
        if q.get("volume") or q.get("open") is not None or q.get("prev") != q.get("price"):
            continue
        last = last if last is not None else _last_session()
        px, chg, vol = last.get(c) or (None, None, None)
        if px is not None and chg is not None and abs(px - q["price"]) < 1e-6:
            q["prev"] = round(px - chg, 4)
            q["volume"] = vol


def _tw_quotes_fetch(codes):
    global _mis_down_until
    chans = []
    for c in codes:
        if c == "t00":
            chans.append("tse_t00.tw")
        elif c == "o00":
            chans.append("otc_o00.tw")
        else:
            mk = market_of(c)
            chans += [f"{mk}_{c}.tw"] if mk else [f"tse_{c}.tw", f"otc_{c}.tw"]
    out = {}
    if time.time() > _mis_down_until:
        parts = [chans[i:i + 80] for i in range(0, len(chans), 80)]
        failed = False
        for res in pmap(lambda p: _safe(mis_batch, p, None), parts):
            if res is None:
                failed = True
                continue
            for q in res:
                out[q["code"]] = q
        if failed:  # 連續失敗 3 次才暫停 30 秒（期間改用 Yahoo，Yahoo 台股約延遲 20 分鐘）
            _mis_fails[0] += 1
            if _mis_fails[0] >= 3:
                _mis_down_until = time.time() + 30
                _mis_fails[0] = 0
                print("MIS 連續失敗，暫停 30 秒改用 Yahoo 備援", file=sys.stderr)
        else:
            _mis_fails[0] = 0
    missing = [c for c in codes if c not in out and c != "o00"]
    for q in pmap(lambda c: _safe(yahoo_quote, c, None), missing):
        if q:
            info = stock_list().get(q["code"]) or {}
            q.update(mkt=info.get("mkt", "tse"), name=info.get("name", q["name"]), isOpen=tw_open(), source="yahoo")
            out[q["code"]] = q
    return out


def _safe(fn, arg, default):
    try:
        return fn(arg)
    except Exception as e:
        print(f"{fn.__name__} error:", e, file=sys.stderr)
        return default


# ---------------- Yahoo 報價 (美股/指數/匯率) ----------------
def _fmt_local(ts, off):
    return datetime.fromtimestamp(ts + off, timezone.utc).strftime("%H:%M:%S") if ts else None


def yahoo_quote(code):
    sym = yahoo_symbol(code)

    def load():
        url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}"
               "?interval=1m&range=1d&includePrePost=true")
        d = fetch_json(url)["chart"]["result"][0]
        m = d["meta"]
        off = m.get("gmtoffset", 0)
        reg = (m.get("currentTradingPeriod") or {}).get("regular") or {}
        now = time.time()
        ts = d.get("timestamp") or []
        q = d["indicators"]["quote"][0]
        opn, ext = None, None
        for i, t in enumerate(ts):
            if reg and t >= reg.get("start", 0) and q["open"][i] is not None:
                opn = q["open"][i]
                break
        # 盤前/盤後價：最後一筆不在正規時段內才算。今天盤前開始之前的價格是上一個交易日的盤後價
        pre_p = (m.get("currentTradingPeriod") or {}).get("pre") or {}
        for i in range(len(ts) - 1, -1, -1):
            if q["close"][i] is not None:
                t = ts[i]
                if reg and code.startswith("US.") and (t >= reg.get("end", 1e18) or t < reg.get("start", 0)):  # 只有美股有盤前盤後
                    is_pre = pre_p.get("start", 0) <= t < reg.get("start", 0)
                    ext = {"price": q["close"][i], "label": "盤前" if is_pre else "盤後", "time": _fmt_local(t, off), "ts": t}
                break
        rt = m.get("regularMarketTime")
        ctp = m.get("currentTradingPeriod") or {}
        pre, post = ctp.get("pre") or {}, ctp.get("post") or {}
        sess = "CLOSED"
        if reg and reg.get("start", 0) <= now < reg.get("end", 0):
            sess = "REGULAR"
        elif pre and pre.get("start", 0) <= now < pre.get("end", 0):
            sess = "PRE"
        elif post and post.get("start", 0) <= now < post.get("end", 0):
            sess = "POST"
        elif code.startswith("US."):
            lt = datetime.fromtimestamp(now + off, timezone.utc)  # 交易所當地時間
            wd, hr = lt.weekday(), lt.hour  # Mon=0 ... Sun=6
            if (hr >= 20 and wd in (6, 0, 1, 2, 3)) or (hr < 4 and wd in (0, 1, 2, 3, 4)):
                sess = "OVERNIGHT"
        trade_px = ext["price"] if (sess in ("PRE", "POST") and ext) else m.get("regularMarketPrice")
        return {
            "code": code, "symbol": sym, "name": m.get("shortName") or m.get("longName") or sym,
            "fullName": m.get("longName"), "mkt": "us" if code.startswith("US.") else "gl" if code.startswith("G.") else "fx",
            "price": m.get("regularMarketPrice"), "prev": m.get("chartPreviousClose") or m.get("previousClose"),
            "open": opn, "high": m.get("regularMarketDayHigh"), "low": m.get("regularMarketDayLow"),
            "volume": m.get("regularMarketVolume"), "w52h": m.get("fiftyTwoWeekHigh"), "w52l": m.get("fiftyTwoWeekLow"),
            "ts": rt, "time": _fmt_local(rt, off),
            "date": datetime.fromtimestamp((rt or 0) + off, timezone.utc).strftime("%Y%m%d") if rt else None,
            "tz": m.get("exchangeTimezoneName"), "exchange": m.get("fullExchangeName"),
            "asks": [], "bids": [], "currency": m.get("currency"),
            "isOpen": bool(reg) and reg.get("start", 0) <= now <= reg.get("end", 0),
            "ext": ext, "session": sess, "tradable": sess in ("REGULAR", "PRE", "POST"), "tradePrice": trade_px,
            "preStart": pre.get("start"), "postEnd": post.get("end"),
        }
    old = _cache.get("yq:" + sym)  # 休市時報價不會變：放久一點，少打 Yahoo
    if old and old[1] and old[1].get("session") == "CLOSED" and time.time() - old[0] < 30:
        return old[1]
    return cached("yq:" + sym, 4, load)


def taifex_open(now=None):
    n = now or datetime.now(TW)
    m = n.hour * 60 + n.minute
    return n.weekday() < 5 and 8 * 60 + 45 <= m <= 13 * 60 + 45


US_OPT_RE = re.compile(r"^([A-Z.]+)(\d{2})(\d{2})(\d{2})([CP])(\d{8})$")


def opt_quote(code):
    if code.startswith("OPT.TW:"):
        sid = code[7:]
        if sid.startswith("Y_"):  # Yahoo 備援時下的單：Y_WTXOF7_30600C
            parts = sid.split("_")
            if len(parts) != 3 or not re.fullmatch(r"\d+[CP]", parts[2]):
                return None
            q, strike, cp = _yopt_find(parts[1], parts[2][:-1], parts[2][-1]), int(parts[2][:-1]), "買權" if parts[2][-1] == "C" else "賣權"
        else:
            try:
                r = next((x for x in _txo_rows() if x["SymbolID"] == sid), None)
                q = _tfq(r) if r else None
            except Exception:  # 期交所連不上：同一個合約到 Yahoo 找
                y = _tf_to_yopt(sid)
                q = _yopt_find(*y) if y else None
            m = OPT_RE.match(sid)
            strike = int(m.group(2)) if m else ""
            cp = "買權" if m and m.group(3) <= "L" else "賣權"
        if not q:
            return None
        last = q["last"] or None
        op = taifex_open()
        return {"code": code, "name": f"台指選 {q['ename'] or ''} {strike} {cp}", "mkt": "opt", "price": last or q["ref"],
                "prev": q["ref"], "bid": q["bid"] or None, "ask": q["ask"] or None, "high": q["high"], "low": q["low"],
                "volume": q["vol"], "isOpen": op, "tradable": op, "mult": 50, "currency": "TWD", "asks": [], "bids": [],
                "time": q["time"], "date": q["date"]}
    if code.startswith("OPT.US:"):
        sym = code[7:]
        d = cached("oq:" + sym, 10, lambda: yahoo_auth_json(
            "https://query1.finance.yahoo.com/v7/finance/quote?symbols=" + urllib.parse.quote(sym)))
        res = (d.get("quoteResponse") or {}).get("result") or []
        if not res:
            return None
        r = res[0]
        m = US_OPT_RE.match(sym)
        name = f"{m.group(1)} 20{m.group(2)}/{m.group(3)}/{m.group(4)} {int(m.group(6)) / 1000:g} {'Call' if m.group(5) == 'C' else 'Put'}" if m else sym
        und = r.get("underlyingSymbol") or (m.group(1) if m else None)
        uq = _safe(yahoo_quote, "US." + und, None) if und else None
        op = bool(uq and uq.get("session") == "REGULAR")  # 選擇權的 marketState 不可靠，改看標的股；只在正規時段交易
        return {"code": code, "name": name, "mkt": "opt", "price": r.get("regularMarketPrice"), "prev": r.get("regularMarketPreviousClose"),
                "bid": r.get("bid") or None, "ask": r.get("ask") or None, "high": r.get("regularMarketDayHigh"), "low": r.get("regularMarketDayLow"),
                "volume": r.get("regularMarketVolume"), "isOpen": op, "tradable": op, "mult": 100, "currency": "USD", "asks": [], "bids": []}
    return None


def quotes(codes):
    opts = [c for c in codes if c.startswith("OPT.")]
    futs = [c for c in codes if is_fut(c)]
    cry = [c for c in codes if is_crypto(c)]
    codes = [c for c in codes if not c.startswith("OPT.") and not is_fut(c) and not is_crypto(c)]
    tw = [c for c in codes if is_tw(c)]
    other = [c for c in codes if not is_tw(c)]
    out = tw_quotes(tw) if tw else {}
    if cry:
        out.update(_safe(crypto_quotes, cry, {}))
    for q in pmap(lambda c: _safe(fut_quote, c, None), futs):
        if q:
            out[q["code"]] = q
    for q in pmap(lambda c: _safe(opt_quote, c, None), opts):
        if q:
            out[q["code"]] = q
    for q in pmap(lambda c: _safe(yahoo_quote, c, None), other):
        if q:
            out[q["code"]] = q
    night = [c for c, q in out.items() if q.get("session") == "OVERNIGHT" and c.startswith("US.") and "^" not in c]
    if night and alpaca_on():
        lt = alpaca_latest(night)
        for c, x in lt.items():
            q = out[c] = dict(out[c])  # 快取裡的物件不要直接改
            if x["ts"] > (q.get("ts") or 0) and (not q.get("ext") or x["ts"] >= q["ext"].get("ts", 0)):
                q["ext"] = {"price": x["price"], "label": "夜盤", "time": _fmt_local(x["ts"], -5 * 3600 if not _us_dst_now() else -4 * 3600), "ts": x["ts"], "night": True}
    return out


def _us_dst_now():
    return _us_dst(datetime.now(timezone.utc).replace(tzinfo=None))


# ---------------- 台指期（近月連續） ----------------
# K線用奇摩股市的「台指期近一」（WTX&，含夜盤、自動換月），報價用期交所 MIS（日盤 MarketType 0、夜盤 1）
FUT = {"FUT.TXF": ("TXF", "WTX&", "台指期近月"), "FUT.MXF": ("MXF", "WMT&", "小台指近月"), "FUT.TMF": ("TMF", "WTM&", "微台指近月"),
       "FUT.TXF2": ("TXF", "WTX@", "台指期次月"), "FUT.MXF2": ("MXF", "WMT@", "小台指次月"), "FUT.TMF2": ("TMF", "WTM@", "微台指次月")}
FUT_DAY, FUT_NIGHT = (8 * 60 + 45, 13 * 60 + 45), (15 * 60, 5 * 60)


def is_fut(code):
    return code in FUT


def fut_session(now=None):
    """現在的時段：'day'、'night'，休市回傳 None（國定假日不判斷）"""
    n = now or datetime.now(TW)
    m, wd = n.hour * 60 + n.minute, n.weekday()
    if wd < 5 and FUT_DAY[0] <= m < FUT_DAY[1]:
        return "day"
    if (wd < 5 and m >= FUT_NIGHT[0]) or (1 <= wd <= 5 and m < FUT_NIGHT[1]):
        return "night"
    return None


def _fut_tday(ts):
    """這筆成交屬於哪個交易日（夜盤算下一個交易日），回傳當天台北 01:00 的時間戳"""
    n = datetime.fromtimestamp(ts, TW)
    m = n.hour * 60 + n.minute
    if m >= FUT_NIGHT[0] or m < FUT_NIGHT[1]:
        d = (n - timedelta(hours=5)).date() + timedelta(days=1)
        while d.weekday() >= 5:
            d += timedelta(days=1)
    else:
        d = n.date()
    return int(datetime(d.year, d.month, d.day, 1, tzinfo=TW).timestamp())


def fut_quote(code):
    cid, _, name = FUT[code]
    n = datetime.now(TW)
    m = n.hour * 60 + n.minute
    night = not (n.weekday() < 5 and FUT_DAY[0] <= m < FUT_NIGHT[0])  # 平日 08:45–15:00 看日盤，其餘看夜盤

    def load():
        try:
            return load_tf()
        except Exception as e:  # 期交所連不上：改用 Yahoo 台股的期貨分時（沒有五檔、未平倉和基差）
            print("TAIFEX fut quote fallback:", e, file=sys.stderr)
            return _fut_quote_yahoo(code, night)

    def load_tf():
        rows = taifex_post({**_tf_body("F", cid), "MarketType": "1" if night else "0"})
        sfx = "-M" if night else "-F"
        if code.endswith("2"):  # 次月：用結算日算出合約月份，直接找那一個
            yr, mo = _fut_month(1)
            r = next((x for x in rows if x["SymbolID"] == f"{cid}{chr(64 + mo)}{yr % 10}{sfx}"), None)
        else:
            pat = re.compile("^" + cid + r"[A-L]\d" + sfx + "$")
            r = next((x for x in rows if pat.match(x["SymbolID"])), None)
        if not r:
            return None
        q = _tfq(r)
        # 現貨（加權指數）：期交所有給就用，夜盤沒有時用證交所的加權指數（夜盤時是當天收盤）
        spot = next((_num(x.get("CLastPrice")) for x in rows if x["SymbolID"] == cid + "-S"), None)
        if spot is None:
            day = _safe(lambda _: cached(f"tfday:{cid}", 60, lambda: taifex_post({**_tf_body("F", cid), "MarketType": "0"})), None, [])
            spot = next((_num(x.get("CLastPrice")) for x in day or [] if x["SymbolID"] == cid + "-S"), None)
        ts = int(time.time())
        if q["date"] and q["time"] and len(q["time"]) >= 4:
            t = q["time"].zfill(6)
            dt = datetime(int(q["date"][:4]), int(q["date"][4:6]), int(q["date"][6:8]), int(t[:2]), int(t[2:4]), int(t[4:6]), tzinfo=TW)
            # 夜盤過了午夜，日期欄位可能還是開盤那天：取最接近現在、又不在未來的那一個
            cands = [int((dt + timedelta(days=k)).timestamp()) for k in (0, 1)]
            ok = [c for c in cands if c <= time.time() + 300]
            ts = max(ok) if ok else cands[0]
        return {"code": code, "name": name, "contract": q["name"], "mkt": "fut", "price": q["last"] or q["ref"], "prev": q["ref"],
                "open": q["open"], "high": q["high"], "low": q["low"], "volume": q["vol"], "oi": q["oi"], "bid": q["bid"], "ask": q["ask"],
                "ts": ts, "tday": _fut_tday(ts), "time": datetime.fromtimestamp(ts, TW).strftime("%H:%M:%S"), "date": q["date"],
                "session": "NIGHT" if night else "DAY", "isOpen": fut_session() is not None, "currency": "TWD",
                "spot": spot, "basis": round((q["last"] or q["ref"]) - spot, 2) if spot and (q["last"] or q["ref"]) else None}
    return cached(f"fq:{code}:{night}", 4, load)


def _ytw_fut(ysym):
    """Yahoo 台股的期貨分時（WTX& 近月、WTX@ 次月…）整理成一筆報價"""
    c = _ytw_chart(ysym, ";type=tick", 10)
    m = c.get("meta") or {}
    q = c["indicators"]["quote"][0]
    bars = [b for b in zip(c.get("timestamp") or [], q.get("open") or [], q.get("high") or [], q.get("low") or [],
                           q.get("close") or [], q.get("volume") or []) if b[4] is not None]
    price = m.get("regularMarketPrice")
    if price is None:
        return None
    # Yahoo 把夜盤標成下一個交易日的日期（週五夜盤顯示成週一）：日期就是交易日，時間往回推到真正成交的那天
    ts = tday = None
    if bars:
        d = datetime.fromtimestamp(bars[-1][0], TW).date()
        tday = int(datetime(d.year, d.month, d.day, 1, tzinfo=TW).timestamp())
        ts = bars[-1][0]
        while ts > time.time() + 300:
            ts -= 86400
    cur = [b for b in bars if b[0] >= _fut_sess_start(bars[-1][0] - 60)] if bars else []  # 減 60 秒：05:00 那根算夜盤
    hi = [b[2] if b[2] is not None else b[4] for b in cur]  # 分時資料常常只有收盤價
    lo = [b[3] if b[3] is not None else b[4] for b in cur]
    prev = m.get("previousClose") or m.get("chartPreviousClose")
    return {"contract": m.get("name"), "price": price, "prev": prev, "open": (cur[0][1] or cur[0][4]) if cur else None,
            "high": max(hi) if hi else None, "low": min(lo) if lo else None, "volume": sum(b[5] or 0 for b in cur) or None,
            "ts": ts, "tday": tday}


def _twii():
    """加權指數（證交所）：算正逆價差用；夜盤時是當天收盤"""
    return _safe(lambda _: (tw_quotes(["t00"]).get("t00") or {}).get("price"), None, None)


TF_OD = {"TXF": "TX", "MXF": "MTX", "TMF": "TMF"}  # 期交所開放資料的商品代號


def _tf_daily_oi():
    """期交所開放資料（openapi.taifex.com.tw，跟被擋的即時行情不同網站）：前一交易日各月份合約的未平倉量，一小時更新一次"""
    def load():
        out = {}
        for r in fetch_json("https://openapi.taifex.com.tw/v1/DailyMarketReportFut", 30):
            oi = _num(r.get("OpenInterest"))
            if r.get("TradingSession") == "一般" and oi is not None:
                out[f"{r.get('Contract')}:{r.get('ContractMonth(Week)')}"] = (oi, r.get("Date"))
        return out
    return cached("tfod", 3600, load)


def _fut_oi(cid, k):
    yr, mo = _fut_month(k)
    return _safe(lambda _: _tf_daily_oi().get(f"{TF_OD[cid]}:{yr}{mo:02d}"), None, None) or (None, None)


def _fut_quote_yahoo(code, night):
    y = _ytw_fut(FUT[code][1])
    if not y:
        return None
    oi, oid = _fut_oi(FUT[code][0], 1 if code.endswith("2") else 0)
    ts, spot = y["ts"], _twii()
    return {"code": code, "name": FUT[code][2], "contract": y["contract"], "mkt": "fut", "price": y["price"], "prev": y["prev"],
            "open": y["open"], "high": y["high"], "low": y["low"], "volume": y["volume"], "oi": oi, "oiDate": oid, "bid": None, "ask": None,
            "ts": ts, "tday": y["tday"], "time": datetime.fromtimestamp(ts, TW).strftime("%H:%M:%S") if ts else "",
            "date": datetime.fromtimestamp(ts, TW).strftime("%Y%m%d") if ts else None, "session": "NIGHT" if night else "DAY",
            "isOpen": fut_session() is not None, "currency": "TWD", "spot": spot,
            "basis": round(y["price"] - spot, 2) if spot else None, "src": "yahoo"}


def _fut_month(k=0, now=None):
    """近月（k=0）、次月（k=1）合約的年、月：每月第三個週三 13:30 結算，之後換下個月"""
    n = now or datetime.now(TW)
    first = datetime(n.year, n.month, 1, tzinfo=TW)
    wed3 = 1 + (2 - first.weekday()) % 7 + 14
    mo = n.month + k + (1 if (n.day, n.hour * 60 + n.minute) > (wed3, 13 * 60 + 30) else 0)
    return n.year + (mo - 1) // 12, (mo - 1) % 12 + 1


def _tw_futures_yahoo():
    """期交所連不上時的期貨列表（台指、小台、微台的近月和次月），格式跟期交所的一樣"""
    out = []
    for cid, (ych, base) in (("TXF", ("WTX", "台指期")), ("MXF", ("WMT", "小台指")), ("TMF", ("WTM", "微台指"))):
        for k, mark in ((0, "&"), (1, "@")):
            y = _safe(_ytw_fut, ych + mark, None)
            if not y:
                continue
            yr, mo = _fut_month(k)
            oi, oid = _fut_oi(cid, k)
            chg = round(y["price"] - y["prev"], 2) if y["prev"] else None
            ts = y["ts"]
            out.append({"id": f"{cid}{chr(64 + mo)}{yr % 10}-F", "name": f"{base}{yr % 100:02d}{mo:02d}", "ename": f"{cid}{mo:02d}",
                        "last": y["price"], "ref": y["prev"], "chg": chg, "pct": round(chg / y["prev"] * 100, 2) if chg is not None else None,
                        "open": y["open"], "high": y["high"], "low": y["low"], "vol": y["volume"], "oi": oi, "oiDate": oid, "bid": None, "ask": None,
                        "time": datetime.fromtimestamp(ts, TW).strftime("%H%M%S") if ts else "", "date": datetime.fromtimestamp(ts, TW).strftime("%Y%m%d") if ts else "",
                        "product": cid, "src": "yahoo"})
    return out


def _ytw_chart(sym, extra, ttl):
    url = ("https://tw.stock.yahoo.com/_td-stock/api/resource/FinanceChartService.ApacLibraCharts;symbols="
           + urllib.parse.quote(json.dumps([sym]), safe="") + extra)
    return cached("ytw:" + sym + extra, ttl, lambda: fetch_json(url)[0]["chart"])


def _fut_sess_start(t):
    """t 所在時段的開盤時間（夜盤 15:00、日盤 08:45）"""
    n = datetime.fromtimestamp(t, TW)
    m = n.hour * 60 + n.minute
    if m >= FUT_NIGHT[0] or m < FUT_NIGHT[1]:
        d = (n - timedelta(hours=5)).date()
        return int(datetime(d.year, d.month, d.day, 15, tzinfo=TW).timestamp())
    return int(datetime(n.year, n.month, n.day, 8, 45, tzinfo=TW).timestamp())


def _fut_agg(bars, step):
    out, key = [], None
    for b in bars:
        s0 = _fut_sess_start(b["t"])
        k = s0 + (b["t"] - s0) // step * step
        if k != key:
            out.append(dict(b, t=k)); key = k
        else:
            c = out[-1]; c["h"] = max(c["h"], b["h"]); c["l"] = min(c["l"], b["l"]); c["c"] = b["c"]; c["v"] += b["v"]
    return out


def fut_kline(code, interval, rng):
    _, ysym, _ = FUT[code]
    intraday = interval.endswith("m")
    if interval in ("1m", "2m"):
        src, step = ";type=tick", 60
    elif interval == "90m":
        src, step = ";period=30m", 1800
    else:
        src = ";period=" + {"5m": "5m", "15m": "15m", "30m": "30m", "60m": "60m", "1d": "d", "1wk": "w", "1mo": "m", "3mo": "m"}[interval]
        step = STEP.get(interval, 0)
    c = _ytw_chart(ysym, src, 5 if intraday else 60)
    meta, ts = c.get("meta") or {}, c.get("timestamp") or []
    q = c["indicators"]["quote"][0]
    bars = []
    for i, t in enumerate(ts):
        o, h, l, cl, v = (q[k][i] for k in ("open", "high", "low", "close", "volume"))
        if None in (o, h, l, cl):
            continue
        if intraday:
            # 奇摩以K棒「結束」時間標記、對齊整點（60 分K 是 09:00、10:00…13:00、13:45），改成「開始」時間：
            # 往前取整到週期，但不早於該時段開盤；開盤競價那一筆（08:45、15:00）不動
            n = datetime.fromtimestamp(t, TW)
            if (n.hour * 60 + n.minute) not in (FUT_DAY[0], FUT_NIGHT[0]):
                t = max((t - 1) // step * step, _fut_sess_start(t - 1))
        if src != ";type=tick":
            v = round((v or 0) * 1000)  # 分時以外的量是「千口」
        bars.append({"t": t, "o": o, "h": h, "l": l, "c": cl, "v": v or 0})
    if interval in ("2m", "90m"):
        bars = _fut_agg(bars, STEP[interval])
    elif intraday:  # 開盤競價和第一分鐘落在同一個時間，合併
        mb = []
        for b in bars:
            if mb and mb[-1]["t"] == b["t"]:
                x = mb[-1]; x["h"] = max(x["h"], b["h"]); x["l"] = min(x["l"], b["l"]); x["c"] = b["c"]; x["v"] += b["v"]
            else:
                mb.append(dict(b))
        bars = mb
    elif interval == "3mo":
        qb, key = [], None
        for b in bars:
            n = datetime.fromtimestamp(b["t"], TW)
            k = (n.year, (n.month - 1) // 3)
            if k != key:
                qb.append(dict(b)); key = k
            else:
                x = qb[-1]; x["h"] = max(x["h"], b["h"]); x["l"] = min(x["l"], b["l"]); x["c"] = b["c"]; x["v"] += b["v"]; x["t"] = b["t"]
        bars = qb
    sessions = []
    if src == ";type=tick" and ts:  # 這個交易日的夜盤、日盤時段（分時用來補空白）
        starts = [ts[0]] + [b for a, b in zip(ts, ts[1:]) if b - a > 60]
        for s0 in starts:  # 日盤 08:45–13:45、夜盤 15:00–05:00（奇摩預排的時間只到 13:43，不能直接用）
            day = datetime.fromtimestamp(s0, TW).hour < 12
            sessions.append([s0, s0 + (5 if day else 14) * 3600])
    return {"symbol": ysym, "bars": bars, "prev": meta.get("previousClose"), "gmtoffset": 8 * 3600,
            "sessionStart": sessions[0][0] if sessions else None, "sessionEnd": sessions[-1][1] if sessions else None,
            "sessions": sessions, "ext": False, "regular": [], "contract": meta.get("name")}


def fut_spark(code):
    c = _ytw_chart(FUT[code][1], ";type=tick", 30)
    ts, cl = c.get("timestamp") or [], c["indicators"]["quote"][0].get("close") or []
    pts = [(t, v) for t, v in zip(ts, cl) if v is not None]
    pts = pts[::3] + ([pts[-1]] if pts and (len(pts) - 1) % 3 else [])
    return {"t": [p[0] for p in pts], "c": [p[1] for p in pts], "prev": (c.get("meta") or {}).get("previousClose"),
            "start": ts[0] if ts else None, "end": ts[-1] if ts else None}


# ---------------- 加密貨幣（幣安公開行情，OKX 備援） ----------------
# 代號 C.BTCUSDT＝幣安現貨 BTC/USDT。全部用不需要金鑰的公開 API；同一檔同一時間只抓一次，很多人看也只多一個請求。
CRYPTO_RE = re.compile(r"^C\.[A-Z0-9]{2,15}USDT$")
BN_HOSTS = ("https://api.binance.com", "https://data-api.binance.vision")  # 第二個是幣安專門給行情的網域
CRYPTO_STABLE = {"USDC", "FDUSD", "TUSD", "USDP", "DAI", "BUSD", "USD1", "EUR", "AEUR", "EURI", "XUSD", "BFUSD", "USDE", "PYUSD", "RLUSD", "PAXG", "WBTC", "WBETH", "BNSOL"}
CRYPTO_LEV = re.compile(r"(UP|DOWN|BULL|BEAR)USDT$")
C_IV = {"1m": ("1m", 60), "2m": ("1m", 60), "5m": ("5m", 300), "15m": ("15m", 900), "30m": ("30m", 1800), "60m": ("1h", 3600),
        "90m": ("30m", 1800), "1d": ("1d", 86400), "1wk": ("1w", 604800), "1mo": ("1M", 2592000), "3mo": ("1M", 2592000)}
C_RANGE = {"1d": 86400, "5d": 5 * 86400, "1mo": 31 * 86400, "3mo": 92 * 86400, "6mo": 183 * 86400, "1y": 366 * 86400,
           "2y": 731 * 86400, "5y": 1827 * 86400, "10y": 3653 * 86400, "max": 20 * 365 * 86400}
OKX_BAR = {"1m": "1m", "5m": "5m", "15m": "15m", "30m": "30m", "1h": "1H", "1d": "1Dutc", "1w": "1Wutc", "1M": "1Mutc"}


def is_crypto(code):
    return code.startswith("C.")


def _bn(path, timeout=10):
    err = None
    for h in BN_HOSTS:
        try:
            return fetch_json(h + path, timeout)
        except Exception as e:  # 美國等地的 IP 會被幣安擋（HTTP 451），換下一個
            err = e
    raise err


def _okx(path, timeout=10):
    d = fetch_json("https://www.okx.com" + path, timeout)
    if str(d.get("code")) != "0":
        raise RuntimeError("OKX: " + str(d.get("msg")))
    return d.get("data") or []


def _crypto_all():
    """全市場 24 小時行情（約 1 MB）：排行、熱力圖、搜尋用，快取 60 秒；幣安連不上時用 OKX"""
    def load():
        try:
            rows = _bn("/api/v3/ticker/24hr?type=MINI", 20)
            return [{"sym": r["symbol"], "price": _num(r["lastPrice"]), "prev": _num(r["openPrice"]), "high": _num(r["highPrice"]),
                     "low": _num(r["lowPrice"]), "volume": _num(r["volume"]), "value": _num(r["quoteVolume"])} for r in rows if r["symbol"].endswith("USDT")]
        except Exception as e:
            print("binance all tickers fallback:", e, file=sys.stderr)
            return [{"sym": r["instId"].replace("-", ""), "price": _num(r["last"]), "prev": _num(r["open24h"]), "high": _num(r["high24h"]),
                     "low": _num(r["low24h"]), "volume": _num(r["vol24h"]), "value": _num(r["volCcy24h"])}
                    for r in _okx("/api/v5/market/tickers?instType=SPOT", 20) if r["instId"].endswith("-USDT")]
    return cached("c:all", 60, load)


def _crypto_syms():
    """有在交易的 USDT 交易對（查代號是否存在用），半小時更新一次"""
    return cached("c:syms", 1800, lambda: {r["sym"] for r in _crypto_all() if r["value"]})


def _crypto_ok(code):
    return bool(CRYPTO_RE.match(code)) and code[2:] in _safe(lambda _: _crypto_syms(), None, set())


def _cq_row(code, price, prev, high, low, vol, value, ts, src=None):
    tsec = int(ts) if ts else int(time.time())
    q = {"code": code, "name": code[2:-4] + "/USDT", "mkt": "crypto", "price": price, "prev": prev, "open": prev, "high": high, "low": low,
         "volume": vol, "amount": value, "ts": tsec, "time": datetime.fromtimestamp(tsec, TW).strftime("%H:%M:%S"),
         "date": datetime.fromtimestamp(tsec, timezone.utc).strftime("%Y%m%d"), "asks": [], "bids": [], "currency": "USDT",
         "isOpen": True, "tradable": False, "session": "REGULAR"}
    if src:
        q["source"] = src
    return q


def _crypto_fetch(codes):
    syms = [c[2:] for c in codes]
    try:
        rows = _bn("/api/v3/ticker/24hr?symbols=" + urllib.parse.quote(json.dumps(syms, separators=(",", ":")), safe=""))
        return {"C." + r["symbol"]: _cq_row("C." + r["symbol"], _num(r["lastPrice"]), _num(r["openPrice"]), _num(r["highPrice"]), _num(r["lowPrice"]),
                                            _num(r["volume"]), _num(r["quoteVolume"]), (r.get("closeTime") or 0) / 1000) for r in rows}
    except Exception as e:
        print("binance quote fallback:", e, file=sys.stderr)
    want = set(syms)
    allr = cached("c:okxq", 5, lambda: _okx("/api/v5/market/tickers?instType=SPOT", 15))
    return {"C." + s: _cq_row("C." + s, _num(r["last"]), _num(r["open24h"]), _num(r["high24h"]), _num(r["low24h"]), _num(r["vol24h"]),
                              _num(r["volCcy24h"]), int(r.get("ts") or 0) / 1000, "okx")
            for r in allr for s in [r["instId"].replace("-", "")] if s in want}


_cq = {}
_cq_lock = threading.Lock()


def crypto_quotes(codes):
    """加密報價：每檔快取 3 秒，一次最多 100 檔一起問幣安"""
    codes = [c for c in dict.fromkeys(codes) if _crypto_ok(c)]

    def fresh():
        now = time.time()
        hit = {c: _cq[c][1] for c in codes if c in _cq and now - _cq[c][0] < 3}
        return {c: q for c, q in hit.items() if q}, [c for c in codes if c not in hit]
    out, need = fresh()
    if not need:
        return out
    with _cq_lock:
        out, need = fresh()
        if need:
            got = {}
            for i in range(0, len(need), 100):
                got.update(_safe(_crypto_fetch, need[i:i + 100], {}))
            now = time.time()
            for c in need:
                _cq[c] = (now, got.get(c))
            out.update({c: got[c] for c in need if got.get(c)})
    return out


def crypto_book(code):
    """掛單簿前 10 檔（買賣各 10 檔），快取 2 秒"""
    if not _crypto_ok(code):
        return {"asks": [], "bids": []}

    def load():
        try:
            d = _bn(f"/api/v3/depth?symbol={code[2:]}&limit=10")
            a, b = d.get("asks") or [], d.get("bids") or []
        except Exception:
            d = _okx(f"/api/v5/market/books?instId={code[2:-4]}-USDT&sz=10")[0]
            a, b = d.get("asks") or [], d.get("bids") or []
        return {"asks": [{"p": float(x[0]), "v": float(x[1])} for x in a[:10]], "bids": [{"p": float(x[0]), "v": float(x[1])} for x in b[:10]],
                "ts": int(time.time())}
    return cached("c:book:" + code, 2, load)


def _bn_klines(sym, iv, need):
    """幣安 K 線：一次最多 1000 根，不夠就往前再抓（最多 3 次）"""
    out, end = [], None
    for _ in range(3):
        lim = min(1000, need - len(out))
        if lim <= 0:
            break
        rows = _bn(f"/api/v3/klines?symbol={sym}&interval={iv}&limit={lim}" + (f"&endTime={end}" if end else ""))
        if not rows:
            break
        out = rows + out
        if len(rows) < lim:
            break
        end = rows[0][0] - 1
    return [{"t": int(r[0] // 1000), "o": float(r[1]), "h": float(r[2]), "l": float(r[3]), "c": float(r[4]), "v": float(r[5])} for r in out]


def _okx_klines(sym, iv, need):
    rows = _okx(f"/api/v5/market/candles?instId={sym[:-4]}-USDT&bar={OKX_BAR[iv]}&limit={min(300, need)}")
    return [{"t": int(int(r[0]) // 1000), "o": float(r[1]), "h": float(r[2]), "l": float(r[3]), "c": float(r[4]), "v": float(r[5])} for r in reversed(rows)]


def _agg_step(bars, step):
    out = []
    for b in bars:
        k = b["t"] // step * step
        if out and out[-1]["t"] == k:
            x = out[-1]; x["h"] = max(x["h"], b["h"]); x["l"] = min(x["l"], b["l"]); x["c"] = b["c"]; x["v"] += b["v"]
        else:
            out.append(dict(b, t=k))
    return out


def crypto_kline(code, interval, rng):
    if not _crypto_ok(code):
        raise ValueError("找不到這個交易對")
    iv, sec = C_IV.get(interval, ("1d", 86400))
    need = max(2, min(3000, C_RANGE.get(rng, 366 * 86400) // sec + 1))
    sym = code[2:]

    def load():
        try:
            bars = _bn_klines(sym, iv, need)
        except Exception as e:
            print("binance kline fallback:", e, file=sys.stderr)
            bars = _okx_klines(sym, iv, need)
        if interval == "2m":
            bars = _agg_step(bars, 120)
        elif interval == "90m":
            bars = _agg_step(bars, 5400)
        elif interval == "3mo":
            qb = []
            for b in bars:
                n = datetime.fromtimestamp(b["t"], timezone.utc)
                k = (n.year, (n.month - 1) // 3)
                if qb and qb[-1][0] == k:
                    x = qb[-1][1]; x["h"] = max(x["h"], b["h"]); x["l"] = min(x["l"], b["l"]); x["c"] = b["c"]; x["v"] += b["v"]
                else:
                    qb.append((k, dict(b)))
            bars = [x for _, x in qb]
        return bars
    bars = cached(f"c:k:{code}:{interval}:{rng}", 10 if interval.endswith("m") else 60, load)
    # 24 小時不休市：分時用最近 24 小時，「昨收」用 24 小時前的價格
    start = bars[0]["t"] if bars else None
    return {"symbol": sym, "bars": bars, "prev": bars[0]["o"] if bars and rng == "1d" else None, "gmtoffset": 8 * 3600,
            "sessionStart": start, "sessionEnd": (bars[-1]["t"] + 60) if bars else None, "sessions": [], "ext": False, "regular": [],
            "contract": None, "crypto": True}


def crypto_spark(codes):
    def one(part):
        res = {}
        for s in part:
            try:
                b = _bn_klines(s, "15m", 96)
            except Exception:
                b = _safe(lambda x: _okx_klines(x, "15m", 96), s, [])
            if b:
                res[s] = {"t": [x["t"] for x in b], "c": [x["c"] for x in b], "prev": b[0]["o"], "start": b[0]["t"], "end": b[-1]["t"] + 900}
        return res
    syms = [c[2:] for c in codes if _crypto_ok(c)]
    return {"C." + s: v for s, v in _per_symbol("cspk", syms, 120, one, size=5).items()}


def crypto_rows(n=None):
    """可交易的 USDT 交易對（排除穩定幣、槓桿代幣），照 24 小時成交額排序"""
    def stable(r):  # 名單外的新穩定幣：價格在 1 美元附近、24 小時高低差不到 1%
        return r["sym"][:-4] in CRYPTO_STABLE or (0.97 < r["price"] < 1.03 and r["high"] and r["low"] and (r["high"] - r["low"]) / r["price"] < 0.01)
    rows = [dict(r, code="C." + r["sym"], name=r["sym"][:-4], mkt="crypto") for r in _crypto_all()
            if r["value"] and r["price"] and not stable(r) and not CRYPTO_LEV.search(r["sym"])]
    rows.sort(key=lambda r: -r["value"])
    return rows[:n] if n else rows


def crypto_rank():
    def load():
        rows = [{k: r[k] for k in ("code", "name", "mkt", "price", "prev", "volume", "value")} for r in crypto_rows(300) if r["value"] > 1e6]
        res = _rank_rows(rows, 100)
        res["updated"] = int(time.time())
        return res
    return cached("c:rank", 60, load)


def crypto_heatmap():
    rows = []
    for r in crypto_rows(100):
        rows.append({"code": r["code"], "name": r["name"], "price": r["price"], "pct": (r["price"] / r["prev"] - 1) * 100 if r["prev"] else 0,
                     "mcap": r["value"], "volume": r["volume"], "industry": "Crypto", "industryZh": "加密貨幣"})
    return {"mkt": "crypto", "rows": rows, "live": True, "updated": int(time.time()), "sizeBy": "value"}


def crypto_search(q):
    q = q.strip().upper().replace("/", "").replace("-", "")
    if not q or not re.fullmatch(r"[A-Z0-9]{1,15}", q):
        return []
    base = q[:-4] if q.endswith("USDT") and len(q) > 4 else q
    try:
        rows = crypto_rows()
    except Exception:
        return []
    hits = [r for r in rows if r["name"].startswith(base)]
    hits.sort(key=lambda r: (r["name"] != base, -r["value"]))
    return [{"code": r["code"], "name": zh_name("Y." + r["name"] + "-USD", r["name"] + "/USDT"), "mkt": "crypto", "ex": "加密"} for r in hits[:10]]


def crypto_deriv(code):
    """幣安 U 本位永續合約：資金費率、未平倉量、多空人數比（第二階段）。現貨有、合約沒有的幣回傳 None。"""
    if not _crypto_ok(code):
        return None
    sym = code[2:]

    def load():
        F = "https://fapi.binance.com"
        try:
            pi = fetch_json(f"{F}/fapi/v1/premiumIndex?symbol={sym}", 10)
        except Exception:
            return {"none": True}
        oi = _safe(lambda _: fetch_json(f"{F}/fapi/v1/openInterest?symbol={sym}", 10), None, {}) or {}
        oih = _safe(lambda _: fetch_json(f"{F}/futures/data/openInterestHist?symbol={sym}&period=4h&limit=42", 10), None, []) or []
        ls = _safe(lambda _: fetch_json(f"{F}/futures/data/globalLongShortAccountRatio?symbol={sym}&period=4h&limit=42", 10), None, []) or []
        top = _safe(lambda _: fetch_json(f"{F}/futures/data/topLongShortPositionRatio?symbol={sym}&period=4h&limit=1", 10), None, []) or []
        fr = _safe(lambda _: fetch_json(f"{F}/fapi/v1/fundingRate?symbol={sym}&limit=21", 10), None, []) or []
        mark = _num(pi.get("markPrice"))
        oiq = _num(oi.get("openInterest"))
        return {"mark": mark, "index": _num(pi.get("indexPrice")), "funding": _num(pi.get("lastFundingRate")),
                "nextFunding": int((pi.get("nextFundingTime") or 0) / 1000) or None, "oi": oiq, "oiValue": oiq * mark if oiq and mark else None,
                "oiHist": [[int(x["timestamp"] / 1000), _num(x.get("sumOpenInterestValue"))] for x in oih],
                "ls": _num(ls[-1]["longShortRatio"]) if ls else None, "longPct": _num(ls[-1]["longAccount"]) if ls else None,
                "lsHist": [[int(x["timestamp"] / 1000), _num(x.get("longShortRatio"))] for x in ls],
                "topLs": _num(top[-1]["longShortRatio"]) if top else None,
                "fundingHist": [[int(x["fundingTime"] / 1000), _num(x.get("fundingRate"))] for x in fr], "ts": int(time.time())}
    d = cached("c:deriv:" + code, 60, load)
    return None if d.get("none") else d


# ---------------- K 線 (Yahoo) ----------------
def kline(code, interval, rng, ext=False):
    if is_fut(code):
        return fut_kline(code, interval, rng)
    if is_crypto(code):
        return crypto_kline(code, interval, rng)
    sym = yahoo_symbol(code)
    pre = "true" if (code.startswith("US.") and interval.endswith("m") and rng in ("1d", "5d")) else "false"
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}"
           f"?interval={interval}&range={rng}&includePrePost={pre}")
    ttl = 10 if interval.endswith("m") else 120

    def load():
        d = fetch_json(url)["chart"]["result"][0]
        ts = d.get("timestamp") or []
        q = d["indicators"]["quote"][0]
        meta = d.get("meta", {})
        reg = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
        bars = []
        for i, t in enumerate(ts):
            o, h, l, c, v = (q[k][i] for k in ("open", "high", "low", "close", "volume"))
            if None in (o, h, l, c):
                continue
            bars.append({"t": t, "o": round(o, 4), "h": round(h, 4), "l": round(l, 4), "c": round(c, 4), "v": v or 0})
        bars = sorted({b["t"]: b for b in bars}.values(), key=lambda b: b["t"])  # Yahoo 偶爾在時段交界回傳重複或亂序的時間
        ctp = meta.get("currentTradingPeriod") or {}
        tps = meta.get("tradingPeriods") or {}
        if (is_tw(code) or code == "t00") and interval.endswith("m"):
            bars = merge_tw_today(code, interval, bars)  # 當天部分改用即時資料
        if pre == "true" and not ext:  # 只留正規交易時段（多日時用每日的 regular 區間）
            regs = [p for day in (tps.get("regular") or []) for p in day] if isinstance(tps, dict) else []
            if regs:
                bars = [b for b in bars if any(p["start"] <= b["t"] < p["end"] for p in regs)] or bars
            elif reg:
                bars = [b for b in bars if reg["start"] <= b["t"] < reg["end"]] or bars
        post = ctp.get("post") or {}
        prep = ctp.get("pre") or {}
        regs_all = [[p["start"], p["end"]] for day in (tps.get("regular") or []) for p in day] if isinstance(tps, dict) else []
        return {"symbol": sym, "bars": bars, "prev": meta.get("chartPreviousClose"),
                "gmtoffset": meta.get("gmtoffset", 0), "sessionStart": reg.get("start"), "sessionEnd": reg.get("end"),
                "preStart": prep.get("start"), "postEnd": post.get("end"), "ext": bool(ext and pre == "true"),
                "regular": regs_all}
    return cached(f"k:{sym}:{interval}:{rng}:{ext}", ttl, load)


def tw_intraday(code):
    """Yahoo 奇摩股市的當日 1 分鐘走勢（即時；國際版 Yahoo 台股約延遲 20 分鐘）。"""
    sym = yahoo_symbol(code)
    url = ("https://tw.stock.yahoo.com/_td-stock/api/resource/FinanceChartService.ApacLibraCharts;symbols="
           + urllib.parse.quote(json.dumps([sym]), safe="") + ";type=tick")

    def load():
        c = fetch_json(url)[0]["chart"]
        q = c["indicators"]["quote"][0]
        mul = 1 if code == "t00" else 1000  # 個股成交量單位是張 -> 換成股，和國際版一致
        out = []
        for i, t in enumerate(c.get("timestamp") or []):
            o, h, l, cl, v = (q[k][i] for k in ("open", "high", "low", "close", "volume"))
            if None in (o, h, l, cl):
                continue
            if (t + 8 * 3600) % 86400 != 9 * 3600:
                t -= 60  # 奇摩以分鐘「結束」時間標記，改成「開始」時間（09:00 開盤競價那筆除外）
            out.append({"t": t, "o": o, "h": h, "l": l, "c": cl, "v": (v or 0) * mul})
        return out
    return cached("twi:" + sym, 5, load)


STEP = {"1m": 60, "2m": 120, "5m": 300, "15m": 900, "30m": 1800, "60m": 3600, "90m": 5400}


def merge_tw_today(code, interval, bars):
    tb = _safe(tw_intraday, code, [])
    if not tb or interval not in STEP:
        return bars
    step, start = STEP[interval], tb[0]["t"]
    anchor = start - (start + 8 * 3600) % 86400 + 9 * 3600  # 當天 09:00（UTC 秒）
    agg, cur, key = [], None, None
    for b in tb:
        k = anchor + (b["t"] - anchor) // step * step
        if k != key:
            cur = dict(b, t=k)
            agg.append(cur)
            key = k
        else:
            cur["h"] = max(cur["h"], b["h"]); cur["l"] = min(cur["l"], b["l"]); cur["c"] = b["c"]; cur["v"] += b["v"]
    cut = agg[0]["t"]  # 即時資料沒涵蓋的較早部分，保留國際版的K棒
    return [b for b in bars if b["t"] < cut] + agg


def sparks(codes):
    out = {c: v for c in codes if is_fut(c) for v in [_safe(fut_spark, c, None)] if v}
    out.update(_safe(crypto_spark, [c for c in codes if is_crypto(c)], {}))
    syms = {yahoo_symbol(c): c for c in codes if not is_fut(c) and not is_crypto(c)}
    keys = list(syms)

    def one(part):
        url = ("https://query1.finance.yahoo.com/v8/finance/spark?range=1d&interval=5m&symbols="
               + urllib.parse.quote(",".join(part), safe=",.^="))
        return fetch_json(url)
    tw = [s for s in keys if is_tw(syms[s])]
    us = [s for s in keys if not is_tw(syms[s])]
    for d in [_per_symbol("spk", us, 60, one)]:
        for s, v in d.items():
            pts = [(t, c) for t, c in zip(v.get("timestamp") or [], v.get("close") or []) if c is not None]
            out[syms.get(s, s)] = {"t": [p[0] for p in pts], "c": [p[1] for p in pts], "prev": v.get("chartPreviousClose"),
                                   "start": v.get("start"), "end": v.get("end")}
    # 台股改用奇摩即時 1 分鐘走勢（國際版 5 分 K 延遲又常缺資料），一次可查多檔，取每 3 分鐘一點
    for s, v in _per_symbol("tspk", tw, 60, tw_spark_batch).items():
        out[syms.get(s, s)] = v
    return out


_ps_lock = threading.Lock()


def _per_symbol(tag, syms, ttl, fetch_batch, size=20):
    """一次可以查多檔的 API（走勢圖）：每個代號各自快取，只抓還沒有或過期的，每 size 檔一批。"""
    now, out, need = time.time(), {}, []
    with _cache_lock:
        for s in syms:
            hit = _cache.get(f"{tag}:{s}")
            if hit and now - hit[0] < ttl:
                if hit[1] is not None:
                    out[s] = hit[1]
            else:
                need.append(s)
    if not need:
        return out
    with _ps_lock:  # 同時很多人要：排隊，輪到時先看別人是不是已經抓好了
        now = time.time()
        with _cache_lock:
            for s in list(need):
                hit = _cache.get(f"{tag}:{s}")
                if hit and now - hit[0] < ttl:
                    need.remove(s)
                    if hit[1] is not None:
                        out[s] = hit[1]
        for d in pmap(lambda p: _safe(fetch_batch, p, {}), [need[i:i + size] for i in range(0, len(need), size)]):
            with _cache_lock:
                for s, v in (d or {}).items():
                    _cache[f"{tag}:{s}"] = (now, v)
                    out[s] = v
        with _cache_lock:  # 查不到的也記一下，免得每個人都再查一次
            for s in need:
                _cache.setdefault(f"{tag}:{s}", (now, None))
    return out


def tw_spark_batch(syms):
    url = ("https://tw.stock.yahoo.com/_td-stock/api/resource/FinanceChartService.ApacLibraCharts;symbols="
           + urllib.parse.quote(json.dumps(syms), safe="") + ";type=tick")

    def load():
        res = {}
        for item in fetch_json(url):
            c = item.get("chart") or {}
            m = c.get("meta") or {}
            ts, cl = c.get("timestamp") or [], ((c.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
            pts = [(t, v) for t, v in zip(ts, cl) if v is not None]
            if not pts:
                continue
            day0 = pts[0][0] - (pts[0][0] + 8 * 3600) % 86400  # 當天 00:00（台北）
            pts = pts[::3] + ([pts[-1]] if (len(pts) - 1) % 3 else [])
            res[m.get("symbol")] = {"t": [p[0] for p in pts], "c": [p[1] for p in pts], "prev": m.get("chartPreviousClose") or m.get("previousClose"),
                                    "start": day0 + 9 * 3600, "end": day0 + 13 * 3600 + 1800}
        return res
    return cached("twspark:" + ",".join(syms), 60, load)


# ---------------- 搜尋（美股＋其他股市） ----------------
US_EX = {"NMS", "NYQ", "NGM", "NCM", "ASE", "PCX", "BTS", "NAS", "NYS", "CBO"}
_CJK_Q = re.compile(r"[぀-ヿ㐀-鿿가-힯]")


def _zh_search(q):
    """中文名稱查詢：Yahoo 搜尋不吃中文（會回 400），改查本機的中文名稱表"""
    ql = q.lower()
    hits = [(c, n) for c, n in ZH_NAMES.items() if ql in n.lower() and (c.startswith("US.") or c.startswith("G."))]
    hits.sort(key=lambda x: (not x[1].lower().startswith(ql), len(x[1])))
    return [{"code": c, "name": n, "mkt": "us" if c.startswith("US.") else "gl", "ex": "美股" if c.startswith("US.") else region_of(c)} for c, n in hits[:12]]


REGION = {"KS": "韓股", "KQ": "韓股", "T": "日股", "HK": "港股", "SS": "陸股", "SZ": "陸股", "L": "英股", "DE": "德股", "F": "德股",
          "PA": "法股", "AS": "荷股", "SW": "瑞士", "MI": "義股", "MC": "西股", "ST": "瑞典", "CO": "丹麥", "OL": "挪威", "HE": "芬蘭",
          "BR": "比股", "TO": "加股", "V": "加股", "AX": "澳股", "NZ": "紐股", "SI": "星股", "NS": "印股", "BO": "印股", "KL": "馬股",
          "BK": "泰股", "JK": "印尼", "SA": "巴西", "MX": "墨股"}


def region_of(code):
    suf = code.rsplit(".", 1)[-1] if code.count(".") >= 2 else ""
    return REGION.get(suf, "國際")


_SECONDARY = {"F", "BE", "DU", "MU", "SG", "HM", "IL", "VI", "MX", "BA", "SN", "NE", "CN"}  # 法蘭克福等地的重複掛牌，結果太雜


def us_search(q):
    q = q.strip()
    if not q:
        return []
    if _CJK_Q.search(q):
        return _zh_search(q)
    url = ("https://query1.finance.yahoo.com/v1/finance/search?quotesCount=15&newsCount=0&q="
           + urllib.parse.quote(q))
    try:
        d = cached("search:" + q.lower(), 300, lambda: fetch_json(url, timeout=6))
    except Exception:
        d = {}
    if not d.get("quotes"):  # Yahoo 偶爾回空結果（限流），不要快取 5 分鐘
        with _cache_lock:
            _cache.pop("search:" + q.lower(), None)
    out = []
    for r in d.get("quotes", []):
        sym, qt = r.get("symbol") or "", r.get("quoteType")
        if qt not in ("EQUITY", "ETF") or not sym:
            continue
        name = r.get("shortname") or r.get("longname") or sym
        if r.get("exchange") in US_EX and "." not in sym.replace("BRK.", "").replace("BF.", ""):
            out.append({"code": "US." + sym, "name": name, "mkt": "us", "ex": r.get("exchDisp")})
        elif sym.endswith(".TW") or sym.endswith(".TWO"):
            out.append({"code": sym.split(".")[0], "name": name, "mkt": "otc" if sym.endswith(".TWO") else "tse"})
        elif "." in sym and sym.rsplit(".", 1)[1] not in _SECONDARY:
            code = "G." + sym
            out.append({"code": code, "name": zh_name(code, name), "mkt": "gl", "ex": region_of(code)})
    return out


# ---------------- 排行 ----------------
def _rank_rows(rows, n=50):
    rows = [r for r in rows if r["price"] and r["prev"]]
    for r in rows:
        r["chg"] = r["price"] - r["prev"]
        r["pct"] = r["chg"] / r["prev"] * 100
    return {
        "gainers": sorted(rows, key=lambda r: -r["pct"])[:n],
        "losers": sorted(rows, key=lambda r: r["pct"])[:n],
        "volume": sorted(rows, key=lambda r: -(r["volume"] or 0))[:n],
        "value": sorted(rows, key=lambda r: -(r["value"] or 0))[:n],
    }


TW_SORT = {"gainers": "-changePercent", "losers": "changePercent", "volume": "-volume", "value": "-turnoverK"}


def tw_rank(include_etf=True):
    """Yahoo 奇摩股市排行 API（上市 TAI + 上櫃 TWO 各取前 100 再合併排序）。"""
    def one(args):
        ex, sort = args
        url = (f"https://tw.stock.yahoo.com/_td-stock/api/resource/StockServices.rank;exchange={ex};"
               f"limit=100;offset=0;period=1D;sortBy={sort}")
        out = []
        for r in fetch_json(url).get("list", []):
            code = r["symbol"].split(".")[0]
            out.append({"code": code, "name": r.get("name") or r.get("symbolName"), "mkt": "otc" if ex == "TWO" else "tse",
                        "price": _num(r.get("price")), "prev": _num(r.get("previousClose")),
                        "volume": (_num(r.get("volume")) or 0) / 1000, "value": (_num(r.get("turnoverK")) or 0) * 1000,
                        "limitUp": r.get("limitUp"), "limitDown": r.get("limitDown")})
        return out

    def load():
        res = {}
        for key, sort in TW_SORT.items():
            rows = []
            for part in pmap(lambda a: _safe(one, a, []), [("TAI", sort), ("TWO", sort)]):
                rows += part
            res[key] = rows
        return {"lists": res, "updated": int(time.time())}
    snap = cached("twrank", 60 if tw_open() else 600, load)
    out = {"updated": snap["updated"]}
    for key, rows in snap["lists"].items():
        rows = [dict(r) for r in rows if include_etf or not r["code"].startswith("0")]
        out[key] = _rank_rows(rows, 100)[key]
    return out


def us_rank():
    def scr(sid):
        url = f"https://query1.finance.yahoo.com/v1/finance/screener/predefined/saved?scrIds={sid}&count=50"
        r = fetch_json(url)["finance"]["result"][0]["quotes"]
        return [{"code": "US." + q["symbol"], "name": q.get("shortName") or q["symbol"], "mkt": "us",
                 "price": q.get("regularMarketPrice"), "prev": q.get("regularMarketPreviousClose"),
                 "volume": q.get("regularMarketVolume"),
                 "value": (q.get("regularMarketPrice") or 0) * (q.get("regularMarketVolume") or 0)} for q in r]

    def load():
        g, l, a = pmap(lambda s: _safe(scr, s, []), ["day_gainers", "day_losers", "most_actives"])
        res = _rank_rows(g + l + a)
        res["gainers"] = _rank_rows(g)["gainers"]
        res["losers"] = _rank_rows(l)["losers"]
        res["volume"] = _rank_rows(a)["volume"]
        res["value"] = _rank_rows(a)["value"]
        res["updated"] = int(time.time())
        return res
    return cached("usrank", 60, load)


# ---------------- 三大法人 (T86, 上市) ----------------
def _t86(date_str):
    def load():
        url = f"https://www.twse.com.tw/rwd/zh/fund/T86?date={date_str}&selectType=ALLBUT0999&response=json"
        d = fetch_json(url, 20)
        if d.get("stat") != "OK":
            return None
        rows = {}

        def n(x):
            try:
                return int(str(x).replace(",", ""))
            except ValueError:
                return 0
        for r in d.get("data", []):
            rows[r[0].strip()] = {"foreign": n(r[4]) + n(r[7]), "trust": n(r[10]), "dealer": n(r[11]), "total": n(r[-1])}
        return rows
    today = datetime.now(TW).strftime("%Y%m%d")
    return cached(f"t86:{date_str}", 600 if date_str == today else 86400 * 7, load)


def institutional(code, days=10):
    if market_of(code) != "tse":
        return {"supported": False, "rows": []}
    rows, d, tries = [], datetime.now(TW), 0
    while len(rows) < days and tries < days * 2 + 6:
        tries += 1
        if d.weekday() < 5:
            ds = d.strftime("%Y%m%d")
            fresh = f"t86:{ds}" not in _cache
            try:
                t = _t86(ds)
            except Exception as e:
                print("T86 error:", ds, e, file=sys.stderr)
                t = None
            if t and code in t:
                rows.append({"date": ds, **{k: int(v / 1000) for k, v in t[code].items()}})  # 換算成張
            if fresh:
                time.sleep(0.35)  # 避免證交所擋流量
        d -= timedelta(days=1)
    return {"supported": True, "rows": rows}


# ---------------- 模擬倉 ----------------
_paper_lock = threading.RLock()
DEFAULT_CASH = {"TWD": 10_000_000.0, "USD": 30_000.0}


def paper_new(cash=None):
    cash = cash or DEFAULT_CASH
    return {"cash": dict(cash), "initial": dict(cash), "positions": {}, "orders": [],
            "realized": {"TWD": 0.0, "USD": 0.0}, "created": int(time.time())}


def _paper_file(acct="me"):
    return {"ai": PAPER_AI_FILE, "ai_s": PAPER_AI_S_FILE}.get(acct, PAPER_FILE)


def paper_load(acct="me"):
    try:
        with open(_paper_file(acct), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return paper_new()


def paper_save(acc, acct="me"):
    path = _paper_file(acct)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(acc, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def ccy_of(code):
    return "TWD" if (is_tw(code) or code.startswith("OPT.TW:")) else "USD"


def mult_of(code):
    return 50 if code.startswith("OPT.TW:") else 100 if code.startswith("OPT.US:") else 1


qty_of_amount_ctx = {}  # 選擇權手續費按口數計，透過這裡傳口數


def fees(code, side, amount):
    """台股: 手續費 0.1425% (最低 20 元)、賣出證交稅 0.3% (ETF 0.1%)。美股: 先以零手續費計。
    台指選: 每口 25 元 + 期交稅 0.1%（權利金）。美股選擇權: 每口 0.65 美元。amount 為權利金總額。"""
    if code.startswith("OPT.TW:"):
        return float(25 * qty_of_amount_ctx.get("qty", 1)), float(round(amount * 0.001))
    if code.startswith("OPT.US:"):
        return round(0.65 * qty_of_amount_ctx.get("qty", 1), 2), 0.0
    if is_tw(code):
        fee = max(20.0, round(amount * 0.001425))
        tax = round(amount * (0.001 if code.startswith("0") else 0.003)) if side == "sell" else 0.0
        return float(fee), float(tax)
    return 0.0, 0.0


def _fill(acc, o, price):
    code, qty, side, ccy = o["code"], o["qty"], o["side"], o["ccy"]
    mult = mult_of(code)
    amount = price * qty * mult
    qty_of_amount_ctx["qty"] = qty
    fee, tax = fees(code, side, amount)
    pos = acc["positions"].get(code)
    if side == "buy":
        need = amount + fee + tax  # 台股買進 tax=0；台指選買進也要期交稅
        if acc["cash"][ccy] + 1e-9 < need:
            o.update(status="rejected", reason="現金不足", doneAt=int(time.time()))
            return
        acc["cash"][ccy] -= need
        if not pos:
            pos = acc["positions"][code] = {"code": code, "name": o["name"], "qty": 0, "cost": 0.0, "ccy": ccy, "mult": mult}
        pos["qty"] += qty
        pos["cost"] += need
    else:
        if not pos or pos["qty"] < qty:
            o.update(status="rejected", reason="庫存不足", doneAt=int(time.time()))
            return
        avg = pos["cost"] / pos["qty"]
        pnl = amount - fee - tax - avg * qty
        acc["cash"][ccy] += amount - fee - tax
        acc["realized"][ccy] = acc["realized"].get(ccy, 0) + pnl
        pos["qty"] -= qty
        pos["cost"] -= avg * qty
        o["pnl"] = round(pnl, 2)
        if pos["qty"] == 0:
            del acc["positions"][code]
    o.update(status="filled", fillPrice=price, fee=fee, tax=tax, doneAt=int(time.time()))


def paper_order(body, acct="me"):
    code = str(body.get("code", "")).strip()
    if is_crypto(code):
        return {"ok": False, "msg": "加密貨幣目前不能模擬下單"}
    side = body.get("side")
    otype = body.get("type", "market")
    qty = int(body.get("qty") or 0)
    limit = _num(body.get("price"))
    if side not in ("buy", "sell") or qty <= 0 or not code:
        return {"ok": False, "msg": "委託內容不正確"}
    if otype == "limit" and not limit:
        return {"ok": False, "msg": "限價單要填價格"}
    q = quotes([code]).get(code)
    if not q or not q.get("price"):
        return {"ok": False, "msg": "抓不到這檔的報價"}
    o = {"id": uuid.uuid4().hex[:10], "code": code, "name": q.get("name") or code, "side": side, "type": otype,
         "qty": qty, "limit": limit, "ccy": ccy_of(code), "status": "pending", "created": int(time.time())}
    if body.get("note"):
        o["note"] = str(body["note"])[:300]
    with _paper_lock:
        acc = paper_load(acct)
        is_opt = code.startswith("OPT.")
        if is_opt:  # 選擇權：買用賣價、賣用買價成交
            price = (q.get("ask") if side == "buy" else q.get("bid")) or q["price"]
        else:
            price = q.get("tradePrice") or q["price"]
        can_trade = q.get("tradable", q.get("isOpen"))
        if side == "buy":
            est = (limit if otype == "limit" else price) * qty * mult_of(code)
            qty_of_amount_ctx["qty"] = qty
            if acc["cash"][o["ccy"]] < est + fees(code, "buy", est)[0]:
                return {"ok": False, "msg": "現金不足"}
        else:
            pos = acc["positions"].get(code)
            reserved = sum(x["qty"] for x in acc["orders"] if x["status"] == "pending" and x["code"] == code and x["side"] == "sell")
            if not pos or pos["qty"] - reserved < qty:
                return {"ok": False, "msg": "可賣庫存不足"}
        if otype == "market":
            if not q.get("isOpen"):
                msg = "盤前/盤後只接受限價單" if q.get("tradable") else "目前不是交易時段，市價單無法成交；請改用限價單（開盤後自動撮合）"
                return {"ok": False, "msg": msg}
            _fill(acc, o, price)
        elif can_trade and ((side == "buy" and price <= limit) or (side == "sell" and price >= limit)):
            _fill(acc, o, price)  # 美股盤前/盤後時段限價單也可成交（用延長時段價格）
        acc["orders"].insert(0, o)
        acc["orders"] = acc["orders"][:500]
        paper_save(acc, acct)
    msg = {"filled": f"成交 @ {o.get('fillPrice')}", "pending": "已委託，等待成交", "rejected": o.get("reason", "")}[o["status"]]
    return {"ok": o["status"] != "rejected", "msg": msg, "order": o}


def paper_cancel(oid, acct="me"):
    with _paper_lock:
        acc = paper_load(acct)
        for o in acc["orders"]:
            if o["id"] == oid and o["status"] == "pending":
                o.update(status="cancelled", doneAt=int(time.time()))
                paper_save(acc, acct)
                return {"ok": True, "msg": "已取消"}
    return {"ok": False, "msg": "找不到可取消的委託"}


def paper_matcher():
    """背景撮合限價單：每 5 秒檢查一次。"""
    while True:
        time.sleep(5)
        for acct in ("me", "ai", "ai_s"):
            _match_once(acct)


def _match_once(acct):
    if True:
        try:
            with _paper_lock:
                acc = paper_load(acct)
                pend = [o for o in acc["orders"] if o["status"] == "pending"]
            if not pend:
                return
            qs = quotes(list({o["code"] for o in pend}))
            changed = False
            with _paper_lock:
                acc = paper_load(acct)
                for o in acc["orders"]:
                    if o["status"] != "pending":
                        continue
                    q = qs.get(o["code"])
                    if not q or not q.get("tradable", q.get("isOpen")) or not q.get("price"):
                        continue
                    if o["code"].startswith("OPT."):
                        p = (q.get("ask") if o["side"] == "buy" else q.get("bid"))
                        if not p:
                            continue
                    else:
                        p = q.get("tradePrice") or q["price"]
                    if (o["side"] == "buy" and p <= o["limit"]) or (o["side"] == "sell" and p >= o["limit"]):
                        _fill(acc, o, p)
                        changed = True
                if changed:
                    paper_save(acc, acct)
        except Exception as e:
            print("matcher error:", e, file=sys.stderr)



# ---------------- Yahoo crumb (美股選擇權需要) ----------------
_yjar = http.cookiejar.CookieJar()
_yopener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(_yjar), urllib.request.HTTPSHandler(context=SSL_CTX))
_ycrumb = {"v": None, "t": 0}


def yahoo_crumb(force=False):
    if force or not _ycrumb["v"] or time.time() - _ycrumb["t"] > 3600:
        try:
            _yopener.open(urllib.request.Request("https://fc.yahoo.com", headers={"User-Agent": UA}), timeout=10)
        except Exception:
            pass  # fc.yahoo.com 回 404 但會設定 cookie
        r = _yopener.open(urllib.request.Request("https://query1.finance.yahoo.com/v1/test/getcrumb", headers={"User-Agent": UA}), timeout=10)
        _ycrumb.update(v=r.read().decode().strip(), t=time.time())
    return _ycrumb["v"]


def yahoo_auth_json(url):
    for attempt in (0, 1):
        crumb = yahoo_crumb(force=attempt == 1)
        sep = "&" if "?" in url else "?"
        try:
            r = _yopener.open(urllib.request.Request(f"{url}{sep}crumb={urllib.parse.quote(crumb)}", headers={"User-Agent": UA}), timeout=15)
            return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code != 401 or attempt:
                raise


# ---------------- 選擇權 ----------------
def us_options(code, date=None):
    sym = yahoo_symbol(code)
    url = f"https://query1.finance.yahoo.com/v7/finance/options/{urllib.parse.quote(sym)}" + (f"?date={date}" if date else "")
    d = cached(f"opt:{sym}:{date}", 20, lambda: yahoo_auth_json(url))["optionChain"]["result"][0]
    o = (d.get("options") or [{}])[0]
    q = d.get("quote", {})

    def m(x):
        return {"id": x.get("contractSymbol"), "strike": x.get("strike"), "last": x.get("lastPrice"), "chg": x.get("change"), "pct": x.get("percentChange"),
                "bid": x.get("bid"), "ask": x.get("ask"), "vol": x.get("volume"), "oi": x.get("openInterest"),
                "iv": x.get("impliedVolatility"), "itm": x.get("inTheMoney")}
    strikes = {}
    for side in ("calls", "puts"):
        for x in o.get(side, []):
            strikes.setdefault(x["strike"], {"strike": x["strike"]})[side[:-1]] = m(x)
    return {"underlying": code, "name": q.get("shortName") or sym, "spot": q.get("regularMarketPrice"),
            "expiries": [{"id": str(t), "label": datetime.fromtimestamp(t, timezone.utc).strftime("%Y/%m/%d")} for t in d.get("expirationDates", [])],
            "expiry": str(o.get("expirationDate") or ""), "rows": sorted(strikes.values(), key=lambda r: r["strike"]), "currency": "USD"}


_tf_block = [0.0]  # 期交所最近一次擋我們（429/403）的時間


def taifex_post(body):
    # 期交所前面有 Cloudflare，打太兇會整個 IP 被擋：被擋後 5 分鐘內完全不打，讓它自己解除
    if time.time() - _tf_block[0] < 300:
        raise RuntimeError("期交所暫時擋住連線，稍後自動重試")
    url = "https://mis.taifex.com.tw/futures/api/getQuoteList"
    req = urllib.request.Request(url, data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                 headers={"Content-Type": "application/json", "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=15, context=SSL_CTX) as r:
            return json.loads(r.read().decode("utf-8", errors="replace"))["RtData"]["QuoteList"]
    except urllib.error.HTTPError as e:
        if e.code in (403, 429):
            _tf_block[0] = time.time()
            print("TAIFEX blocked:", e.code, file=sys.stderr)
        raise


def _tf_body(stype, cid, month=""):
    return {"MarketType": "0", "SymbolType": stype, "KindID": "1", "CID": cid, "ExpireMonth": month,
            "RowSize": "全部", "PageNo": "", "SortColumn": "", "AscDesc": "A"}


def _tfq(r):
    return {"id": r["SymbolID"], "name": r.get("DispCName"), "ename": r.get("DispEName"),
            "last": _num(r.get("CLastPrice")), "ref": _num(r.get("CRefPrice")), "chg": _num(r.get("CDiff")),
            "pct": _num(r.get("CDiffRate")), "open": _num(r.get("COpenPrice")), "high": _num(r.get("CHighPrice")),
            "low": _num(r.get("CLowPrice")), "vol": _num(r.get("CTotalVolume")), "oi": _num(r.get("OpenInterest")),
            "bid": _num(r.get("CBidPrice1")), "ask": _num(r.get("CAskPrice1")), "time": r.get("CTime"), "date": r.get("CDate")}


def tw_futures():
    def load():
        out = []
        for cid in ("TXF", "MXF", "TMF"):
            try:
                out += [dict(_tfq(r), product=cid) for r in taifex_post(_tf_body("F", cid))]
            except Exception as e:
                print("TAIFEX fut error:", e, file=sys.stderr)
        return out or _tw_futures_yahoo()
    return cached("twfut", 5, load)


OPT_RE = re.compile(r"^(TX[A-Z0-9])(\d+)([A-X])(\d)-O$")


def _txo_rows():
    # 期交所整張選擇權表很大、打太頻繁會被回 429：交易中 15 秒更新一次，休市 5 分鐘
    return cached("txo", 15 if fut_session() else 300, lambda: taifex_post(_tf_body("O", "TXO")))


YOPT_SID_RE = re.compile(r"^W[A-Z0-9]{3}[A-Z]\d$")  # Yahoo 的選擇權系列代號，例如 WTXOF7（台指 2027/01 月選）
FUT_MON = "FGHJKMNQUVXZ"  # 期貨月份代碼 1～12 月


def _yopt_sectors():
    """台指選擇權有哪些到期系列（Yahoo 股市選擇權頁裡附的清單，一小時更新一次）"""
    def load():
        html = fetch("https://tw.stock.yahoo.com/future/options.html", timeout=15)
        i = html.index('"sectorsObject":{"TXO":') + len('"sectorsObject":{"TXO":')
        arr, _ = json.JSONDecoder().raw_decode(html, i)
        return [x for x in arr if YOPT_SID_RE.match(x.get("id", ""))]
    return cached("yopt:sectors", 3600, load)


def _yopt_rows(sid):
    """一個到期系列的全部履約價（分頁抓）"""
    if not YOPT_SID_RE.match(sid):
        raise ValueError("選擇權系列代號不對")

    def load():
        out = []
        for off in range(0, 1400, 70):
            d = fetch_json("https://tw.stock.yahoo.com/_td-stock/api/resource/StockServices.futureOptionsClassQuotes;"
                           f"exchange=TOE;limit=70;offset={off};sectorId={sid}?returnMeta=true", timeout=15)
            lst = (d.get("data") or {}).get("list") or []
            out += lst
            if len(lst) < 35:  # 每頁 35 個履約價（買權＋賣權共 70 個合約），offset 以合約數算
                break
        return out
    return cached("yopt:" + sid, 15 if fut_session() else 300, load)


def _yv(x):
    v = x.get("raw") if isinstance(x, dict) else x
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _yopt_q(sid, strike, side, x, name):
    last, ref, chg = _yv(x.get("price")), _yv(x.get("previousClose")), _yv(x.get("change"))
    t = d = ""
    if x.get("refreshedTs") not in (None, "", "-"):
        try:
            dt = datetime.strptime(x["refreshedTs"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).astimezone(TW)
            t, d = dt.strftime("%H%M%S"), dt.strftime("%Y%m%d")
        except ValueError:
            pass
    return {"id": f"Y_{sid}_{strike}{'C' if side == 'CALL' else 'P'}", "name": name, "ename": name, "last": last, "ref": ref, "chg": chg,
            "pct": round(chg / ref * 100, 2) if chg is not None and ref else None, "open": None, "high": None, "low": None,
            "vol": _yv(x.get("volume")), "oi": _yv(x.get("openInterest")), "bid": _yv(x.get("bid")), "ask": _yv(x.get("ask")),
            "time": t, "date": d, "strike": float(strike)}


def _tf_to_yopt(sid):
    """期交所的選擇權代號（TXO41000L6-O）換成 Yahoo 的（WTXOZ6、41000、C）"""
    m = OPT_RE.match(sid)
    if not m:
        return None
    prefix, strike, letter, yd = m.groups()
    month = (ord(letter) - ord("A")) % 12 + 1
    return f"W{prefix}{FUT_MON[month - 1]}{yd}", strike, "C" if letter <= "L" else "P"


def _yopt_find(sid, strike, cp):
    sec = next((x for x in _safe(lambda _: _yopt_sectors(), None, []) if x["id"] == sid), None)
    r = next((x for x in _yopt_rows(sid) if str(x.get("strikePrice")) == str(strike)), None)
    x = r and r.get("CALL" if cp == "C" else "PUT")
    if not x:
        return None
    return _yopt_q(sid, strike, "CALL" if cp == "C" else "PUT", x, (sec or {}).get("name") or sid)


def _tw_options_yahoo(expiry=None):
    now = time.time()
    secs = sorted((x for x in _yopt_sectors() if (x.get("expiryTime") or 0) > now - 3600), key=lambda x: x["expiryTime"])
    base = {"underlying": "TXO", "name": "台指選擇權", "spot": _twii(), "currency": "TWD", "source": "Yahoo 股市（期交所連不上時的備援）"}
    if not secs:
        return {**base, "expiries": [], "rows": []}
    cur = next((x for x in secs if x["id"] == expiry), secs[0])
    rows = {}
    for r in _yopt_rows(cur["id"]):
        k = r.get("strikePrice")
        if not k:
            continue
        row = rows.setdefault(float(k), {"strike": float(k)})
        for side in ("CALL", "PUT"):
            if r.get(side):
                row["call" if side == "CALL" else "put"] = _yopt_q(cur["id"], k, side, r[side], cur.get("name"))

    def lab(x):
        d = datetime.fromtimestamp(x["expiryTime"], TW)
        return f"{x.get('name')}（{'月選' if x.get('parentId') == 'TXO' else '週選'} {d.month}/{d.day} 結算）"
    return {**base, "expiries": [{"id": x["id"], "label": lab(x)} for x in secs], "expiry": cur["id"],
            "rows": sorted(rows.values(), key=lambda r: r["strike"])}


def tw_options(expiry=None):
    try:
        rows = _txo_rows()
    except Exception as e:  # 期交所連不上：改用 Yahoo 股市
        print("TAIFEX options fallback:", e, file=sys.stderr)
        return _tw_options_yahoo(expiry if expiry and YOPT_SID_RE.match(expiry) else None)
    spot = None
    series = {}
    for r in rows:
        if r["SymbolID"] == "TXO-Q":
            spot = _num(r.get("CLastPrice"))
            continue
        m = OPT_RE.match(r["SymbolID"])
        if not m:
            continue
        prefix, strike, letter, yd = m.groups()
        call = letter <= "L"
        month = (ord(letter) - ord("A")) % 12 + 1
        key = r.get("DispEName") or f"{prefix}{month}{yd}"
        s = series.setdefault(key, {"id": key, "prefix": prefix, "month": month, "year": int(yd), "rows": {}})
        q = _tfq(r)
        q["strike"] = float(strike)
        s["rows"].setdefault(float(strike), {"strike": float(strike)})["call" if call else "put"] = q

    def order(s):  # 依到期日排序（名稱裡有日期就用，月選沒有日期時以當月第三個週三估算）
        m = re.search(r"(\d{4})/(\d{2})/(\d{2})", s["id"])
        if m:
            return m.group(0)
        y = 2020 + s["year"] if s["year"] >= 6 else 2030 + s["year"]
        return f"{y}/{s['month']:02d}/18"
    exps = sorted(series.values(), key=order)
    if not exps:
        return {"underlying": "TXO", "name": "台指選擇權", "spot": spot, "expiries": [], "rows": []}
    cur = next((s for s in exps if s["id"] == expiry), exps[0])

    def lab(s):
        return f"{s['id']}（{'月選' if s['prefix'] == 'TXO' else '週選'}）"
    return {"underlying": "TXO", "name": "台指選擇權", "spot": spot, "currency": "TWD",
            "expiries": [{"id": s["id"], "label": lab(s)} for s in exps], "expiry": cur["id"],
            "rows": sorted(cur["rows"].values(), key=lambda r: r["strike"])}


# ---------------- 新聞 ----------------
def _rss_items(xml):
    items = []
    for it in re.findall(r"<item>(.*?)</item>", xml, re.S):
        def tag(t):
            m = re.search(rf"<{t}>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</{t}>", it, re.S)
            return m.group(1).strip() if m else ""
        ts = None
        try:
            ts = int(datetime.strptime(tag("pubDate"), "%a, %d %b %Y %H:%M:%S %Z").replace(tzinfo=timezone.utc).timestamp())
        except ValueError:
            pass
        items.append({"title": tag("title"), "link": tag("link"), "publisher": "Yahoo股市", "time": ts})
    return items


def news(code=None):
    def load():
        out = []
        if code and not is_tw(code):
            d = fetch_json("https://query1.finance.yahoo.com/v1/finance/search?quotesCount=0&newsCount=20&q=" + urllib.parse.quote(yahoo_symbol(code)))
            out = [{"title": n["title"], "link": n["link"], "publisher": n.get("publisher"), "time": n.get("providerPublishTime")}
                   for n in d.get("news", [])]
        elif code:
            out = _rss_items(fetch(f"https://tw.stock.yahoo.com/rss?s={urllib.parse.quote(code)}"))
        else:
            for cat, label in (("tw_stock", "台股"), ("wd_stock", "國際股")):
                try:
                    d = fetch_json(f"https://api.cnyes.com/media/api/v1/newslist/category/{cat}?limit=30")
                    for n in d["items"]["data"]:
                        out.append({"title": n["title"], "link": f"https://news.cnyes.com/news/id/{n['newsId']}", "publisher": "鉅亨網",
                                    "time": n.get("publishAt"), "cat": label, "summary": n.get("summary")})
                except Exception as e:
                    print("cnyes error:", e, file=sys.stderr)
            out.sort(key=lambda n: -(n["time"] or 0))
        return out
    return cached(f"news:{code}", 180, load)


# ---------------- 日曆 ----------------
def _roc(d):  # 民國 1151113 -> 20261113
    return f"{int(d[:3]) + 1911}{d[3:]}" if d and len(d) == 7 else d


def calendar(date):
    """date: YYYY-MM-DD"""
    def nas(kind):
        d = fetch_json(f"https://api.nasdaq.com/api/calendar/{kind}?date={date}", 15)
        return ((d.get("data") or {}).get("rows")) or []

    def load():
        res = {"date": date}
        try:
            res["earnings"] = [{"symbol": r.get("symbol"), "name": r.get("name"), "time": r.get("time"), "cap": r.get("marketCap"),
                                "eps": r.get("epsForecast"), "lastEps": r.get("lastYearEPS")} for r in nas("earnings")]
        except Exception as e:
            res["earnings"] = []
            print("earnings error:", e, file=sys.stderr)
        try:
            res["economic"] = [{"time": r.get("gmt"), "country": r.get("country"), "event": r.get("eventName"), "actual": r.get("actual"),
                                "consensus": r.get("consensus"), "previous": r.get("previous")} for r in nas("economicevents")]
        except Exception as e:
            res["economic"] = []
            print("econ error:", e, file=sys.stderr)
        return res
    out = dict(cached(f"cal:{date}", 1800, load))
    try:
        divs = cached("twdiv", 6 * 3600, lambda: fetch_json("https://openapi.twse.com.tw/v1/exchangeReport/TWT48U_ALL", 20))
        out["twDividends"] = [{"date": _roc(r["Date"]), "code": r["Code"], "name": r["Name"], "type": r.get("Exdividend"),
                               "cash": _num(r.get("CashDividend")), "stock": r.get("StockDividendRatio")} for r in divs]
    except Exception as e:
        out["twDividends"] = []
        print("div error:", e, file=sys.stderr)
    try:
        hol = cached("twhol", 86400, lambda: fetch_json("https://openapi.twse.com.tw/v1/holidaySchedule/holidaySchedule", 20))
        out["twHolidays"] = [{"date": _roc(r["Date"]), "name": r["Name"], "desc": r.get("Description")} for r in hol]
    except Exception as e:
        out["twHolidays"] = []
        print("holiday error:", e, file=sys.stderr)
    return out



# ---------------- 個股資訊 ----------------
def _open_data(url, ttl=6 * 3600):
    return cached("od:" + url, ttl, lambda: fetch_json(url, 25))


def _find(rows, code, *keys):
    for r in rows or []:
        for k in keys:
            if str(r.get(k, "")).strip() == code:
                return r
    return None


def _roc_date(s):
    s = str(s or "").strip()
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}/{s[4:6]}/{s[6:]}"
    return f"{int(s[:3]) + 1911}/{s[3:5]}/{s[5:7]}" if len(s) == 7 and s.isdigit() else s


def _money(v):
    n = _num(v)
    return f"{n / 1e8:,.2f} 億元" if n else v


def _shares(v):
    n = _num(v)
    return f"{n:,.0f} 股（{n / 1000:,.0f} 張）" if n else v


def _div_history(code):
    sym = yahoo_symbol(code)
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?range=10y&interval=3mo&events=div"
    d = cached("div:" + sym, 6 * 3600, lambda: fetch_json(url))["chart"]["result"][0]
    divs = sorted(((d.get("events") or {}).get("dividends") or {}).values(), key=lambda x: -x["date"])
    return [{"date": datetime.fromtimestamp(x["date"], timezone.utc).strftime("%Y/%m/%d"), "amount": round(x["amount"], 4)} for x in divs[:40]]


def _summary(code, modules):
    sym = yahoo_symbol(code)
    url = f"https://query2.finance.yahoo.com/v10/finance/quoteSummary/{urllib.parse.quote(sym)}?modules={modules}"
    r = cached(f"qs:{sym}:{modules}", 3600, lambda: yahoo_auth_json(url))
    res = (r.get("quoteSummary") or {}).get("result") or [{}]
    return res[0] or {}


def _raw(x):
    return x.get("raw") if isinstance(x, dict) else x


def _fmt(x):
    if isinstance(x, dict):
        return x.get("fmt") or x.get("longFmt") or x.get("raw")
    return x


def _eps_fin(s):
    e = s.get("earnings") or {}
    eps = [{"q": q.get("date"), "actual": _raw(q.get("actual")), "estimate": _raw(q.get("estimate"))}
           for q in ((e.get("earningsChart") or {}).get("quarterly") or [])]
    fin = [{"year": y.get("date"), "revenue": _raw(y.get("revenue")), "earnings": _raw(y.get("earnings"))}
           for y in ((e.get("financialsChart") or {}).get("yearly") or [])]
    return eps, fin


def tw_info(code):
    mkt = market_of(code) or "tse"
    out = {"code": code, "market": "tw", "mkt": mkt}
    if mkt == "tse":
        prof = _find(_open_data("https://openapi.twse.com.tw/v1/opendata/t187ap03_L"), code, "公司代號")
        rev = _find(_open_data("https://openapi.twse.com.tw/v1/opendata/t187ap05_L"), code, "公司代號")
        val = _find(_open_data("https://openapi.twse.com.tw/v1/exchangeReport/BWIBBU_ALL", 3600), code, "Code")
        ann = [r for r in _open_data("https://openapi.twse.com.tw/v1/opendata/t187ap04_L", 900) if str(r.get("公司代號")).strip() == code]
        if prof:
            g = prof.get
            out["profile"] = [["公司名稱", g("公司名稱")], ["英文簡稱", g("英文簡稱")], ["董事長", g("董事長")], ["總經理", g("總經理")],
                              ["發言人", f"{g('發言人') or ''}（{g('發言人職稱') or ''}）"], ["成立日期", _roc_date(g("成立日期"))],
                              ["上市日期", _roc_date(g("上市日期"))], ["實收資本額", _money(g("實收資本額"))], ["已發行普通股數", _shares(g("已發行普通股數或TDR原股發行股數"))],
                              ["簽證會計師事務所", g("簽證會計師事務所")], ["股務代理", g("股票過戶機構")], ["電話", g("總機電話")],
                              ["地址", g("住址")], ["網址", g("網址")]]
        if val:
            out["valuation"] = {"pe": _num(val.get("PEratio")), "yield": _num(val.get("DividendYield")), "pb": _num(val.get("PBratio")), "date": _roc_date(val.get("Date"))}
        out["announcements"] = [{"date": _roc_date(r.get("發言日期")), "time": str(r.get("發言時間", "")).zfill(6),
                                 "title": (r.get("主旨 ") or r.get("主旨") or "").strip(), "desc": (r.get("說明") or "").strip()} for r in ann]
    else:
        prof = _find(_open_data("https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O"), code, "SecuritiesCompanyCode")
        rev = _find(_open_data("https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap05_O"), code, "公司代號")
        val = _find(_open_data("https://www.tpex.org.tw/openapi/v1/tpex_mainboard_peratio_analysis", 3600), code, "SecuritiesCompanyCode")
        ann = [r for r in _open_data("https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap04_O", 900) if str(r.get("SecuritiesCompanyCode")).strip() == code]
        if prof:
            g = prof.get
            out["profile"] = [["公司名稱", g("CompanyName")], ["英文簡稱", g("Symbol")], ["董事長", g("Chairman")], ["總經理", g("GeneralManager")],
                              ["發言人", f"{g('Spokesman') or ''}（{g('TitleOfSpokesman') or ''}）"], ["成立日期", _roc_date(g("DateOfIncorporation"))],
                              ["上櫃日期", _roc_date(g("DateOfListing"))], ["實收資本額", _money(g("Paidin.Capital.NTDollars"))], ["已發行普通股數", _shares(g("IssueShares"))],
                              ["簽證會計師事務所", g("AccountingFirm")], ["股務代理", g("StockTransferAgent")], ["電話", g("Telephone")],
                              ["地址", g("Address")], ["網址", g("WebAddress")]]
        if val:
            out["valuation"] = {"pe": _num(val.get("PriceEarningRatio")), "yield": _num(val.get("YieldRatio")), "pb": _num(val.get("PriceBookRatio")), "date": _roc_date(val.get("Date"))}
        out["announcements"] = [{"date": _roc_date(r.get("發言日期")), "time": str(r.get("發言時間", "")).zfill(6),
                                 "title": (r.get("主旨") or "").strip(), "desc": (r.get("說明") or "").strip()} for r in ann]
    if rev:
        ym = str(rev.get("資料年月", ""))
        out["revenue"] = {"month": f"{int(ym[:3]) + 1911}/{ym[3:]}" if len(ym) == 5 else ym, "industry": rev.get("產業別"),
                          "cur": _num(rev.get("營業收入-當月營收")), "prev": _num(rev.get("營業收入-上月營收")), "lastYear": _num(rev.get("營業收入-去年當月營收")),
                          "mom": _num(rev.get("營業收入-上月比較增減(%)")), "yoy": _num(rev.get("營業收入-去年同月增減(%)")),
                          "ytd": _num(rev.get("累計營業收入-當月累計營收")), "ytdLast": _num(rev.get("累計營業收入-去年累計營收")),
                          "ytdYoy": _num(rev.get("累計營業收入-前期比較增減(%)")), "note": (rev.get("備註") or "").strip()}
    out["dividends"] = _safe(_div_history, code, [])
    if prof:
        out["shares"] = _num(prof.get("已發行普通股數或TDR原股發行股數") or prof.get("IssueShares"))
    s = _safe(lambda c: _summary(c, "earnings,financialData"), code, {})
    out["eps"], out["financials"] = _eps_fin(s)
    return out


def us_info(code):
    s = _summary(code, "assetProfile,summaryDetail,defaultKeyStatistics,financialData,calendarEvents,earnings,price")
    ap, sd, ks, fd, ce, pr = (s.get(k) or {} for k in ("assetProfile", "summaryDetail", "defaultKeyStatistics", "financialData", "calendarEvents", "price"))
    out = {"code": code, "market": "us"}
    out["profile"] = [["公司名稱", pr.get("longName") or pr.get("shortName")], ["產業", f"{ap.get('sector') or ''}／{ap.get('industry') or ''}"],
                      ["員工人數", f"{ap['fullTimeEmployees']:,}" if ap.get("fullTimeEmployees") else None], ["交易所", pr.get("exchangeName")],
                      ["地址", ", ".join(x for x in (ap.get("address1"), ap.get("city"), ap.get("state"), ap.get("country")) if x)],
                      ["電話", ap.get("phone")], ["網址", ap.get("website")]]
    out["officers"] = [[o.get("name"), o.get("title")] for o in (ap.get("companyOfficers") or [])[:5]]
    out["summary"] = ap.get("longBusinessSummary")
    out["stats"] = [["市值", _fmt(sd.get("marketCap")) or _fmt(pr.get("marketCap"))], ["本益比 (TTM)", _fmt(sd.get("trailingPE"))], ["預估本益比", _fmt(sd.get("forwardPE"))],
                    ["每股盈餘 (TTM)", _fmt(ks.get("trailingEps"))], ["股價淨值比", _fmt(ks.get("priceToBook"))], ["殖利率", _fmt(sd.get("dividendYield"))],
                    ["Beta", _fmt(sd.get("beta"))], ["52 週區間", f"{_fmt(sd.get('fiftyTwoWeekLow'))} – {_fmt(sd.get('fiftyTwoWeekHigh'))}"],
                    ["營收 (TTM)", _fmt(fd.get("totalRevenue"))], ["營收成長 (YoY)", _fmt(fd.get("revenueGrowth"))], ["毛利率", _fmt(fd.get("grossMargins"))],
                    ["營業利益率", _fmt(fd.get("operatingMargins"))], ["淨利率", _fmt(fd.get("profitMargins"))], ["股東權益報酬率", _fmt(fd.get("returnOnEquity"))],
                    ["現金", _fmt(fd.get("totalCash"))], ["負債", _fmt(fd.get("totalDebt"))], ["流通股數", _fmt(ks.get("sharesOutstanding"))],
                    ["放空比例", _fmt(ks.get("shortPercentOfFloat"))]]
    out["analyst"] = {"target": _raw(fd.get("targetMeanPrice")), "high": _raw(fd.get("targetHighPrice")), "low": _raw(fd.get("targetLowPrice")),
                      "rec": fd.get("recommendationKey"), "count": _raw(fd.get("numberOfAnalystOpinions")), "price": _raw(fd.get("currentPrice"))}
    ed = (ce.get("earnings") or {}).get("earningsDate") or []
    out["events"] = [["下次財報", " ~ ".join(_fmt(x) for x in ed[:2]) if ed else None], ["除息日", _fmt(ce.get("exDividendDate"))], ["配息日", _fmt(ce.get("dividendDate"))]]
    out["eps"], out["financials"] = _eps_fin(s)
    out["dividends"] = _safe(_div_history, code, [])
    out["shares"] = _raw(ks.get("sharesOutstanding"))
    return out


def stock_info(code, tr=False):
    if is_fut(code):  # 期貨沒有公司資料（Yahoo 也查不到），只給名稱
        return {"code": code, "name": FUT[code][2], "market": "tw", "news": []}
    if is_crypto(code):
        return {"code": code, "name": code[2:-4] + "/USDT", "market": "crypto", "news": []}
    info = dict(tw_info(code) if is_tw(code) else us_info(code))
    info["news"] = _safe(news, code, [])
    if tr and not is_tw(code):
        info["news"] = add_translation(info["news"])
        if info.get("summary"):
            info["summary_zh"] = (translate_zh([info["summary"]]) or [None])[0]
        # 產業別、經營團隊職稱也翻成中文
        prof = [list(r) for r in info.get("profile") or []]
        offs = [list(r) for r in info.get("officers") or []]
        targets = [r for r in prof if r[0] == "產業" and r[1]] + [r for r in offs if r[1]]
        for r, zh in zip(targets, translate_zh([r[1] for r in targets])):
            if zh and zh != r[1]:
                r[1] = zh
        info["profile"], info["officers"] = prof, offs
    return info


# ---------------- 英文翻譯（新聞標題、公司簡介） ----------------
# 使用 Google 翻譯的公開網頁端點；失敗時前端照樣顯示原文，並附「翻譯」連結
_TR, _tr_lock, _tr_fail = {}, threading.Lock(), [0.0]
_CJK = re.compile(r"[぀-ヿ㐀-鿿]")


def translate_zh(texts):
    texts = [t if isinstance(t, str) else "" for t in texts]
    need = [t for t in dict.fromkeys(texts) if t.strip() and t not in _TR and not _CJK.search(t) and re.search(r"[A-Za-z]{2}", t)]
    if need and time.time() - _tr_fail[0] > 300:  # 失敗後 5 分鐘內不再嘗試
        chunks, cur, size = [], [], 0
        for t in need:
            if cur and (size + len(t) > 4000 or len(cur) >= 40):
                chunks.append(cur); cur, size = [], 0
            cur.append(t[:4500]); size += len(t)
        if cur:
            chunks.append(cur)
        for ch in chunks:
            try:
                body = urllib.parse.urlencode([("q", t) for t in ch]).encode()
                req = urllib.request.Request("https://translate.googleapis.com/translate_a/t?client=gtx&sl=en&tl=zh-TW", data=body,
                                             headers={"User-Agent": UA, "Content-Type": "application/x-www-form-urlencoded;charset=utf-8"})
                with urllib.request.urlopen(req, timeout=10, context=SSL_CTX) as r:
                    res = json.loads(r.read().decode("utf-8"))
                if isinstance(res, str):
                    res = [res]
                with _tr_lock:
                    if len(_TR) > 5000:
                        _TR.clear()
                    for src, dst in zip(ch, res):
                        dst = dst[0] if isinstance(dst, list) else dst
                        if isinstance(dst, str) and dst.strip():
                            _TR[src] = dst
            except Exception as e:
                _tr_fail[0] = time.time()
                print("translate error:", e, file=sys.stderr)
                break
    return [_TR.get(t) for t in texts]


def add_translation(items, key="title"):
    items = [dict(n) for n in items]
    for n, zh in zip(items, translate_zh([n.get(key) for n in items])):
        if zh:
            n[key + "_zh"] = zh
    return items



# ---------------- 週日曆 ----------------
# 紐約證交所休市日（含提早收盤）
NYSE_HOLIDAYS = {
    "2026-01-01": "元旦", "2026-01-19": "馬丁路德金恩紀念日", "2026-02-16": "總統日", "2026-04-03": "耶穌受難日",
    "2026-05-25": "陣亡將士紀念日", "2026-06-19": "六月節", "2026-07-03": "獨立紀念日（補假）", "2026-09-07": "勞動節",
    "2026-11-26": "感恩節", "2026-11-27": "感恩節翌日（提早 13:00 收盤）", "2026-12-24": "平安夜（提早 13:00 收盤）", "2026-12-25": "聖誕節",
    "2027-01-01": "元旦", "2027-01-18": "馬丁路德金恩紀念日", "2027-02-15": "總統日", "2027-03-26": "耶穌受難日",
    "2027-05-31": "陣亡將士紀念日", "2027-06-18": "六月節（補假）", "2027-07-05": "獨立紀念日（補假）", "2027-09-06": "勞動節",
    "2027-11-25": "感恩節", "2027-11-26": "感恩節翌日（提早 13:00 收盤）", "2027-12-24": "聖誕節（補假）",
}
COUNTRY_ZH = {"United States": "美國", "China": "中國", "Japan": "日本", "Euro Zone": "歐元區", "Germany": "德國", "United Kingdom": "英國",
              "France": "法國", "Italy": "義大利", "Spain": "西班牙", "Canada": "加拿大", "Australia": "澳洲", "New Zealand": "紐西蘭",
              "South Korea": "南韓", "India": "印度", "Brazil": "巴西", "Russia": "俄羅斯", "South Africa": "南非", "Switzerland": "瑞士"}


def _us_dst(d):
    """美國夏令時間：三月第二個週日 ~ 十一月第一個週日。"""
    def nth_sunday(y, m, n):
        first = datetime(y, m, 1)
        return first + timedelta(days=(6 - first.weekday()) % 7 + 7 * (n - 1))
    return nth_sunday(d.year, 3, 2) <= d < nth_sunday(d.year, 11, 1)


def _et_to_tw(date_str, hhmm):
    """Nasdaq 經濟數據時間為美東時間 -> 台北時間 (date, HH:MM)。"""
    try:
        h, m = map(int, hhmm.split(":"))
    except (ValueError, AttributeError):
        return date_str, None
    et = datetime.strptime(date_str, "%Y-%m-%d").replace(hour=h, minute=m)
    tw = et + timedelta(hours=12 if _us_dst(et) else 13)
    return tw.strftime("%Y-%m-%d"), tw.strftime("%H:%M")


def _nas_rows(kind, date):
    def load():
        d = fetch_json(f"https://api.nasdaq.com/api/calendar/{kind}?date={date}", 15).get("data") or {}
        return (d.get("calendar") or {}).get("rows") or d.get("rows") or []
    return cached(f"nas:{kind}:{date}", 1800, load)


def cal_week(start, mkt):
    """start: 週日 YYYY-MM-DD。回傳 {date: [events]}，時間一律台北時間。"""
    d0 = datetime.strptime(start, "%Y-%m-%d")
    days = [(d0 + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(7)]
    out = {d: [] for d in days}

    def add(date, ev):
        if date in out:
            out[date].append(ev)
    # 經濟數據（前一天也抓，因為時差可能跨日）
    econ_days = [(d0 + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(-1, 7)]
    for date, rows in zip(econ_days, pmap(lambda d: _safe(lambda x: _nas_rows("economicevents", x), d, []), econ_days)):
        for r in rows:
            td, tt = _et_to_tw(date, r.get("gmt"))
            c = r.get("country")
            clean = lambda v: (v or "").replace("&nbsp;", "").strip() or None
            add(td, {"type": "econ", "time": tt, "country": c, "countryZh": COUNTRY_ZH.get(c, c), "title": r.get("eventName"),
                     "actual": clean(r.get("actual")), "consensus": clean(r.get("consensus")), "previous": clean(r.get("previous"))})
    if mkt == "us":
        for date, rows in zip(days, pmap(lambda d: _safe(lambda x: _nas_rows("earnings", x), d, []), days)):
            for r in rows:
                cap = _num(str(r.get("marketCap") or "").replace("$", "").replace(",", "")) or 0
                t = {"time-pre-market": "pre", "time-after-hours": "post"}.get(r.get("time"))
                add(date, {"type": "earn", "code": "US." + r["symbol"], "symbol": r["symbol"], "title": r.get("name"), "cap": cap,
                           "session": t, "eps": r.get("epsForecast"), "lastEps": r.get("lastYearEPS"), "quarter": r.get("fiscalQuarterEnding")})
        for date, rows in zip(days, pmap(lambda d: _safe(lambda x: _nas_rows("dividends", x), d, []), days)):
            for r in rows:
                add(date, {"type": "div", "code": "US." + r["symbol"], "symbol": r["symbol"], "title": r.get("companyName"),
                           "amount": r.get("dividend_Rate"), "annual": r.get("indicated_Annual_Dividend"), "pay": r.get("payment_Date")})
        for d in days:
            if d in NYSE_HOLIDAYS:
                add(d, {"type": "hol", "title": "美股" + ("提早收盤" if "提早" in NYSE_HOLIDAYS[d] else "休市"), "desc": NYSE_HOLIDAYS[d]})
    else:
        try:
            divs = cached("twdiv", 6 * 3600, lambda: fetch_json("https://openapi.twse.com.tw/v1/exchangeReport/TWT48U_ALL", 20))
        except Exception:
            divs = []
        for r in divs:
            dd = _roc(r["Date"])
            dd = f"{dd[:4]}-{dd[4:6]}-{dd[6:]}"
            add(dd, {"type": "div", "code": r["Code"], "symbol": r["Code"], "title": r["Name"], "kind": r.get("Exdividend"),
                     "amount": _num(r.get("CashDividend")), "stock": r.get("StockDividendRatio")})
        try:
            hol = cached("twhol", 86400, lambda: fetch_json("https://openapi.twse.com.tw/v1/holidaySchedule/holidaySchedule", 20))
        except Exception:
            hol = []
        for h in hol:
            dd = _roc(h["Date"])
            name = h.get("Name") or ""
            if "開始交易" in name or "最後交易" in name:
                kind = "台股" + ("開始交易" if "開始交易" in name else "最後交易")
            else:
                kind = "台股休市"
            add(f"{dd[:4]}-{dd[4:6]}-{dd[6:]}", {"type": "hol", "title": kind, "desc": name})
    for d in out:
        out[d].sort(key=lambda e: (e["type"] != "hol", e.get("time") or "99:99", -(e.get("cap") or 0)))
    return {"start": start, "days": days, "events": out}



# ---------------- 設定檔、推播 ----------------
CONFIG_FILE = os.path.join(DATA_DIR, "config.json")
STRAT_FILE = os.path.join(DATA_DIR, "strategies.json")
EVENT_FILE = os.path.join(DATA_DIR, "strategy_events.json")
_store_lock = threading.RLock()


def _jload(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _jsave(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def config_get():
    return _jload(CONFIG_FILE, {"notify": {}})


def config_public():
    """回傳給前端時把 token 遮起來。"""
    c = config_get().get("notify", {})
    def mask(v):
        return (v[:4] + "…" + v[-4:]) if isinstance(v, str) and len(v) > 10 else ("已設定" if v else "")
    return {"telegram": {"enabled": bool(c.get("telegram", {}).get("enabled")), "token": mask(c.get("telegram", {}).get("token")), "chat_id": c.get("telegram", {}).get("chat_id", "")},
            "discord": {"enabled": bool(c.get("discord", {}).get("enabled")), "webhook": mask(c.get("discord", {}).get("webhook"))},
            "ntfy": {"enabled": bool(c.get("ntfy", {}).get("enabled")), "topic": c.get("ntfy", {}).get("topic", ""), "server": c.get("ntfy", {}).get("server", "https://ntfy.sh")},
            "base_url": c.get("base_url", ""), "mode": c.get("mode", "both")}


def config_set_notify(body):
    with _store_lock:
        cfg = config_get()
        n = cfg.setdefault("notify", {})
        for ch, keys in (("telegram", ("token", "chat_id")), ("discord", ("webhook",)), ("ntfy", ("topic", "server"))):
            if ch in body:
                cur = n.setdefault(ch, {})
                cur["enabled"] = bool(body[ch].get("enabled"))
                for k in keys:
                    v = body[ch].get(k)
                    if v is not None and "…" not in str(v) and v != "已設定":  # 遮罩值代表沒改
                        cur[k] = str(v).strip()
        if "base_url" in body:
            n["base_url"] = str(body.get("base_url") or "").strip()
        if body.get("mode") in ("instant", "summary", "both"):
            n["mode"] = body["mode"]
        _jsave(CONFIG_FILE, cfg)
    return {"ok": True, "msg": "推播設定已儲存"}


# ---------------- Alpaca 夜盤資料（美東 20:00–04:00，Blue Ocean ATS） ----------------
ALPACA_DATA = "https://data.alpaca.markets"
_alp_feed = {}  # 記住哪個 feed 這個帳號能用：{"bars": "boats", "latest": "overnight"}


def alpaca_keys():
    a = config_get().get("alpaca") or {}
    return (a.get("key") or "", a.get("secret") or "")


def alpaca_on():
    k, sec = alpaca_keys()
    return bool(k and sec)


def _alp_sym(code):
    return code[3:].replace("-", ".")  # US.BRK-B -> BRK.B


class AlpacaError(Exception):
    pass


def _alp_get(path, params):
    k, sec = alpaca_keys()
    if not (k and sec):
        raise AlpacaError("尚未設定 Alpaca 金鑰")
    url = ALPACA_DATA + path + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"APCA-API-KEY-ID": k, "APCA-API-SECRET-KEY": sec, "Accept": "application/json", "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=8, context=SSL_CTX) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            msg = json.loads(raw).get("message") or raw[:120]
        except ValueError:
            msg = ""
        hint = {401: "金鑰不正確", 403: "這個帳號的方案沒有夜盤資料權限", 429: "請求太頻繁，稍後再試"}.get(e.code, "")
        raise AlpacaError(f"HTTP {e.code} {hint} {msg}".strip()) from None


def _alp_try(kind, path, params):
    """依序試 boats / overnight 兩種 feed，第一個成功的記起來下次直接用。"""
    feeds = [_alp_feed[kind]] if kind in _alp_feed else ["boats", "overnight"]
    err = None
    for f in feeds:
        try:
            d = _alp_get(path, dict(params, feed=f))
            _alp_feed[kind] = f
            return d
        except AlpacaError as e:
            err = e
    _alp_feed.pop(kind, None)
    raise err


def _iso_ts(s):
    return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())


def alpaca_latest(codes):
    """美股代號 -> 最新一筆夜盤成交 {"price","ts"}。"""
    syms = sorted({_alp_sym(c) for c in codes})
    if not syms or not alpaca_on():
        return {}

    def load():
        d = _alp_try("latest", "/v2/stocks/trades/latest", {"symbols": ",".join(syms)})
        return {sym: {"price": t["p"], "ts": _iso_ts(t["t"])} for sym, t in (d.get("trades") or {}).items() if t.get("p")}
    try:
        got = cached("alp:last:" + ",".join(syms), 4, load)
    except Exception as e:  # 金鑰錯、方案沒權限：報價照舊，不要讓整個報價失敗
        print("[alpaca] latest:", e)
        return {}
    return {c: got[_alp_sym(c)] for c in codes if _alp_sym(c) in got}


_alp_delayed = [False]  # 免費方案不能查最近 15 分鐘的 BOATS 分K


ALP_TF = {"1Min": 60, "5Min": 300, "15Min": 900, "30Min": 1800}


def alpaca_night_bars(code, start, end, tf="1Min"):
    if not code.startswith("US."):
        return {"bars": [], "error": "只有美股有夜盤"}
    if not alpaca_on():
        return {"bars": [], "error": "nokey"}
    now = int(time.time())
    start, end = int(start), min(int(end), now + 60)
    if end <= start:
        return {"bars": []}
    iso = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    sym = _alp_sym(code)
    tf = tf if tf in ALP_TF else "1Min"; step = ALP_TF[tf]

    def get(stop):
        bars, tok = [], None
        for _ in range(5):
            prm = {"symbols": sym, "timeframe": tf, "start": iso(start), "end": iso(stop), "limit": 10000, "sort": "asc", "feed": "boats"}
            if tok:
                prm["page_token"] = tok
            d = _alp_get("/v2/stocks/bars", prm)
            for x in (d.get("bars") or {}).get(sym) or []:
                bars.append({"t": _iso_ts(x["t"]), "o": x["o"], "h": x["h"], "l": x["l"], "c": x["c"], "v": x.get("v", 0)})
            tok = d.get("next_page_token")
            if not tok:
                break
        return bars

    def load():
        stop = min(end, now - 16 * 60) if _alp_delayed[0] else end
        bars = []
        if stop > start:
            try:
                bars = get(stop)
            except AlpacaError as e:
                if "recent" not in str(e) or _alp_delayed[0]:
                    raise
                _alp_delayed[0] = True
                stop = min(end, now - 16 * 60)
                bars = get(stop) if stop > start else []
        if _alp_delayed[0] and end > now - 16 * 60:  # 最近 15 分鐘用最新成交補一根，之後由即時報價接著畫
            x = alpaca_latest([code]).get(code)
            if x and start <= x["ts"] < end:
                t = x["ts"] // step * step
                if bars and bars[-1]["t"] == t:
                    b = bars[-1]; b["c"] = x["price"]; b["h"] = max(b["h"], x["price"]); b["l"] = min(b["l"], x["price"])
                elif not bars or t > bars[-1]["t"]:
                    bars.append({"t": t, "o": x["price"], "h": x["price"], "l": x["price"], "c": x["price"], "v": 0})
        return {"bars": bars, "delayed": _alp_delayed[0]}
    try:
        return cached(f"alp:bars:{sym}:{tf}:{start}:{end // 30}:{now // 30}", 20, load)
    except AlpacaError as e:
        return {"bars": [], "error": str(e)}


def config_alpaca_public():
    k, sec = alpaca_keys()
    return {"key": (k[:4] + "…" + k[-4:]) if len(k) > 10 else ("已設定" if k else ""), "secret": "已設定" if sec else ""}


def config_set_alpaca(body):
    with _store_lock:
        cfg = config_get()
        a = cfg.setdefault("alpaca", {})
        for k in ("key", "secret"):
            v = body.get(k)
            if v is not None and "…" not in str(v) and v != "已設定":
                a[k] = str(v).strip()
        _jsave(CONFIG_FILE, cfg)
    _alp_feed.clear()
    with _cache_lock:
        for k in [k for k in _cache if k.startswith("alp:")]:
            _cache.pop(k, None)
    if not alpaca_on():
        return {"ok": True, "msg": "已清除 Alpaca 金鑰"}
    try:
        d = _alp_try("latest", "/v2/stocks/trades/latest", {"symbols": "SPY"})
        t = (d.get("trades") or {}).get("SPY") or {}
        return {"ok": True, "msg": f"Alpaca 連線成功（{_alp_feed.get('latest')}，SPY 最新夜盤成交 {t.get('p', '--')}）"}
    except AlpacaError as e:
        return {"ok": False, "msg": "金鑰已儲存，但連線失敗：" + str(e)}


def _post(url, data, headers=None, form=False):
    body = (urllib.parse.urlencode(data).encode() if form else
            data.encode("utf-8") if isinstance(data, str) else json.dumps(data).encode("utf-8"))
    h = {"User-Agent": UA, "Content-Type": "application/x-www-form-urlencoded" if form else
         ("text/plain; charset=utf-8" if isinstance(data, str) else "application/json")}
    h.update(headers or {})
    with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=h), timeout=10, context=SSL_CTX) as r:
        return r.status


def push(title, text, only=None, url=None, tags=None, priority=None):
    """送到所有已啟用的推播管道。text 可用 **粗體**；url 是點通知要打開的網址。回傳每個管道的結果。"""
    n = config_get().get("notify", {})
    res = {}
    plain = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    t = n.get("telegram", {})
    if t.get("enabled") and t.get("token") and t.get("chat_id") and (not only or only == "telegram"):
        try:
            h = lambda x: x.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            body = f"<b>{h(title)}</b>\n\n" + re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", h(text))
            if url:
                body += f'\n\n<a href="{h(url)}">在 NightMarket 打開</a>'
            _post(f"https://api.telegram.org/bot{t['token']}/sendMessage",
                  {"chat_id": t["chat_id"], "text": body[:4000], "parse_mode": "HTML", "disable_web_page_preview": "true"}, form=True)
            res["telegram"] = "ok"
        except Exception as e:
            res["telegram"] = f"失敗：{e}"
    d = n.get("discord", {})
    if d.get("enabled") and d.get("webhook") and (not only or only == "discord"):
        try:
            emb = {"title": title[:250], "description": text[:4000], "color": {"buy": 0xF0444F, "sell": 0x17B978}.get(priority, 0xF5A524)}
            if url:
                emb["url"] = url
            _post(d["webhook"], {"embeds": [emb]})
            res["discord"] = "ok"
        except Exception as e:
            res["discord"] = f"失敗：{e}"
    f = n.get("ntfy", {})
    if f.get("enabled") and f.get("topic") and (not only or only == "ntfy"):
        try:
            server_ = (f.get("server") or "https://ntfy.sh").rstrip("/")
            msg = {"topic": f["topic"], "title": title, "message": plain[:3800], "tags": tags or ["chart_with_upwards_trend"],
                   "priority": 4 if priority in ("buy", "sell") else 3}
            if url:
                msg["click"] = url
                msg["actions"] = [{"action": "view", "label": "打開圖表", "url": url}]
            _post(server_, msg)  # JSON 發布：標題、中文、按鈕都不會變亂碼
            res["ntfy"] = "ok"
        except Exception as e:
            res["ntfy"] = f"失敗：{e}"
    return res


def app_url(code=None, view=None):
    """通知裡「打開圖表」的網址（推播設定裡填的網頁網址，例如 Tailscale 網址）。"""
    base = (config_get().get("notify", {}).get("base_url") or "").strip().rstrip("/")
    if not base:
        return None
    parts = []
    if code:
        parts += [f"mkt={'tw' if is_tw(code) else 'us'}", f"code={urllib.parse.quote(code)}"]
    if view:
        parts.append(f"view={view}")
    return base + "/" + ("#" + "&".join(parts) if parts else "")


# ---------------- 策略：存取、回測、監控 ----------------
def strategies_get():
    return _jload(STRAT_FILE, [])


def strategies_save(lst):
    with _store_lock:
        _jsave(STRAT_FILE, lst)


def strategy_upsert(st):
    st = dict(st)
    st.setdefault("id", uuid.uuid4().hex[:10])
    st["updated"] = int(time.time())
    with _store_lock:
        lst = [x for x in strategies_get() if x.get("id") != st["id"]]
        lst.insert(0, st)
        strategies_save(lst)
    return {"ok": True, "strategy": st}


def strategy_delete(sid):
    with _store_lock:
        strategies_save([x for x in strategies_get() if x.get("id") != sid])
    return {"ok": True}


def _daily(code, years=2):
    rng = {1: "1y", 2: "2y", 3: "5y", 5: "5y", 10: "10y"}.get(int(years), "2y")
    return (kline(code, "1d", rng) or {}).get("bars") or []


DEFAULT_BENCH = {"tw": "0050", "us": "US.SPY", "crypto": "C.BTCUSDT"}


def bench_of(st):
    return st.get("benchmark") or DEFAULT_BENCH.get(st.get("mkt", "tw"), "0050")


def run_backtest(body):
    st = body.get("strategy") or {}
    codes = [c for c in (st.get("universe") or []) if c][:20]
    if not codes:
        return {"error": "請至少選一檔股票"}
    if not (st.get("entry") or {}).get("rules"):
        return {"error": "請設定進場條件"}
    years = int(body.get("years") or 2)
    capital = float(body.get("capital") or (10_000_000 if st.get("mkt") == "tw" else 30_000))
    data = {}
    for code, bars in zip(codes, pmap(lambda c: _safe(lambda x: _daily(x, years), c, []), codes, HEAVY)):
        if years in (3,) and bars:  # 5y 資料截成 3 年
            cut = bars[-1]["t"] - 3 * 365 * 86400
            bars = [b for b in bars if b["t"] >= cut]
        if len(bars) > 30:
            data[code] = bars
    if not data:
        return {"error": "抓不到歷史資料"}
    bench = _safe(lambda x: _daily(x, max(years, 5) if years != 10 else 10), bench_of(st), [])
    r = S.backtest(st, data, capital, bench)
    r["stats"] = S.signal_stats(st, data, bench)
    r["benchmark"] = bench_of(st)
    r["names"] = {c: (stock_list().get(c) or {}).get("name") or c for c in data}
    return r


def events_get(since=0):
    return [e for e in _jload(EVENT_FILE, []) if e.get("t", 0) > since][:100]


def _event_add(ev):
    with _store_lock:
        lst = _jload(EVENT_FILE, [])
        lst.insert(0, ev)
        _jsave(EVENT_FILE, lst[:300])


_fired = {}  # (sid, code, kind, date) 一天只觸發一次


def _session_frac(code):
    """目前交易時段已經過的比例（台股 09:00–13:30、美股 09:30–16:00 紐約時間），收盤後為 1。"""
    if is_tw(code):
        n = datetime.now(TW)
        m = n.hour * 60 + n.minute - 9 * 60
        return max(0.05, min(1.0, m / 270))
    n = datetime.now(timezone.utc)
    off = -4 if _us_dst(n.replace(tzinfo=None)) else -5
    ny = n + timedelta(hours=off)
    m = ny.hour * 60 + ny.minute - 9 * 60 - 30
    return max(0.05, min(1.0, m / 390))


def _live_bars(code, project=False):
    """日 K 加上今天的即時報價。project=True 時盤中成交量依經過時間推估成全日量（量比條件才不會被低估）。"""
    bars = [dict(b) for b in _daily(code, 1)]
    q = quotes([code]).get(code)
    if is_crypto(code) or not bars or not q or not q.get("price"):
        return bars, q
    last = bars[-1]
    off = 8 * 3600 if is_tw(code) or is_fut(code) else -5 * 3600
    qdate = (q.get("date") or "")
    if is_fut(code) and q.get("tday"):  # 期貨夜盤算下一個交易日的 K 棒
        qdate = datetime.fromtimestamp(q["tday"], TW).strftime("%Y%m%d")
        project = False  # 夜盤＋日盤的量很難依時間推估，不推估
    ldate = datetime.fromtimestamp(last["t"] + off, timezone.utc).strftime("%Y%m%d")
    vol = (q.get("volume") or 0) * (1000 if is_tw(code) else 1)
    if qdate and qdate > ldate:  # 今天的K棒還沒進日K：用即時報價補一根
        bars.append({"t": last["t"] + 86400, "o": q.get("open") or q["price"], "h": q.get("high") or q["price"],
                     "l": q.get("low") or q["price"], "c": q["price"], "v": vol})
    else:
        last.update(c=q["price"], h=max(last["h"], q.get("high") or q["price"]), l=min(last["l"], q.get("low") or q["price"]), v=max(last["v"], vol))
    if project and q.get("isOpen"):
        frac = _session_frac(code)
        if frac < 1:
            bars[-1]["v"] = bars[-1]["v"] / frac
    return bars, q


def _market_open(mkt):
    if mkt == "tw":
        return tw_open()
    if mkt == "crypto":
        return True
    q = _safe(yahoo_quote, "US.^GSPC", None)
    return bool(q and q.get("session") == "REGULAR")


_stats_cache = {}  # (sid, 日期) -> signal_stats


def _strategy_stats(st):
    key = (st["id"], st.get("updated"), datetime.now(TW).strftime("%Y%m%d"))
    if key not in _stats_cache:
        codes = (st.get("universe") or [])[:30]
        data = {c: b for c, b in zip(codes, pmap(lambda c: _safe(lambda x: _daily(x, 5), c, []), codes, HEAVY)) if len(b) > 80}
        bench = _safe(lambda x: _daily(x, 5), bench_of(st), [])
        _stats_cache.clear() if len(_stats_cache) > 50 else None
        _stats_cache[key] = S.signal_stats(st, data, bench, horizons=(5, 20, 60))
    return _stats_cache[key]


def _pct(v, d=1):
    return "-" if v is None else f"{v * 100:+.{d}f}%"


def _stat_line(label, x, h=20):
    x = (x or {}).get(h) or (x or {}).get(str(h)) or {}
    if not x.get("n"):
        return f"{label}：沒有歷史樣本"
    warn = "（樣本少）" if x["n"] < 15 else ""
    ex = f"，比大盤 {_pct(x['excess'])}" if x.get("excess") is not None else ""
    return f"{label} {x['n']} 次{warn}：{h} 天勝率 {x['win'] * 100:.0f}%，平均 {_pct(x['avg'])}{ex}"


try:
    ZH_NAMES = json.load(open(os.path.join(ROOT, "web", "names-zh.json"), encoding="utf-8"))
except Exception:
    ZH_NAMES = {}


def zh_name(code, fallback=None):
    if is_tw(code):
        return (stock_list().get(code) or {}).get("name") or fallback or code
    return ZH_NAMES.get(code) or fallback or code


def _fmt_signal_push(st, evs):
    kind = evs[0]["kind"]
    head = "📈 進場訊號" if kind == "entry" else "📉 出場訊號"
    title = f"{head}｜{st.get('name')}" + (f"（{len(evs)} 檔）" if len(evs) > 1 else "")
    blocks = []
    for ev in evs:
        q = ev.get("q") or {}
        chg = (q["price"] / q["prev"] - 1) if q.get("price") and q.get("prev") else None
        lines = [f"**{ev['name']} {ev['code'].replace('US.', '')}**　{ev['price']:,}" + (f"（{_pct(chg, 2)}）" if chg is not None else "")]
        ok = [d["text"] for d in ev["detail"] if d.get("ok")]
        lines.append("・條件：" + "；".join(ok))
        stx = ev.get("stats")
        if stx and kind == "entry":
            lines.append("・" + _stat_line("本檔過去", stx["per"].get(ev["code"])))
        if ev.get("trade"):
            lines.append("・" + ev["trade"])
        blocks.append("\n".join(lines))
    foot = []
    stx = evs[0].get("stats")
    if stx and kind == "entry":
        foot.append(_stat_line("這個策略在整個股票池", stx["all"]))
        base = (stx.get("base") or {}).get(20) or {}
        if base.get("n"):
            foot.append(f"對照：任意一天進場，20 天平均 {_pct(base['avg'])}、勝率 {base['win'] * 100:.0f}%")
    if evs[0].get("regime"):
        foot.append(f"市場環境：{evs[0]['regime']}")
    return title, "\n\n".join(blocks) + ("\n\n" + "\n".join(foot) if foot else "") + "\n\n（過去 5 年統計，不代表未來）"


def market_regime(mkt):
    code = DEFAULT_BENCH.get(mkt, "0050")
    bars = _safe(lambda x: _daily(x, 2), code, [])
    if len(bars) < 210:
        return {"mkt": mkt, "bench": code, "regime": None}
    c = [b["c"] for b in bars]
    ma = sum(c[-200:]) / 200
    chg20 = c[-1] / c[-21] - 1
    up = c[-1] > ma and chg20 > 0
    label = ("多頭平穩" if up else "修正") + f"（{ {'tw': '0050', 'crypto': 'BTC'}.get(mkt, 'SPY')} 距 200 日線 {_pct(c[-1] / ma - 1)}、近 20 日 {_pct(chg20)}）"
    return {"mkt": mkt, "bench": code, "regime": 1 if up else 0, "label": label, "vs_ma200": c[-1] / ma - 1, "chg20": chg20}



# ---------------- 總經儀表板 ----------------
FRED_SERIES = [  # (代號, 名稱, 單位)；資料來自 FRED 公開 CSV，不用金鑰
    ("DFEDTARU", "Fed 目標利率上限", "%"),
    ("DFF", "Fed 有效利率", "%"),
    ("DGS2", "美債 2 年殖利率", "%"),
    ("DGS10", "美債 10 年殖利率", "%"),
    ("T10Y2Y", "10 年減 2 年利差", "%"),
    ("T10Y3M", "10 年減 3 個月利差", "%"),
    ("BAMLH0A0HYM2", "高收益債利差", "%"),
    ("CPIAUCSL", "CPI 年增率", "%"),
    ("UNRATE", "失業率", "%"),
]


def fred(sid, years=3):
    """FRED 單一序列。回傳 [(YYYY-MM-DD, 值)]，缺值（.）略過。"""
    def load():
        start = (datetime.now(TW) - timedelta(days=int(365 * years))).strftime("%Y-%m-%d")
        # FRED 會把瀏覽器 User-Agent 的自動請求拖到逾時，用通用的命令列工具名稱才會直接回應
        txt = fetch(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}&cosd={start}", 20, ua="curl/8.4.0")
        out = []
        for line in txt.splitlines()[1:]:
            d, _, v = line.partition(",")
            x = _num(v.strip())
            if x is not None and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d.strip()):
                out.append((d.strip(), x))
        if not out:
            raise RuntimeError("FRED 沒有資料：" + sid)
        return out
    return cached("fred:" + sid, 6 * 3600, load)


def _days_before(d, days):
    return (datetime.strptime(d, "%Y-%m-%d") - timedelta(days=days)).strftime("%Y-%m-%d")


def _ago(rows, days):
    """最後一筆往前約 days 天（當天或更早最近一筆）的值"""
    if not rows:
        return None
    target, prev = _days_before(rows[-1][0], days), None
    for d, v in rows:
        if d > target:
            break
        prev = v
    return prev


def sentiment(hy):
    """自算的美股市場情緒（0 = 極度恐慌，100 = 極度貪婪）。
    四個指標各自跟過去一年比的百分位，再平均：
    股市動能（SPY 距 125 日線）、波動率（VIX 對 50 日均值，越高越恐慌）、
    避險需求（SPY 減 TLT 的 20 日報酬）、垃圾債需求（高收益債利差，越高越恐慌）。"""
    day = lambda b: datetime.fromtimestamp(b["t"], timezone.utc).strftime("%Y-%m-%d")
    spy, vix, tlt = _daily("US.SPY", 3), _daily("Y.^VIX", 3), _daily("US.TLT", 3)
    V, T = {day(b): b["c"] for b in vix}, {day(b): b["c"] for b in tlt}
    rows = [(day(b), b["c"]) for b in spy if day(b) in V and day(b) in T]
    if len(rows) < 300:
        return None
    dates = [d for d, _ in rows]
    sc, vc, tc = [c for _, c in rows], [V[d] for d in dates], [T[d] for d in dates]
    hv, j, cur = [], 0, None
    for d in dates:
        while j < len(hy) and hy[j][0] <= d:
            cur = hy[j][1]
            j += 1
        hv.append(cur)
    n = len(dates)
    comp = {k: [None] * n for k in ("mom", "vix", "safe", "junk")}
    for i in range(n):
        if i >= 124:
            comp["mom"][i] = sc[i] / (sum(sc[i - 124:i + 1]) / 125) - 1
        if i >= 49:
            comp["vix"][i] = vc[i] / (sum(vc[i - 49:i + 1]) / 50) - 1
        if i >= 20:
            comp["safe"][i] = sc[i] / sc[i - 20] - tc[i] / tc[i - 20]
        comp["junk"][i] = hv[i]
    return _senti_result(dates, comp, {"vix", "junk"})


def sentiment_tw():
    """自算的台股市場情緒（0～100），跟美股版同樣做法：各指標跟過去一年比的百分位再平均。
    股市動能（加權指數距 125 日線）、波動（20 日實際波動度，越高越恐慌）、
    資金流向（美元兌台幣 20 日變化，台幣貶值＝資金流出、越恐慌）、位置（在 52 週高低區間的哪裡）。"""
    day = lambda b: datetime.fromtimestamp(b["t"] + 8 * 3600, timezone.utc).strftime("%Y-%m-%d")
    idx, fx = _daily("t00", 3), _daily("FX.USDTWD", 3)
    F = {day(b): b["c"] for b in fx}
    rows, last_fx = [], None
    for b in idx:  # 匯率缺的日子沿用前一天
        last_fx = F.get(day(b), last_fx)
        if last_fx:
            rows.append((day(b), b["c"], last_fx))
    if len(rows) < 300:
        return None
    dates, c, f = [r[0] for r in rows], [r[1] for r in rows], [r[2] for r in rows]
    n = len(dates)
    comp = {k: [None] * n for k in ("tmom", "tvol", "fx", "pos")}
    for i in range(n):
        if i >= 124:
            comp["tmom"][i] = c[i] / (sum(c[i - 124:i + 1]) / 125) - 1
        if i >= 20:
            r = [math.log(c[j] / c[j - 1]) for j in range(i - 19, i + 1)]
            m = sum(r) / 20
            comp["tvol"][i] = math.sqrt(sum((x - m) ** 2 for x in r) / 19 * 252)
            comp["fx"][i] = f[i] / f[i - 20] - 1
        if i >= 251:
            hi, lo = max(c[i - 251:i + 1]), min(c[i - 251:i + 1])
            comp["pos"][i] = (c[i] - lo) / (hi - lo) if hi > lo else 0.5
    return _senti_result(dates, comp, {"tvol", "fx"}, raw={"pos"})


def sentiment_crypto():
    """加密貨幣恐懼貪婪指數：直接用 alternative.me 公開的官方數字（波動、交易量、社群、比特幣市占、搜尋趨勢）"""
    d = fetch_json("https://api.alternative.me/fng/?limit=400", timeout=15)
    rows = sorted(((int(x["timestamp"]), float(x["value"])) for x in d.get("data") or []), key=lambda r: r[0])
    if not rows:
        return None
    full = [(datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d"), v) for t, v in rows]
    hist = full[-260:]
    back = lambda k: full[-1 - k][1] if len(full) > k else None  # 每天一筆（含週末）
    return {"score": hist[-1][1], "date": hist[-1][0], "parts": [], "w1": back(7), "m1": back(30), "y1": back(365),
            "hist": [v for _, v in hist], "hist_dates": [hist[0][0], hist[-1][0]], "source": "alternative.me"}


def _senti_result(dates, comp, inv, raw=()):
    n = len(dates)

    def score(k, i):
        xs = comp[k]
        if xs[i] is None:
            return None
        if k in raw:  # 本身就是 0～1 的位置，不再換算百分位
            return round(xs[i] * 100, 1)
        w = [x for x in xs[max(0, i - 251):i + 1] if x is not None]
        if len(w) < 60:
            return None
        p = sum(1 for x in w if x < xs[i]) / (len(w) - 1) * 100
        return round(100 - p if k in inv else p, 1)

    hist = []
    for i in range(max(0, n - 260), n):
        s = [x for x in (score(k, i) for k in comp) if x is not None]
        if len(s) >= 3:
            hist.append((dates[i], round(sum(s) / len(s), 1)))
    if not hist:
        return None
    parts = [{"key": k, "score": score(k, n - 1), "value": comp[k][n - 1]} for k in comp]
    back = lambda k: hist[-1 - k][1] if len(hist) > k else None
    return {"score": hist[-1][1], "date": hist[-1][0], "parts": parts, "w1": back(5), "m1": back(21), "y1": back(250),
            "hist": [v for _, v in hist], "hist_dates": [hist[0][0], hist[-1][0]]}


def macro_data():
    def load():
        ids = [s[0] for s in FRED_SERIES]
        got = dict(zip(ids, pmap(lambda sid: _safe(fred, sid, []), ids)))
        cpi = got.get("CPIAUCSL") or []
        got["CPIAUCSL"] = [(cpi[i][0], round((cpi[i][1] / cpi[i - 12][1] - 1) * 100, 2)) for i in range(12, len(cpi))]
        series = {}
        for sid, name, unit in FRED_SERIES:
            rows = got.get(sid) or []
            if not rows:
                continue
            d0 = _days_before(rows[-1][0], 365)
            yr = [v for d, v in rows if d >= d0]
            step = max(1, len(yr) // 120)
            spark = yr[::step]
            if (len(yr) - 1) % step:
                spark.append(yr[-1])
            series[sid] = {"name": name, "unit": unit, "last": rows[-1][1], "date": rows[-1][0],
                           "m1": _ago(rows, 30), "y1": _ago(rows, 365), "spark": spark}
        if not series:
            raise RuntimeError("FRED 暫時抓不到資料，稍後再試")
        return {"series": series, "sentiment": _safe(sentiment, got.get("BAMLH0A0HYM2") or [], None),
                "sentiment_tw": _safe(lambda _: sentiment_tw(), None, None), "sentiment_crypto": _safe(lambda _: sentiment_crypto(), None, None),
                "ts": int(time.time())}
    return cached("macro", 1800, load)


# ---------------- 真實持股記帳 ----------------
# 個人資料：只存在這台電腦（不進 git），分享連結的連線一律看不到
HOLD_FILE = os.path.join(DATA_DIR, "holdings.json")


def holdings_get():
    return _jload(HOLD_FILE, {"positions": [], "cash": {"TWD": 0, "USD": 0}, "cashTarget": None})


def holdings_set(body):
    pos = []
    for p in (body.get("positions") or [])[:300]:
        code = str(p.get("code") or "").strip()[:32]
        sh = _num(p.get("shares"))
        if not code or not sh or sh <= 0:
            continue
        t = _num(p.get("target"))
        pos.append({"code": code, "shares": sh, "cost": max(0.0, _num(p.get("cost")) or 0.0),
                    "target": None if t is None else max(0.0, min(100.0, t)), "note": str(p.get("note") or "")[:60]})
    cash = {}
    for k, v in (body.get("cash") or {}).items():
        k, x = str(k).upper(), _num(v)
        if re.fullmatch(r"[A-Z]{3}", k) and x is not None:
            cash[k] = x
    ct = _num(body.get("cashTarget"))
    obj = {"positions": pos, "cash": cash, "cashTarget": None if ct is None else max(0.0, min(100.0, ct))}
    _jsave(HOLD_FILE, obj)
    return obj

def check_strategies(force=False):
    """檢查所有啟用中的策略；force=True 時不管是否開盤（手動「立即檢查」）。"""
    out = []
    mode = config_get().get("notify", {}).get("mode", "both")
    for st in strategies_get():
        if not st.get("enabled") or not (st.get("alert") or st.get("auto_trade")):
            continue
        mkt = st.get("mkt", "tw")
        codes = (st.get("universe") or [])[:30]
        mkt_live = _market_open(mkt)
        # 台指期、小台、微台照期貨自己的時段檢查：日盤 08:45–13:45、夜盤 15:00–05:00
        fut_live = mkt == "tw" and any(is_fut(c) for c in codes) and fut_session() is not None
        if not force and not mkt_live and not fut_live:
            continue
        need_bench = any(r.get(side, {}).get("k") in S.BENCH_KEYS for g in (st.get("entry"), st.get("exit")) for r in ((g or {}).get("rules") or []) for side in ("a", "b"))
        bench = _safe(lambda x: _live_bars(x)[0], bench_of(st), None) if need_bench else None
        fired = []
        for code in codes:
            live = fut_live if is_fut(code) else mkt_live
            if not force and not live:
                continue
            try:
                bars, q = _live_bars(code, project=True)
            except Exception as e:
                print("strategy data error:", code, e, file=sys.stderr)
                continue
            if len(bars) < 30:
                continue
            # 同一個交易日只推一次；期貨夜盤跨過午夜，算在下一個交易日
            day = datetime.fromtimestamp(_fut_tday(time.time()), TW).strftime("%Y%m%d") if is_fut(code) else datetime.now(TW).strftime("%Y%m%d")
            acc = paper_load()
            pos = acc["positions"].get(code)
            checks = [("exit", st.get("exit"))] if (st.get("auto_trade") and pos) else [("entry", st.get("entry"))]
            if st.get("alert") and not st.get("auto_trade") and (st.get("exit") or {}).get("rules"):
                checks = [("entry", st.get("entry")), ("exit", st.get("exit"))]
            for kind, grp in checks:
                if not (grp or {}).get("rules") or not S.signal_now(bars, grp, bench):
                    continue
                key = (st["id"], code, kind, day)
                if key in _fired:
                    continue
                # 非交易時段手動檢查時，自動交易的策略只回報訊號、不下單，也不記為已觸發，開盤後監控仍會照常下單
                trade = bool(st.get("auto_trade")) and not is_fut(code) and not is_crypto(code)  # 期貨、加密不能模擬下單，只推播
                hold = trade and not live
                if not hold:
                    _fired[key] = True
                name = zh_name(code, (q or {}).get("name"))
                price = bars[-1]["c"]
                ev = {"t": int(time.time()), "sid": st["id"], "strategy": st.get("name"), "code": code, "name": name,
                      "kind": kind, "price": price, "detail": S.explain(grp, bars, bench), "mkt": mkt}
                if hold:
                    ev["trade"] = "非交易時段，未下單（開盤後監控會自動判斷）"
                    out.append(ev)
                    continue
                trade_msg = ""
                if trade:
                    ccy = ccy_of(code)
                    if kind == "entry" and not pos:
                        budget = acc["cash"][ccy] * float(st.get("size_pct") or 100) / 100 / max(1, len(codes))
                        lots = int(budget / (price * 1000)) if is_tw(code) else 0
                        qty = lots * 1000 if lots >= 1 else int(budget / price)  # 台股夠一張就買整張，不夠買零股
                        if qty > 0:
                            r = paper_order({"code": code, "side": "buy", "type": "market", "qty": qty})
                            trade_msg = f"模擬買進 {qty} 股：{r.get('msg')}"
                    elif kind == "exit" and pos:
                        r = paper_order({"code": code, "side": "sell", "type": "market", "qty": pos["qty"]})
                        trade_msg = f"模擬賣出 {pos['qty']} 股：{r.get('msg')}"
                ev["trade"] = trade_msg
                if kind == "entry":
                    try:
                        stx = _strategy_stats(st)
                        ev["stats"] = {"per": {code: stx["per"].get(code)}, "all": stx["all"], "base": stx["base"]}
                    except Exception as e:
                        print("stats error:", e, file=sys.stderr)
                _event_add({k: v for k, v in ev.items() if k != "q"})
                ev["q"] = q
                fired.append(ev)
                out.append({k: v for k, v in ev.items() if k != "q"})
        # 同一次檢查、同一個策略的訊號合併成一則推播（不洗版）
        if fired and st.get("alert") and mode in ("instant", "both"):
            reg = (_safe(market_regime, mkt, {}) or {}).get("label")
            for kind in ("entry", "exit"):
                evs = [e for e in fired if e["kind"] == kind]
                if evs:
                    for e in evs:
                        e["regime"] = reg
                    title, text = _fmt_signal_push(st, evs)
                    push(title, text, url=app_url(evs[0]["code"]), tags=["chart_with_upwards_trend" if kind == "entry" else "chart_with_downwards_trend"],
                         priority="buy" if kind == "entry" else "sell")
    return out


def daily_summary(mkt, force=False):
    """收盤摘要：今天每個訊號從提醒價到收盤價的變化、大盤漲跌、市場環境。"""
    today = datetime.now(TW).date()
    evs = [e for e in events_get() if e.get("mkt", "tw" if is_tw(e["code"]) else "us") == mkt
           and datetime.fromtimestamp(e["t"], TW).date() >= today - timedelta(days=0 if mkt == "tw" else 1)
           and (mkt == "tw" or e["t"] > time.time() - 18 * 3600)]
    if not evs and not force:
        return None
    qs = quotes(list({e["code"] for e in evs} | {DEFAULT_BENCH[mkt]}))
    bq = qs.get(DEFAULT_BENCH[mkt]) or {}
    bchg = (bq["price"] / bq["prev"] - 1) if bq.get("price") and bq.get("prev") else None
    lines = []
    for e in sorted(evs, key=lambda e: e["t"]):
        q = qs.get(e["code"]) or {}
        now = q.get("price")
        d = (now / e["price"] - 1) if now and e.get("price") else None
        tag = "進場" if e["kind"] == "entry" else "出場"
        lines.append(f"・{tag}　**{e['name']} {e['code'].replace('US.', '')}**　{e['price']:,} → {f'{now:,}' if now is not None else '-'}（{_pct(d)}）　{e['strategy']}")
    reg = (_safe(market_regime, mkt, {}) or {}).get("label")
    title = f"🌙 {'台股' if mkt == 'tw' else '美股'}收盤摘要：{len(evs)} 則訊號"
    text = ("\n".join(lines) if lines else "今天沒有觸發任何策略。") + \
        f"\n\n{'0050' if mkt == 'tw' else 'SPY'} 今日 {_pct(bchg, 2)}" + (f"\n市場環境：{reg}" if reg else "")
    return push(title, text, url=app_url(view="strategy"), tags=["crescent_moon"])


_summary_sent = {}


def _maybe_summary():
    mode = config_get().get("notify", {}).get("mode", "both")
    if mode not in ("summary", "both"):
        return
    now_tw = datetime.now(TW)
    if now_tw.weekday() < 5 and (now_tw.hour, now_tw.minute) >= (13, 40) and now_tw.hour < 18:
        k = ("tw", now_tw.strftime("%Y%m%d"))
        if k not in _summary_sent:
            _summary_sent[k] = True
            daily_summary("tw")
    nu = datetime.now(timezone.utc)
    ny = nu + timedelta(hours=-4 if _us_dst(nu.replace(tzinfo=None)) else -5)
    if ny.weekday() < 5 and (ny.hour, ny.minute) >= (16, 10) and ny.hour < 20:
        k = ("us", ny.strftime("%Y%m%d"))
        if k not in _summary_sent:
            _summary_sent[k] = True
            daily_summary("us")


def strategy_monitor():
    while True:
        time.sleep(60)
        try:
            check_strategies()
        except Exception as e:
            print("strategy monitor error:", e, file=sys.stderr)
        try:
            _maybe_summary()
        except Exception as e:
            print("summary error:", e, file=sys.stderr)


# ---------------- AI 選股與 AI 模擬倉 ----------------
import picker as PK  # noqa: E402

AI_FILE = os.path.join(DATA_DIR, "ai.json")          # AI 狀態：設定、每天檢查到哪一天、短線持有天數
RESEARCH_FILE = os.path.join(DATA_DIR, "ai_research.json")  # tools/pick_research.py 的研究結果
AI_UNIVERSE = {"tw": 150, "us": 100}
AI_FALLBACK = {"strat": "composite", "top": 10, "keep": 2, "stop": 10, "regime": True}
AI_SWING_FALLBACK = {"entry": "breakout", "top": 10, "sl": 8, "tp": 0, "trail": 0, "hold": 20, "park": 0, "regime": "ftd"}
LONG_KEYS = ("strat", "top", "keep", "stop", "regime")
SWING_KEYS = ("entry", "top", "sl", "tp", "trail", "hold", "park", "regime")
_ai_lock = threading.RLock()


def ai_universe(mkt):
    """股票池：台股市值前 150 檔（不含 ETF）、美股市值前 100 檔。"""
    if mkt == "tw":
        rows = [r for r in tw_snapshot() if r.get("mcap") and r.get("industry") not in ("ETF", "存託憑證") and not r["code"].startswith("00")]
    else:
        rows = [r for r in us_snapshot() if r.get("mcap") and "." not in r["code"][3:] and "-" not in r["code"][3:]]
    rows.sort(key=lambda r: -r["mcap"])
    return [r["code"] for r in rows[:AI_UNIVERSE[mkt]]]


def ai_research():
    try:
        with open(RESEARCH_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def ai_state():
    try:
        with open(AI_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def ai_state_save(st):
    tmp = AI_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, AI_FILE)


def ai_state_reset(book="long"):
    with _ai_lock:
        st = ai_state()
        for m in ("tw", "us"):
            x = st.setdefault(m, {})
            if book == "swing":
                x["swing"] = {}
            else:
                x.update(seen=None)
                for k in ("last_rebal", "days"):
                    x.pop(k, None)
        ai_state_save(st)


def ai_cfg(mkt):
    """長線倉的策略：使用者有指定就用指定的，否則用研究結果第一名。舊版研究結果沒有 keep，用 2。"""
    st = ai_state().get(mkt, {})
    cfg = st.get("cfg") or (ai_research().get(mkt) or {}).get("best") or AI_FALLBACK
    return {"keep": 2, **{k: cfg[k] for k in LONG_KEYS if k in cfg}}


def ai_swing_cfg(mkt):
    """短線倉的策略：使用者指定的，否則研究第一名，都沒有就用預設（20 日新高突破）。"""
    st = ai_state().get(mkt, {})
    cfg = st.get("swing_cfg") or ((ai_research().get(mkt) or {}).get("swing") or {}).get("best") or AI_SWING_FALLBACK
    return {"tp": 0, "trail": 0, "park": 0, **{k: cfg[k] for k in SWING_KEYS if k in cfg}}


def ai_enabled(mkt, book="long"):
    return ai_state().get(mkt, {}).get("swing_enabled" if book == "swing" else "enabled", True)


def ai_config_set(body):
    mkt, swing = body.get("mkt", "tw"), body.get("book") == "swing"
    with _ai_lock:
        st = ai_state(); m = st.setdefault(mkt, {})
        if "enabled" in body:
            m["swing_enabled" if swing else "enabled"] = bool(body["enabled"])
        key, keys, ok = ("swing_cfg", SWING_KEYS, "entry") if swing else ("cfg", LONG_KEYS, "strat")
        if body.get("cfg") == "auto":
            m.pop(key, None)
        elif isinstance(body.get("cfg"), dict) and body["cfg"].get(ok) in (PK.SWING if swing else PK.STRATS):
            m[key] = {k: body["cfg"][k] for k in keys if k in body["cfg"]}
        ai_state_save(st)
    return {"ok": True, "msg": "已儲存", "cfg": ai_swing_cfg(mkt) if swing else ai_cfg(mkt), "enabled": ai_enabled(mkt, "swing" if swing else "long")}


def _completed(bars, mkt):
    """盤中最後一根是今天還沒收完的K棒，打分數只用收完的。"""
    if bars and _market_open(mkt):
        tz = TW if mkt == "tw" else timezone(timedelta(hours=-4 if _us_dst_now() else -5))
        today = datetime.now(tz).date()
        if datetime.fromtimestamp(bars[-1]["t"], tz).date() == today:
            return bars[:-1]
    return bars


def ai_compute(mkt):
    """抓股票池日K、算因子、依目前策略排名。結果快取 20 分鐘。"""
    def load():
        codes = ai_universe(mkt)
        from concurrent.futures import ThreadPoolExecutor

        def one(c):
            try:
                return c, _completed(_daily(c, 2), mkt)
            except Exception:
                return c, None
        with ThreadPoolExecutor(6) as ex:
            data = {c: b for c, b in ex.map(one, codes) if b and len(b) > 260}
        bench = _completed(_daily(DEFAULT_BENCH[mkt], 2), mkt)
        if mkt == "tw" and bench:  # Yahoo 台股個股日K常晚一天：用證交所報價補上大盤已有的那一天
            bday = bench[-1]["t"] // 86400
            lag = [c for c, b in data.items() if b[-1]["t"] // 86400 < bday]
            if lag:
                ds = time.strftime("%Y%m%d", time.gmtime(bench[-1]["t"] + 8 * 3600))
                qs = _safe(quotes, lag, {}) or {}
                for c in lag:
                    q = qs.get(c) or {}
                    if q.get("date") == ds and q.get("price") and q.get("open"):
                        data[c] = data[c] + [{"t": bench[-1]["t"], "o": q["open"], "h": q.get("high") or q["price"], "l": q.get("low") or q["price"],
                                              "c": q["price"], "v": (q.get("volume") or 0) * 1000}]
        full = {c: PK.features(b) for c, b in data.items()}
        feats = {c: fs[-1] for c, fs in full.items()}
        last_t = max((b[-1]["t"] for b in data.values()), default=0)
        feats = {c: f for c, f in feats.items() if f and data[c][-1]["t"] >= last_t - 5 * 86400}  # 停牌太久的不選
        PK.rank_rs(feats)  # 短線規則用的相對強度排名（0～100）
        mr5 = PK.bench_r5_map(bench).get(bench[-1]["t"] // 86400) if bench else None
        for f in feats.values():
            f["mr5"] = mr5  # 大盤近 5 日報酬（「大盤回檔買強勢股」用）
        bc = [b["c"] for b in bench]
        ma200 = sum(bc[-200:]) / 200 if len(bc) >= 200 else None
        ms = PK.market_state(bench) if bench else []
        brm = PK.breadth_map(data, full)
        br = brm.get(bench[-1]["t"] // 86400) if bench else None
        return {"feats": feats, "full": full, "data": data, "bench": bench, "asof": bench[-1]["t"] if bench else last_t,
                "ms": ms[-1] if ms else None, "br": br, "brm": brm, "ms_all": ms,
                "bench_px": bc[-1] if bc else None, "bench_ma200": ma200, "n": len(data)}
    return cached("ai:" + mkt, 1200, load)


def ai_picks_api(mkt, refresh=False):
    if refresh:
        _cache.pop("ai:" + mkt, None)
    try:
        d = ai_compute(mkt)
    except Exception as e:
        return {"ok": False, "msg": f"計算失敗：{e}"}
    cfg = ai_cfg(mkt)
    ranked = PK.pick(d["feats"], cfg["strat"], 0)
    top = cfg["top"]
    mode = PK.regime_mode(cfg.get("regime"))
    ro = PK.risk_off(mode, d["ms"], d["br"])
    ai_signal_record(mkt, d, cfg, ranked, ro)
    rows = [{"code": c, "name": zh_name(c, None), "score": sc, "rank": i + 1, "price": d["feats"][c]["c"], "reason": PK.reasons(d["feats"][c]),
             "r20": d["feats"][c]["r20"] * 100, "r120": d["feats"][c]["r120"] * 100} for i, (c, sc) in enumerate(ranked[:max(20, top * 2)])]
    st = ai_state().get(mkt, {})
    return {"ok": True, "mkt": mkt, "asof": d["asof"], "cfg": cfg, "strat_name": PK.STRATS[cfg["strat"]]["name"], "strat_desc": PK.STRATS[cfg["strat"]]["desc"],
            "risk_off": ro, "regime_text": PK.REGIMES[mode], "market": {"label": (d["ms"] or {}).get("label"), "below": (d["ms"] or {}).get("below"),
                                                                       "breadth": d["br"], "ftd_off": (d["ms"] or {}).get("ftd_off")},
            "track": ai_signal_eval(mkt, d, cfg),
            "bench_px": d["bench_px"], "bench_ma200": d["bench_ma200"], "universe": d["n"],
            "rows": rows, "enabled": ai_enabled(mkt), "auto": not st.get("cfg"), "seen": st.get("seen"),
            "log": [x for x in paper_load("ai").get("log", []) if x.get("mkt") == mkt][:50], "swing": ai_swing_api(mkt, d),
            "held": list(paper_load("ai")["positions"])}


SWING_EXIT_TEXT = {"rsi2": "收盤站回 5 日線", "pullback": "RSI 回到 55 以上", "breakout": "跌破 10 日線", "rs_break": "跌破 50 日線",
                   "tight_break": "跌破 50 日線", "trend_pull": "跌破 50 日線", "rs_rsi2": "收盤高過前一天高點", "rs_rsi2_mkt": "收盤高過前一天高點",
                   "dip_buy": "收盤高過前一天高點"}


def _stop_text(v):
    return f"{v[1:]} 倍 ATR" if isinstance(v, str) and v.startswith("a") else f"{v}%"


def ai_swing_api(mkt, d):
    """短線倉：今天的進場訊號、持有中的部位（持有天數、停損停利價、出場條件是否成立）、閒置資金停在 ETF 的部位。"""
    cfg = ai_swing_cfg(mkt); rule = PK.SWING[cfg["entry"]]; ccy = "TWD" if mkt == "tw" else "USD"
    mode = PK.regime_mode(cfg.get("regime"))
    st = ai_state().get(mkt, {}); sw = st.get("swing") or {}
    sig = PK.swing_signals(d["feats"], cfg)
    acc = paper_load("ai_s")
    etf = DEFAULT_BENCH[mkt]
    held, park = [], None
    for c, p in acc["positions"].items():
        if p["ccy"] != ccy:
            continue
        avg = p["cost"] / p["qty"] if p["qty"] else 0
        if c == etf:
            park = {"code": c, "name": zh_name(c, None), "qty": p["qty"], "avg": avg}
            continue
        info = (sw.get("pos") or {}).get(c) or {}
        f = d["feats"].get(c)
        kind = info.get("kind") or cfg["entry"]
        slp = info.get("sl", PK.stop_pct(cfg.get("sl"), f))
        held.append({"code": c, "name": zh_name(c, None), "qty": p["qty"], "avg": avg, "days": info.get("n", 0), "kind": kind,
                     "exit_text": SWING_EXIT_TEXT.get(kind, ""),
                     "stop": avg * (1 - slp) if slp else None, "tp": avg * (1 + cfg["tp"] / 100) if cfg.get("tp") else None,
                     "peak": info.get("peak"), "exit_now": bool(f and PK._swing_exit(cfg["entry"], kind, f))})
    return {"cfg": cfg, "name": rule["name"], "desc": rule["desc"], "risk_off": PK.risk_off(mode, d["ms"], d["br"]), "regime_text": PK.REGIMES[mode],
            "signals": [{"code": c, "name": zh_name(c, None), "score": sc, "price": d["feats"][c]["c"], "kind": PK._swing_kind(cfg["entry"], d["feats"][c]),
                         "rsi": d["feats"][c]["rsi"], "r5": d["feats"][c]["r5"] * 100, "r20": d["feats"][c]["r20"] * 100, "vr": d["feats"][c]["vr"],
                         "rs": d["feats"][c].get("rs"), "reason": PK.reasons(d["feats"][c])} for c, sc in sig[:20]],
            "n_signals": len(sig), "held": held, "park": park, "park_code": etf, "enabled": ai_enabled(mkt, "swing"), "auto": not st.get("swing_cfg"), "seen": sw.get("seen"),
            "log": [x for x in acc.get("log", []) if x.get("mkt") == mkt][:50]}


SIGNAL_FILE = os.path.join(DATA_DIR, "ai_signals.json")  # 每天的建議名單，事後追蹤 5、20 個交易日的實際表現


def ai_signal_record(mkt, d, cfg, ranked, ro):
    day = time.strftime("%Y-%m-%d", time.gmtime(d["asof"] + (8 * 3600 if mkt == "tw" else 0)))
    with _ai_lock:
        try:
            with open(SIGNAL_FILE, encoding="utf-8") as f:
                allsig = json.load(f)
        except (OSError, ValueError):
            allsig = {}
        m = allsig.setdefault(mkt, {})
        if day in m:
            return
        m[day] = {"t": d["asof"], "strat": cfg["strat"], "cfg": cfg, "risk_off": ro, "bench": d["bench_px"],
                  "picks": [[c, d["feats"][c]["c"]] for c, _ in ranked[:cfg["top"]]]}
        for k in sorted(m)[:-250]:
            del m[k]
        tmp = SIGNAL_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(allsig, f, ensure_ascii=False)
        os.replace(tmp, SIGNAL_FILE)


def ai_signal_eval(mkt, d, cfg, backfill=40):
    """建議名單事後的實際表現：買進名單（等權重）5、20 個交易日後的報酬，跟大盤比。
    實盤紀錄從開始使用後每天累積；另外用當時的資料回填最近 40 個交易日（標示「回填」，用的是目前的策略設定）。"""
    bench = d["bench"]
    if not bench:
        return {}
    bdays = [b["t"] // 86400 for b in bench]; bpos = {x: i for i, x in enumerate(bdays)}
    closes = {c: {b["t"] // 86400: b["c"] for b in bars} for c, bars in d["data"].items()}

    def px(code, day):
        s = closes.get(code)
        if not s:
            return None
        if day in s:
            return s[day]
        prev = [x for x in s if x <= day]
        return s[max(prev)] if prev else None

    def fwd(rec_day, picks, n):
        i = bpos.get(rec_day)
        if i is None or i + n >= len(bench):
            return None
        tday = bdays[i + n]
        rs = [(px(c, tday) / p0 - 1) for c, p0 in picks if p0 and px(c, tday)]
        if not rs:
            return None
        b = bench[i + n]["c"] / bench[i]["c"] - 1
        return {"ret": sum(rs) / len(rs) * 100, "bench": b * 100, "hit": sum(1 for r in rs if r > b) / len(rs) * 100}

    rows = []
    try:
        with open(SIGNAL_FILE, encoding="utf-8") as f:
            live = json.load(f).get(mkt, {})
    except (OSError, ValueError):
        live = {}
    for day, r in sorted(live.items()):
        rd = r["t"] // 86400
        rows.append({"date": day, "strat": r["strat"], "risk_off": r.get("risk_off"), "n": len(r["picks"]), "live": True,
                     "d5": fwd(rd, r["picks"], 5), "d20": fwd(rd, r["picks"], 20)})
    # 回填：用每一天當時的因子選股（不偷看未來），只是策略設定是現在的
    live_days = {r["t"] // 86400 for r in live.values()}
    mode = PK.regime_mode(cfg.get("regime"))
    idx = {c: {b["t"] // 86400: i for i, b in enumerate(bars)} for c, bars in d["data"].items()}
    for i in range(max(0, len(bench) - backfill), len(bench)):
        rd = bdays[i]
        if rd in live_days:
            continue
        today = {c: d["full"][c][idx[c][rd]] for c in d["data"] if rd in idx[c]}
        ranked = PK.pick(today, cfg["strat"], cfg["top"])
        picks = [[c, today[c]["c"]] for c, _ in ranked]
        ro = PK.risk_off(mode, d["ms_all"][i] if i < len(d["ms_all"]) else None, d["brm"].get(rd))
        rows.append({"date": time.strftime("%Y-%m-%d", time.gmtime(bench[i]["t"] + (8 * 3600 if mkt == "tw" else 0))), "strat": cfg["strat"],
                     "risk_off": ro, "n": len(picks), "live": False, "d5": fwd(rd, picks, 5), "d20": fwd(rd, picks, 20)})
    rows.sort(key=lambda x: x["date"], reverse=True)

    def summ(k, only_live=None):
        xs = [r[k] for r in rows if r[k] and (only_live is None or r["live"] == only_live)]
        if not xs:
            return None
        return {"n": len(xs), "ret": sum(x["ret"] for x in xs) / len(xs), "bench": sum(x["bench"] for x in xs) / len(xs),
                "beat": sum(1 for x in xs if x["ret"] > x["bench"]) / len(xs) * 100, "hit": sum(x["hit"] for x in xs) / len(xs)}
    return {"rows": rows[:60], "sum5": summ("d5"), "sum20": summ("d20"), "live5": summ("d5", True), "live20": summ("d20", True), "live_n": len(live)}


def _ai_log(acc, mkt, msg):
    acc.setdefault("log", []).insert(0, {"t": int(time.time()), "mkt": mkt, "msg": msg})
    acc["log"] = acc["log"][:300]


def _ai_buy(mkt, acct, codes, top, notes):
    """等金額買進：每檔 = 帳戶總值 ÷ 最多持股數。回傳訊息與成功買進的代號。"""
    ccy = "TWD" if mkt == "tw" else "USD"
    acc = paper_load(acct)
    held = {c: p for c, p in acc["positions"].items() if p["ccy"] == ccy}
    qs = quotes(list(set(codes) | set(held)))
    value = acc["cash"][ccy] + sum(p["qty"] * (qs.get(c) or {}).get("price", 0) for c, p in held.items())
    slot, msgs, bought = value / top, [], []
    for c in codes:
        px = (qs.get(c) or {}).get("price")
        if not px:
            continue
        budget = min(slot, paper_load(acct)["cash"][ccy] * 0.995)
        if mkt == "tw":
            lots = int(budget / (px * 1000 * 1.002))
            qty = lots * 1000 if lots >= 1 else int(budget / (px * 1.002))
        else:
            qty = int(budget / px)
        if qty <= 0:
            continue
        r = paper_order({"code": c, "side": "buy", "type": "market", "qty": qty, "note": notes.get(c, "")}, acct)
        msgs.append(f"買進 {zh_name(c, None)} {qty} 股：{r.get('msg')}")
        if r.get("ok"):
            bought.append(c)
    return msgs, bought


def _ai_sell(acct, c, p, note):
    r = paper_order({"code": c, "side": "sell", "type": "market", "qty": p["qty"], "note": note}, acct)
    return f"賣出 {zh_name(c, None)}（{note}）：{r.get('msg')}"


def ai_run_long(mkt, d, sig, force=False):
    """長線倉：不固定調倉。每個新的交易日（用前一天收盤資料）檢查一次：
    不再符合條件（排名掉出前 top×keep 名、或已不符合策略的篩選條件）就賣；大盤濾網轉空就全部出場；有空位就補進前幾名。
    盤中每分鐘檢查停損。"""
    if not force and not ai_enabled(mkt):
        return []
    cfg = ai_cfg(mkt); ccy = "TWD" if mkt == "tw" else "USD"
    msgs = []
    st = ai_state(); ms = st.setdefault(mkt, {})
    if "last_rebal" in ms or "days" in ms:  # 舊版固定調倉留下的狀態：清掉，讓每日檢查馬上跑一次
        ms.pop("last_rebal", None); ms.pop("days", None); ms["seen"] = None
    acc = paper_load("ai")
    held = {c: p for c, p in acc["positions"].items() if p["ccy"] == ccy and not c.startswith("OPT.")}
    qs = quotes(list(held)) if held else {}
    stop = (cfg.get("stop") or 0) / 100
    for c, p in list(held.items()):
        q = qs.get(c) or {}
        avg = p["cost"] / p["qty"] if p["qty"] else 0
        if stop and q.get("price") and avg and q["price"] <= avg * (1 - stop):
            msgs.append(_ai_sell("ai", c, p, f"停損：跌破成本 {cfg['stop']}%"))
            held.pop(c, None)
    if force or ms.get("seen") != sig:
        ranked = PK.pick(d["feats"], cfg["strat"], 0)
        top, keep = cfg["top"], cfg.get("keep", 2)
        rank_of = {c: i + 1 for i, (c, _) in enumerate(ranked)}
        mode = PK.regime_mode(cfg.get("regime"))
        if PK.risk_off(mode, d["ms"], d["br"]):
            why = {"ma200": "大盤跌破 200 日均線", "ftd": "大盤在 200 日線下且還沒出現追蹤日", "breadth": "市場廣度不足（站上均線的股票太少）"}.get(mode, "大盤濾網")
            for c, p in held.items():
                msgs.append(_ai_sell("ai", c, p, why + "，全部出場空手"))
            if not held:
                msgs.append(f"每日檢查：{why}，維持空手")
        else:
            keep_zone = {c for c, _ in ranked[:top * keep]}
            for c, p in list(held.items()):
                if c not in keep_zone:
                    note = f"掉出前 {top * keep} 名（目前第 {rank_of[c]} 名）" if c in rank_of else "不再符合策略條件（" + PK.STRATS[cfg["strat"]]["desc"] + "）"
                    msgs.append(_ai_sell("ai", c, p, note)); held.pop(c)
            new = [c for c, _ in ranked if c not in held][:max(0, top - len(held))]
            if new:
                notes = {c: f"{PK.STRATS[cfg['strat']]['name']} 第 {rank_of.get(c)} 名：" + PK.reasons(d["feats"][c]) for c in new}
                msgs += _ai_buy(mkt, "ai", new, top, notes)[0]
            if not msgs:
                msgs.append(f"每日檢查：持股 {len(held)} 檔都還在前 {top * keep} 名，不用調整")
        ms["seen"] = sig
        ai_state_save(st)
    return msgs


def ai_run_swing(mkt, d, sig, force=False):
    """短線倉：符合條件就進出場。
    每個新的交易日（用前一天收盤資料）：持有天數 +1，出場訊號成立或持有滿 hold 天就賣；有空位且大盤濾網沒有擋就買進今天的訊號。
    盤中每分鐘檢查停損、停利、移動停利（ATR 倍數的停損在買進時依前一天的 ATR 換算成 %）。
    park：閒置資金停在大盤 ETF（台股 0050、美股 SPY），要買股票時先賣掉，大盤濾網轉空時改拿現金。"""
    if not force and not ai_enabled(mkt, "swing"):
        return []
    cfg = ai_swing_cfg(mkt); ccy = "TWD" if mkt == "tw" else "USD"
    etf = DEFAULT_BENCH[mkt]
    msgs = []
    st = ai_state(); sw = st.setdefault(mkt, {}).setdefault("swing", {}); info = sw.setdefault("pos", {})
    acc = paper_load("ai_s")
    held = {c: p for c, p in acc["positions"].items() if p["ccy"] == ccy and c != etf}
    for c in list(info):  # 跟帳戶同步：已經不在帳戶裡的拿掉
        if c not in held:
            info.pop(c)
    qs = quotes(list(held)) if held else {}
    tp = (cfg.get("tp") or 0) / 100
    for c, p in list(held.items()):
        px = (qs.get(c) or {}).get("price")
        avg = p["cost"] / p["qty"] if p["qty"] else 0
        x = info.setdefault(c, {"n": 0, "kind": cfg["entry"] if cfg["entry"] != "combo" else "breakout", "peak": avg})
        if "sl" not in x:  # 舊部位：用目前設定補上停損距離
            f = d["feats"].get(c)
            x["sl"], x["tr"] = PK.stop_pct(cfg.get("sl"), f), PK.stop_pct(cfg.get("trail"), f)
        if not px or not avg:
            continue
        note = None
        if x["sl"] and px <= avg * (1 - x["sl"]):
            note = f"停損：跌破成本 {x['sl'] * 100:.1f}%"
        elif x["tr"] and (x.get("peak") or avg) > avg and px <= x["peak"] * (1 - x["tr"]):
            note = f"移動停利：從最高 {x['peak']:.2f} 回落 {x['tr'] * 100:.1f}%"
        elif tp and px >= avg * (1 + tp):
            note = f"停利：漲到成本 +{cfg['tp']}%"
        if note:
            msgs.append(_ai_sell("ai_s", c, p, note)); held.pop(c); info.pop(c, None)
        else:
            x["peak"] = max(x.get("peak") or avg, px)
    if force or sw.get("seen") != sig:
        new_day = sw.get("seen") != sig
        for c, p in list(held.items()):
            x = info[c]
            if new_day:
                x["n"] = x.get("n", 0) + 1
            f = d["feats"].get(c)
            kind = x.get("kind") or cfg["entry"]
            if x["n"] >= cfg["hold"]:
                note = f"持有滿 {cfg['hold']} 個交易日"
            elif f and PK._swing_exit(cfg["entry"], kind, f):
                note = "出場訊號：" + SWING_EXIT_TEXT.get(kind, "")
            else:
                continue
            msgs.append(_ai_sell("ai_s", c, p, note)); held.pop(c); info.pop(c, None)
        free = cfg["top"] - len(held)
        mode = PK.regime_mode(cfg.get("regime"))
        ro = PK.risk_off(mode, d["ms"], d["br"])
        etf_pos = paper_load("ai_s")["positions"].get(etf)
        if free > 0:
            if ro:
                msgs.append(f"每日檢查：大盤濾網（{PK.REGIMES[mode]}）擋住新進場")
            else:
                sigs = [c for c, _ in PK.swing_signals(d["feats"], cfg) if c not in held and c != etf][:free]
                if sigs:
                    if etf_pos:  # 先賣掉停在 ETF 的資金再買股票，買完剩下的再停回去
                        msgs.append(_ai_sell("ai_s", etf, etf_pos, "騰出資金買進短線訊號")); etf_pos = None
                    rule = PK.SWING[cfg["entry"]]
                    notes = {c: f"{rule['name']}：" + PK.reasons(d["feats"][c]) for c in sigs}
                    m, bought = _ai_buy(mkt, "ai_s", sigs, cfg["top"], notes)
                    msgs += m
                    for c in bought:
                        f = d["feats"][c]
                        info[c] = {"n": 0, "kind": PK._swing_kind(cfg["entry"], f), "peak": f["c"],
                                   "sl": PK.stop_pct(cfg.get("sl"), f), "tr": PK.stop_pct(cfg.get("trail"), f)}
        if etf_pos and (ro or not cfg.get("park")):
            msgs.append(_ai_sell("ai_s", etf, etf_pos, "大盤濾網轉空，閒置資金改拿現金" if ro else "設定不再停放 ETF"))
        elif cfg.get("park") and not ro:
            a2 = paper_load("ai_s")
            idle = a2["cash"][ccy]
            value = idle + sum(p["cost"] for c, p in a2["positions"].items() if p["ccy"] == ccy)
            if idle > value * 0.03:
                m, _ = _ai_buy(mkt, "ai_s", [etf], 1, {etf: "閒置資金停在大盤 ETF"})
                msgs += m
        if not msgs:
            msgs.append(f"每日檢查：持股 {len(held)} 檔，今天沒有新的進場訊號，也沒有要出場的")
        sw["seen"] = sig
    ai_state_save(st)
    return msgs


def ai_run(mkt, force=False):
    """AI 模擬倉（長線、短線）：開盤中每分鐘執行。force＝手動「立即檢查」，就算今天檢查過也重新跑一次。"""
    if not force and not (ai_enabled(mkt) or ai_enabled(mkt, "swing")):
        return {"ok": False, "msg": "AI 模擬倉已暫停"}
    if not _market_open(mkt):
        return {"ok": False, "msg": "目前不是交易時段，開盤後 AI 會自動檢查"}
    d = ai_compute(mkt)
    sig = time.strftime("%Y-%m-%d", time.gmtime(d["asof"] + (8 * 3600 if mkt == "tw" else 0)))
    out = []
    with _ai_lock:
        for acct, fn in (("ai", ai_run_long), ("ai_s", ai_run_swing)):
            msgs = fn(mkt, d, sig, force)
            if msgs:
                acc = paper_load(acct)
                for m in msgs:
                    _ai_log(acc, mkt, m)
                paper_save(acc, acct)
                out.append(("長線：" if acct == "ai" else "短線：") + "；".join(msgs))
    return {"ok": True, "msg": "　".join(out) or "沒有需要調整的部位"}


_research = {"running": False, "msg": ""}


def _research_job(which="all"):
    """實際跑研究（在子程序裡執行；子程序吃滿 CPU 也不會拖慢看盤）。"""
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import pick_research
    if meta_stale(ai_meta()):  # 「選策略的方式」每季重新交叉測試一次（約 10 分鐘）
        import meta_research
        for m in ("tw", "us"):
            r = meta_research.run(m)
            cur = ai_meta(); cur[m] = r
            with open(META_FILE, "w", encoding="utf-8") as f:
                json.dump(cur, f, ensure_ascii=False, indent=1)
    pick_research.run_all(which)


RESEARCH_LOG = os.path.join(DATA_DIR, "research.log")
_research_proc = {"p": None}


def _research_cmd(which):
    if FROZEN:  # 打包成 exe：由 launcher 接 --nm-research 參數
        return [sys.executable, "--nm-research", which]
    code = ("import sys; sys.path[:0] = [sys.argv[1], sys.argv[1] + '/tools']; import server; server._research_job(sys.argv[2])")
    return [sys.executable, "-c", code, os.path.dirname(os.path.abspath(__file__)), which]


def _spawn_research(which):
    """開低優先權的子程序跑研究：研究是純 Python 計算，放在同一個程序會跟看盤搶 GIL，整個 App 卡十幾分鐘。"""
    log = open(RESEARCH_LOG, "w", encoding="utf-8")
    kw = {"stdout": log, "stderr": subprocess.STDOUT, "stdin": subprocess.DEVNULL, "cwd": DATA_DIR}
    if os.name == "nt":
        kw["creationflags"] = 0x00004000 | 0x08000000  # BELOW_NORMAL_PRIORITY_CLASS | CREATE_NO_WINDOW
    else:
        kw["preexec_fn"] = lambda: os.nice(10)
    try:
        return subprocess.Popen(_research_cmd(which), **kw)
    finally:
        log.close()


def _kill_research():
    p = _research_proc["p"]
    if p and p.poll() is None:
        p.terminate()


atexit.register(_kill_research)  # 關掉 App 時一起結束，不留背景程序


def ai_research_run(which="all"):
    """背景重新跑策略研究（平常 5～20 分鐘；第一次或每季的交叉測試要 30～60 分鐘）。"""
    if _research["running"]:
        return {"ok": False, "msg": "研究正在進行中"}

    def go():
        _research.update(running=True, msg="研究中…（在背景執行，不影響看盤）")
        try:
            try:
                p = _research_proc["p"] = _spawn_research(which)
            except OSError as e:  # 開不了子程序（極少數環境）：退回在這個程序裡跑
                print("research subprocess failed, running inline:", e, file=sys.stderr)
                _research_job(which)
            else:
                if p.wait() != 0:
                    try:
                        tail = open(RESEARCH_LOG, encoding="utf-8", errors="replace").read().strip().splitlines()[-1:]
                    except OSError:
                        tail = []
                    raise RuntimeError((tail[0] if tail else f"結束代碼 {p.returncode}")[:200])
            _research["msg"] = "研究完成"
            for m in ("tw", "us"):
                _cache.pop("ai:" + m, None)
        except Exception as e:
            _research["msg"] = f"研究失敗：{e}"
        finally:
            _research["running"] = False
    threading.Thread(target=go, daemon=True).start()
    return {"ok": True, "msg": "開始重新研究（長線＋短線），約需 5～20 分鐘（第一次或每季重新交叉測試時約 30～60 分鐘），在背景執行不影響看盤"}


META_FILE = os.path.join(DATA_DIR, "ai_meta.json")


def ai_meta():
    try:
        with open(META_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def meta_stale(meta):
    return any(time.time() - (meta.get(m) or {}).get("updated", 0) > 91 * 86400 for m in ("tw", "us"))


def research_due(r):
    """研究多久重跑一次＝這個市場「多久重選一次策略」（每月或每季），跟交叉測試驗證過的做法一致。"""
    for m in ("tw", "us"):
        x = r.get(m) or {}
        period = 30 if (x.get("method") or {}).get("rebal") == "monthly" else 91
        if time.time() - x.get("updated", 0) > period * 86400:
            return True
    return False


def ai_trader():
    time.sleep(30)
    while True:
        try:
            r = ai_research()
            if not _research["running"] and (not r or research_due(r) or meta_stale(ai_meta())):
                ai_research_run()
        except Exception as e:
            print("ai research error:", e, file=sys.stderr)
        for mkt in ("tw", "us"):
            try:
                if (ai_enabled(mkt) or ai_enabled(mkt, "swing")) and _market_open(mkt):
                    ai_run(mkt)
            except Exception as e:
                print("ai trader error:", mkt, e, file=sys.stderr)
        time.sleep(60)


# ---------------- 市場快照（選股、熱力圖） ----------------
TW_INDUSTRY = {"01": "水泥", "02": "食品", "03": "塑膠", "04": "紡織纖維", "05": "電機機械", "06": "電器電纜", "08": "玻璃陶瓷", "09": "造紙",
               "10": "鋼鐵", "11": "橡膠", "12": "汽車", "14": "建材營造", "15": "航運", "16": "觀光餐旅", "17": "金融保險", "18": "貿易百貨",
               "20": "其他", "21": "化學", "22": "生技醫療", "23": "油電燃氣", "24": "半導體", "25": "電腦週邊", "26": "光電", "27": "通信網路",
               "28": "電子零組件", "29": "電子通路", "30": "資訊服務", "31": "其他電子", "32": "文化創意", "33": "農業科技", "34": "電子商務",
               "35": "綠能環保", "36": "數位雲端", "37": "運動休閒", "38": "居家生活", "80": "管理股票", "91": "存託憑證"}


def tw_snapshot():
    def load():
        rows = {}
        for r in _safe(lambda u: _open_data(u, 1800), "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL", []):
            c = r.get("Code", "")
            if STOCK_RE.match(c):
                rows[c] = {"code": c, "name": r.get("Name"), "mkt": "tse", "price": _num(r.get("ClosingPrice")),
                           "chg": _num(r.get("Change")), "volume": (_num(r.get("TradeVolume")) or 0) / 1000}
        for r in _safe(lambda u: _open_data(u, 1800), "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes", []):
            c = r.get("SecuritiesCompanyCode", "")
            if STOCK_RE.match(c):
                rows[c] = {"code": c, "name": r.get("CompanyName"), "mkt": "otc", "price": _num(r.get("Close")),
                           "chg": _num(str(r.get("Change") or "").strip()), "volume": (_num(r.get("TradingShares")) or 0) / 1000}
        for r in _safe(_open_data, "https://openapi.twse.com.tw/v1/exchangeReport/BWIBBU_ALL", []):
            x = rows.get(r.get("Code"))
            if x:
                x.update(pe=_num(r.get("PEratio")), yld=_num(r.get("DividendYield")), pb=_num(r.get("PBratio")))
        for r in _safe(_open_data, "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_peratio_analysis", []):
            x = rows.get(r.get("SecuritiesCompanyCode"))
            if x:
                x.update(pe=_num(r.get("PriceEarningRatio")), yld=_num(r.get("YieldRatio")), pb=_num(r.get("PriceBookRatio")))
        for r in _safe(_open_data, "https://openapi.twse.com.tw/v1/opendata/t187ap03_L", []):
            x = rows.get(str(r.get("公司代號")).strip())
            if x:
                x.update(industry=TW_INDUSTRY.get(r.get("產業別"), "其他"), shares=_num(r.get("已發行普通股數或TDR原股發行股數")))
        for r in _safe(_open_data, "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O", []):
            x = rows.get(str(r.get("SecuritiesCompanyCode")).strip())
            if x:
                x.update(industry=TW_INDUSTRY.get(r.get("SecuritiesIndustryCode"), "其他"), shares=_num(r.get("IssueShares")))
        for x in rows.values():
            if x["code"].startswith("00"):
                x["industry"] = "ETF"
            x.setdefault("industry", "其他")
            p, c = x.get("price"), x.get("chg")
            x["pct"] = c / (p - c) * 100 if p and c is not None and p - c else 0
            x["mcap"] = (x.get("shares") or 0) * (p or 0)
        return list(rows.values())
    return cached("twsnap", 1800, load)


def us_snapshot():
    def load():
        d = fetch_json("https://api.nasdaq.com/api/screener/stocks?tableonly=true&limit=10000&offset=0&download=true", 30)
        out = []
        for r in (d.get("data") or {}).get("rows") or []:
            sym = r.get("symbol", "")
            if not sym or "^" in sym or "/" in sym:
                continue
            mcap = _num(r.get("marketCap")) or 0
            out.append({"code": "US." + sym.strip(), "name": r.get("name"), "mkt": "us", "price": _num(str(r.get("lastsale", "")).replace("$", "")),
                        "chg": _num(r.get("netchange")), "pct": _num(str(r.get("pctchange", "")).replace("%", "")) or 0,
                        "volume": _num(r.get("volume")) or 0, "mcap": mcap, "industry": r.get("sector") or "Other", "sub": r.get("industry")})
        return out
    return cached("ussnap", 120, load)


def us_live_changes(codes):
    """美股最新一個交易日的價格與漲跌幅：有 Alpaca 金鑰就用批次快照（一次 100 檔），否則用 Yahoo 報價。"""
    out = {}
    if alpaca_on():
        try:
            for i in range(0, len(codes), 100):
                part = codes[i:i + 100]
                d = _alp_get("/v2/stocks/snapshots", {"symbols": ",".join(_alp_sym(c) for c in part), "feed": "iex"})
                for c in part:
                    x = d.get(_alp_sym(c)) or {}
                    cur, prev = (x.get("dailyBar") or {}).get("c"), (x.get("prevDailyBar") or {}).get("c")
                    if cur and prev:
                        out[c] = {"price": cur, "pct": (cur / prev - 1) * 100}
            if out:
                return out
        except Exception as e:
            print("alpaca snapshot error:", e, file=sys.stderr)
    for c, q in (_safe(quotes, codes, {}) or {}).items():
        if q.get("price") and q.get("prev"):
            out[c] = {"price": q["price"], "pct": (q["price"] / q["prev"] - 1) * 100}
    return out


US_SECTOR_ZH = {"Technology": "科技", "Health Care": "醫療保健", "Finance": "金融", "Consumer Discretionary": "非必需消費", "Industrials": "工業",
                "Energy": "能源", "Utilities": "公用事業", "Real Estate": "房地產", "Basic Materials": "原物料", "Consumer Staples": "必需消費",
                "Telecommunications": "通訊", "Miscellaneous": "其他", "Other": "其他"}


def heatmap(mkt):
    if mkt == "crypto":
        return crypto_heatmap()
    if mkt == "us":
        rows = [dict(r) for r in sorted((r for r in us_snapshot() if r["mcap"] > 0), key=lambda r: -r["mcap"])[:300]]
        live = cached("hm:usq", 60, lambda: us_live_changes([r["code"] for r in rows]))  # Nasdaq 快照常停在前一個交易日，用即時資料蓋過去
        for r in rows:
            r["industryZh"] = US_SECTOR_ZH.get(r["industry"], r["industry"])
            x = live.get(r["code"])
            if x:
                r["mcap"] = r["mcap"] * x["price"] / r["price"] if r.get("price") else r["mcap"]
                r["price"], r["pct"] = x["price"], x["pct"]
        return {"mkt": "us", "rows": rows, "live": bool(live), "updated": int(time.time())}
    rows = sorted((r for r in tw_snapshot() if r.get("mcap") and r["industry"] not in ("ETF", "存託憑證")), key=lambda r: -r["mcap"])[:250]
    rows = [dict(r) for r in rows]

    def live():
        return quotes([r["code"] for r in rows])
    qs = cached("hm:twq", 30, live)
    for r in rows:
        q = qs.get(r["code"])
        if q and q.get("price") and q.get("prev"):
            r["price"], r["pct"] = q["price"], (q["price"] - q["prev"]) / q["prev"] * 100
            r["mcap"] = (r.get("shares") or 0) * q["price"]
        r["industryZh"] = r["industry"]
    return {"mkt": "tw", "rows": rows, "live": bool(qs), "updated": int(time.time())}


def screener(body):
    mkt = body.get("mkt", "tw")
    f = body.get("filters") or {}
    rows = us_snapshot() if mkt == "us" else tw_snapshot()

    def ok(r):
        def rng(key, lo, hi):
            v = r.get(key)
            if f.get(lo) not in (None, "") and (v is None or v < float(f[lo])):
                return False
            if f.get(hi) not in (None, "") and (v is None or v > float(f[hi])):
                return False
            return True
        if not (rng("price", "price_min", "price_max") and rng("pct", "pct_min", "pct_max") and rng("volume", "vol_min", "vol_max")
                and rng("pe", "pe_min", "pe_max") and rng("yld", "yld_min", "yld_max") and rng("pb", "pb_min", "pb_max")):
            return False
        if f.get("mcap_min") not in (None, "") and (r.get("mcap") or 0) < float(f["mcap_min"]) * (1e8 if mkt == "tw" else 1e9):
            return False
        if f.get("industries") and r.get("industry") not in f["industries"]:
            return False
        if f.get("no_etf") and (r.get("industry") == "ETF"):
            return False
        return True
    cand = [r for r in rows if ok(r)]
    sort = body.get("sort") or "volume"
    cand.sort(key=lambda r: -(r.get(sort) or 0))
    tech = body.get("tech") or {}
    total = len(cand)
    if not (tech.get("rules")):
        return {"rows": cand[:300], "total": total, "scanned": 0}
    limit = min(int(body.get("limit") or 80), 150)
    pool = cand[:limit]
    results = []
    for r, bars in zip(pool, pmap(lambda c: _safe(lambda x: _daily(x, 1), c["code"], []), pool, HEAVY)):
        if len(bars) > 30 and S.signal_now(bars, tech):
            results.append(dict(r, detail=S.explain(tech, bars)))
    return {"rows": results, "total": total, "scanned": len(pool)}


# ---------------- HTTP ----------------
class Handler(SimpleHTTPRequestHandler):
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".webmanifest": "application/manifest+json",
                      ".js": "text/javascript", ".css": "text/css", ".png": "image/png", ".svg": "image/svg+xml"}

    is_share = False  # 從分享連結進來的連線

    def __init__(self, *a, **kw):
        super().__init__(*a, directory=os.path.join(ROOT, "web"), **kw)

    def _authorized(self):
        if not PASSWORD:
            return True
        ip = self.client_address[0]
        # 本機直接連線免密碼；經由 tailscale serve 等反向代理進來的請求會帶 X-Forwarded-For，仍要密碼
        if ip in ("127.0.0.1", "::1") and not self.headers.get("X-Forwarded-For"):
            return True
        h = self.headers.get("Authorization", "")
        if h.startswith("Basic "):
            try:
                _, pw = base64.b64decode(h[6:]).decode("utf-8").split(":", 1)
                return hmac.compare_digest(pw, PASSWORD)
            except Exception:
                return False
        return False

    def _deny(self):
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="nightmarket", charset="UTF-8"')
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, fmt, *args):
        pass

    def parse_request(self):
        self._t0 = time.time()
        return super().parse_request()

    def _client_ip(self):
        ip = self.client_address[0]
        fwd = self.headers.get("X-Forwarded-For") if self.headers else None
        if ip in ("127.0.0.1", "::1") and fwd:  # 經過 tailscale funnel 等反向代理：取代理最後加上的那個
            ip = fwd.split(",")[-1].strip() or ip
        return ip

    def log_request(self, code="-", size="-"):
        """分享連結與公開版的請求記到使用統計（本機自己用的不記）"""
        if not (self.is_share and _ana["on"]):
            return
        try:
            u = urllib.parse.urlparse(self.path)
            st = int(getattr(code, "value", code))
            page = u.path in ("/", "/index.html")
            if not page and not u.path.startswith("/api/"):
                return  # 靜態檔不記
            if u.path in ANA_POLL and st < 400:
                return ana_count(u.path, st)
            q = urllib.parse.parse_qs(u.query)
            rec = {"t": int(time.time()), "mode": "pub" if isinstance(self, PublicHandler) else "share", "ip": _ana_ip(self._client_ip()),
                   "m": self.command, "p": u.path, "s": st, "ms": int((time.time() - getattr(self, "_t0", time.time())) * 1000),
                   "ua": _ana_ua(self.headers.get("User-Agent"))}
            qq = {k: q[k][0][:40] for k in ANA_KEEP_Q if k in q}
            if "codes" in q:
                qq["n"] = len(q["codes"][0].split(","))
            if qq:
                rec["q"] = qq
            if page:
                ref = self.headers.get("Referer") or ""
                host = urllib.parse.urlparse(ref).hostname or ""
                if host and host != (self.headers.get("Host") or "").split(":")[0]:
                    rec["ref"] = host[:60]
                rec["lang"] = (self.headers.get("Accept-Language") or "")[:5]
            ana_put("req", rec)
        except Exception:
            pass

    def _track(self, body):
        if self.is_share and _ana["on"] and _pub_rl.allow(("track", self._client_ip()), 30):
            ana_events(self, body)
        self.send_response(204)
        self.end_headers()

    def _direct_local(self):
        return self.client_address[0] in ("127.0.0.1", "::1") and not self.headers.get("X-Forwarded-For")

    def _host_ok(self):
        """防 DNS rebinding：惡意網站把自己的網域指到 127.0.0.1，就能用你的瀏覽器讀寫本機的 NightMarket。
        只接受 localhost、IP、*.ts.net、*.local、本機名稱、--share-url／--public-url 的網域與 NM_ALLOW_HOSTS 列的網域。"""
        host = (self.headers.get("Host") or "").strip().lower()
        if not host:
            return True
        name = host[1:host.find("]")] if host.startswith("[") and "]" in host else host.rsplit(":", 1)[0]
        if name in ("localhost", "127.0.0.1", "::1") or name.endswith((".localhost", ".ts.net", ".local")) or re.fullmatch(r"[\d.]+|[0-9a-f]*:[0-9a-f:]+", name):
            return True
        if name in _allowed_hosts():
            return True
        return bool(PASSWORD) and not self._direct_local()  # 有密碼、又不是本機直連：反正要密碼，網域隨意（Docker、反向代理）

    def _guard(self, post=False):
        if not self._host_ok():
            body = b"Host not allowed. Set NM_ALLOW_HOSTS=your.domain to allow it."
            self.send_response(403)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return False
        if post:
            # 防 CSRF：別的網站不能叫你的瀏覽器對這裡送 POST（改推播設定、下單、改持股）
            origin = self.headers.get("Origin")
            if self.headers.get("Sec-Fetch-Site") == "cross-site" or (origin and urllib.parse.urlparse(origin).netloc.lower() != (self.headers.get("Host") or "").lower()):
                self.send_json({"ok": False, "error": "拒絕跨站請求", "msg": "拒絕跨站請求"}, 403)
                return False
            if "application/json" not in (self.headers.get("Content-Type") or ""):
                self.send_json({"ok": False, "error": "只接受 JSON", "msg": "只接受 JSON"}, 415)
                return False
        return True

    def list_directory(self, path):  # 不列出資料夾內容
        self.send_error(404)
        return None

    def end_headers(self):
        if not self.path.startswith("/api/"):
            self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        if self.is_share:  # 分享與公開版不讓別的網站用 iframe 嵌入（防點擊劫持）
            self.send_header("X-Frame-Options", "DENY")
        super().end_headers()

    def send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self._guard():
            return
        if not self._authorized():
            return self._deny()
        u = urllib.parse.urlparse(self.path)
        if u.path in ("/sw.js",):  # service worker 不快取
            self.send_response(200)
            body = open(os.path.join(ROOT, "web", "sw.js"), "rb").read()
            self.send_header("Content-Type", "text/javascript; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if not u.path.startswith("/api/"):
            return super().do_GET()
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        codes = [c for c in q.get("codes", "").split(",") if c][:200]
        try:
            if u.path == "/api/ping":
                self.send_json({"app": "nightmarket"})
            elif u.path == "/api/list":
                self.send_json(list(stock_list().values()))
            elif u.path == "/api/quote":
                self.send_json(quotes(codes))
            elif u.path == "/api/kline":
                self.send_json(kline(q["code"], q.get("interval", "1d"), q.get("range", "1y"), q.get("ext") == "1"))
            elif u.path == "/api/spark":
                self.send_json(sparks(codes))
            elif u.path == "/api/inst":
                self.send_json(institutional(q["code"], int(q.get("days", "10"))))
            elif u.path == "/api/search":
                self.send_json(us_search(q.get("q", "")) + _safe(crypto_search, q.get("q", ""), []))
            elif u.path == "/api/book":
                self.send_json(crypto_book(q["code"]))
            elif u.path == "/api/cderiv":
                self.send_json(crypto_deriv(q["code"]) or {"none": True})
            elif u.path == "/api/rank":
                if q.get("mkt") == "crypto":
                    self.send_json(crypto_rank())
                elif q.get("mkt") == "us":
                    self.send_json(us_rank())
                else:
                    self.send_json(tw_rank(q.get("etf", "1") == "1"))
            elif u.path == "/api/options":
                und = q.get("u", "TXO")
                self.send_json(tw_options(q.get("exp")) if und == "TXO" else us_options(und, q.get("exp")))
            elif u.path == "/api/futures":
                self.send_json(tw_futures())
            elif u.path == "/api/strategies":
                self.send_json(strategies_get())
            elif u.path == "/api/strategy/events":
                self.send_json(events_get(int(q.get("since") or 0)))
            elif u.path == "/api/strategy/operands":
                self.send_json({"operands": S.OPERANDS, "ops": S.OPS})
            elif u.path == "/api/config/notify":
                self.send_json(config_public())
            elif u.path == "/api/config/alpaca":
                self.send_json(config_alpaca_public())
            elif u.path == "/api/overnight":
                self.send_json(alpaca_night_bars(q["code"], q["start"], q["end"], q.get("tf", "1Min")))
            elif u.path == "/api/heatmap":
                self.send_json(heatmap(q.get("mkt", "tw")))
            elif u.path == "/api/calweek":
                self.send_json(cal_week(q["start"], q.get("mkt", "tw")))
            elif u.path == "/api/info":
                self.send_json(stock_info(q["code"], q.get("tr") == "1"))
            elif u.path == "/api/regime":
                self.send_json(market_regime(q.get("mkt", "tw")))
            elif u.path == "/api/news":
                n = news(q.get("code"))
                self.send_json(add_translation(n) if q.get("tr") == "1" and q.get("code") and not is_tw(q["code"]) else n)
            elif u.path == "/api/calendar":
                self.send_json(calendar(q.get("date") or datetime.now(TW).strftime("%Y-%m-%d")))
            elif u.path == "/api/paper":
                with _paper_lock:
                    self.send_json(paper_load(q.get("acct", "me")))
            elif u.path == "/api/ai/picks":
                if q.get("mkt", "tw") not in AI_UNIVERSE:
                    self.send_json({"error": "這個市場沒有 AI 選股"}, 400)
                else:
                    self.send_json(ai_picks_api(q.get("mkt", "tw"), q.get("refresh") == "1"))
            elif u.path == "/api/ai/research":
                self.send_json({**ai_research(), "status": _research, "meta": ai_meta()})
            elif u.path == "/api/macro":
                self.send_json(macro_data())
            elif u.path == "/api/holdings":
                if self.is_share:
                    self.send_json({"error": "分享連結看不到真實持股", "share": True}, 403)
                else:
                    self.send_json(holdings_get())
            elif u.path == "/api/share":
                self.send_json({"enabled": False, "guest": True} if self.is_share else share_info())
            else:
                self.send_json({"error": "not found"}, 404)
        except Exception as e:
            self.send_json({"error": str(e)}, 500)

    def do_POST(self):
        if not self._guard(post=True):
            return
        if not self._authorized():
            return self._deny()
        u = urllib.parse.urlparse(self.path)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n > 2_000_000:
                return self.send_json({"ok": False, "msg": "資料太大"}, 413)
            body = json.loads(self.rfile.read(n) or b"{}")
            if u.path == "/api/track":
                return self._track(body if isinstance(body, dict) else {})
            if u.path == "/api/strategies":
                self.send_json(strategy_upsert(body))
            elif u.path == "/api/strategies/delete":
                self.send_json(strategy_delete(body.get("id")))
            elif u.path == "/api/backtest":
                self.send_json(run_backtest(body))
            elif u.path == "/api/strategy/check":
                self.send_json({"events": check_strategies(force=True)})
            elif u.path == "/api/screener":
                self.send_json(screener(body))
            elif u.path == "/api/config/notify":
                self.send_json(config_set_notify(body))
            elif u.path == "/api/config/alpaca":
                self.send_json(config_set_alpaca(body))
            elif u.path == "/api/notify/test":
                r = push("測試推播", "NightMarket：推播設定成功 ✅", only=body.get("channel"))
                self.send_json({"ok": bool(r) and all(v == "ok" for v in r.values()), "result": r or {"-": "沒有啟用中的管道"}})
            elif u.path == "/api/notify/summary":
                self.send_json({"result": daily_summary(body.get("mkt", "tw"), force=True) or {}})
            elif u.path == "/api/notify/send":
                self.send_json({"result": push(body.get("title") or "提醒", body.get("text") or "")})
            elif u.path == "/api/paper/order":
                if str(body.get("acct", "")).startswith("ai"):
                    self.send_json({"ok": False, "msg": "AI 模擬倉只由 AI 自己下單"})
                else:
                    self.send_json(paper_order(body))
            elif u.path == "/api/paper/cancel":
                self.send_json(paper_cancel(body.get("id"), body.get("acct", "me")))
            elif u.path == "/api/ai/config":
                self.send_json(ai_config_set(body))
            elif u.path == "/api/ai/research/run":
                self.send_json(ai_research_run(body.get("mkt", "all")))
            elif u.path == "/api/ai/run":
                self.send_json(ai_run(body.get("mkt", "tw"), force=True))
            elif u.path == "/api/holdings":
                if self.is_share:
                    self.send_json({"error": "分享連結看不到真實持股", "share": True}, 403)
                else:
                    self.send_json(holdings_set(body))
            elif u.path == "/api/share/reset" and not self.is_share:
                share_token(reset=True)
                self.send_json({"ok": True, **share_info()})
            elif u.path == "/api/paper/reset":
                cash = {"TWD": float(body.get("TWD") or DEFAULT_CASH["TWD"]), "USD": float(body.get("USD") or DEFAULT_CASH["USD"])}
                with _paper_lock:
                    acct = body.get("acct", "me")
                    paper_save(paper_new(cash), acct)
                    if acct in ("ai", "ai_s"):
                        ai_state_reset("swing" if acct == "ai_s" else "long")
                self.send_json({"ok": True, "msg": "模擬帳戶已重設"})
            else:
                self.send_json({"error": "not found"}, 404)
        except Exception as e:
            self.send_json({"ok": False, "msg": str(e)}, 500)


SHARE_FILE = os.path.join(DATA_DIR, "share.json")  # 分享連結的密鑰
SHARE = {"port": 0, "url": ""}


def share_token(reset=False):
    try:
        with open(SHARE_FILE, encoding="utf-8") as f:
            tok = json.load(f).get("token")
    except (OSError, ValueError):
        tok = None
    if reset or not tok:
        import secrets
        tok = secrets.token_urlsafe(18)
        with open(SHARE_FILE, "w", encoding="utf-8") as f:
            json.dump({"token": tok}, f)
    return tok


def share_info():
    if not SHARE["port"]:
        return {"enabled": False}
    tok = share_token()
    base = SHARE["url"].rstrip("/") or f"http://localhost:{SHARE['port']}"
    return {"enabled": True, "url": f"{base}/?k={tok}"}


def _allowed_hosts():
    hs = {socket.gethostname().lower()}
    for u in (SHARE.get("url"), PUBLIC.get("url")):
        if u:
            hs.add((urllib.parse.urlparse(u).hostname or "").lower())
    hs.update(h.strip().lower() for h in os.environ.get("NM_ALLOW_HOSTS", "").split(",") if h.strip())
    return hs


class ShareHandler(Handler):
    """分享用的 port：功能跟本機完全一樣，只是要帶密鑰。
    第一次用 /?k=密鑰 開啟後存成 cookie，之後直接連就好；重設密鑰後舊連結失效。"""
    COOKIE = "nm_share"
    is_share = True
    timeout = 30  # 連上來卻不送資料的連線 30 秒後斷掉（防慢速攻擊佔住執行緒）

    def _has_key(self):
        """網址帶了正確密鑰回傳 "url"、cookie 裡有回傳 "cookie"，都沒有回傳 None"""
        tok = share_token()
        k = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("k", [""])[0]
        if k and hmac.compare_digest(k, tok):
            return "url"
        for part in (self.headers.get("Cookie") or "").split(";"):
            name, _, val = part.strip().partition("=")
            if name == ShareHandler.COOKIE and hmac.compare_digest(val, tok):  # 也會被 SharePublicHandler 拿來用
                return "cookie"
        return None

    def _authorized(self):
        u = urllib.parse.urlparse(self.path)
        # 網頁原始碼本來就公開在 GitHub，只擋首頁和 API
        if u.path not in ("/", "/index.html") and not u.path.startswith("/api/"):
            return True
        how = self._has_key()
        if how == "url":
            self._set_cookie = share_token()
        return bool(how)

    def _deny(self):
        body = "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'><title>NightMarket</title><body style='font:16px sans-serif;padding:40px;background:#111;color:#ddd'>連結已失效或不完整，請向分享給你的人重新索取連結。</body>".encode("utf-8")
        self.send_response(403)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def end_headers(self):
        if getattr(self, "_set_cookie", None):  # 帶密鑰進來：存成 cookie（一年）
            self.send_header("Set-Cookie", f"{self.COOKIE}={self._set_cookie}; Path=/; Max-Age=31536000; HttpOnly; Secure; SameSite=Lax")
        super().end_headers()

    def _send_text(self, body, ctype):
        body = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        # 不要轉址：裝了 service worker 之後，瀏覽器會拒絕 service worker 交回「轉址過」的頁面，
        # 朋友第二次點同一條連結就會變成「無法連上這個網站」
        self._set_cookie = None
        if not self._guard():
            return
        if not self._authorized():
            return self._deny()
        u = urllib.parse.urlparse(self.path)
        tok = share_token()
        if u.path in ("/", "/index.html"):
            # 網址列一律帶著密鑰，加書籤、加入主畫面、換瀏覽器開都不會掉；manifest 也帶密鑰，主畫面圖示的起始網址才會有
            html = open(os.path.join(ROOT, "web", "index.html"), encoding="utf-8").read()
            html = html.replace('href="manifest.webmanifest"', f'href="manifest.webmanifest?k={tok}"', 1)
            fix = ("<script>window.NM_TRACK=1;(function(){var p=new URLSearchParams(location.search);if(p.get('k')!==%s){p.set('k',%s);"
                   "history.replaceState(null,'',location.pathname+'?'+p+location.hash);}})();</script>") % (json.dumps(tok), json.dumps(tok))
            html = html.replace("</head>", fix + "</head>", 1)
            return self._send_text(html, "text/html; charset=utf-8")
        if u.path == "/manifest.webmanifest" and hmac.compare_digest(urllib.parse.parse_qs(u.query).get("k", [""])[0], tok):
            m = json.load(open(os.path.join(ROOT, "web", "manifest.webmanifest"), encoding="utf-8"))
            m["start_url"] = "./?k=" + tok
            return self._send_text(json.dumps(m, ensure_ascii=False), "application/manifest+json")
        return super().do_GET()

    def do_POST(self):
        self._set_cookie = None
        return super().do_POST()


# ---------------- 使用統計（只記分享連結與公開體驗版的訪客；自己用的本機版不記） ----------------
# 存在 資料夾/analytics/（前天以前的會壓成 .jsonl.gz）：req-日期.jsonl（伺服器收到的請求）、ev-日期.jsonl（網頁送回的操作事件）、agg-日期.jsonl（報價輪詢等高頻請求只記次數）。
# IP 只存「每天換一次鹽的雜湊」，隔天就對不起來、也還原不回 IP；保留 180 天。分析用 tools/analytics_report.py。
ANA_KEEP_DAYS = 180
ANA_POLL = {"/api/quote", "/api/spark", "/api/futures", "/api/book", "/api/strategy/events", "/api/ping", "/api/cderiv", "/api/track", "/api/paper"}
ANA_KEEP_Q = ("code", "mkt", "interval", "range", "u", "exp", "q", "days", "date", "acct")
ANA_BOTS = (("facebookexternalhit", "facebook"), ("meta-external", "meta"), ("twitterbot", "x"), ("linespider", "line"), ("telegrambot", "telegram"), ("discordbot", "discord"),
            ("slackbot", "slack"), ("whatsapp", "whatsapp"), ("googlebot", "google"), ("bingbot", "bing"), ("applebot", "apple"),
            ("bot", "other"), ("crawler", "other"), ("spider", "other"), ("curl/", "script"), ("python", "script"), ("wget", "script"),
            ("go-http", "script"), ("headless", "script"))
ANA_EV_RE = re.compile(r"^[a-z][a-z0-9_.]{0,31}$")
ANA_ID_RE = re.compile(r"^[a-z0-9]{6,24}$")
_ana = {"q": [], "agg": {}, "lock": threading.Lock(), "salt": ("", b""), "on": False}


def _ana_day(t=None):
    return time.strftime("%Y-%m-%d", time.localtime(t))


def _ana_ip(ip):
    d = _ana_day()
    with _ana["lock"]:
        if _ana["salt"][0] != d:
            _ana["salt"] = (d, os.urandom(16))  # 只放記憶體：隔天換新、重開也換新
        salt = _ana["salt"][1]
    return hmac.new(salt, (ip or "").encode(), "sha256").hexdigest()[:12]


def _ana_ua(ua):
    u = (ua or "").lower()
    for k, name in ANA_BOTS:
        if k in u:
            return "bot:" + name
    dev = "tablet" if ("ipad" in u or ("android" in u and "mobile" not in u)) else "mobile" if ("mobi" in u or "iphone" in u or "android" in u) else "desktop"
    br = ("threads" if "barcelona" in u else "line" if " line/" in u else "fb" if ("fban" in u or "fbav" in u) else "ig" if "instagram" in u else "edge" if "edg/" in u
          else "samsung" if "samsungbrowser" in u else "chrome" if ("chrome/" in u or "crios" in u) else "firefox" if ("firefox" in u or "fxios" in u)
          else "safari" if "safari" in u else "other")
    os_ = "ios" if ("iphone" in u or "ipad" in u) else "android" if "android" in u else "windows" if "windows" in u else "mac" if "mac os" in u else "linux" if "linux" in u else "other"
    return f"{dev}/{os_}/{br}"


def ana_put(kind, rec):
    if not _ana["on"]:
        return
    with _ana["lock"]:
        if len(_ana["q"]) < 20000:  # 寫不及時寧可丟，不要吃光記憶體
            _ana["q"].append((kind, rec))


def ana_count(path, status):
    if not _ana["on"]:
        return
    k = (time.strftime("%Y-%m-%d %H", time.localtime()), path, status // 100)
    with _ana["lock"]:
        _ana["agg"][k] = _ana["agg"].get(k, 0) + 1


def _ana_writer():
    d = os.path.join(DATA_DIR, "analytics")
    os.makedirs(d, exist_ok=True)
    last_agg, last_clean = time.time(), 0
    while True:
        time.sleep(5)
        try:
            with _ana["lock"]:
                q, _ana["q"] = _ana["q"], []
                agg = None
                if time.time() - last_agg >= 600 and _ana["agg"]:
                    agg, _ana["agg"] = _ana["agg"], {}
            if agg:
                last_agg = time.time()
                for (hour, path, sc), n in agg.items():
                    q.append(("agg", {"t": int(time.time()), "hour": hour, "p": path, "sc": sc, "n": n}))
            files = {}
            for kind, rec in q:
                files.setdefault(f"{kind}-{_ana_day(rec.get('t'))}.jsonl", []).append(json.dumps(rec, ensure_ascii=False, separators=(",", ":")))
            for name, lines in files.items():
                with open(os.path.join(d, name), "a", encoding="utf-8") as f:
                    f.write("\n".join(lines) + "\n")
            if time.time() - last_clean > 6 * 3600:  # 定期整理：前天以前的壓縮（約剩 1/10），超過保留天數的刪掉
                last_clean = time.time()
                _ana_tidy(d)
        except Exception as e:
            print("analytics:", e, file=sys.stderr)


def _ana_tidy(d):
    import gzip
    import shutil
    cut = _ana_day(time.time() - ANA_KEEP_DAYS * 86400)
    old = _ana_day(time.time() - 2 * 86400)
    for name in os.listdir(d):
        m = re.match(r"^(req|ev|agg)-(\d{4}-\d{2}-\d{2})\.jsonl(\.gz)?$", name)
        if not m:
            continue
        f = os.path.join(d, name)
        if m.group(2) < cut:
            os.remove(f)
        elif not m.group(3) and m.group(2) <= old:
            with open(f, "rb") as src, gzip.open(f + ".gz.tmp", "wb") as dst:
                shutil.copyfileobj(src, dst)
            os.replace(f + ".gz.tmp", f + ".gz")
            os.remove(f)


def ana_start():
    if not _ana["on"]:
        _ana["on"] = True
        threading.Thread(target=_ana_writer, daemon=True).start()


def _ana_clip(v, n=120):
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, (int, float)):
        return v if abs(v) < 1e12 else None
    return str(v)[:n]


def ana_events(h, body):
    """網頁送回來的操作事件（track.js）：只收白名單格式，字串都截短"""
    vid, sid, ev = body.get("vid"), body.get("sid"), body.get("ev")
    if not (isinstance(vid, str) and ANA_ID_RE.match(vid) and isinstance(sid, str) and ANA_ID_RE.match(sid) and isinstance(ev, list)):
        return False
    base = {"vid": vid, "sid": sid, "ip": _ana_ip(h._client_ip()), "ua": _ana_ua(h.headers.get("User-Agent")),
            "mode": "pub" if isinstance(h, PublicHandler) else "share"}
    now = int(time.time())
    for e in ev[:50]:
        if not isinstance(e, dict) or not isinstance(e.get("e"), str) or not ANA_EV_RE.match(e["e"]):
            continue
        p = e.get("p") if isinstance(e.get("p"), dict) else {}
        p = {str(k)[:16]: _ana_clip(v) for k, v in list(p.items())[:16] if isinstance(v, (str, int, float, bool)) or v is None}
        ct = e.get("t") if isinstance(e.get("t"), (int, float)) else None
        ana_put("ev", {"t": now, "ct": int(ct) if ct else None, **base, "e": e["e"], "v": _ana_clip(e.get("v"), 16), "m": _ana_clip(e.get("m"), 8), "p": p})
    return True


# ---------------- 公開體驗版 ----------------
# 給陌生人直接用的 port：不用密鑰、不用註冊，只能看盤、看 AI 選股、回測；
# 會改到你資料的功能（模擬下單、策略監控、推播、AI 設定、持股記帳）全部擋掉，並限制每個 IP 的請求速度。
PUBLIC = {"port": 0, "url": ""}
PUB_MSG = "公開體驗版不能用這個功能。推播、模擬下單、策略監控、持股記帳請下載免費完整版：https://github.com/mintguesss/NightMarket"
PUB_GET = {"/api/ping", "/api/list", "/api/quote", "/api/kline", "/api/spark", "/api/inst", "/api/search", "/api/rank", "/api/options",
           "/api/futures", "/api/strategy/operands", "/api/heatmap", "/api/calweek", "/api/info", "/api/regime", "/api/news", "/api/calendar",
           "/api/ai/picks", "/api/ai/research", "/api/macro", "/api/book", "/api/cderiv"}
PUB_GET_STUB = {"/api/strategies": [], "/api/strategy/events": [], "/api/config/notify": {}, "/api/config/alpaca": {"key": "", "secret": ""},
                "/api/overnight": {"bars": [], "error": "公開體驗版沒有夜盤資料"}}
# 吃電腦的計算（回測、選股）：每個 IP 每分鐘 6 次；全站同時算 4 個，其他人排隊等，排隊的人太多才拒絕。
# 實測一次回測熱資料 0.03～0.4 秒、第一次抓資料約 10 秒（多半在等網路）；Python 同時只能用一個核心算，
# 同時算更多個不會比較快，只會每個人都變慢，所以用排隊而不是加大同時數。
PUB_POST_HEAVY = {"/api/backtest", "/api/screener"}
PUB_LIMIT = {"api": 300, "heavy": 6}  # 每個 IP 每分鐘
PUB_HEAVY_SLOTS, PUB_QUEUE_MAX, PUB_QUEUE_WAIT = 4, 40, 60  # 同時算幾個、最多幾個人排隊、最多等幾秒
_pub_heavy = threading.BoundedSemaphore(PUB_HEAVY_SLOTS)
_pub_queue = {"n": 0, "lock": threading.Lock()}


class _RateLimit:
    def __init__(self):
        self.lock, self.hits = threading.Lock(), {}

    def allow(self, key, limit, window=60):
        now = time.time()
        with self.lock:
            q = [t for t in self.hits.get(key, ()) if t > now - window]
            ok = len(q) < limit
            if ok:
                q.append(now)
            self.hits[key] = q
            if len(self.hits) > 20000:  # 清掉很久沒來的 IP
                self.hits = {k: v for k, v in self.hits.items() if v and v[-1] > now - window}
            return ok


_pub_rl = _RateLimit()


PUB_INTERVALS = {"1m", "2m", "5m", "15m", "30m", "60m", "90m", "1d", "1wk", "1mo", "3mo"}
PUB_RANGES = {"1d", "5d", "1mo", "3mo", "6mo", "1y", "2y", "5y", "10y", "ytd", "max"}
PUB_CODE_RE = re.compile(r"^[A-Za-z0-9.^=:_&-]{1,40}$")


def _pub_check_rules(groups, max_rules=12, max_n=300):
    """公開版的策略條件：條件數、週期 N 都設上限（N 太大會讓回測算很久，等於讓人拖垮伺服器）。"""
    for g in groups:
        rules = (g or {}).get("rules") or []
        if not isinstance(rules, list) or len(rules) > max_rules:
            return f"每組條件最多 {max_rules} 個"
        for r in rules:
            for side in ("a", "b"):
                o = (r or {}).get(side) or {}
                n = o.get("n")
                if n is not None and not (isinstance(n, (int, float)) and 1 <= n <= max_n):
                    return f"週期 N 要在 1～{max_n} 之間"
    return None


class PublicHandler(Handler):
    """公開體驗版：功能是本機版的子集，個人資料一律看不到也改不到。"""
    is_share = True
    timeout = 30  # 連上來卻不送資料的連線 30 秒後斷掉（防慢速攻擊佔住執行緒）

    def send_json(self, obj, status=200):
        if status >= 400:  # 出錯時可能還有沒讀完的資料，這條連線用完就關，避免下一個請求讀到垃圾
            self.close_connection = True
        if status >= 500:  # 錯誤細節（檔案路徑、上游網址）不給陌生人看
            print("public error:", self.path, obj, file=sys.stderr)
            obj = {"ok": False, "error": "伺服器錯誤，請稍後再試", "msg": "伺服器錯誤，請稍後再試"}
        return super().send_json(obj, status)

    def _bad_params(self, path, q):
        if path in ("/api/quote", "/api/spark"):
            codes = [c for c in q.get("codes", "").split(",") if c]
            if len(codes) > 80 or not all(PUB_CODE_RE.match(c) for c in codes):
                return "代號格式不對或太多（最多 80 個）"
        if "code" in q and not PUB_CODE_RE.match(q["code"]):
            return "代號格式不對"
        if path == "/api/kline" and (q.get("interval", "1d") not in PUB_INTERVALS or q.get("range", "1y") not in PUB_RANGES):
            return "K 線週期不支援"
        if path == "/api/calendar" and q.get("date") and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", q["date"]):
            return "日期格式不對"
        if path == "/api/calweek" and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", q.get("start", "")):
            return "日期格式不對"
        if path == "/api/search" and len(q.get("q", "")) > 40:
            return "搜尋字太長"
        if path == "/api/inst" and not q.get("days", "10").isdigit():
            return "天數格式不對"
        if path == "/api/options" and (not PUB_CODE_RE.match(q.get("u", "TXO")) or len(q.get("exp", "")) > 40):
            return "選擇權參數不對"
        return None

    def _authorized(self):
        return True

    def _limited(self, kind):
        if _pub_rl.allow((kind, self._client_ip()), PUB_LIMIT[kind]):
            return False
        self.send_json({"ok": False, "error": "請求太頻繁，請稍等一分鐘再試", "msg": "請求太頻繁，請稍等一分鐘再試"}, 429)
        return True

    def _send_index(self):
        html = open(os.path.join(ROOT, "web", "index.html"), encoding="utf-8").read()
        base = PUBLIC["url"].rstrip("/")
        desc = "免費的台股／美股看盤：證交所即時五檔、台指期／小台／微台即時（含夜盤）、AI 選股、策略回測。不用註冊、手機也能用。"
        meta = (f'<meta name="description" content="{desc}">'
                f'<meta property="og:title" content="NightMarket 夜市｜免費台股、台指期即時看盤">'
                f'<meta property="og:description" content="{desc}"><meta property="og:type" content="website">'
                + (f'<meta property="og:url" content="{base}/"><meta property="og:image" content="{base}/og.png">' if base else "")
                + '<meta name="twitter:card" content="summary_large_image">'
                "<script>window.NM_PUBLIC=1</script>")
        body = html.replace("</head>", meta + "</head>", 1).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self._guard():
            return
        u = urllib.parse.urlparse(self.path)
        if u.path in ("/", "/index.html"):
            return self._send_index()
        if not u.path.startswith("/api/"):
            return super().do_GET()
        if self._limited("api"):
            return
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        bad = self._bad_params(u.path, q)
        if bad:
            return self.send_json({"ok": False, "error": bad, "msg": bad}, 400)
        try:
            if u.path == "/api/share":
                return self.send_json({"enabled": False, "guest": True, "public": True})
            if u.path in PUB_GET_STUB:
                return self.send_json(PUB_GET_STUB[u.path])
            if u.path == "/api/paper":  # 只看得到 AI 模擬倉；「我的」給一個空帳戶
                acct = q.get("acct", "me")
                if acct not in ("ai", "ai_s"):
                    return self.send_json(paper_new())
                with _paper_lock:
                    return self.send_json(paper_load(acct))
            if u.path == "/api/ai/picks":  # 不讓陌生人觸發重新計算
                return self.send_json(ai_picks_api(q.get("mkt", "tw"), False))
            if u.path not in PUB_GET:
                return self.send_json({"ok": False, "error": PUB_MSG, "msg": PUB_MSG, "public": True}, 403)
        except Exception as e:
            return self.send_json({"error": str(e)}, 500)
        return super().do_GET()

    def do_POST(self):
        if not self._guard(post=True):
            return
        u = urllib.parse.urlparse(self.path)
        if u.path == "/api/track":
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}") if 0 <= n <= 16 * 1024 else {}
            except Exception:
                body = {}
            return self._track(body if isinstance(body, dict) else {})
        if u.path not in PUB_POST_HEAVY:
            return self.send_json({"ok": False, "error": PUB_MSG, "msg": PUB_MSG, "public": True}, 403)
        if self._limited("api") or self._limited("heavy"):
            return
        # 先讀進來檢查：大小上限、條件數與週期上限；檢查過的內容放回去給原本的處理程式用
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 <= n <= 256 * 1024:
                return self.send_json({"ok": False, "error": "資料太大", "msg": "資料太大"}, 413)
            raw = self.rfile.read(n)
            body = json.loads(raw or b"{}")
            assert isinstance(body, dict)
        except Exception:
            return self.send_json({"ok": False, "error": "資料格式不對", "msg": "資料格式不對"}, 400)
        if u.path == "/api/backtest" and not isinstance(body.get("strategy"), dict):
            return self.send_json({"ok": False, "error": "資料格式不對", "msg": "資料格式不對"}, 400)
        st = body.get("strategy") if isinstance(body.get("strategy"), dict) else {}
        bad = _pub_check_rules([st.get("entry"), st.get("exit"), body.get("tech") if isinstance(body.get("tech"), dict) else None])
        if not bad and u.path == "/api/backtest" and len(st.get("universe") or []) > 20:
            bad = "股票池最多 20 檔"
        if bad:
            return self.send_json({"ok": False, "error": bad, "msg": bad}, 400)
        busy = {"ok": False, "error": "現在使用的人比較多，請過一分鐘再試", "msg": "現在使用的人比較多，請過一分鐘再試"}
        with _pub_queue["lock"]:
            if _pub_queue["n"] >= PUB_QUEUE_MAX:
                return self.send_json(busy, 429)
            _pub_queue["n"] += 1
        try:
            got = _pub_heavy.acquire(timeout=PUB_QUEUE_WAIT)  # 排隊等前面的人算完
        finally:
            with _pub_queue["lock"]:
                _pub_queue["n"] -= 1
        if not got:
            return self.send_json(busy, 429)
        orig, self.rfile = self.rfile, io.BytesIO(raw)  # 已經讀過的內容放回去給原本的處理程式用
        try:
            return super().do_POST()
        finally:
            self.rfile = orig
            _pub_heavy.release()


class SharePublicHandler(Handler):
    """分享和公開體驗版共用同一個 port（--public-port 跟 --share-port 設成一樣）：
    帶分享密鑰（網址或 cookie）的走分享版，其他人走公開體驗版。
    每個請求各自判斷：反向代理（tailscale funnel）會把不同人的請求放在同一條連線上，不能整條連線認定一次。"""
    timeout = 30

    def _route(self, meth):
        self.__class__ = ShareHandler if ShareHandler._has_key(self) else PublicHandler
        try:
            return getattr(self, meth)()
        finally:
            self.__class__ = SharePublicHandler

    def do_GET(self):
        return self._route("do_GET")

    def do_POST(self):
        return self._route("do_POST")


class _Server(ThreadingHTTPServer):
    """連線佇列加大：預設只排 5 個，一堆人同時連進來時多的會直接被拒絕連線"""
    request_queue_size = 128
    daemon_threads = True


def start(port=PORT, host=None, share_port=0, share_url="", public_port=0, public_url=""):
    os.makedirs(DATA_DIR, exist_ok=True)
    merged = bool(public_port and public_port == share_port)
    if public_port or share_port:
        ana_start()  # 同一個 port：有密鑰走分享版、沒有走公開版
    if public_port:
        PUBLIC.update(port=public_port, url=public_url or (share_url if merged else ""))
        if not merged:
            psrv = _Server(("127.0.0.1", public_port), PublicHandler)
            threading.Thread(target=psrv.serve_forever, daemon=True).start()
    if share_port:
        SHARE.update(port=share_port, url=share_url)
        share_token()
        ssrv = _Server(("127.0.0.1", share_port), SharePublicHandler if merged else ShareHandler)
        threading.Thread(target=ssrv.serve_forever, daemon=True).start()
    threading.Thread(target=stock_list, daemon=True).start()
    threading.Thread(target=paper_matcher, daemon=True).start()
    threading.Thread(target=strategy_monitor, daemon=True).start()
    threading.Thread(target=ai_trader, daemon=True).start()
    srv = _Server((host or HOST, port), Handler)
    return srv


def _lan_ips():
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith("127."))


if __name__ == "__main__":
    import argparse
    import socket
    ap = argparse.ArgumentParser(description="NightMarket 後端")
    ap.add_argument("--host", default=HOST, help="監聽位址，預設 127.0.0.1（只有本機）；0.0.0.0 讓同網路裝置連線")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--password", default=PASSWORD, help="非本機連線需要的密碼（建議 --host 0.0.0.0 時設定）")
    ap.add_argument("--share-port", type=int, default=int(os.environ.get("NM_SHARE_PORT") or 0),
                    help="另開一個只聽本機的分享用 port（要帶密鑰連結才能進），再用 tailscale funnel 等工具公開")
    ap.add_argument("--share-url", default=os.environ.get("NM_SHARE_URL", ""), help="分享 port 對外的網址，例如 https://電腦.tailnet.ts.net:10000")
    ap.add_argument("--public-port", type=int, default=int(os.environ.get("NM_PUBLIC_PORT") or 0),
                    help="另開一個只聽本機的公開體驗版 port（不用密鑰、只能看盤與回測，個人資料都擋掉），再用 tailscale funnel 等工具公開；"
                         "設成跟 --share-port 一樣就共用同一個網址：帶分享密鑰的走分享版、其他人走公開版")
    ap.add_argument("--public-url", default=os.environ.get("NM_PUBLIC_URL", ""), help="公開體驗版對外的網址（用在分享預覽圖），例如 https://電腦.tailnet.ts.net")
    args = ap.parse_args()
    PASSWORD = args.password
    srv = start(args.port, args.host, args.share_port, args.share_url, args.public_port, args.public_url)
    print(f"看盤已啟動: http://localhost:{args.port}")
    if args.share_port:
        print(f"  分享連結: {share_info()['url']}")
    if args.public_port:
        print(f"  公開體驗版: {PUBLIC['url'] or f'http://localhost:{args.public_port}'}")
    if args.host not in ("127.0.0.1", "localhost"):
        for ip in _lan_ips():
            print(f"  其他裝置可連: http://{ip}:{args.port}")
        if not PASSWORD:
            print("  ⚠ 沒有設定密碼，同網路的人都連得到。建議加上 --password 你的密碼")
    srv.serve_forever()
