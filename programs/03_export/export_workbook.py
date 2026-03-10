#!/usr/bin/env python3
"""Export processed financial datasets into a single Excel workbook."""

from __future__ import annotations

import argparse
import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Optional

import pandas as pd


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Export processed CSV files to Excel workbook")
    parser.add_argument("--manifest", default="outputs/processed/latest_manifest.json", help="Optional manifest file from transform stage")
    parser.add_argument("--annual-csv", default="", help="Annual long CSV path (optional if manifest or auto-discovery is used)")
    parser.add_argument("--quarterly-csv", default="", help="Quarterly long CSV path (optional if manifest or auto-discovery is used)")
    parser.add_argument("--combined-csv", default="", help="Combined long CSV path (optional if manifest or auto-discovery is used)")
    parser.add_argument("--metric-csv", default="", help="Metric dictionary CSV path (optional if manifest or auto-discovery is used)")
    parser.add_argument("--processed-root", default="outputs/processed", help="Processed root for auto-discovery")
    parser.add_argument("--company-info", default="", help="Optional company info CSV/XLSX path")
    parser.add_argument("--company-sheet", default="Company Info", help="Sheet name when company-info is xlsx")
    parser.add_argument("--output", default="", help="Output workbook path")
    parser.add_argument("--output-dir", default="outputs/excel", help="Output directory when --output is not provided")
    parser.add_argument("--log-file", default="outputs/logs/export.log", help="Log file path")
    return parser


def setup_logging(log_file: Path) -> None:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
        handlers=[logging.FileHandler(log_file, encoding="utf-8"), logging.StreamHandler()],
    )


def load_company_info(path: str, sheet_name: str) -> pd.DataFrame:
    if not path:
        return pd.DataFrame()
    p = Path(path)
    if not p.exists():
        logging.warning("company-info file not found: %s", p)
        return pd.DataFrame()
    if p.suffix.lower() in {".xlsx", ".xls"}:
        return pd.read_excel(p, sheet_name=sheet_name)
    return pd.read_csv(p)


def latest_file(pattern: str) -> Optional[Path]:
    files = [Path(p) for p in sorted(Path().glob(pattern))]
    if not files:
        return None
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return files[0]


def resolve_paths(args: argparse.Namespace) -> dict:
    manifest_path = Path(args.manifest) if args.manifest else None
    if manifest_path and manifest_path.exists():
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        p = payload.get("paths", {})
        annual = Path(args.annual_csv) if args.annual_csv else Path(p.get("annual_long_csv", ""))
        quarterly = Path(args.quarterly_csv) if args.quarterly_csv else Path(p.get("quarterly_long_csv", ""))
        combined = Path(args.combined_csv) if args.combined_csv else Path(p.get("combined_long_csv", ""))
        metric = Path(args.metric_csv) if args.metric_csv else Path(p.get("metric_dictionary_csv", ""))
        return {
            "annual": annual,
            "quarterly": quarterly,
            "combined": combined,
            "metric": metric,
            "source": f"manifest:{manifest_path}",
        }

    processed_root = Path(args.processed_root)

    annual = Path(args.annual_csv) if args.annual_csv else latest_file(str(processed_root / "annual" / "*" / "annual_long.csv"))
    quarterly = Path(args.quarterly_csv) if args.quarterly_csv else latest_file(str(processed_root / "quarterly" / "*" / "quarterly_long.csv"))
    combined = Path(args.combined_csv) if args.combined_csv else latest_file(str(processed_root / "combined" / "*" / "combined_long.csv"))
    metric = Path(args.metric_csv) if args.metric_csv else latest_file(str(processed_root / "combined" / "*" / "metric_dictionary.csv"))

    return {
        "annual": annual or Path(""),
        "quarterly": quarterly or Path(""),
        "combined": combined or Path(""),
        "metric": metric or Path(""),
        "source": "auto-discovery",
    }


def build_annual_wide(df_annual: pd.DataFrame) -> pd.DataFrame:
    if df_annual.empty:
        return df_annual
    id_cols = [
        c
        for c in ["Index", "Company", "Type", "Frequently", "Metric", "Metrics Index", "Currency Index", "Group Index"]
        if c in df_annual.columns
    ]
    wide = df_annual.pivot_table(index=id_cols, columns="Year", values="Value", aggfunc="first").reset_index()

    year_cols = [c for c in wide.columns if str(c).isdigit()]
    year_cols_sorted = sorted(year_cols, key=lambda x: int(str(x)))
    keep = id_cols + year_cols_sorted
    other = [c for c in wide.columns if c not in keep]
    return wide[keep + other]


def build_quarterly_wide(df_quarterly: pd.DataFrame) -> pd.DataFrame:
    if df_quarterly.empty:
        return df_quarterly
    id_cols = [
        c
        for c in ["Index", "Company", "Type", "Frequently", "Metric", "Metrics Index", "Currency Index", "Group Index"]
        if c in df_quarterly.columns
    ]
    wide_src = df_quarterly.copy()
    wide_src["period"] = wide_src["Year"].astype(str) + " " + wide_src["Quarter"].astype(str)
    wide = wide_src.pivot_table(index=id_cols, columns="period", values="Value", aggfunc="first").reset_index()

    period_cols = [c for c in wide.columns if isinstance(c, str) and "Q" in c]

    def period_sort_key(label: str) -> tuple:
        parts = str(label).split()
        if len(parts) != 2:
            return (9999, 9)
        year, q = parts
        q_num = int(q.replace("Q", "")) if q.startswith("Q") else 9
        return (int(year), q_num)

    period_cols_sorted = sorted(period_cols, key=period_sort_key)
    keep = id_cols + period_cols_sorted
    other = [c for c in wide.columns if c not in keep]
    return wide[keep + other]


def write_sheet(writer: pd.ExcelWriter, df: pd.DataFrame, name: str) -> None:
    if df.empty:
        pd.DataFrame({"note": ["empty sheet"]}).to_excel(writer, sheet_name=name, index=False)
    else:
        df.to_excel(writer, sheet_name=name, index=False)


def main() -> None:
    args = build_parser().parse_args()
    setup_logging(Path(args.log_file))

    resolved = resolve_paths(args)
    annual_path = resolved["annual"]
    quarterly_path = resolved["quarterly"]
    combined_path = resolved["combined"]
    metric_path = resolved["metric"]

    if args.output:
        output_path = Path(args.output)
    else:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_path = Path(args.output_dir) / f"top_tire_financials_optimized_{ts}.xlsx"

    output_path.parent.mkdir(parents=True, exist_ok=True)

    annual = pd.read_csv(annual_path) if annual_path and annual_path.exists() else pd.DataFrame()
    quarterly = pd.read_csv(quarterly_path) if quarterly_path and quarterly_path.exists() else pd.DataFrame()
    if combined_path and combined_path.exists():
        combined = pd.read_csv(combined_path)
    else:
        combined = pd.concat([annual, quarterly], ignore_index=True)

    metric = pd.read_csv(metric_path) if metric_path and metric_path.exists() else pd.DataFrame()
    company_info = load_company_info(args.company_info, args.company_sheet)

    annual_wide = build_annual_wide(annual)
    quarterly_wide = build_quarterly_wide(quarterly)

    summary = pd.DataFrame(
        {
            "dataset": ["annual_long", "quarterly_long", "combined_long", "annual_wide", "quarterly_wide"],
            "rows": [len(annual), len(quarterly), len(combined), len(annual_wide), len(quarterly_wide)],
            "columns": [
                len(annual.columns),
                len(quarterly.columns),
                len(combined.columns),
                len(annual_wide.columns),
                len(quarterly_wide.columns),
            ],
        }
    )

    with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
        write_sheet(writer, summary, "Summary")
        write_sheet(writer, company_info, "Company Info")
        write_sheet(writer, metric, "Metric")
        write_sheet(writer, annual_wide, "Annual")
        write_sheet(writer, quarterly_wide, "Quarterly")
        write_sheet(writer, annual, "Annual (2)")
        write_sheet(writer, quarterly, "Quarterly (2)")
        write_sheet(writer, combined, "追加")

    logging.info("Resolved source: %s", resolved["source"])
    logging.info("Annual csv: %s", annual_path)
    logging.info("Quarterly csv: %s", quarterly_path)
    logging.info("Combined csv: %s", combined_path)
    logging.info("Workbook exported: %s", output_path)


if __name__ == "__main__":
    main()
