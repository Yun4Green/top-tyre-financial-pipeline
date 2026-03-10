#!/usr/bin/env bash
set -euo pipefail

INPUT_XLSX="Top tire company financial info/Top tire company financial info 202511.xlsx"

python3 programs/02_transform/transform_financials.py \
  --mode from_wide_excel \
  --input "$INPUT_XLSX" \
  --annual-sheet "Annual" \
  --quarterly-sheet "Quarterly" \
  --output-dir outputs/processed

python3 programs/03_export/export_workbook.py \
  --manifest outputs/processed/latest_manifest.json \
  --company-info "$INPUT_XLSX" \
  --company-sheet "Company Info" \
  --output-dir outputs/excel
