# Top Tyre Financials - Optimized Repo (中英双语 / Bilingual)

## 中文说明

### 项目目标

将原先 notebook 逻辑重构为可交接、可维护、可批量运行的三段式流程：

1. `programs/01_scraper`：抓取 MarketScreener 原始财务表。
2. `programs/02_transform`：标准化清洗为长表。
3. `programs/03_export`：导出统一 Excel 工作簿。

### 目录结构

- `config/`：共享配置（公司清单）
- `programs/`：分阶段程序
- `outputs/raw/`：原始抓取结果
- `outputs/processed/annual/<timestamp>/`：年度记录（独立时间戳）
- `outputs/processed/quarterly/<timestamp>/`：季度记录（独立时间戳）
- `outputs/processed/combined/<timestamp>/`：合并结果与指标字典
- `outputs/processed/latest_manifest.json`：最近一次转换结果路径索引
- `outputs/excel/`：最终导出工作簿
- `outputs/debug/`：抓取调试表
- `outputs/logs/`：运行日志
- `docs/`：补充文档（含 GitHub 上传说明）
- `scripts/`：辅助脚本

### 安装

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 步骤1：抓取

```bash
python3 programs/01_scraper/scrape_marketscreener.py \
  --config config/companies.json \
  --output outputs/raw/marketscreener_raw.jsonl \
  --summary outputs/raw/marketscreener_run_summary.csv \
  --debug-dir outputs/debug \
  --headless
```

### 更新检测（先判断是否需要爬取）

```bash
python3 programs/01_scraper/check_update.py \
  --manifest outputs/processed/latest_manifest.json \
  --headless
```

若检测到更新再自动执行“增量爬取 + 清洗 + 导出”：

```bash
python3 programs/01_scraper/check_update.py \
  --headless \
  --trigger-scrape-if-update \
  --trigger-mode incremental \
  --scraper-resume \
  --trigger-transform-export-if-update \
  --transform-mode from_scrape_jsonl \
  --transform-input outputs/raw/marketscreener_raw.jsonl \
  --export-manifest outputs/processed/latest_manifest.json \
  --export-company-info "Top tire company financial info/Top tire company financial info 202511.xlsx"
```

### 步骤2：清洗（从现有宽表）

```bash
python3 programs/02_transform/transform_financials.py \
  --mode from_wide_excel \
  --input "Top tire company financial info/Top tire company financial info 202511.xlsx" \
  --annual-sheet "Annual" \
  --quarterly-sheet "Quarterly" \
  --output-dir outputs/processed
```

### 步骤3：导出

```bash
python3 programs/03_export/export_workbook.py \
  --manifest outputs/processed/latest_manifest.json \
  --output-dir outputs/excel
```

### 一键示例

```bash
bash scripts/run_from_existing_workbook.sh
```

或使用自动更新检测流程：

```bash
bash scripts/check_update_and_refresh.sh
```

### 上传 GitHub

见 `docs/upload_to_github.md`，或直接：

```bash
bash scripts/init_git_and_push.sh <github_repo_url>
```

### GitHub 每月定时运行

已配置工作流：`.github/workflows/monthly-update.yml`

- 调度：每月 15 日 `02:00 UTC`（北京时间 `10:00`）
- 流程：`check_update` 检测更新，有更新才触发爬取/清洗/导出
- 结果：有变更时自动提交并推送到 `main`

---

## English

### Goal

Refactor notebook logic into a maintainable 3-stage pipeline:

1. `programs/01_scraper`: scrape raw financial tables from MarketScreener.
2. `programs/02_transform`: normalize data into long format.
3. `programs/03_export`: export a standardized Excel workbook.

### Folder Layout

- `config/`: shared configs (company list)
- `programs/`: stage-based scripts
- `outputs/raw/`: raw scraped output
- `outputs/processed/annual/<timestamp>/`: annual records (timestamped)
- `outputs/processed/quarterly/<timestamp>/`: quarterly records (timestamped)
- `outputs/processed/combined/<timestamp>/`: combined dataset + metric dictionary
- `outputs/processed/latest_manifest.json`: pointer to latest transformed outputs
- `outputs/excel/`: exported workbook
- `outputs/debug/`: debug table exports
- `outputs/logs/`: logs
- `docs/`: docs (including GitHub upload)
- `scripts/`: helper scripts

### Install

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### Step 1: Scrape

```bash
python3 programs/01_scraper/scrape_marketscreener.py \
  --config config/companies.json \
  --output outputs/raw/marketscreener_raw.jsonl \
  --summary outputs/raw/marketscreener_run_summary.csv \
  --debug-dir outputs/debug \
  --headless
```

### Update Check (decide before scraping)

```bash
python3 programs/01_scraper/check_update.py \
  --manifest outputs/processed/latest_manifest.json \
  --headless
```

Run conditional pipeline only when updates are detected:

```bash
python3 programs/01_scraper/check_update.py \
  --headless \
  --trigger-scrape-if-update \
  --trigger-mode incremental \
  --scraper-resume \
  --trigger-transform-export-if-update \
  --transform-mode from_scrape_jsonl \
  --transform-input outputs/raw/marketscreener_raw.jsonl \
  --export-manifest outputs/processed/latest_manifest.json \
  --export-company-info "Top tire company financial info/Top tire company financial info 202511.xlsx"
```

### Step 2: Transform (from existing wide sheets)

```bash
python3 programs/02_transform/transform_financials.py \
  --mode from_wide_excel \
  --input "Top tire company financial info/Top tire company financial info 202511.xlsx" \
  --annual-sheet "Annual" \
  --quarterly-sheet "Quarterly" \
  --output-dir outputs/processed
```

### Step 3: Export

```bash
python3 programs/03_export/export_workbook.py \
  --manifest outputs/processed/latest_manifest.json \
  --output-dir outputs/excel
```

### One-command example

```bash
bash scripts/run_from_existing_workbook.sh
```

Or run automatic check-and-refresh:

```bash
bash scripts/check_update_and_refresh.sh
```

### GitHub upload

See `docs/upload_to_github.md`, or run:

```bash
bash scripts/init_git_and_push.sh <github_repo_url>
```

### Monthly GitHub Schedule

Workflow configured at `.github/workflows/monthly-update.yml`.

- Schedule: day 15 of every month at `02:00 UTC` (`10:00` Asia/Shanghai)
- Flow: run `check_update`; only scrape/transform/export when updates are detected
- Result: auto-commit and push to `main` when files changed
# top-tyre-financial-pipeline
