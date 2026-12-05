<img src="web/icons/icon-192.png" width="96" alt="NightMarket logo">

# NightMarket 夜市 🌙

[![CI](https://github.com/mintguesss/NightMarket/actions/workflows/ci.yml/badge.svg)](https://github.com/mintguesss/NightMarket/actions/workflows/ci.yml) [![Release](https://img.shields.io/github/v/release/mintguesss/NightMarket)](https://github.com/mintguesss/NightMarket/releases) ![Python](https://img.shields.io/badge/python-3.10%2B-blue) ![Dependencies](https://img.shields.io/badge/dependencies-0-brightgreen) [![License: MIT](https://img.shields.io/badge/license-MIT-yellow)](LICENSE)

*白天看台股，晚上逛美股。*

**免費的台股／美股看盤軟體：交易所即時五檔、策略回測加推播、手機也能用。** 不用註冊、不用 API 金鑰、不用裝任何套件。

[English](README.en.md) · MIT 授權

## 下載就能用（免指令）

**Windows**：[⬇ 下載 NightMarket.exe](https://github.com/mintguesss/NightMarket/releases/latest/download/NightMarket.exe)，雙擊就會開一個獨立視窗，不用裝 Python。

> 執行檔沒有數位簽章，第一次開啟時 Windows 可能跳出「Windows 已保護您的電腦」，按「其他資訊 → 仍要執行」即可。

**macOS、Linux，或想用最新版的 Windows**（需要 [Python 3.10 以上](https://www.python.org/downloads/)，不用裝任何套件）：

1. [⬇ 下載 ZIP](https://github.com/mintguesss/NightMarket/archive/refs/heads/main.zip) 並解壓縮
2. Windows 雙擊 `start.bat`；macOS 雙擊 `start.command`（第一次要按右鍵 →「打開」）；Linux 執行 `python3 launcher.pyw`
3. 瀏覽器會自動打開（沒有的話，自己開 <http://localhost:8765>）

> 這是個人使用的專案，**不提供真實下單**，也不是投資建議。

![NightMarket 操作示範](docs/demo-zh.gif)

## 招牌功能

- **免費的台股即時報價與五檔**：直接接證交所 MIS，約 5 秒更新，不用券商帳號
- **台指期、小台、微台即時（含夜盤）**：報價直接接期交所，顯示正逆價差；策略在夜盤也會檢查、推播
- **美股盤前盤後**：04:00–20:00 都有報價與走勢，填 Alpaca 免費金鑰還能看夜盤
- **策略回測加推播**：用 38 種條件組策略、回測多年歷史；盤中每分鐘檢查，觸發就推到 Telegram／Discord
- **AI 選股與 AI 模擬倉**：先回測、壓力測試、滾動樣本外驗證才採用，頁面直接寫出有沒有贏大盤
- **總經與持股記帳**：利率、利差、市場情緒一頁看完；真實持股多幣別換算台幣，還能試算再平衡
- **手機能用**：手機版介面、可加入主畫面（PWA），Android 還能單獨執行

| AI 選股與驗證 | 多圖同框 |
|---|---|
| ![AI 選股](docs/screenshots/ai-zh.png) | ![多圖](docs/screenshots/multi-zh.png) |

| 策略回測 | 市場熱力圖 | 手機版 | 手機多圖 |
|---|---|---|---|
| ![回測](docs/screenshots/backtest-zh.png) | ![熱力圖](docs/screenshots/heatmap-zh.png) | <img src="docs/screenshots/mobile-zh.jpg" width="180"> | <img src="docs/screenshots/mobile-multi-zh.jpg" width="180"> |

<details>
<summary><b>完整功能清單</b></summary>

**台股、美股兩個模式**：左上角切換，自選清單、分組、搜尋、排行、期權、新聞、日曆、模擬倉帳戶都各自獨立。

- **看盤**：分時、5日、日／週／月／季／年 K、1～240 分 K；美股可顯示盤前（04:00–09:30）、盤後（16:00–20:00），填入 Alpaca 免費金鑰還能看夜盤（20:00–04:00）分時與分 K；美股時間軸以台北時間顯示；價格軸可切換成漲跌百分比（以昨收為 0%，跟報價漲跌幅一致）；即時報價只更新最後一根 K 棒，不會打亂縮放；日／週／月 K 可以打開「波動範圍」，依過去波動度畫出未來約一個月 50%、90% 的可能區間（只看波動大小、不預測方向，預設關閉）
- **技術指標**：主圖 MA、EMA、BOLL、SAR、包絡線；副圖 VOL、MACD、KD、RSI、BIAS、W%R、CCI、DMI、OBV、ATR、ROC、MTM、PSY、TRIX、DMA、VR（參數可調、最多兩個副圖）
- **畫線**：趨勢線、射線、延長線、水平線、水平射線、垂直線、平行通道、矩形、黃金分割、測量、文字（可拖曳、磁吸，每檔分開儲存）
- **自選股**：分組、排序、置頂、特別關注、備註、個股筆記、匯出 CSV、右鍵（手機長按）選單；刪除前會確認
- **報價**：台股五檔、三大法人（上市）、新聞
- **市場**：台股大盤／期貨／亞股與亞洲熱門股／匯率；美股指數／期貨／類股 ETF／債券／歐洲與全球股市／商品／加密貨幣
- **其他股市**：日、韓、港、陸、歐、印、澳等股市都能搜尋，加進台股或美股的自選清單；有 K 線、分時與個股數據，70 多檔大型股附中文名稱
- **排行**：漲幅、跌幅、成交量、成交值
- **期權**：台指選擇權（含週選）、美股選擇權 T 字報價，可模擬買進／平倉
- **資訊**：公司資料、關鍵數據（本益比、殖利率等）、台股月營收與重大訊息、每季 EPS、年度營收淨利、股利歷史、美股分析師目標價、個股新聞與市場快訊（美股英文新聞與公司簡介自動附中文翻譯）
- **日曆**：週檢視（本週焦點／業績／財經／權息／休市），左側月曆與國家篩選；台股除權息、休市日；美股財報（盤前／盤後）、配息、休市日；各國經濟數據（台北時間）
- **模擬倉**：起始資金台股 1,000 萬台幣、美股 3 萬美元（可在模擬倉頁重設）；台股（含手續費、證交稅、零股）、美股（含盤前盤後限價單）、期權；限價單背景自動撮合
- **價格提醒**：漲到／跌到／漲跌幅，跳出通知並發出提示音
- **策略與回測**：用 38 種價格、量能與指標條件（均線、RSI、MACD、KD、布林 %B／帶寬、ADX／DMI、CCI、威廉、MFI、OBV、SAR、乖離率、跳空、連漲連跌、距 N 日高點…）組合進場／出場規則，16 種範本，支援停損、停利、移動停損、最長持有天數；回測顯示權益曲線、買進持有比較、年化報酬、最大回撤、夏普值、勝率、獲利因子與交易紀錄（隔日開盤成交、含手續費與稅）
- **條件提醒與自動模擬下單**：啟用的策略在交易時段每分鐘檢查（網頁關掉也會繼續），觸發時推播到 **Telegram／Discord／ntfy**，也可以自動在模擬倉下單；股票池放台指期、小台、微台（輸入「微台」就能加入）時，日盤 08:45–13:45 與夜盤 15:00–05:00 都會檢查（期貨只推播、不模擬下單）
- **選股器**：價格、漲跌幅、成交量、市值、本益比、殖利率、淨值比、產業，加上技術條件；結果可一鍵轉成策略
- **市場熱力圖**：台股市值前 250、美股市值前 300，依產業分區
- **AI 選股**：用日 K 因子（動能、多頭排列、距一年高點、量能、波動度…）替股票池（台股市值前 150、美股前 100）打分數；11 種候選策略（含 Minervini 第二階段趨勢模板）× 停損、持股數、續抱名次、4 種大盤濾網（不看、200 日線、市場廣度、O'Neil 追蹤日底部確認）共 352 組設定做投資組合回測，再用壓力測試（成本加重、逐年表現、參數鄰近穩定、交易次數）挑出「最不容易壞」的，用哪段期間的表現來挑、多久重挑一次，台股與美股各自交叉測試 18 種做法後決定（目前台股看近 12 個月＋3 年、每月重選；美股看近 6＋12 個月、每季重選），並用「滾動樣本外測試」與前後半段比較檢查是否過度擬合，頁面直接顯示有沒有贏過等權重全買與大盤、目前大盤狀態（修正中／反彈第幾天／追蹤日確認）與市場廣度，並追蹤每天建議名單之後 5、20 個交易日的實際表現；研究依選法每月或每季自動重跑
- **AI 模擬倉（長線、短線兩個帳戶）**：跟自己的模擬倉同樣的介面與撮合規則，但完全分開；不固定調倉，符合條件就進出場。長線倉每天檢查，排名掉出名次、不再符合策略或大盤濾網轉空才賣，有空位就補進前幾名；短線倉出現進場訊號就買（台股：20 日新高突破、強勢股突破抱波段、盤整收斂後突破、強勢股回測月線；美股：強勢股超賣反彈、大盤回檔買強勢股（大盤近 5 天在跌時才買強勢股的超賣）、多頭急跌買進；「強勢股」用全股票池的相對強度排名篩選），出場訊號、停損（固定 % 或 ATR 倍數）或持有天數到了就賣，閒置資金可選擇停在大盤 ETF（0050／SPY）。進場規則先用事件研究篩選（`tools/swing_events.py`：每個訊號各自模擬、前兩年找後兩年驗證，每個市場只留在自己市場有優勢的），參數再經過回測、壓力測試與滾動樣本外驗證挑選。每筆交易附上理由
- **總經**：Fed 利率、美債 2 年與 10 年殖利率、殖利率曲線利差、高收益債利差、CPI 年增率、失業率（FRED 公開資料），加上自己算的市場情緒指數（股市動能、VIX、股票對公債的避險需求、高收益債利差，各自跟過去一年比的百分位平均；不是 CNN 恐懼貪婪指數）
- **持股記帳**：記錄真實持股與多幣別現金，換算成台幣總資產、今日損益與未實現損益；填目標占比就能算出再平衡要買賣幾股。資料只存在自己電腦的 `holdings.json`，分享連結看不到
- **多圖同框**：2×2／3×2／3×3，週期跟主圖一樣完整；只更新最後一根 K 棒，不會打亂縮放；手機版兩欄可捲動
- **介面語言**：繁體中文／English，可用網址 `?lang=en` 指定；`#view=heatmap` 等可直接開到指定頁面
- **右側面板**：最右邊的圖示選單切換行情、資訊（新聞／公告／營收／評級）、籌碼分布、模擬下單、筆記
- **籌碼分布**：依日 K 與換手率估算成本分布，顯示獲利比例、平均成本、90%／70% 成本集中度（估算值，非真實持股資料）
- **版面**：左右欄可拖曳調整寬度、收合；手機版為單欄操作（底部分頁列）

</details>

## 用指令啟動

需要 Python 3.10 以上（Windows 建議從 [python.org](https://www.python.org/) 安裝，會附 `py` 指令），不需要安裝任何套件。

```bash
git clone https://github.com/mintguesss/NightMarket.git
cd NightMarket
python server.py
```

然後打開 <http://localhost:8765>。Windows 也可以雙擊 `start.bat`，會用 Edge 開一個沒有網址列的視窗，關掉視窗就結束。

## 部署方式

| 方式 | 需要電腦一直開著？ | 怎麼做 |
|---|---|---|
| 本機使用 | 是 | `start.bat`、`start.command`（macOS）或 `python server.py` |
| 手機透過 Tailscale 連回家 | 是（或用樹莓派） | 電腦執行 `python server.py`，再執行 `tailscale serve --bg 8765`，手機開 `https://<電腦名稱>.<tailnet>.ts.net`。只有你的 Tailscale 裝置連得到，而且是 HTTPS，可以加入主畫面 |
| 同一個 Wi-Fi 的手機 | 是 | `python server.py --host 0.0.0.0 --password 你的密碼`，手機開畫面上顯示的網址 |
| **Android 手機單獨執行** | **否** | 安裝 Termux，`pkg install git python`、clone 這個 repo，執行 `bash deploy/run-android.sh`，用手機 Chrome 開 `http://localhost:8765` |
| 樹莓派／NAS 常駐 | 否（小主機一直開） | 參考 `deploy/nightmarket.service`（systemd 開機自動執行），搭配 Tailscale |
| Docker | 依主機而定 | `docker build -t nightmarket .`，`docker run -d -p 8765:8765 -e TWSTOCK_PASSWORD=密碼 -v nightmarket-data:/data nightmarket` |
| **給朋友一個網址** | 是 | `python server.py --share-port 8767 --share-url https://<電腦名稱>.<tailnet>.ts.net:10000`，再執行 `tailscale funnel --bg --https=10000 http://127.0.0.1:8767`。到「設定 → 分享給朋友」複製帶密鑰的網址傳給對方，對方直接點開就能用，不用裝 Tailscale。功能跟你一樣，模擬倉、提醒與設定是共用的；按「重設連結」就能讓舊網址失效 |
| **公開體驗站（給陌生人用）** | 是 | `python server.py --public-port 8768 --public-url https://<電腦名稱>.<tailnet>.ts.net`，再執行 `tailscale funnel --bg 8768`。不用密鑰、不用註冊，打開就能看盤、看 AI 選股、回測；模擬下單、推播、策略監控、持股記帳、設定都擋掉，自選、畫線、策略存在訪客自己的瀏覽器。每個 IP 每分鐘最多 300 次請求、回測和選股 6 次，全站同時算 4 個回測、其他人排隊（最多 40 人、等 60 秒）。把交易所即時報價公開給大眾看，可能需要交易所的資訊授權，請自行確認 |
| Windows 執行檔 | 是 | 到 [Releases](../../releases) 下載 `NightMarket.exe`（GitHub Actions 自動打包），或自己執行 `py -m pip install pyinstaller` 後跑 `build_exe.bat` |

**加入主畫面（PWA）**：用 `localhost` 或 HTTPS（例如 Tailscale serve）開啟時，手機瀏覽器選單的「加入主畫面」會變成一個 App 圖示，全螢幕開啟。iPhone 用 Safari 的「分享 → 加入主畫面」。

**密碼**：`--password`（或環境變數 `TWSTOCK_PASSWORD`）設定後，除了本機直接連線，其他連線都要輸入密碼（帳號隨意）。

**雲端主機**：實測從資料中心連線時，證交所、櫃買中心、Yahoo 都能正常取得資料，但 Nasdaq（美股財報與經濟日曆）會逾時。請只給自己使用、一定要設密碼，不要公開。

## 策略研究

★ 範本是用本程式的回測引擎、10 年日 K 調整的（18 檔台股、15 檔美股，都是 AI／半導體股）。
「多賺」= 訊號的平均報酬減掉「同一批股票任意一天進場」的平均報酬，用來扣掉挑股票時的後見之明。

| 規則 | 20 天勝率（任意一天） | 20 天多賺 | 最近 4 個月（類股崩跌） |
|---|---|---|---|
| 台股逢低：單日跌 3%、距 20 日高點跌 10%、比 0050 多跌 4% | 64%（55%） | +4.3% | −9.9% |
| **…且只在大盤修正時買** | **71%**（55%） | **+6.5%** | **−5.5%** |
| 美股逢低（同樣規則、比 SPY） | 54%（56%） | +0.4% | −9.1% |
| **美股強勢突破：創 250 日新高、量 1.5 倍、SOXX 在 50 日線上** | **63%**（56%） | **+4.2%** | 2 筆，最大回撤 −7.5% |

所有逢低規則在最近的崩跌期都是虧損；單一訊號仍接近擲銅板，股票清單也有存活者偏差。請用自己的股票池回測，並看「歷史訊號統計」表再決定要不要用。

## 資料來源與即時性

| 資料 | 來源 | 即時性（實測） |
|---|---|---|
| 台股報價、五檔 | 證交所 MIS | 約 5 秒更新一次 |
| 台股當日分 K | Yahoo 奇摩股市 | 即時 |
| 台股歷史 K 線 | Yahoo Finance | 當日部分約延遲 20 分鐘（已用即時資料補上） |
| 台股備援報價 | Yahoo Finance | 約延遲 20 分鐘，只在 MIS 連不上時使用，畫面會提示 |
| 台股排行 | Yahoo 奇摩股市 | — |
| 三大法人、除權息、休市日、股票清單 | 證交所、櫃買中心 OpenAPI | 每日 |
| 台指期、台指選擇權報價 | 期交所 MIS | 盤中即時（日盤、夜盤） |
| 台指期、小台、微台近月 K 線 | Yahoo 奇摩股市 | 即時，含夜盤、自動換月；日K約半年、週K約 7 年、月K約 12 年 |
| 美股報價、K 線、盤前盤後 | Yahoo Finance | 盤中延遲不到 1 秒 |
| 美股選擇權 | Yahoo Finance | 可能延遲 15 分鐘 |
| 其他股市（日韓港歐等） | Yahoo Finance | 多數延遲 15–20 分鐘 |
| 美股夜盤（美東 20:00–04:00） | [Alpaca](https://alpaca.markets)（Blue Ocean ATS） | 選用，在「設定 → 夜盤資料」填入自己的免費金鑰 |
| 新聞 | Yahoo 股市、鉅亨網 | — |
| 英文新聞中文翻譯（可選） | Google 翻譯網頁端點 | — |
| 台股公司資料、月營收、重大訊息、本益比 | 證交所、櫃買中心 OpenAPI | 每日 |
| EPS、年度財務、股利、美股公司資料與分析師 | Yahoo Finance | 每日 |
| 美股財報、經濟數據 | Nasdaq | 每日 |
| 利率、利差、通膨、就業（總經頁） | [FRED](https://fred.stlouisfed.org)（聖路易聯準銀行） | 每日或每月，通常落後 1 個交易日 |

所有資料的權利屬於各資料提供者。本專案只在使用者自己的電腦上即時取得資料，不儲存、不轉發。請遵守各網站的使用條款，**不要把它架成公開服務**，也不要調高請求頻率（證交所 MIS 請求太密會暫時封鎖 IP）。

## 限制

- 不支援真實下單
- 沒有券商分點資料（官方來源需要驗證碼）
- 美股沒有五檔（需付費 Level 2 行情）、沒有夜盤（20:00–04:00）報價
- 三大法人目前只支援上市股票
- 期權模擬只能買進建倉、賣出平倉，不做賣方，到期不會自動結算
- 自選、畫線、設定存在瀏覽器的 localStorage；模擬倉存在 `paper.json`，持股記帳存在 `holdings.json`

## 專案結構

```
server.py         後端：抓資料、模擬倉撮合、策略監控、推播（只用 Python 標準函式庫）
strategy.py       技術指標、條件引擎、回測
launcher.pyw      Windows 獨立視窗啟動器
start.bat         雙擊啟動（Windows）
start.command     雙擊啟動（macOS）
web/
  index.html      頁面
  style.css       樣式（含手機版）
  app.js          核心：看盤、自選、報價、下單、版面
  pages.js        市場、排行、期權、資訊、日曆、模擬倉
  indicators.js   技術指標
  draw.js         畫線工具
  features.js     策略、回測、選股、熱力圖、多圖、推播設定
  extras.js       總經、持股記帳
  i18n.js         英文介面
  panels.js       右側面板：資訊、籌碼分布、筆記
  mobile.js       手機版操作
  manifest.webmanifest, sw.js, icons/   加入主畫面（PWA）
deploy/           Android（Termux）啟動腳本、樹莓派 systemd 設定
tools/gen_icons.py  產生圖示（純 Python）
Dockerfile        容器版
build_exe.bat     打包 Windows 執行檔
```

圖表使用 [TradingView Lightweight Charts](https://github.com/tradingview/lightweight-charts)（Apache 2.0，從 unpkg CDN 載入）。

## 授權

程式碼以 [MIT 授權](LICENSE) 釋出。授權只涵蓋本專案的程式碼，不包含透過程式取得的市場資料；資料的權利仍屬於各資料提供者。

## 免責聲明

本專案僅供學習與研究，所有資訊不保證正確、完整或即時，不構成任何投資建議。使用者應自行承擔使用風險。
