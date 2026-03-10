# 01 Scraper

Scrapes MarketScreener financial pages by company and writes raw rows into JSONL.

## Algorithm Improvements

1. Search candidate scoring (not first result click).
2. Retry per `(statement, period)` with backoff.
3. Resume mode to skip completed combinations.
4. Table prioritization to keep most relevant financial tables.

## Input

- `config/companies.json`

## Output

- `outputs/raw/marketscreener_raw.jsonl`
- `outputs/raw/marketscreener_run_summary.csv`
- `outputs/debug/debug_<company>_<statement>_<period>.xlsx`
- `outputs/logs/scraper.log`

## Run

```bash
python3 programs/01_scraper/scrape_marketscreener.py \
  --config config/companies.json \
  --output outputs/raw/marketscreener_raw.jsonl \
  --summary outputs/raw/marketscreener_run_summary.csv \
  --debug-dir outputs/debug \
  --headless
```

## Useful Options

- `--companies "Michelin,Bridgestone"` run selected companies only.
- `--max-companies 3` dry-run on first N companies.
- `--resume` continue from existing summary/output.
- `--max-retries 3` retry count per statement-period combo.
- `--min-row-threshold 30` acceptance threshold for successful combo.
- `--candidate-threshold 12` minimum search match score.

## Check Update (Lightweight Probe)

Probe latest Year/Quarter online and compare with local `latest_manifest.json`.

```bash
python3 programs/01_scraper/check_update.py \
  --manifest outputs/processed/latest_manifest.json \
  --headless
```

Outputs:

- `outputs/raw/update_checks/update_check_<timestamp>.csv`
- `outputs/raw/update_checks/update_check_<timestamp>.json`
- `outputs/raw/update_checks/latest_summary.json`

## Conditional Update Pipeline

If updates are detected, trigger incremental scrape and then transform/export:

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
