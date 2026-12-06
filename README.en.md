<img src="web/icons/icon-192.png" width="96" alt="NightMarket logo">

# NightMarket 🌙

[![CI](https://github.com/mintguesss/NightMarket/actions/workflows/ci.yml/badge.svg)](https://github.com/mintguesss/NightMarket/actions/workflows/ci.yml) [![Release](https://img.shields.io/github/v/release/mintguesss/NightMarket)](https://github.com/mintguesss/NightMarket/releases) ![Python](https://img.shields.io/badge/python-3.10%2B-blue) ![Dependencies](https://img.shields.io/badge/dependencies-0-brightgreen) [![License: MIT](https://img.shields.io/badge/license-MIT-yellow)](LICENSE)

*Taiwan trades by day, Wall Street by night.*

**A free stock terminal for Taiwan 🇹🇼 and US 🇺🇸 markets, plus crypto ₿: real-time exchange order books, strategy backtests with push alerts, and it works on your phone.** No account, no API keys, nothing to install.

[繁體中文](README.md) · MIT License

## Download and run (no command line)

**Windows**: [⬇ Download NightMarket.exe](https://github.com/mintguesss/NightMarket/releases/latest/download/NightMarket.exe) and double-click it. It opens in its own window; no Python needed.

> The .exe is not code-signed, so Windows may show "Windows protected your PC" the first time. Click "More info → Run anyway".

**macOS, Linux, or the latest version on Windows** (needs [Python 3.10+](https://www.python.org/downloads/), no packages):

1. [⬇ Download the ZIP](https://github.com/mintguesss/NightMarket/archive/refs/heads/main.zip) and unzip it
2. Windows: double-click `start.bat`. macOS: double-click `start.command` (the first time, right-click → Open). Linux: `python3 launcher.pyw`
3. Your browser opens automatically (if not, go to <http://localhost:8765>)

![NightMarket demo](docs/demo-en.gif)

## Highlights

- **Free real-time Taiwan quotes and 5-level order book** straight from TWSE MIS, about every 5 seconds, no broker account
- **US pre-market and after-hours** quotes and charts from 04:00 to 20:00 ET, plus the overnight session with a free Alpaca key
- **Crypto, live 24/7**: Binance spot quotes, order book, volume rankings and heatmap, plus perpetual funding rates, open interest and long/short ratios; strategy alerts run around the clock
- **Real-time TAIEX, mini and micro futures (night session too)**: quotes straight from TAIFEX with the futures–index basis; strategy alerts keep running in the night session
- **Strategy backtests with push alerts**: build rules from 38 conditions, test them on years of history, get a Telegram/Discord push when they trigger
- **AI picks and AI paper accounts** that are backtested, stress-tested and validated out of sample, with the page saying plainly whether they beat the market
- **Macro dashboard and portfolio tracker**: rates, spreads and market sentiment on one page; your real holdings in any currency, totalled in TWD, with a rebalancing calculator
- **Works on phones**: mobile layout, installable PWA, and it even runs on an Android phone by itself

<details>
<summary><b>Full feature list</b></summary>

| | |
|---|---|
| **Charts** | 1D/5D intraday, 1m–4h, daily/weekly/monthly/quarterly/yearly · US overnight session (20:00–04:00 ET) with a free Alpaca key · price axis switchable to % change vs. previous close · live ticks only update the last bar · 5 overlays (MA, EMA, Bollinger, SAR, Envelope) · 16 indicator panes (Volume, MACD, KD, RSI, BIAS, W%R, CCI, DMI, OBV, ATR, ROC, MTM, PSY, TRIX, DMA, VR) with adjustable parameters · optional volatility range on daily/weekly/monthly charts: 50% and 90% bands for about the next month from past volatility (size, not direction; off by default) |
| **Drawing tools** | Trend line, ray, extended line, horizontal/vertical lines, parallel channel, rectangle, Fibonacci, measure, text — draggable, magnet snap, saved per symbol |
| **Strategies & backtesting** | Visual condition builder (crosses above/below, >, <, …) over 38 price, volume and indicator inputs (MA, RSI, MACD, KD, Bollinger %B/width, ADX/DMI, CCI, Williams %R, MFI, OBV, SAR, bias, gaps, streaks, distance from N-day high…) · 16 templates · stop loss, take profit, trailing stop, max holding days · equity curve vs. buy & hold, CAGR, max drawdown, Sharpe, win rate, profit factor, trade log · fees and taxes included, next-open fills (no look-ahead) |
| **Alerts & push** | Strategies are checked every minute during market hours (even with the page closed) · push to **Telegram**, **Discord** or **ntfy** · optional auto-trading in the paper account · TAIEX, mini and micro futures are checked in both the day (08:45–13:45) and night (15:00–05:00) sessions (alerts only, no paper trading) · simple price alerts too |
| **Screener** | Fundamental filters (price, change, volume, market cap, P/E, yield, P/B, sector) + technical conditions · turn results into a strategy in one click |
| **Heatmap** | Top 250 Taiwan / top 300 US stocks by market cap, grouped by sector · top 100 coins by 24h volume |
| **AI picks** | Scores a universe (top 150 Taiwan / top 100 US by market cap) on daily-bar factors — momentum, trend alignment, distance from the 52-week high, volume, volatility · 11 candidate strategies (incl. a Minervini Stage 2 trend template) × stop loss, holdings, hold-until rank and 4 market filters (none, 200-day MA, breadth, O'Neil follow-through day) — 352 configurations — are portfolio-backtested, then stress-tested (higher costs, year-by-year, parameter neighbors, trade count) to keep the one least likely to break; how far back to look and how often to re-select are chosen per market by cross-testing 18 selection methods out of sample (currently Taiwan: last 12 months + 3 years, re-selected monthly; US: last 6+12 months, quarterly), with split-half checks for robustness, with the page stating plainly whether it beats the equal-weight universe and the index · shows the market state (correction / rally day N / follow-through confirmed) and breadth, and tracks how each day's picks actually did 5 and 20 trading days later · research re-runs monthly or quarterly |
| **AI paper accounts (long-term + short-term)** | Same interface and fills as your paper account but fully separate, with no fixed rebalance — trades happen when conditions are met. The long-term book checks daily and sells only when a stock drops out of rank, no longer qualifies, or the market filter turns off, refilling empty slots from the top of the list; the short-term book buys on entry signals (Taiwan: 20-day breakout, relative-strength breakout held until the 50-day line breaks, tight-range breakout, pullback to the 20-day line in a leader; US: 2-day RSI dip in a leader, the same dip only while the market (SPY) is down over 5 days, sharp 5-day dip in an uptrend — "leaders" ranked by relative strength across the universe) and exits on its exit signal, stop loss (fixed % or ATR multiple) or max holding days, optionally parking idle cash in the index ETF (0050 / SPY). Entry rules are screened by an event study first (`tools/swing_events.py`: each signal simulated on its own, found on the first two years and checked on the last two; each market keeps only the rules with an edge in that market), then parameters are chosen by the same backtests, stress tests and walk-forward validation. Every trade is logged with its reason |
| **Macro** | Fed target and effective rates, 2- and 10-year Treasury yields, yield-curve spreads, high-yield spread, CPI and unemployment (FRED public data), plus our own market sentiment index (momentum, VIX, stocks-vs-bonds safe-haven demand, high-yield spread, each ranked against the past year; not the CNN Fear & Greed Index) |
| **Portfolio tracker** | Record your real holdings and cash in any currency, see total assets, today's and unrealized P&L in TWD, and set target weights to see how many shares to buy or sell to rebalance. Stored only in `holdings.json` on your machine; share links cannot see it |
| **Multi-chart** | 2×2, 3×2, 4×2 or 3×3 grid with every chart period · live updates only touch the last bar, so your zoom stays put · two-column layout on phones |
| **Crypto** | Binance spot USDT pairs (OKX as a fallback) · live 24/7 quotes, last-24h intraday chart, 10-level order book · gainers/losers/turnover among the top 300 pairs, heatmap of the top 100 (stablecoins and leveraged tokens excluded) · "Perps" tab with Binance USDT-margined funding rate, next funding time, open interest and its 7-day change, long/short account ratio · search by ticker or Chinese name · backtests include 0.1% fees per side, and strategy templates show their 3-year crypto results · holdings tracker accepts coins · no paper trading or AI picks for crypto |
| **Global stocks** | Search and watch stocks from Japan, Korea, Hong Kong, China, Europe, India, Australia and more alongside your Taiwan/US lists — charts, key data and Chinese names for 70+ majors |
| **Market data** | Global indices, futures, sector ETFs, FX, commodities, crypto · gainers/losers/volume movers · company profile, monthly revenue (TW), EPS, dividends, analyst targets (US), news, filings |
| **Options** | TAIEX options chain (incl. weeklies) and US options chain, paper trading |
| **Calendar** | Weekly view of earnings (pre/post-market), economic releases, dividends and market holidays |
| **Cost distribution** | Estimated holder cost distribution with profit ratio and concentration |
| **Paper trading** | Taiwan (lots/odd lots, fees, transaction tax), US (extended-hours limit orders), options · background matching of limit orders |
| **Everything else** | Taiwan / US / crypto mode switch, watchlist groups, notes, context menus, resizable panels, mobile layout, installable PWA, English / 繁體中文 UI |

</details>

| Strategy backtest | Market heatmap |
|---|---|
| ![Backtest](docs/screenshots/backtest-en.png) | ![Heatmap](docs/screenshots/heatmap-us-en.png) |

| AI picks & validation | Multi-chart |
|---|---|
| ![AI picks](docs/screenshots/ai-en.png) | ![Multi-chart](docs/screenshots/multi-en.png) |

| Mobile |
|---|
| <img src="docs/screenshots/mobile-en.jpg" width="260"> |

## Run from the command line

Requires Python 3.10+. Nothing to install.

```bash
git clone https://github.com/mintguesss/NightMarket.git
cd NightMarket
python server.py
```

Open <http://localhost:8765>. On Windows you can also double-click `start.bat` for a standalone app window, and on macOS `start.command`.

## Run it anywhere

| Where | How |
|---|---|
| Your computer | `python server.py` |
| Phone, anywhere (private) | Run it at home and use [Tailscale](https://tailscale.com): `tailscale serve --bg 8765`, then open `https://<machine>.<tailnet>.ts.net` on your phone (HTTPS, only your devices) |
| Phone on the same Wi-Fi | `python server.py --host 0.0.0.0 --password <secret>` |
| **Android phone, no computer** | Install Termux → `pkg install git python` → clone → `bash deploy/run-android.sh` → open `http://localhost:8765` in Chrome |
| Raspberry Pi / NAS | `deploy/nightmarket.service` (systemd) + Tailscale |
| Docker | `docker build -t nightmarket . && docker run -d -p 8765:8765 -e TWSTOCK_PASSWORD=<secret> -v nightmarket-data:/data nightmarket` |
| **Share a link with a friend** | `python server.py --share-port 8767 --share-url https://<machine>.<tailnet>.ts.net:10000`, then `tailscale funnel --bg --https=10000 http://127.0.0.1:8767`. Settings → *Share with a friend* gives a link with a secret key; they just open it (no Tailscale needed). Same features as you, and the paper accounts, alerts and settings are shared. Reset the link to revoke it |
| **Public demo site (for anyone)** | `python server.py --public-port 8768 --public-url https://<machine>.<tailnet>.ts.net`, then `tailscale funnel --bg 8768`. No key and no sign-up: visitors can chart, see AI picks and run backtests; paper trading, push alerts, strategy monitoring, the portfolio tracker and settings are blocked, and watchlists, drawings and strategies live in each visitor's browser. Rate limits: 300 requests per minute per IP, 6 backtests/screens per minute, 4 backtests run at once and the rest wait in a queue (up to 40 people, 60 seconds). Showing exchange real-time data to the public may need a licence from the exchange; check before you do. Funnel only offers ports 443, 8443 and 10000; if you run out, set `--public-port` to the same value as `--share-port` (e.g. both 8767) and the share URL doubles as the public site: visitors with the share key get the full shared app, everyone else gets the public demo. |
| Windows .exe | Download `NightMarket.exe` from [Releases](../../releases) (built by GitHub Actions), or build it yourself: `py -m pip install pyinstaller` then `build_exe.bat` |

**Usage analytics (share link and public demo only)**: with `--share-port` or `--public-port`, the server logs visitor usage to `analytics/` in the data folder: requests (path, status, latency, device type) and events sent by the page (views and symbols opened, buttons clicked, backtests, features blocked in the demo, page errors). Visitors are told apart by a random ID kept in their browser; IPs are stored only as a hash with a salt that changes daily, so they cannot be linked across days or reversed. Holdings, strategy contents and typed text (except search terms) are not recorded; Do Not Track / GPC turns it off; files are kept 180 days and never sent to third parties. The local app you run for yourself records nothing and talks to no analytics service. Report: `python tools/analytics_report.py --days 7` (`--out report.md` to save, `--csv events.csv` for Excel).

Open it on a phone and use **Add to Home Screen** to get an app icon (PWA). Add `?lang=en` or `?lang=zh` to the URL to force a language, and `#view=heatmap` (or `strategy`, `screener`, `multi`, `calendar`…) to open a page directly.

## Strategy research

The ★ templates were tuned with this app's own engine on 10 years of daily bars (18 Taiwan and 15 US AI/semiconductor stocks).
"Edge" is the signal's average return minus the average return of entering on *any* day in the same stocks, which removes most of the hindsight bias of a hand-picked list.

| Rule | 20-day win rate (any day) | 20-day edge | Last 4 months (sector sell-off) |
|---|---|---|---|
| TW dip: −3% day, −10% from 20-day high, 4% worse than 0050 | 64% (55%) | +4.3% | −9.9% |
| **… only while the market is in a correction** | **71%** (55%) | **+6.5%** | **−5.5%** |
| US dip (same rule vs SPY) | 54% (56%) | +0.4% | −9.1% |
| **US breakout: 250-day high on 1.5× volume, SOXX above its 50-day line** | **63%** (56%) | **+4.2%** | 2 trades, max drawdown −7.5% |

Every dip rule lost money during the recent sell-off, single signals are close to coin flips, and the stock lists are survivors. Treat the numbers as a starting point, run the backtest on your own list, and look at the signal-history table before trusting a rule.

## Strategy format

Strategies are plain JSON, so they are easy to share:

```json
{
  "name": "SMA golden cross",
  "mkt": "tw",
  "universe": ["2330", "2454"],
  "entry": { "mode": "all", "rules": [{ "a": {"k": "ma", "n": 20}, "op": "cross_up", "b": {"k": "ma", "n": 60} }] },
  "exit":  { "mode": "any", "rules": [{ "a": {"k": "ma", "n": 20}, "op": "cross_down", "b": {"k": "ma", "n": 60} }] },
  "stop_loss": 10, "take_profit": 0, "size_pct": 100
}
```

The engine lives in [`strategy.py`](strategy.py) (standard library only) and can be used on its own.

## Data sources

| Data | Source | Latency (measured) |
|---|---|---|
| Taiwan quotes & order book | TWSE MIS | ~5 s |
| Taiwan intraday bars | Yahoo Taiwan | real time |
| Taiwan fallback quotes | Yahoo Finance | ~20 min delay (only if MIS is unreachable; the UI says so) |
| TAIEX futures & options quotes | TAIFEX MIS | real time (day and night sessions) |
| TAIEX / mini / micro futures charts (front month) | Yahoo Taiwan | real time, night session included, auto roll; ~6 months daily, ~7 years weekly, ~12 years monthly |
| US quotes, charts, extended hours | Yahoo Finance | < 1 s during market hours |
| US options | Yahoo Finance | may be delayed |
| Other markets (JP, KR, HK, EU…) | Yahoo Finance | mostly 15–20 min delay |
| US overnight (8 pm–4 am ET) | [Alpaca](https://alpaca.markets) (Blue Ocean ATS) | optional — paste your own free API key in Settings → Overnight data |
| Company data, revenue, dividends, institutional flows | TWSE / TPEx open data, Yahoo Finance | daily |
| Earnings & economic calendar, US screener | Nasdaq | daily / live |
| Rates, spreads, inflation, jobs (Macro page) | [FRED](https://fred.stlouisfed.org) (St. Louis Fed) | daily or monthly, usually 1 trading day behind |
| News | Yahoo, cnyes | — |
| Chinese translation of English news (optional) | Google Translate web endpoint | — |

All market data belongs to its providers. This app fetches data on your own machine for personal use; it does not store or redistribute it. **Please don't host it as a public service**, keep request rates modest (TWSE MIS temporarily blocks IPs that poll too fast), and respect each provider's terms. Tested from a data-center IP: TWSE, TPEx and Yahoo work; Nasdaq timed out.

## Project layout

```
server.py            backend: data fetching, paper trading, strategy monitor, push
strategy.py          indicators, condition engine, backtester
web/                 frontend (index.html, app.js, pages.js, features.js, panels.js, …)
deploy/              Android (Termux) script, systemd unit
Dockerfile, build_exe.bat, launcher.pyw, start.bat, start.command
```

Charts use [TradingView Lightweight Charts](https://github.com/tradingview/lightweight-charts) (Apache-2.0).

## Disclaimer

For education and research only. Data may be inaccurate, incomplete or delayed. Nothing here is investment advice, and backtest results do not predict future returns.

## License

[MIT](LICENSE) — covers this project's code only, not the market data it retrieves.
