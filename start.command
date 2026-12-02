#!/bin/bash
# macOS：雙擊這個檔案啟動 NightMarket（會自動打開瀏覽器；關掉這個終端機視窗就結束）
# 第一次開啟如果被擋，請在檔案上按右鍵 →「打開」
cd "$(dirname "$0")" || exit 1
PY=""
for c in python3 python; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" 2>/dev/null; then PY="$c"; break; fi
done
if [ -z "$PY" ]; then
  echo "找不到 Python 3.10 以上。請先到 https://www.python.org/downloads/ 安裝，再雙擊一次。"
  read -r -p "按 Enter 關閉…" _
  exit 1
fi
echo "NightMarket 啟動中，瀏覽器會自動打開。關掉這個視窗就會結束。"
exec "$PY" launcher.pyw
