# 03 Export

Exports processed CSV files into one standardized workbook.

## Input Resolution Priority

1. Explicit CSV arguments (`--annual-csv`, `--quarterly-csv`, ...)
2. `--manifest` (default: `outputs/processed/latest_manifest.json`)
3. Auto-discovery of latest timestamp folders under `outputs/processed`

## Output

- `outputs/excel/top_tire_financials_optimized_<timestamp>.xlsx` (default)
- `outputs/logs/export.log`

## Generated Sheets

- `Summary`
- `Company Info` (optional)
- `Metric`
- `Annual` (wide)
- `Quarterly` (wide)
- `Annual (2)` (long)
- `Quarterly (2)` (long)
- `追加` (combined)

## Run

```bash
python3 programs/03_export/export_workbook.py \
  --manifest outputs/processed/latest_manifest.json \
  --output-dir outputs/excel
```

Optional company info injection:

```bash
python3 programs/03_export/export_workbook.py \
  --manifest outputs/processed/latest_manifest.json \
  --company-info "Top tire company financial info/Top tire company financial info 202511.xlsx" \
  --company-sheet "Company Info"
```
