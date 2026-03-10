#!/usr/bin/env python3
"""Scrape tyre company financial tables from MarketScreener.

Algorithm improvements over the notebook version:
1) Search candidate scoring instead of first-hit click.
2) Retry each (statement, period) combination with backoff.
3) Resume mode based on existing summary.
4) Table prioritization to reduce noisy tables.
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import random
import re
import time
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import quote

import pandas as pd
from selenium import webdriver
from selenium.common.exceptions import TimeoutException
from selenium.webdriver.chrome.service import Service as ChromeService
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from webdriver_manager.chrome import ChromeDriverManager

SEARCH_BASE = "https://www.marketscreener.com/search/?q="

STATEMENT_PAGES = {
    "Income Statement": ("income_statement", "finances-income-statement", "financial-table-type-d1"),
    "Balance Sheet": ("balance_sheet", "finances-balance-sheet", "financial-table-type-d2"),
    "Cash flow": ("cash_flow", "finances-cash-flow-statement", "financial-table-type-d3"),
}
PERIODS = ["Annual", "Quarterly"]
TARGET_CURRENCY = "USD"
STOPWORDS = {"TIRE", "TIRES", "TYRE", "TYRES", "GROUP", "INDUSTRIES", "INDUSTRY", "RUBBER", "THE"}


class ScrapeError(RuntimeError):
    pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="MarketScreener financial table scraper")
    parser.add_argument("--config", default="config/companies.json", help="Path to companies JSON config")
    parser.add_argument("--output", default="outputs/raw/marketscreener_raw.jsonl", help="Output JSONL path")
    parser.add_argument("--summary", default="outputs/raw/marketscreener_run_summary.csv", help="Run summary CSV path")
    parser.add_argument("--debug-dir", default="outputs/debug", help="Folder for debug xlsx exports")
    parser.add_argument("--log-file", default="outputs/logs/scraper.log", help="Log file path")
    parser.add_argument("--headless", action="store_true", help="Run Chrome in headless mode")
    parser.add_argument("--max-companies", type=int, default=0, help="Limit number of companies (0 means all)")
    parser.add_argument("--companies", default="", help="Optional comma-separated companies to run")
    parser.add_argument("--sleep-sec", type=float, default=1.5, help="Base sleep seconds after key page actions")
    parser.add_argument("--jitter-sec", type=float, default=0.8, help="Random jitter seconds to reduce blocking")
    parser.add_argument("--max-retries", type=int, default=3, help="Retry times per statement+period combination")
    parser.add_argument("--min-row-threshold", type=int, default=30, help="Minimal row count to accept a combo")
    parser.add_argument("--max-search-candidates", type=int, default=12, help="Max links used for scoring from search page")
    parser.add_argument("--candidate-threshold", type=float, default=12.0, help="Min score to accept a search candidate")
    parser.add_argument("--max-tables-per-combo", type=int, default=3, help="Keep top N tables per combo by priority")
    parser.add_argument("--resume", action="store_true", help="Resume from existing summary/output files")
    return parser


def setup_logging(log_file: Path) -> None:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
        handlers=[logging.FileHandler(log_file, encoding="utf-8"), logging.StreamHandler()],
    )


def load_config(path: Path) -> Tuple[List[str], Dict[str, str]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    companies = payload.get("companies", [])
    search_keywords = payload.get("search_keywords", {})
    if not companies:
        raise ScrapeError(f"No companies found in config: {path}")
    return companies, search_keywords


def init_driver(headless: bool) -> webdriver.Chrome:
    options = webdriver.ChromeOptions()
    if headless:
        options.add_argument("--headless=new")
    options.add_argument("--start-maximized")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")

    driver = webdriver.Chrome(service=ChromeService(ChromeDriverManager().install()), options=options)
    driver.implicitly_wait(5)
    return driver


def wait_with_jitter(base: float, jitter: float) -> None:
    time.sleep(max(0.1, base + random.uniform(0, max(0.0, jitter))))


def handle_cookies_banner(driver: webdriver.Chrome) -> None:
    labels = ["Accept all", "I accept", "I agree", "Agree", "Got it"]
    for label in labels:
        try:
            elem = WebDriverWait(driver, 2).until(
                EC.element_to_be_clickable((By.XPATH, f"//button[contains(., '{label}')]"))
            )
            driver.execute_script("arguments[0].click();", elem)
            logging.debug("Cookies banner closed: %s", label)
            return
        except TimeoutException:
            continue


def normalize_for_match(text: str) -> str:
    text = re.sub(r"[^A-Za-z0-9 ]+", " ", (text or "").upper())
    text = re.sub(r"\s+", " ", text).strip()
    return text


def tokenize_company(text: str) -> List[str]:
    tokens = [tok for tok in normalize_for_match(text).split() if len(tok) >= 2 and tok not in STOPWORDS]
    return tokens


def build_keyword_candidates(company: str, search_keywords: Dict[str, str]) -> List[str]:
    candidates: List[str] = []

    manual = (search_keywords.get(company) or "").strip()
    if manual:
        candidates.append(manual)

    candidates.append(company)

    no_paren = re.sub(r"\([^)]*\)", "", company).strip()
    if no_paren:
        candidates.append(no_paren)

    no_symbols = re.sub(r"[^A-Za-z0-9 ]+", " ", company)
    no_symbols = re.sub(r"\s+", " ", no_symbols).strip()
    if no_symbols:
        candidates.append(no_symbols)

    dedup: List[str] = []
    seen = set()
    for item in candidates:
        key = item.lower()
        if key and key not in seen:
            seen.add(key)
            dedup.append(item)
    return dedup


def extract_search_candidates(driver: webdriver.Chrome, max_candidates: int) -> List[Dict[str, str]]:
    links = driver.find_elements(By.XPATH, "//a[contains(@href, '/quote/stock/') and @href]")
    candidates: List[Dict[str, str]] = []
    seen_href = set()

    for elem in links:
        href = (elem.get_attribute("href") or "").strip()
        if not href or href in seen_href:
            continue
        seen_href.add(href)

        text = (elem.text or "").strip()
        title = (elem.get_attribute("title") or "").strip()
        candidates.append({"href": href, "text": text, "title": title})
        if len(candidates) >= max_candidates:
            break

    return candidates


def score_candidate(company: str, candidate: Dict[str, str]) -> float:
    company_norm = normalize_for_match(company)
    company_tokens = set(tokenize_company(company))

    haystack = normalize_for_match(" ".join([candidate.get("title", ""), candidate.get("text", "")]))
    href = normalize_for_match(candidate.get("href", ""))
    hay_tokens = set(haystack.split())

    score = 0.0

    if company_norm and company_norm in haystack:
        score += 40.0

    overlap = len(company_tokens & hay_tokens)
    score += overlap * 12.0

    if company_tokens:
        partial = sum(1 for tok in company_tokens if tok in href)
        score += partial * 3.0

    if candidate.get("text"):
        score += 2.0
    if candidate.get("title"):
        score += 2.0

    if "/QUOTE/STOCK/" in href:
        score += 5.0

    return score


def select_best_candidate(company: str, candidates: Sequence[Dict[str, str]]) -> Tuple[Optional[Dict[str, str]], List[Tuple[float, Dict[str, str]]]]:
    if not candidates:
        return None, []

    scored: List[Tuple[float, Dict[str, str]]] = []
    for item in candidates:
        score = score_candidate(company, item)
        scored.append((score, item))

    scored.sort(key=lambda x: x[0], reverse=True)
    best = scored[0][1] if scored else None
    return best, scored[:3]


def open_company_from_search(
    driver: webdriver.Chrome,
    company: str,
    search_keywords: Dict[str, str],
    sleep_sec: float,
    jitter_sec: float,
    max_candidates: int,
    min_score: float,
) -> Optional[str]:
    keywords = build_keyword_candidates(company, search_keywords)

    for keyword in keywords:
        search_url = f"{SEARCH_BASE}{quote(keyword)}"
        logging.info("Search company=%s keyword=%s url=%s", company, keyword, search_url)

        driver.get(search_url)
        wait_with_jitter(sleep_sec, jitter_sec)
        handle_cookies_banner(driver)

        candidates = extract_search_candidates(driver, max_candidates)
        best, top3 = select_best_candidate(company, candidates)

        for rank, (score, item) in enumerate(top3, start=1):
            logging.info(
                "Search rank=%s company=%s score=%.1f text=%s href=%s",
                rank,
                company,
                score,
                (item.get("text") or "")[:80],
                item.get("href") or "",
            )

        if not best:
            continue

        best_score = score_candidate(company, best)
        if best_score < min_score:
            logging.warning(
                "Search candidate score too low company=%s keyword=%s score=%.1f threshold=%.1f",
                company,
                keyword,
                best_score,
                min_score,
            )
            continue

        href = (best.get("href") or "").split("?")[0].rstrip("/")
        try:
            driver.get(href)
            wait_with_jitter(sleep_sec, jitter_sec)
            current = driver.current_url.split("?")[0].rstrip("/")
            if "/quote/stock/" in current:
                return current
        except Exception:
            continue

    logging.error("No stock page found from search company=%s", company)
    return None


def get_selected_currency(driver: webdriver.Chrome) -> Optional[str]:
    try:
        elem = driver.find_element(By.CSS_SELECTOR, "span.js-selectedCurrency")
        txt = (elem.text or "").strip()
        return txt or None
    except Exception:
        return None


def click_period(driver: webdriver.Chrome, period_text: str) -> bool:
    xpath = f"//*[contains(@class,'js-financial-periodChange') and normalize-space()='{period_text}']"
    for _ in range(2):
        try:
            elem = WebDriverWait(driver, 8).until(EC.element_to_be_clickable((By.XPATH, xpath)))
            driver.execute_script("arguments[0].click();", elem)
            return True
        except TimeoutException:
            continue
    logging.warning("Period switch failed period=%s", period_text)
    return False


def click_currency(driver: webdriver.Chrome, currency: str = TARGET_CURRENCY) -> bool:
    current = get_selected_currency(driver)
    if current and current.upper() == currency.upper():
        return True

    try:
        dropdown = WebDriverWait(driver, 3).until(
            EC.presence_of_element_located(
                (By.XPATH, "//span[contains(@class,'js_dropdown') and @data-dropdown='#currencyChoiceDropdown']")
            )
        )
        driver.execute_script("arguments[0].click();", dropdown)
        time.sleep(0.5)
    except TimeoutException:
        pass

    xpath = (
        "//div[@id='currencyChoiceDropdown']"
        f"//div[contains(@class,'js-currencyChange') and @data-currency='{currency}']"
    )
    try:
        elem = WebDriverWait(driver, 6).until(EC.presence_of_element_located((By.XPATH, xpath)))
        driver.execute_script("arguments[0].click();", elem)
        time.sleep(1.0)
    except TimeoutException:
        logging.warning("Currency switch failed currency=%s", currency)
        return False

    after = get_selected_currency(driver)
    return bool(after and after.upper() == currency.upper())


def clean_colname(name: object) -> str:
    if name is None:
        return ""
    txt = str(name)
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt


def table_priority(df: pd.DataFrame) -> float:
    rows, cols = df.shape
    area = rows * cols
    cols_str = [str(col) for col in df.columns]
    year_like = sum(1 for c in cols_str if re.search(r"\b\d{4}\b", c) or re.search(r"\bQ[1-4]\b", c))
    filled_ratio = 0.0
    if rows > 0 and cols > 0:
        filled_ratio = float(df.notna().sum().sum()) / float(rows * cols)
    return float(area) + 80.0 * year_like + 30.0 * filled_ratio


def prioritize_tables(tables: List[pd.DataFrame], max_keep: int) -> List[pd.DataFrame]:
    valid = [df for df in tables if df.shape[0] >= 2 and df.shape[1] >= 2]
    valid.sort(key=table_priority, reverse=True)
    return valid[: max(1, max_keep)]


def scrape_tables_from_container(driver: webdriver.Chrome, container_id: str, max_keep: int) -> List[pd.DataFrame]:
    html = ""
    try:
        container = WebDriverWait(driver, 10).until(EC.presence_of_element_located((By.ID, container_id)))
        html = container.get_attribute("outerHTML")
    except TimeoutException:
        logging.warning("Container not found id=%s, fallback to #financial-data", container_id)
        try:
            fallback = driver.find_element(By.ID, "financial-data")
            html = fallback.get_attribute("outerHTML")
        except Exception:
            return []

    try:
        tables = pd.read_html(html)
    except ValueError:
        return []

    normalized: List[pd.DataFrame] = []
    for df in tables:
        df = df.copy()
        df.columns = [clean_colname(col) for col in df.columns]
        normalized.append(df)

    return prioritize_tables(normalized, max_keep)


def safe_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text.strip())


def dump_debug_tables(
    debug_dir: Path,
    company: str,
    statement_type: str,
    period_type: str,
    tables: List[pd.DataFrame],
) -> None:
    debug_dir.mkdir(parents=True, exist_ok=True)
    out = debug_dir / f"debug_{safe_name(company)}_{statement_type}_{period_type}.xlsx"
    with pd.ExcelWriter(out, engine="openpyxl") as writer:
        for idx, table in enumerate(tables):
            table.to_excel(writer, sheet_name=f"t{idx}"[:31], index=False)


def iter_companies(companies: List[str], only_companies: str, max_companies: int) -> Iterable[str]:
    pool = companies
    if only_companies.strip():
        wanted = {item.strip() for item in only_companies.split(",") if item.strip()}
        pool = [item for item in companies if item in wanted]
    if max_companies > 0:
        pool = pool[:max_companies]
    return pool


def load_existing_summary(path: Path) -> List[Dict[str, object]]:
    if not path.exists():
        return []
    rows: List[Dict[str, object]] = []
    with path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            rows.append(row)
    return rows


def build_done_pairs(rows: List[Dict[str, object]]) -> set:
    done = set()
    for row in rows:
        company = str(row.get("company", "")).strip()
        st = str(row.get("statement_type", "")).strip()
        period = str(row.get("period_type", "")).strip()
        if not company or not st or not period:
            continue
        try:
            row_count = int(float(str(row.get("rows", "0") or 0)))
        except ValueError:
            row_count = 0
        if row_count > 0:
            done.add((company, st, period))
    return done


def scrape_combo_once(
    driver: webdriver.Chrome,
    page_url: str,
    period: str,
    container_id: str,
    sleep_sec: float,
    jitter_sec: float,
    max_tables_per_combo: int,
) -> Tuple[bool, bool, List[pd.DataFrame], int]:
    driver.get(page_url)
    wait_with_jitter(sleep_sec, jitter_sec)
    handle_cookies_banner(driver)

    period_ok = click_period(driver, period)
    currency_ok = click_currency(driver, TARGET_CURRENCY)
    wait_with_jitter(0.5, jitter_sec)

    tables = scrape_tables_from_container(driver, container_id, max_tables_per_combo)
    rows = sum(len(df) for df in tables)
    return period_ok, currency_ok, tables, rows


def scrape_combo_with_retry(
    driver: webdriver.Chrome,
    page_url: str,
    period: str,
    container_id: str,
    sleep_sec: float,
    jitter_sec: float,
    max_retries: int,
    min_row_threshold: int,
    max_tables_per_combo: int,
) -> Tuple[bool, bool, List[pd.DataFrame], int, int]:
    best = (False, False, [], 0, 1)

    for attempt in range(1, max_retries + 1):
        period_ok, currency_ok, tables, row_count = scrape_combo_once(
            driver,
            page_url,
            period,
            container_id,
            sleep_sec,
            jitter_sec,
            max_tables_per_combo,
        )

        if row_count > best[3]:
            best = (period_ok, currency_ok, tables, row_count, attempt)

        good_enough = period_ok and currency_ok and row_count >= min_row_threshold
        if good_enough:
            return period_ok, currency_ok, tables, row_count, attempt

        if attempt < max_retries:
            wait_with_jitter(sleep_sec * attempt, jitter_sec)

    return best


def scrape_company(
    driver: webdriver.Chrome,
    company: str,
    stock_url: str,
    output_handle,
    summary_rows: List[Dict[str, object]],
    done_pairs: set,
    sleep_sec: float,
    jitter_sec: float,
    max_retries: int,
    min_row_threshold: int,
    max_tables_per_combo: int,
    debug_dir: Path,
) -> None:
    base = stock_url.rstrip("/")

    for tab_name, (stmt_key, suffix, container_id) in STATEMENT_PAGES.items():
        page_url = f"{base}/{suffix}/"
        for period in PERIODS:
            key = (company, stmt_key, period)
            if key in done_pairs:
                logging.info("Resume skip company=%s statement=%s period=%s", company, stmt_key, period)
                continue

            period_ok, currency_ok, tables, row_count, used_attempt = scrape_combo_with_retry(
                driver=driver,
                page_url=page_url,
                period=period,
                container_id=container_id,
                sleep_sec=sleep_sec,
                jitter_sec=jitter_sec,
                max_retries=max_retries,
                min_row_threshold=min_row_threshold,
                max_tables_per_combo=max_tables_per_combo,
            )

            if tables:
                dump_debug_tables(debug_dir, company, stmt_key, period, tables)

            for table_index, table in enumerate(tables):
                records = table.to_dict("records")
                for row_index, row_data in enumerate(records):
                    payload = {
                        "company": company,
                        "statement_tab": tab_name,
                        "statement_type": stmt_key,
                        "period_type": period,
                        "currency": TARGET_CURRENCY,
                        "page_url": page_url,
                        "container_id": container_id,
                        "table_index": table_index,
                        "row_index": row_index,
                        "row_data": row_data,
                    }
                    output_handle.write(json.dumps(payload, ensure_ascii=False) + "\n")

            summary_rows.append(
                {
                    "company": company,
                    "statement_type": stmt_key,
                    "period_type": period,
                    "tables": len(tables),
                    "rows": row_count,
                    "period_ok": int(period_ok),
                    "currency_ok": int(currency_ok),
                    "attempts": used_attempt,
                    "page_url": page_url,
                }
            )

            if row_count > 0:
                done_pairs.add(key)

            logging.info(
                "Scraped company=%s statement=%s period=%s tables=%s rows=%s attempts=%s",
                company,
                stmt_key,
                period,
                len(tables),
                row_count,
                used_attempt,
            )


def write_summary(path: Path, rows: List[Dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "company",
        "statement_type",
        "period_type",
        "tables",
        "rows",
        "period_ok",
        "currency_ok",
        "attempts",
        "page_url",
    ]
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    args = build_parser().parse_args()

    config_path = Path(args.config)
    output_path = Path(args.output)
    summary_path = Path(args.summary)
    debug_dir = Path(args.debug_dir)
    log_path = Path(args.log_file)

    setup_logging(log_path)
    companies, search_keywords = load_config(config_path)

    output_path.parent.mkdir(parents=True, exist_ok=True)

    existing_rows = load_existing_summary(summary_path) if args.resume else []
    summary_rows: List[Dict[str, object]] = list(existing_rows)
    done_pairs = build_done_pairs(existing_rows)

    driver = init_driver(args.headless)
    selected = list(iter_companies(companies, args.companies, args.max_companies))

    file_mode = "a" if args.resume and output_path.exists() else "w"

    logging.info("Start scrape companies=%d resume=%s", len(selected), int(args.resume))
    try:
        with output_path.open(file_mode, encoding="utf-8") as output_handle:
            for company in selected:
                stock_url = open_company_from_search(
                    driver=driver,
                    company=company,
                    search_keywords=search_keywords,
                    sleep_sec=args.sleep_sec,
                    jitter_sec=args.jitter_sec,
                    max_candidates=args.max_search_candidates,
                    min_score=args.candidate_threshold,
                )
                if not stock_url:
                    summary_rows.append(
                        {
                            "company": company,
                            "statement_type": "all",
                            "period_type": "all",
                            "tables": 0,
                            "rows": 0,
                            "period_ok": 0,
                            "currency_ok": 0,
                            "attempts": 0,
                            "page_url": "",
                        }
                    )
                    logging.warning("Skip company=%s because stock url not found", company)
                    continue

                try:
                    scrape_company(
                        driver=driver,
                        company=company,
                        stock_url=stock_url,
                        output_handle=output_handle,
                        summary_rows=summary_rows,
                        done_pairs=done_pairs,
                        sleep_sec=args.sleep_sec,
                        jitter_sec=args.jitter_sec,
                        max_retries=args.max_retries,
                        min_row_threshold=args.min_row_threshold,
                        max_tables_per_combo=args.max_tables_per_combo,
                        debug_dir=debug_dir,
                    )
                except Exception as exc:  # pragma: no cover
                    logging.exception("Company scrape failed company=%s error=%s", company, exc)
    finally:
        driver.quit()
        logging.info("Driver closed")

    write_summary(summary_path, summary_rows)
    logging.info("Done output=%s summary=%s", output_path, summary_path)


if __name__ == "__main__":
    main()
