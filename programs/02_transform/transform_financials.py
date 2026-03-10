#!/usr/bin/env python3
"""Transform financial data into normalized long tables.

Supports two modes:
- from_wide_excel: unpivot Annual and Quarterly sheets from an Excel workbook.
- from_scrape_jsonl: normalize raw JSONL rows from scraper output.

Output layout (timestamped and separated):
- outputs/processed/annual/<annual_timestamp>/annual_long.csv
- outputs/processed/quarterly/<quarterly_timestamp>/quarterly_long.csv
- outputs/processed/combined/<combined_timestamp>/combined_long.csv
"""

from __future__ import annotations

import argparse
import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

import pandas as pd

YEAR_RE = re.compile(r"^\d{4}$")
QUARTER_RE = re.compile(r"^(\d{4})\s*Q([1-4])$")


@dataclass
class TransformOutputs:
    output_root: Path
    annual_timestamp: str
    quarterly_timestamp: str
    combined_timestamp: str
    annual_path: Path
    quarterly_path: Path
    combined_path: Path
    metric_path: Path
    manifest_path: Path
    latest_manifest_path: Path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Transform financial data to normalized tables")
    parser.add_argument("--mode", choices=["from_wide_excel", "from_scrape_jsonl"], required=True)
    parser.add_argument("--input", required=True, help="Input file path")
    parser.add_argument("--output-dir", default="outputs/processed", help="Output root folder")
    parser.add_argument("--log-file", default="outputs/logs/transform.log", help="Log file path")
    parser.add_argument("--annual-sheet", default="Annual", help="Annual sheet name for from_wide_excel")
    parser.add_argument("--quarterly-sheet", default="Quarterly", help="Quarterly sheet name for from_wide_excel")
    parser.add_argument("--annual-timestamp", default="", help="Override annual output timestamp")
    parser.add_argument("--quarterly-timestamp", default="", help="Override quarterly output timestamp")
    parser.add_argument("--combined-timestamp", default="", help="Override combined output timestamp")
    return parser


def setup_logging(log_file: Path) -> None:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
        handlers=[logging.FileHandler(log_file, encoding="utf-8"), logging.StreamHandler()],
    )


def make_timestamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S_%f")


def ensure_output_paths(
    output_root: Path,
    annual_timestamp: str,
    quarterly_timestamp: str,
    combined_timestamp: str,
) -> TransformOutputs:
    output_root.mkdir(parents=True, exist_ok=True)
    used = set()

    def next_unique(candidate: str) -> str:
        ts = candidate or make_timestamp()
        while ts in used:
            ts = make_timestamp()
        used.add(ts)
        return ts

    annual_ts = next_unique(annual_timestamp)
    quarterly_ts = next_unique(quarterly_timestamp)
    combined_ts = next_unique(combined_timestamp)

    annual_dir = output_root / "annual" / annual_ts
    quarterly_dir = output_root / "quarterly" / quarterly_ts
    combined_dir = output_root / "combined" / combined_ts

    annual_dir.mkdir(parents=True, exist_ok=True)
    quarterly_dir.mkdir(parents=True, exist_ok=True)
    combined_dir.mkdir(parents=True, exist_ok=True)

    return TransformOutputs(
        output_root=output_root,
        annual_timestamp=annual_ts,
        quarterly_timestamp=quarterly_ts,
        combined_timestamp=combined_ts,
        annual_path=annual_dir / "annual_long.csv",
        quarterly_path=quarterly_dir / "quarterly_long.csv",
        combined_path=combined_dir / "combined_long.csv",
        metric_path=combined_dir / "metric_dictionary.csv",
        manifest_path=combined_dir / "manifest.json",
        latest_manifest_path=output_root / "latest_manifest.json",
    )


def clean_period_values(df: pd.DataFrame, period_cols: List[str]) -> pd.DataFrame:
    clean = df.copy()
    for col in period_cols:
        clean[col] = clean[col].replace(["", "-", None], 0)
        clean[col] = clean[col].fillna(0)
    return clean


def standardize_columns(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out.columns = [str(col).strip() for col in out.columns]
    return out


def detect_id_cols(df: pd.DataFrame) -> List[str]:
    preferred = [
        "Index",
        "Company",
        "Type",
        "Frequently",
        "Metric",
        "Metrics Index",
        "Currency Index",
        "Group Index",
    ]
    return [col for col in preferred if col in df.columns]


def unpivot_annual(df_annual: pd.DataFrame) -> pd.DataFrame:
    df_annual = standardize_columns(df_annual)
    period_cols = [col for col in df_annual.columns if YEAR_RE.match(str(col))]
    id_cols = detect_id_cols(df_annual)
    if not period_cols:
        raise ValueError("No annual year columns found (expected YYYY columns).")

    clean = clean_period_values(df_annual, period_cols)
    long = clean.melt(id_vars=id_cols, value_vars=period_cols, var_name="Year", value_name="Value")
    long["Year"] = long["Year"].astype(str)
    long["Quarter"] = pd.NA
    if "Frequently" not in long.columns:
        long["Frequently"] = "Annual"
    return long


def unpivot_quarterly(df_quarterly: pd.DataFrame) -> pd.DataFrame:
    df_quarterly = standardize_columns(df_quarterly)
    period_cols = [col for col in df_quarterly.columns if QUARTER_RE.match(str(col))]
    id_cols = detect_id_cols(df_quarterly)
    if not period_cols:
        raise ValueError("No quarterly period columns found (expected YYYY QN columns).")

    clean = clean_period_values(df_quarterly, period_cols)
    long = clean.melt(id_vars=id_cols, value_vars=period_cols, var_name="period", value_name="Value")
    parts = long["period"].str.extract(QUARTER_RE)
    long["Year"] = parts[0].astype("Int64")
    long["Quarter"] = "Q" + parts[1].astype(str)
    long = long.drop(columns=["period"])
    if "Frequently" not in long.columns:
        long["Frequently"] = "Quarterly"
    return long


def parse_sign_and_number(raw: object) -> Tuple[str, float]:
    if raw is None:
        return "", 0.0
    text = str(raw).strip()
    if not text:
        return "", 0.0

    sign = "".join(ch for ch in text if ch.isalpha())
    num_chars = []
    for ch in text:
        if ch.isdigit() or ch in {".", "-", ","}:
            num_chars.append(ch)
    num_txt = "".join(num_chars).replace(",", "")
    try:
        num = float(num_txt) if num_txt else 0.0
    except ValueError:
        num = 0.0
    return sign, num


def to_million(number: float, sign: str) -> float:
    sign_upper = sign.upper()
    if sign_upper == "B":
        return number * 1000
    if sign_upper == "K":
        return number / 1000
    return number


def enrich_combined(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    signs: List[str] = []
    numbers: List[float] = []
    values_m: List[float] = []

    for val in out.get("Value", pd.Series(dtype=object)).tolist():
        sign, number = parse_sign_and_number(val)
        signs.append(sign)
        numbers.append(number)
        values_m.append(to_million(number, sign))

    out["Sign"] = signs
    out["Number"] = numbers
    out["Value (USD in Millions)"] = values_m

    if "Group Index" in out.columns:
        group_index = pd.to_numeric(out["Group Index"], errors="coerce").fillna(0)
        out["Group"] = out["Metric"].where(group_index != 0, "")
    else:
        out["Group"] = ""

    ordered = [
        "Index",
        "Company",
        "Type",
        "Frequently",
        "Metric",
        "Metrics Index",
        "Currency Index",
        "Group Index",
        "Year",
        "Quarter",
        "Value",
        "Sign",
        "Number",
        "Value (USD in Millions)",
        "Group",
    ]
    final_cols = [c for c in ordered if c in out.columns] + [c for c in out.columns if c not in ordered]
    return out[final_cols]


def read_jsonl(path: Path) -> Iterable[Dict[str, object]]:
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            yield json.loads(line)


def period_from_key(key: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    key = str(key).strip()
    if YEAR_RE.match(key):
        return "Annual", key, None
    m = QUARTER_RE.match(key)
    if m:
        return "Quarterly", m.group(1), f"Q{m.group(2)}"
    return None, None, None


def normalize_company_type(raw_type: str) -> str:
    mapping = {
        "income_statement": "Income Statement",
        "balance_sheet": "Balance Sheet",
        "cash_flow": "Cash Flow",
    }
    return mapping.get(raw_type, raw_type)


def transform_from_scrape_jsonl(path: Path) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    rows: List[Dict[str, object]] = []

    for item in read_jsonl(path):
        row_data = item.get("row_data") or {}
        if not isinstance(row_data, dict):
            continue

        non_period_keys = []
        for key in row_data.keys():
            freq, _, _ = period_from_key(str(key))
            if freq is None:
                non_period_keys.append(str(key))

        metric_value = str(row_data.get(non_period_keys[0], "")).strip() if non_period_keys else ""
        if not metric_value:
            continue

        for key, val in row_data.items():
            freq, year, quarter = period_from_key(str(key))
            if freq is None:
                continue

            rows.append(
                {
                    "Index": None,
                    "Company": item.get("company", ""),
                    "Type": normalize_company_type(str(item.get("statement_type", ""))),
                    "Frequently": freq,
                    "Metric": metric_value,
                    "Metrics Index": None,
                    "Currency Index": 0,
                    "Group Index": 0,
                    "Year": year if freq == "Annual" else int(year),
                    "Quarter": quarter,
                    "Value": val,
                }
            )

    expected_cols = [
        "Index",
        "Company",
        "Type",
        "Frequently",
        "Metric",
        "Metrics Index",
        "Currency Index",
        "Group Index",
        "Year",
        "Quarter",
        "Value",
    ]

    all_long = pd.DataFrame(rows, columns=expected_cols)
    annual = all_long[all_long["Frequently"] == "Annual"].copy()
    quarterly = all_long[all_long["Frequently"] == "Quarterly"].copy()
    return annual, quarterly, all_long


def build_metric_dictionary(df: pd.DataFrame) -> pd.DataFrame:
    cols = [c for c in ["Type", "Metric", "Metrics Index", "Currency Index", "Group Index"] if c in df.columns]
    if not cols:
        return pd.DataFrame()
    metric = df[cols].drop_duplicates().sort_values(cols).reset_index(drop=True)
    return metric


def save_outputs(
    annual: pd.DataFrame,
    quarterly: pd.DataFrame,
    combined: pd.DataFrame,
    outputs: TransformOutputs,
) -> None:
    annual.to_csv(outputs.annual_path, index=False, encoding="utf-8-sig")
    quarterly.to_csv(outputs.quarterly_path, index=False, encoding="utf-8-sig")
    combined.to_csv(outputs.combined_path, index=False, encoding="utf-8-sig")

    metric = build_metric_dictionary(combined)
    metric.to_csv(outputs.metric_path, index=False, encoding="utf-8-sig")

    manifest = {
        "annual_timestamp": outputs.annual_timestamp,
        "quarterly_timestamp": outputs.quarterly_timestamp,
        "combined_timestamp": outputs.combined_timestamp,
        "annual_rows": int(len(annual)),
        "quarterly_rows": int(len(quarterly)),
        "combined_rows": int(len(combined)),
        "annual_columns": list(annual.columns),
        "quarterly_columns": list(quarterly.columns),
        "combined_columns": list(combined.columns),
        "paths": {
            "annual_long_csv": str(outputs.annual_path),
            "quarterly_long_csv": str(outputs.quarterly_path),
            "combined_long_csv": str(outputs.combined_path),
            "metric_dictionary_csv": str(outputs.metric_path),
        },
    }

    manifest_text = json.dumps(manifest, ensure_ascii=False, indent=2)
    outputs.manifest_path.write_text(manifest_text, encoding="utf-8")
    outputs.latest_manifest_path.write_text(manifest_text, encoding="utf-8")


def main() -> None:
    args = build_parser().parse_args()
    input_path = Path(args.input)
    output_root = Path(args.output_dir)
    log_file = Path(args.log_file)

    setup_logging(log_file)
    outputs = ensure_output_paths(
        output_root=output_root,
        annual_timestamp=args.annual_timestamp,
        quarterly_timestamp=args.quarterly_timestamp,
        combined_timestamp=args.combined_timestamp,
    )

    if args.mode == "from_wide_excel":
        logging.info("Transform mode=from_wide_excel input=%s", input_path)
        annual_sheet = pd.read_excel(input_path, sheet_name=args.annual_sheet)
        quarterly_sheet = pd.read_excel(input_path, sheet_name=args.quarterly_sheet)
        annual = unpivot_annual(annual_sheet)
        quarterly = unpivot_quarterly(quarterly_sheet)
        combined = pd.concat([annual, quarterly], ignore_index=True)
    else:
        logging.info("Transform mode=from_scrape_jsonl input=%s", input_path)
        annual, quarterly, combined = transform_from_scrape_jsonl(input_path)

    combined = enrich_combined(combined)
    save_outputs(annual, quarterly, combined, outputs)

    logging.info(
        "Done annual=%s quarterly=%s combined=%s",
        len(annual),
        len(quarterly),
        len(combined),
    )
    logging.info("Annual output: %s", outputs.annual_path)
    logging.info("Quarterly output: %s", outputs.quarterly_path)
    logging.info("Combined output: %s", outputs.combined_path)
    logging.info("Latest manifest: %s", outputs.latest_manifest_path)


if __name__ == "__main__":
    main()
