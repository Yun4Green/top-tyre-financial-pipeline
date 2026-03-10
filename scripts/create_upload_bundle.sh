#!/usr/bin/env bash
set -euo pipefail

OUT_FILE="top_tire_financials_repo_bundle.zip"

zip -r "$OUT_FILE" \
  README.md requirements.txt .gitignore \
  config programs docs scripts \
  outputs/raw/.gitkeep outputs/processed/.gitkeep outputs/excel/.gitkeep outputs/debug/.gitkeep outputs/logs/.gitkeep \
  -x "*.DS_Store" "*/__pycache__/*" "outputs/logs/*.log" "outputs/processed/*.csv" "outputs/processed/*.json" "outputs/excel/*.xlsx" "outputs/raw/*.jsonl" "outputs/debug/*.xlsx"

echo "Created $OUT_FILE"
