#!/usr/bin/env python3
"""Lightweight update checker for MarketScreener financial periods.

Workflow:
1) Probe latest Year/Quarter for each company + statement + frequency.
2) Compare with local latest data from outputs/processed/latest_manifest.json.
3) Optionally trigger scraper only when updates are detected.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import pandas as pd

import scrape_marketscreener as sm

TYPE_TO_KEY = {
    "INCOME STATEMENT": "income_statement",
    "BALANCE SHEET": "balance_sheet",
    "CASH FLOW": "cash_flow",
    "CASH FLOW STATEMENT": "cash_flow",
}

KEY_TO_TYPE = {
    "income_statement": "Income Statement",
    "balance_sheet": "Balance Sheet",
    "cash_flow": "Cash Flow",
}

YEAR_INLINE_RE = re.compile(r"\b((?:19|20)\d{2})\b")
QUARTER_INLINE_RE = re.compile(r"\b((?:19|20)\d{2})\s*Q([1-4])\b", re.IGNORECASE)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Check if online data has newer periods than local processed data")
    parser.add_argument("--config", default="config/companies.json", help="Path to companies JSON config")
    parser.add_argument("--manifest", default="outputs/processed/latest_manifest.json", help="Latest processed manifest")
    parser.add_argument("--report-dir", default="outputs/raw/update_checks", help="Folder for check reports")
    parser.add_argument("--log-file", default="outputs/logs/check_update.log", help="Log file path")
    parser.add_argument("--headless", action="store_true", help="Run Chrome in headless mode")
    parser.add_argument("--max-companies", type=int, default=0, help="Limit number of companies (0 means all)")
    parser.add_argument("--companies", default="", help="Optional comma-separated companies to check")
    parser.add_argument("--sleep-sec", type=float, default=1.2, help="Base sleep seconds")
    parser.add_argument("--jitter-sec", type=float, default=0.5, help="Random jitter seconds")
    parser.add_argument("--max-search-candidates", type=int, default=10, help="Max links scored per search page")
    parser.add_argument("--candidate-threshold", type=float, default=12.0, help="Minimum search score threshold")
    parser.add_argument("--probe-retries", type=int, default=2, help="Retries per statement+period probe")
    parser.add_argument("--max-tables-per-combo", type=int, default=1, help="Max tables parsed per probe")
    parser.add_argument("--trigger-scrape-if-update", action="store_true", help="Trigger scraper when updates are detected")
    parser.add_argument("--trigger-mode", choices=["incremental", "full"], default="incremental", help="Scrape mode when update detected")
    parser.add_argument("--scraper-output", default="outputs/raw/marketscreener_raw.jsonl", help="Scraper output JSONL")
    parser.add_argument("--scraper-summary", default="outputs/raw/marketscreener_run_summary.csv", help="Scraper summary CSV")
    parser.add_argument("--scraper-debug-dir", default="outputs/debug", help="Scraper debug folder")
    parser.add_argument("--scraper-max-retries", type=int, default=3, help="Scraper retry count")
    parser.add_argument("--scraper-min-row-threshold", type=int, default=30, help="Scraper row threshold")
    parser.add_argument("--scraper-resume", action="store_true", help="Run scraper with --resume")
    parser.add_argument(
        "--trigger-transform-export-if-update",
        action="store_true",
        help="After update scrape, run transform and export pipeline",
    )
    parser.add_argument(
        "--transform-mode",
        choices=["from_scrape_jsonl", "from_wide_excel"],
        default="from_scrape_jsonl",
        help="Transform mode when auto-running pipeline",
    )
    parser.add_argument(
        "--transform-input",
        default="outputs/raw/marketscreener_raw.jsonl",
        help="Transform input path when auto-running pipeline",
    )
    parser.add_argument("--transform-output-dir", default="outputs/processed", help="Transform output root")
    parser.add_argument("--export-output-dir", default="outputs/excel", help="Export output directory")
    parser.add_argument("--export-manifest", default="outputs/processed/latest_manifest.json", help="Manifest used by export")
    parser.add_argument("--export-company-info", default="", help="Optional company info xlsx/csv for export")
    parser.add_argument("--export-company-sheet", default="Company Info", help="Company sheet name for export")
    return parser


def setup_logging(log_file: Path) -> None:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
        handlers=[logging.FileHandler(log_file, encoding="utf-8"), logging.StreamHandler()],
    )


def iter_companies(companies: List[str], only_companies: str, max_companies: int) -> Iterable[str]:
    pool = companies
    if only_companies.strip():
        wanted = {x.strip() for x in only_companies.split(",") if x.strip()}
        pool = [x for x in companies if x in wanted]
    if max_companies > 0:
        pool = pool[:max_companies]
    return pool


def normalize_type_to_key(type_name: object) -> Optional[str]:
    txt = str(type_name or "").strip().upper()
    return TYPE_TO_KEY.get(txt)


def read_local_latest_periods(manifest_path: Path) -> Dict[Tuple[str, str, str], Tuple[int, int]]:
    out: Dict[Tuple[str, str, str], Tuple[int, int]] = {}
    if not manifest_path.exists():
        logging.warning("Manifest not found: %s", manifest_path)
        return out

    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    paths = payload.get("paths", {})

    annual_path = Path(paths.get("annual_long_csv", "")) if paths.get("annual_long_csv") else None
    quarterly_path = Path(paths.get("quarterly_long_csv", "")) if paths.get("quarterly_long_csv") else None

    if annual_path and annual_path.exists():
        annual = pd.read_csv(annual_path)
        if not annual.empty and {"Company", "Type", "Year"}.issubset(set(annual.columns)):
            annual["_type_key"] = annual["Type"].map(normalize_type_to_key)
            annual["_year_i"] = pd.to_numeric(annual["Year"], errors="coerce")
            annual = annual.dropna(subset=["_type_key", "_year_i"])

            grouped = annual.groupby(["Company", "_type_key"], as_index=False)["_year_i"].max()
            for _, row in grouped.iterrows():
                out[(str(row["Company"]), str(row["_type_key"]), "Annual")] = (int(row["_year_i"]), 0)

    if quarterly_path and quarterly_path.exists():
        quarterly = pd.read_csv(quarterly_path)
        if not quarterly.empty and {"Company", "Type", "Year", "Quarter"}.issubset(set(quarterly.columns)):
            quarterly["_type_key"] = quarterly["Type"].map(normalize_type_to_key)
            quarterly["_year_i"] = pd.to_numeric(quarterly["Year"], errors="coerce")
            quarterly["_q_i"] = (
                quarterly["Quarter"]
                .astype(str)
                .str.extract(r"Q([1-4])", expand=False)
                .astype(float)
            )
            quarterly = quarterly.dropna(subset=["_type_key", "_year_i", "_q_i"])
            quarterly["_period_key"] = quarterly["_year_i"] * 10 + quarterly["_q_i"]

            grouped = quarterly.groupby(["Company", "_type_key"], as_index=False)["_period_key"].max()
            for _, row in grouped.iterrows():
                period = int(row["_period_key"])
                year = period // 10
                quarter = period % 10
                out[(str(row["Company"]), str(row["_type_key"]), "Quarterly")] = (int(year), int(quarter))

    return out


def extract_periods_from_tables(tables: Sequence[pd.DataFrame], period_type: str) -> Optional[Tuple[int, int]]:
    years = set()
    quarters = set()

    for df in tables:
        cols = [str(c) for c in df.columns]
        for col in cols:
            for m in YEAR_INLINE_RE.finditer(col):
                years.add(int(m.group(1)))
            for m in QUARTER_INLINE_RE.finditer(col):
                quarters.add((int(m.group(1)), int(m.group(2))))

    if period_type == "Annual":
        if not years:
            return None
        return (max(years), 0)

    if period_type == "Quarterly":
        if quarters:
            return max(quarters)
        if years:
            return (max(years), 0)
        return None

    return None


def probe_latest_period(
    driver,
    page_url: str,
    period_type: str,
    container_id: str,
    sleep_sec: float,
    jitter_sec: float,
    retries: int,
    max_tables_per_combo: int,
) -> Tuple[Optional[Tuple[int, int]], int, int]:
    best_period: Optional[Tuple[int, int]] = None
    best_rows = 0
    used_attempt = 0

    for attempt in range(1, retries + 1):
        used_attempt = attempt
        period_ok, currency_ok, tables, row_count = sm.scrape_combo_once(
            driver=driver,
            page_url=page_url,
            period=period_type,
            container_id=container_id,
            sleep_sec=sleep_sec,
            jitter_sec=jitter_sec,
            max_tables_per_combo=max_tables_per_combo,
        )

        if not period_ok:
            continue
        if not currency_ok:
            # Keep trying; currency switch occasionally fails transiently.
            pass

        period = extract_periods_from_tables(tables, period_type)
        if period is not None:
            if best_period is None or period > best_period:
                best_period = period

        if row_count > best_rows:
            best_rows = row_count

        if best_period is not None and row_count > 0:
            break

    return best_period, best_rows, used_attempt


def fmt_period(period: Optional[Tuple[int, int]], period_type: str) -> str:
    if period is None:
        return ""
    year, quarter = period
    if period_type == "Annual":
        return str(year)
    if quarter > 0:
        return f"{year} Q{quarter}"
    return str(year)


def compare_periods(network: Optional[Tuple[int, int]], local: Optional[Tuple[int, int]]) -> Tuple[int, str]:
    if network is None:
        return 0, "network_unknown"
    if local is None:
        return 1, "no_local_record"
    if network > local:
        return 1, "network_newer"
    if network == local:
        return 0, "up_to_date"
    return 0, "local_newer_or_mismatch"


def write_reports(rows: List[Dict[str, object]], report_dir: Path) -> Tuple[Path, Path]:
    report_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_path = report_dir / f"update_check_{ts}.csv"
    json_path = report_dir / f"update_check_{ts}.json"

    pd.DataFrame(rows).to_csv(csv_path, index=False, encoding="utf-8-sig")
    json_path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")

    latest_csv = report_dir / "latest.csv"
    latest_json = report_dir / "latest.json"
    pd.DataFrame(rows).to_csv(latest_csv, index=False, encoding="utf-8-sig")
    latest_json.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")

    return csv_path, json_path


def trigger_scraper_if_needed(args: argparse.Namespace, affected_companies: List[str]) -> bool:
    if not args.trigger_scrape_if_update:
        return False
    if not affected_companies:
        logging.info("No updates detected, scraper not triggered")
        return False

    scraper_script = Path(__file__).with_name("scrape_marketscreener.py")
    cmd = [
        "python3",
        str(scraper_script),
        "--config",
        args.config,
        "--output",
        args.scraper_output,
        "--summary",
        args.scraper_summary,
        "--debug-dir",
        args.scraper_debug_dir,
        "--sleep-sec",
        str(args.sleep_sec),
        "--jitter-sec",
        str(args.jitter_sec),
        "--max-retries",
        str(args.scraper_max_retries),
        "--min-row-threshold",
        str(args.scraper_min_row_threshold),
    ]

    if args.headless:
        cmd.append("--headless")
    if args.scraper_resume:
        cmd.append("--resume")

    if args.trigger_mode == "incremental":
        cmd.extend(["--companies", ",".join(affected_companies)])

    logging.info("Trigger scraper mode=%s companies=%s", args.trigger_mode, len(affected_companies))
    subprocess.run(cmd, check=True)
    return True


def trigger_transform_export_if_needed(
    args: argparse.Namespace,
    updates_detected: bool,
    scraper_was_triggered: bool,
) -> None:
    if not args.trigger_transform_export_if_update:
        return
    if not updates_detected:
        logging.info("No updates detected, transform/export not triggered")
        return

    if not scraper_was_triggered and args.trigger_scrape_if_update:
        # scraper was requested but did not run (usually no updates); keep explicit guard.
        logging.info("Scraper did not run, transform/export skipped")
        return

    transform_script = Path(__file__).resolve().parents[1] / "02_transform" / "transform_financials.py"
    export_script = Path(__file__).resolve().parents[1] / "03_export" / "export_workbook.py"

    transform_cmd = [
        "python3",
        str(transform_script),
        "--mode",
        args.transform_mode,
        "--input",
        args.transform_input,
        "--output-dir",
        args.transform_output_dir,
    ]

    export_cmd = [
        "python3",
        str(export_script),
        "--manifest",
        args.export_manifest,
        "--output-dir",
        args.export_output_dir,
    ]
    if args.export_company_info:
        export_cmd.extend(["--company-info", args.export_company_info])
    if args.export_company_sheet:
        export_cmd.extend(["--company-sheet", args.export_company_sheet])

    logging.info("Trigger transform: %s", " ".join(transform_cmd))
    subprocess.run(transform_cmd, check=True)
    logging.info("Trigger export: %s", " ".join(export_cmd))
    subprocess.run(export_cmd, check=True)


def main() -> None:
    args = build_parser().parse_args()
    setup_logging(Path(args.log_file))

    config_path = Path(args.config)
    companies, search_keywords = sm.load_config(config_path)
    selected = list(iter_companies(companies, args.companies, args.max_companies))

    local_latest = read_local_latest_periods(Path(args.manifest))
    try:
        driver = sm.init_driver(args.headless)
    except Exception as exc:
        logging.error("Failed to initialize Chrome driver: %s", exc)
        logging.error("Check network access or pre-install ChromeDriver cache for webdriver-manager.")
        raise SystemExit(2)

    rows: List[Dict[str, object]] = []
    affected = set()

    try:
        for company in selected:
            stock_url = sm.open_company_from_search(
                driver=driver,
                company=company,
                search_keywords=search_keywords,
                sleep_sec=args.sleep_sec,
                jitter_sec=args.jitter_sec,
                max_candidates=args.max_search_candidates,
                min_score=args.candidate_threshold,
            )

            if not stock_url:
                rows.append(
                    {
                        "company": company,
                        "statement_type": "all",
                        "period_type": "all",
                        "network_latest": "",
                        "local_latest": "",
                        "update_needed": 0,
                        "reason": "stock_url_not_found",
                        "probe_rows": 0,
                        "attempts": 0,
                        "stock_url": "",
                    }
                )
                continue

            base = stock_url.rstrip("/")
            for _, (stmt_key, suffix, container_id) in sm.STATEMENT_PAGES.items():
                page_url = f"{base}/{suffix}/"
                for period_type in sm.PERIODS:
                    network_period, probe_rows, attempts = probe_latest_period(
                        driver=driver,
                        page_url=page_url,
                        period_type=period_type,
                        container_id=container_id,
                        sleep_sec=args.sleep_sec,
                        jitter_sec=args.jitter_sec,
                        retries=args.probe_retries,
                        max_tables_per_combo=args.max_tables_per_combo,
                    )

                    local_period = local_latest.get((company, stmt_key, period_type))
                    update_needed, reason = compare_periods(network_period, local_period)
                    if update_needed:
                        affected.add(company)

                    rows.append(
                        {
                            "company": company,
                            "statement_type": stmt_key,
                            "statement_type_name": KEY_TO_TYPE.get(stmt_key, stmt_key),
                            "period_type": period_type,
                            "network_latest": fmt_period(network_period, period_type),
                            "local_latest": fmt_period(local_period, period_type),
                            "update_needed": int(update_needed),
                            "reason": reason,
                            "probe_rows": probe_rows,
                            "attempts": attempts,
                            "stock_url": stock_url,
                        }
                    )
    finally:
        driver.quit()

    report_csv, report_json = write_reports(rows, Path(args.report_dir))
    affected_companies = sorted(affected)
    updates_detected = len(affected_companies) > 0

    logging.info("Check done rows=%s affected_companies=%s", len(rows), len(affected_companies))
    logging.info("Report CSV: %s", report_csv)
    logging.info("Report JSON: %s", report_json)
    if affected_companies:
        logging.info("Affected companies: %s", ",".join(affected_companies))

    latest_summary = {
        "checked_rows": len(rows),
        "affected_companies_count": len(affected_companies),
        "affected_companies": affected_companies,
        "report_csv": str(report_csv),
        "report_json": str(report_json),
        "checked_at": datetime.now().isoformat(),
    }
    summary_path = Path(args.report_dir) / "latest_summary.json"
    summary_path.write_text(json.dumps(latest_summary, ensure_ascii=False, indent=2), encoding="utf-8")
    logging.info("Summary: %s", summary_path)

    scraper_triggered = trigger_scraper_if_needed(args, affected_companies)
    trigger_transform_export_if_needed(args, updates_detected, scraper_triggered)


if __name__ == "__main__":
    main()
