<div align="center">

# VK_WMap — Python T5830 Wafer Map & EFA Studio

### *把 T5830 晶圓圖、Site Datalog 與 EFA 關鍵字分析接成一條順手的桌面與 CLI 流程。*

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-blue.svg)](pyproject.toml)
[![UI: PySide6](https://img.shields.io/badge/UI-PySide6-green.svg)](vkwmap/ui/main_window.py)
[![Dev Version: 1129_26](https://img.shields.io/badge/Dev%20Version-1129__26-informational.svg)](vkwmap/ui/about_dialog.py)

<br>

<table>
<tr><td align="left">

🗺️ &nbsp;手上拿到 T5830 `.wmd` 晶圓圖，想快速比對 `compat`／`full` 邊界與各顆 Die 的 Bin／Site 分布？<br>
🔍 &nbsp;需要從龐大的多 Site Datalog 中，批次追查 `FAIL *`、關鍵字命中行與對應測項標題？<br>
📊 &nbsp;想把 Bin 分布長條圖、Per-Site 熱力圖與單顆 Die 搜尋反黃高亮度視圖整在同一個工具內？

</td></tr>
</table>

### ✨ 這個 repo 把 T5830 晶圓圖檢視、Bin／Per-Site 視覺化報表與 Site Datalog EFA 整合成一套 64-bit Python 工具。

</div>

## 30 秒上手

這個 repo 提供 PySide6 桌面介面與 CLI 自動化入口：

| 入口 | 用途 | 產出／互動功能 |
| :-- | :-- | :-- |
| `python -m vkwmap` | 啟動 PySide6 桌面工作室 | 互動晶圓圖、Bin 長條圖、Per-Site 熱力圖、Keyword FA／EFA、Die Datalog 反黃搜尋 |
| `python -m vkwmap report` | CLI 批次報表匯出 | `BinSummary.TXT`、`BinSummaryPerSite.TXT`、`.CSV`、`.html` |
| `python -m vkwmap datalog` | CLI 建立與抽取 Site Datalog | 唯讀 `mmap` 索引、依 `(X, Y)` 抽取指定 Die Datalog |

### Windows PowerShell 快速啟動

```powershell
git clone https://github.com/desmondlyu/vk_wmap.git
Set-Location vk_wmap
pip install -r requirements.txt
pip install -e .
python -m vkwmap
```

開啟後可透過工具列 **Open**、選單 **File → Open** 或直接拖曳 `.wmd` 檔進入主視窗；上方工具列已整合縮放鍵（`*`、`+`、`-`），最上方選單列可直接點擊 **About Me** 查看版本與作者資訊。

## 這個專案解決什麼問題？

在 ATE 晶圓測試與失效分析（EFA）日常中，只看單純的文字彙總表往往不夠。工程師還需要同步確認：

- 原版 Grid 範圍（`compat`）與完整測試範圍（`full`）之間，是否排除了邊緣 Die？
- 特定 Cat／Bin 或特定測試 Site 的良率異常，在晶圓空間與熱力圖上如何聚集？
- 多顆問題 Die 的 Datalog 內，關鍵字串出現在哪一個測項區段（`############  *. *  ############`）？
- 開啟單顆 Die Datalog 後，能不能立即對單一關鍵字做不分大小寫搜尋、前後跳轉與反黃色標記？

本 repo 的目標，是將這些晶圓分析與 Datalog 追查動作整合成可即時操作、不改動原始 rawdata 的 64-bit Python 工具，取代容易受限於舊環境與跨檔案手動搜尋的工作方式。

## 它提供哪些功能與產出？

### 互動式晶圓圖與視覺化報表（PySide6 GUI）

- **T5830 `.wmd` 雙模式解析**：支援 `compat` 與 `full` 切換，即時計算並於頂部 KPI 儀表列顯示 `VISIBLE`、`PASS`、`FAIL`、`YIELD` 與 `COMPAT EXCL.` 排除數量。
- **半導體主題與無捲軸版面**：支援 **ATE 深色**／**無塵室亮色** 雙主題切換與客製化 SVG 圖示；縮放控制（`*` 還原全圖、`+` 放大、`-` 縮小）整合於主工具列，支援滑鼠左鍵拖曳框選放大（`Esc` 取消）與滾輪縮放。
- **多維度晶圓顯示與報表**：
  - 放大後格內顯示 Bin 編號，支援切換 `Data Bin`、`Site`、`Dlog ptr`、`Keyword` 等欄位模式與自訂 Bin 顏色。
  - **Bin Report**：以長條圖（Histogram）視覺化各 Bin 數量與佔比。
  - **Per Site**：以熱力圖（Heatmap）呈現在各 Site 上的 Bin 分布與總數彙總。

### Keyword FA、EFA by Cat/Site 與單顆 Die Datalog

- **高效能唯讀索引**：以唯讀 `mmap` 與 shot 邊界索引處理大型多 Site Datalog，背景掃描過程支援進度條與隨時 `Cancel` 中止。
- **Keyword FA 全晶圓掃描**：支援跨 Die 批次搜尋關鍵字並列出命中行清單，點擊清單項目即可開啟或聚焦對應 Die 的 Datalog 並精準跳行。
- **EFA by Cat/Site（右側資訊卡）**：針對指定 Cat／Bin 或 Site 篩選 Die，預設以 `FAIL *` 進行萬用字元搜尋，並自動向上追溯所屬測項標題（`############   *. *  ############`）一併彙整顯示。
- **單顆 Die Datalog 檢視器**：雙擊任一 Die 抽取 Datalog（預設包含完整 shot 檔頭並去除前綴），支援複製、另存文字檔、`Home`/`End`、`F3`/`F2` 搜尋，且搜尋單一關鍵字時會將**所有命中項與目前跳轉項以反黃色高亮顯示**（清空或更換字詞即自動清除）。

### CLI 批次報表與 Datalog 抽取

```powershell
# 產生 BinSummary、BinSummaryPerSite、Excel CSV 與 HTML 地圖
python -m vkwmap report path\to\wafer.wmd --summary --per-site --csv --html --mode compat --out-dir out

# 啟動 GUI 並指定模式開啟指定晶圓檔
python -m vkwmap gui path\to\wafer.wmd --mode full

# 建立 Site Datalog 索引或抽取指定座標 Datalog
python -m vkwmap datalog path\to\wafer.wmd --index-all
python -m vkwmap datalog path\to\wafer.wmd --x 22 --y 24
```

## 使用流程

### 1. 開啟晶圓圖

執行 `python -m vkwmap`（或直接帶入 `.wmd` 路徑），主視窗會自動掃描同目錄內的 Wafer 與對應 Site Datalog 檔案；也可用 **Wafers** 按鈕切換同資料夾內其他晶圓。

### 2. 檢視良率分布與圖表

- 觀察頂部 KPI 列與左側晶圓圖，必要時切換 `compat`／`full` 確認邊界 Die 數量。
- 點擊工具列 **Bin Report**（長條圖）、**Per Site**（熱力圖）、**Count**（特定 Bin 高亮）或 **CSV** 匯出整理後報表。

### 3. 進行 EFA 與 Datalog 追查

- 在右側 **EFA by Cat/Site** 卡片輸入或挑選 Cat／Bin／Site 與關鍵字（預設 `FAIL *`），一鍵列出所有問題 Die、命中行與對應測試標題。
- 點擊搜尋結果或直接雙擊晶圓上的任一 Die 開啟 Datalog 視窗，利用下方搜尋欄輸入單一關鍵字進行反黃高亮與 `F3`/`F2` 上下跳轉定位。

## 重要邊界

- **唯讀保護原始資料**：所有解析、`mmap` 索引與搜尋皆為唯讀存取，不會改寫原始 `.wmd` 或 Site Datalog rawdata。
- **`compat` 與 `full` 顯示範圍差異**：預設 `compat` 模式沿用原版 Grid 邊界規則；若需要查看邊界外的所有測試 Die，請切換為 `full` 模式。
- **格式支援範圍**：目前完整實作 T5830 `.wmd` 解析與報表流程；其餘預留格式（例如 `WM001.DAT`、`RM001.DAT`、`RB001.DAT`、`WAFERMAP.BIN`、`.xml`）目前為 stub，呼叫時會拋出 `NotImplementedError`。
- **Datalog 搜尋反黃效能防護**：單顆 Die Datalog 單字搜尋對所有命中項反黃設有上限保護（前 2,000 筆命中＋目前作用中命中項），避免超大 Datalog 檔造成介面凍結；大範圍掃描亦可在進度對話框隨時中止。

## 安裝

### 安裝前

需要：

- Python 3.11+（64-bit）
- `PySide6>=6.8`（列於 [requirements.txt](requirements.txt) 與 [pyproject.toml](pyproject.toml)）
- 測試用需 `pytest>=8.0`

### Windows PowerShell

```powershell
git clone https://github.com/desmondlyu/vk_wmap.git
Set-Location vk_wmap
pip install -r requirements.txt
pip install -e .
```

安裝完成後，可直接執行 `vkwmap`（或 `python -m vkwmap`）啟動 GUI。

### 驗證與測試

預設測試套件使用內建合成晶圓與合成 Datalog 夾具，不依賴本機外部路徑：

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
python -m pytest -v
```

若本機備有實機 `.wmd` 與 golden 參考目錄，可透過環境變數選跑實機回歸測試：

```powershell
$env:VKWMAP_REAL_WMD = "path\to\real.wmd"
$env:VKWMAP_GOLDEN_DIR = "path\to\golden_dir"
python -m pytest -v
```

## 相關檔案

- [PySide6 主視窗與工具列](vkwmap/ui/main_window.py)
- [晶圓圖互動檢視器](vkwmap/ui/wafer_view.py)
- [單顆 Die Datalog 檢視與反黃搜尋](vkwmap/ui/datalog_view.py)
- [Bin 長條圖與 Per-Site 熱力圖](vkwmap/ui/report_charts.py)
- [Keyword FA 與 EFA 結果視窗](vkwmap/ui/keyword_fa_dialogs.py)
- [About Me 對話框](vkwmap/ui/about_dialog.py)
- [T5830 `.wmd` 解析器](vkwmap/parsers/t5830_wmd.py)
- [Site Datalog 串流索引與 EFA 掃描](vkwmap/datalog/index.py)
- [CLI 命令列入口](vkwmap/cli.py)

## 常見問題

### 為什麼 `compat` 與 `full` 看到的 Die 數量不一樣？

`compat` 模式依循原版晶圓圖的 Grid 截斷邊界以維持與既有報表一致；若晶圓座標超出原版邊界，上方 KPI 欄的 `COMPAT EXCL.` 會提示排除數量，點擊該按鈕或從 `Mode` 選單即可切換至 `full` 查看全部 Die。

### GUI 的 Bin Report 與 Per Site 可以直接匯出圖表或切換模式嗎？

可以。點擊工具列 **Bin Report** 會開啟 Bin 分布長條圖，**Per Site** 會開啟 Per-Site 熱力圖；若需要大量匯出 `BinSummary.TXT`、`BinSummaryPerSite.TXT`、`.CSV` 或 `.html`，請搭配 `python -m vkwmap report` CLI 指令使用。

### Datalog 單一關鍵字搜尋反黃會區分大小寫嗎？

不會。在 Datalog 視窗下方搜尋欄輸入關鍵字按下 `Enter`／`F3`／`F2` 會進行不分大小寫比對，所有命中項以亮黃底標記、目前跳轉目標以鮮黃底反黃強調；清空搜尋欄或更換關鍵字即自動移除高亮。

### 需要準備真實晶圓檔案才能跑自動化測試嗎？

不需要。直接執行 `python -m pytest -v` 就會以內建合成資料跑完整測試；只有環境變數設定了 `VKWMAP_REAL_WMD` 與 `VKWMAP_GOLDEN_DIR` 時，才會額外執行實機對照驗證。

## 作者與授權

- **作者**：PP32 YPLu (Desmond)
- **Mail**：yplu@winbond.com
- **GitHub**：https://github.com/desmondlyu/
- **授權**：[MIT License](LICENSE)
