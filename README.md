<div align="center">

# VK_WMap — Python T5830 Wafer Map & EFA Studio

### *把 T5830 晶圓圖、Per-Site 熱力／測時分析與 Site Datalog EFA 接成一條順手的桌面流程。*

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Release: v1.1.0](https://img.shields.io/badge/Release-v1.1.0-blue.svg)](https://github.com/desmondlyu/vk_wmap/releases/latest)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-blue.svg)](pyproject.toml)
[![UI: PySide6](https://img.shields.io/badge/UI-PySide6-green.svg)](vkwmap/ui/main_window.py)
[![Dev Version: 1129_26](https://img.shields.io/badge/Dev%20Version-1129__26-informational.svg)](vkwmap/ui/about_dialog.py)

<br>

<table>
<tr><td align="left">

🗺️ &nbsp;手上拿到 T5830 `.wmd` 晶圓圖，想在桌面圖形介面直接比對 `compat`／`full` 邊界與各顆 Die 的 Bin／Site 分布？<br>
📊 &nbsp;想同一個視窗切換查看 Bin 分布長條圖、Per-Site 良率熱力圖與各 Shot 的 `Total Test Time`（耗時偏移）？<br>
🔍 &nbsp;需要從多 Site Datalog 追查 `FAIL *`、前後測項上下文、彙整全晶圓 **Repair Info**（`rblk_cam_used_no`、`RBLK` 與 `ReadBack_CAM` After/Before 比對），並從單行數值拉出全片參數分布圖？

</td></tr>
</table>

### ✨ 這個 repo 把 T5830 晶圓圖檢視、視覺化報表與 Datalog EFA／參數分析整合成一套 64-bit PySide6 桌面工具。

</div>

## 30 秒上手

這個工具以 **PySide6 桌面介面** 為主，支援直接下載免安裝 Windows 執行檔或由原始碼啟動：

| 啟動方式 | 適用對象 | 說明 |
| :-- | :-- | :-- |
| **Windows 免安裝版**（`VK_WMap.exe`） | 一般工程／分析人員（推薦） | 至 [GitHub Releases](https://github.com/desmondlyu/vk_wmap/releases/latest) 下載 `VK_WMap_v1.1.0_win64.zip` 解壓縮即可執行，啟動時會自動檢查更新 |
| **Python 原始碼啟動**（`python -m vkwmap`） | 本機已裝 Python / 開發環境 | 透過 `pip install -e .` 安裝後啟動桌面介面 |

### Windows PowerShell 原始碼啟動

```powershell
git clone https://github.com/desmondlyu/vk_wmap.git
Set-Location vk_wmap
pip install -r requirements.txt
pip install -e .
python -m vkwmap
```

開啟後可透過工具列 **Open**、選單 **File → Open** 或直接拖曳 `.wmd` 檔進入主視窗；上方工具列已整合縮放鍵（`*`、`+`、`-`），最上方選單列點開 **About Me** 就能查看版本、作者資訊或手動檢查更新。

## 這個專案解決什麼問題？

在 ATE 晶圓測試與失效分析（EFA）日常中，只看文字彙總表往往不夠。工程師在操作介面時還需要同步確認：

- 原版 Grid 範圍（`compat`）與完整測試範圍（`full`）之間，是否排除了邊緣 Die？
- 特定 Cat／Bin 或特定探針 Site 的良率異常與測試時間（`Total Test Time`）瓶頸，如何集中呈現？
- 多顆問題 Die 的 Datalog 內，各類失敗主要集中在哪些測項（`#### *. * ####`）？
- 開啟單顆 Die Datalog 後，能否快速過濾雜訊、以黃底標記搜尋關鍵字，並把關鍵量測欄位一鍵畫成整片 Wafer Heatmap？

本 repo 將上述晶圓檢視、圖表互動與 Datalog 追查整合在同一個 64-bit PySide6 桌面視窗，全程以唯讀方式存取 rawdata。

## 它提供哪些功能與產出？

### 互動式晶圓圖與視覺化報表（PySide6 GUI）

- **T5830 `.wmd` 雙模式解析**：支援 `compat` 與 `full` 切換，即時計算並在頂部 KPI 儀表列顯示 `VISIBLE`、`PASS`、`FAIL`、`YIELD` 與 `COMPAT EXCL.` 排除數量。
- **高對比半導體雙主題與無捲軸版面**：支援 **ATE 深色**／**無塵室亮色** 雙主題切換（含高對比核取／單選方塊與客製 SVG 圖示）；縮放控制（`*` 還原全圖、`+` 放大、`-` 縮小）整合於主工具列，支援滑鼠左鍵拖曳框選放大（`Esc` 取消）與滾輪縮放。
- **多欄位顯示、自訂色盤與統計圖表**：
  - 放大後格內顯示 Bin 編號，支援切換 `Data Bin`、`Site`、`Dlog ptr`、`Keyword` 等欄位模式，並透過 4×7 RGB 高對比 **Color Repaint** 色盤自訂各 Bin 顏色。
  - **Bin Report**：用長條圖（Histogram）呈現各 Bin 數量與佔比，支援 `Bin #`/`Count ↓` 排序、`Linear`/`Log` 尺度與 `Fail Only` 過濾。
  - **Per Site**：以互動熱力圖呈現 Site × Bin 分布（`All Bins` / `Fail Only`、`Count` / `Site %`），並支援切換至 **`Total Test Time`（Site × Shot 測試時間熱力圖）**，可比較 `Per-Shot` 或 `Global` 色階與 `Delta (+s)` 延遲差距，直接抓出拖慢整體測時的瓶頸 Site，亦可匯出 `.PNG`、`.TXT` 或複製表格。

### Keyword FA、EFA by Cat/Site 與單顆 Die Datalog 分析

- **高效能唯讀索引**：以唯讀 `mmap` 與 shot 邊界索引處理大型多 Site Datalog，背景掃描會顯示進度條，也能隨時按 `Cancel` 中止。
- **Repair Info 全晶圓修補資訊總覽（工具列 `Repair Info` 按鈕，原 `Keyword` 保留於選單 `Functions → Keyword in datalog`）**：
  - 從 Datalog 檔尾往上掃描每顆 Die 的最終結果，擷取最後一筆 `rblk_cam_used_no`（自動去掉 `0x` 與空白前導零，例如 `0x  2` 顯示為 `2`）、最後一個 `*RBLK_Repair_Analysis*` 的修補區塊（如 `RA_BLOCK106(0x35000)`），以及最後一個 `*ReadBack_CAM*` 內所有 `RA / X / Y / IO` 與 `CAM_No` 資訊（相容同測項編號下的巢狀子標題）。
  - 自動比對 `After` 與 `Before` 數值（略過十六進位多餘空白），兩邊一致時直接顯示 `RA / X / Y / IO`；若任一軸或 `CAM_No` 不相符，整列以紅底醒目標示，並標記 `⚠ Before≠After` 與 `A:... ≠ B:...`。
  - 結果視窗採獨立視窗設計（不鎖定主畫面），支援 **`By Entry`**（每組 `RA` 一列，11 欄獨立顯示 `RA/X/Y/IO`）與 **`By Die`**（每顆 Die 一列，9 欄彙總）切換、`All Dies` / `Repaired Only` / `⚠ Mismatch Only` 篩選、依內容自動撐寬欄寬搭配水平捲軸，以及 `.CSV`／`.TXT` 匯出；點一下任一列就會開啟該顆 Die 的 Datalog，並直接定位到最後一個 `*ReadBack_CAM*`（或 `*RBLK_Repair_Analysis*`）位置。
- **Keyword FA 全晶圓與單顆 Die 上下文精確搜尋**：支援依 `Site` / `Data Bin` 與前後測項（`↑ Prev Header` / `● Current Header` / `↓ Next Header`，含 `Between` 區間與 `Strict Adjacent (±1)` 模式）批次搜尋；設定與結果視窗皆為獨立視窗（不鎖定主畫面），點選清單項目即可精準跳到該行；亦可在 Datalog 右鍵選單一鍵帶入該行上下文搜尋。
- **EFA by Cat/Site（右側資訊卡）**：依指定 Cat／Bin 或 Site 篩選 Die，預設以 `FAIL *` 做萬用字元搜尋，自動往上追溯所屬測項標題（`############  *. *  ############`），並在視窗上方繪製 **Test Header 出現次數直方圖**（垂直 X 軸標籤，點長條即可過濾下方清單並匯出 PNG）。
- **Datalog 雜訊過濾、黃底搜尋與全片參數分析（Parametric Studio）**：
  - 雙擊任一 Die 開啟 Datalog 視窗後，上方提供 **Test Header 快速切換下拉選單**與三段檢視模式（**All** / **Clean** 隱藏 `*DUT Pass.` 與重複陣列行 / **Fail & Headers** 只看失敗與標題）。
  - 下方搜尋欄輸入單一關鍵字（`Enter` / `F3` / `F2`）會把**所有符合項目與目前定位到的那一行以黃底標記**。
  - 右鍵點擊任一數值行或點擊工具列 **Extract Param**，可自動鎖定測項標題與數值欄位（如 `FB=`、`I=` 等）掃描整片晶圓，於獨立視窗同時呈現 **Wafer 連續色階 Heatmap**（支援 P1–P99 與 LSL/USL 超標紅框、雙擊 Die 開啟 Datalog）、**分布直方圖**與 **Per-Site 偏移圖**，並支援 `Push to Wafer Map`、`.CSV` 與 `.PNG` 匯出。

### 版本檢查與一鍵更新

- **GitHub Releases 自動更新**：桌面版啟動後會在背景自動檢查 [Releases Latest](https://github.com/desmondlyu/vk_wmap/releases/latest)（不打擾操作，亦可由 **About Me → Check for Updates** 手動觸發），支援 SHA-256 驗證、跳過特定版本，並一鍵下載替代、自動重啟新版程式且保留原有 `VK_WMap.INI` 設定。

## 使用流程

### 1. 啟動並開啟晶圓圖

啟動 `VK_WMap.exe`（或 `python -m vkwmap`），透過 **Open** 或拖曳載入 `.wmd` 檔，程式會自動掃描同目錄內的 Wafer 與對應 Site Datalog 檔案；也可用 **Wafers** 按鈕切換同資料夾內其他晶圓。

### 2. 檢視良率分布、Per-Site 與測時瓶頸

- 觀察頂部 KPI 列與左側晶圓圖，必要時切換 `compat`／`full` 確認邊界 Die 數量。
- 點擊工具列 **Bin Report**（Bin 長條圖）、**Per Site**（切換 `All Bins` / `Fail Only` / `Total Test Time` 熱力圖）、**Count**（標示特定 Bin）或 **CSV** 匯出整理後報表。

### 3. 進行 Repair Info、EFA 與 Datalog 追查

- 點擊工具列 **Repair Info** 掃描全晶圓修補紀錄，切換 **By Entry**／**By Die** 與 **Mismatch Only** 快速檢查 `rblk_cam_used_no`、`RBLK` 與 `ReadBack_CAM` 是否有 `Before ≠ After` 異常，點擊任一列直接開啟對應 Datalog。
- 在右側 **EFA by Cat/Site** 卡片挑選 Cat／Bin／Site 與關鍵字（預設 `FAIL *`），由上方 Test Header 直方圖快速看出主要失效測項，並點擊清單直接跳到對應 Datalog 行。
- 使用工具列 **Keyword FA** 搭配 `Prev / Current / Next Header` 精確鎖定重複出現的測項區段，或雙擊晶圓上任一 Die 開啟 Datalog，切換 **Clean**／**Fail & Headers** 濾除雜訊、以關鍵字黃底標記定位問題行，或對關鍵數值行點選 **Extract Parameter from This Line...** 拉出全片 Wafer 參數熱圖。

## 重要邊界

- **唯讀保護原始資料**：所有解析、`mmap` 索引與搜尋皆為唯讀存取，不會改寫原始 `.wmd` 或 Site Datalog rawdata。
- **`compat` 與 `full` 顯示範圍差異**：預設 `compat` 模式沿用原版 Grid 邊界規則；若需要查看邊界外的所有測試 Die，請切換為 `full` 模式。
- **格式支援範圍**：目前完整實作 T5830 `.wmd` 解析與桌面分析流程；其餘預留格式（例如 `WM001.DAT`、`RM001.DAT`、`RB001.DAT`、`WAFERMAP.BIN`、`.xml`）目前為 stub，呼叫時會拋出 `NotImplementedError`。
- **Datalog 搜尋標記效能防護**：單顆 Die Datalog 單字搜尋僅標記前 2,000 筆符合項目與目前定位行，避免超大 Datalog 檔造成介面凍結；大範圍掃描亦可在進度對話框隨時中止。

## 開發環境與測試（選用）

### 環境需求

- Python 3.11+（64-bit）
- `PySide6>=6.8`（列於 [requirements.txt](requirements.txt) 與 [pyproject.toml](pyproject.toml)）
- 測試用需 `pytest>=8.0`

### 執行自動化測試

預設測試套件使用內建合成晶圓與合成 Datalog 測試樣本，不依賴外部路徑：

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
- [單顆 Die Datalog 檢視、雜訊過濾與關鍵字標記](vkwmap/ui/datalog_view.py)
- [全片參數擷取與 Wafer Heatmap 視窗](vkwmap/ui/param_analysis_dialog.py)
- [Bin 長條圖與 Per-Site／Total Test Time 熱力圖](vkwmap/ui/report_charts.py)
- [Keyword FA 與 EFA 測項標題直方圖視窗](vkwmap/ui/keyword_fa_dialogs.py)
- [全晶圓 Repair Info 總覽視窗](vkwmap/ui/repair_info_dialog.py)
- [高對比深／淺色主題樣式](vkwmap/ui/qt_theme.py)
- [GitHub Releases 自動更新模組](vkwmap/updater.py)
- [About Me 對話框](vkwmap/ui/about_dialog.py)
- [T5830 `.wmd` 解析器](vkwmap/parsers/t5830_wmd.py)
- [Site Datalog 串流索引、EFA 與 Total Test Time 掃描](vkwmap/datalog/index.py)
- [Repair Info 解析引擎（RBLK / ReadBack_CAM）](vkwmap/datalog/repair.py)

## 常見問題

### 為什麼 `compat` 與 `full` 看到的 Die 數量不一樣？

`compat` 模式依循原版晶圓圖的 Grid 截斷邊界以維持與既有報表一致；若晶圓座標超出原版邊界，上方 KPI 欄的 `COMPAT EXCL.` 會提示排除數量，點擊該按鈕或從 `Mode` 選單即可切換至 `full` 查看全部 Die。

### GUI 的 Bin Report 與 Per Site 可以直接匯出圖表或切換模式嗎？

可以。點擊工具列 **Bin Report** 可切換 Bin 排序與 Linear／Log 尺度；**Per Site** 可切換 `All Bins`、`Fail Only` 與 `Total Test Time` 熱力圖模式，兩者視窗底部皆內建 **Save .PNG**、**Copy Table** 與 **Save .TXT** 一鍵匯出。

### Datalog 單一關鍵字搜尋反黃會區分大小寫嗎？

不會。在 Datalog 視窗下方搜尋欄輸入關鍵字按下 `Enter`／`F3`／`F2` 時，會不分大小寫比對；所有符合項目以亮黃底標記、目前定位的那一行以鮮黃底強調；清空搜尋欄或更換關鍵字就會自動取消標記。

### 需要準備真實晶圓檔案才能跑自動化測試嗎？

不需要。直接執行 `python -m pytest -v` 就會以內建合成資料跑完整測試；只有環境變數設定了 `VKWMAP_REAL_WMD` 與 `VKWMAP_GOLDEN_DIR` 時，才會額外執行實機對照驗證。

## 作者與授權

- **作者**：PP32 YPLu (Desmond)
- **Mail**：yplu@winbond.com
- **GitHub**：https://github.com/desmondlyu/
- **授權**：[MIT License](LICENSE)
