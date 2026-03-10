# 02 Transform

Converts raw/wide datasets into normalized long tables and generates derived fields.

## Modes

1. `from_scrape_jsonl`
- Input: scraper JSONL.
- Output: annual/quarterly/combined long CSVs.

2. `from_wide_excel`
- Input: workbook with `Annual` and `Quarterly` sheets.
- Output: same normalized CSVs (equivalent to Power Query unpivot logic).

## Timestamped Output Layout

Each category is written to its own timestamp folder:

- `outputs/processed/annual/<annual_timestamp>/annual_long.csv`
- `outputs/processed/quarterly/<quarterly_timestamp>/quarterly_long.csv`
- `outputs/processed/combined/<combined_timestamp>/combined_long.csv`
- `outputs/processed/combined/<combined_timestamp>/metric_dictionary.csv`
- `outputs/processed/combined/<combined_timestamp>/manifest.json`
- `outputs/processed/latest_manifest.json` (latest pointer)

## Run

### from_wide_excel

```bash
python3 programs/02_transform/transform_financials.py \
  --mode from_wide_excel \
  --input "Top tire company financial info/Top tire company financial info 202511.xlsx" \
  --annual-sheet "Annual" \
  --quarterly-sheet "Quarterly" \
  --output-dir outputs/processed
```

### from_scrape_jsonl

```bash
python3 programs/02_transform/transform_financials.py \
  --mode from_scrape_jsonl \
  --input outputs/raw/marketscreener_raw.jsonl \
  --output-dir outputs/processed
```

### Optional fixed timestamps

```bash
python3 programs/02_transform/transform_financials.py \
  --mode from_wide_excel \
  --input <input.xlsx> \
  --annual-timestamp 20260309_110000_001 \
  --quarterly-timestamp 20260309_110000_999 \
  --combined-timestamp 20260309_110001_500
```
