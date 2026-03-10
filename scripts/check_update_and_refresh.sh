#!/usr/bin/env bash
set -euo pipefail

COMPANY_INFO_XLSX="Top tire company financial info/Top tire company financial info 202511.xlsx"

python3 programs/01_scraper/check_update.py \
  --headless \
  --manifest outputs/processed/latest_manifest.json \
  --trigger-scrape-if-update \
  --trigger-mode incremental \
  --scraper-resume \
  --trigger-transform-export-if-update \
  --transform-mode from_scrape_jsonl \
  --transform-input outputs/raw/marketscreener_raw.jsonl \
  --transform-output-dir outputs/processed \
  --export-manifest outputs/processed/latest_manifest.json \
  --export-output-dir outputs/excel \
  --export-company-info "$COMPANY_INFO_XLSX" \
  --export-company-sheet "Company Info"
