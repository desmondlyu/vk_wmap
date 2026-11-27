# vkwmap (Python Wafer Map Viewer & CLI)

T5830 `.wmd` 晶圓圖解析、報表匯出、Site Datalog 串流索引與 PySide6 互動式晶圓圖工具（64-bit Python 重建版）。

## 功能特色

- **T5830 `.wmd` 解析器**：支援 `compat`（相容原版 grid 邊界規則）與 `full`（完整包含所有測試 die）雙模式切換，並提示被 `compat` 排除的 die 數量。
- **PySide6 晶圓圖介面**：
  - 滑鼠**左鍵拖曳框選放大**（支援四個方向、`Esc`／右鍵取消）、中心錨定 `+`/`-`、`Ctrl+滾輪` 縮放、`*` 還原全圖。
  - 放大後每顆測試 die 於格內顯示對應 Bin 號碼（支援右鍵切換 `Data Bin`、`Site`、`Dlog ptr`、`Keyword` 等類型及自訂顏色）。
  - 雙擊任一 die 立即抽取並開啟該 die 的 Site Datalog 檢視器（支援搜尋、複製與匯出）。
  - 支援 `Count` Bin 篩選高亮、`Wafers` 資料夾清單與 `Keyword in datalog` 全晶圓擷值上色。
- **高效能 Datalog 索引**：唯讀 `mmap` + shot 邊界索引，可快速處理大型分 site datalog 檔。
- **CLI 批次報表**：支援 `BinSummary.TXT`、`BinSummaryPerSite.TXT`、Excel `.CSV`、HTML map 及 HTML map w/Log。

## 安裝

```powershell
pip install -r requirements.txt
pip install -e .
```

需要 Python 3.11+，核心依賴為 `PySide6>=6.8` 與 `numpy>=1.26`。

## 使用方式

### 啟動 GUI

```powershell
python -m vkwmap
python -m vkwmap path\to\wafer.wmd
python -m vkwmap gui path\to\wafer.wmd --mode full
```

### CLI 批次報表與 Datalog

```powershell
# 產生 Bin Summary、Per-Site Summary、CSV 與 HTML 報表
python -m vkwmap report path\to\wafer.wmd --summary --per-site --csv --html --mode compat --out-dir out

# 建立 site datalog 索引或擷取指定座標 datalog
python -m vkwmap datalog path\to\wafer.wmd --index-all
python -m vkwmap datalog path\to\wafer.wmd --x 22 --y 24
```

## 測試

預設測試套件使用內建合成夾具，不依賴本機檔案路徑：

```powershell
python -m pytest -v
```

若本機備有真實 `.wmd` 與 golden 參考目錄，可透過環境變數選跑實機回歸驗證：

```powershell
$env:VKWMAP_REAL_WMD = "path\to\real.wmd"
$env:VKWMAP_GOLDEN_DIR = "path\to\golden_dir"
python -m pytest -v
```

## License

[MIT](LICENSE)
