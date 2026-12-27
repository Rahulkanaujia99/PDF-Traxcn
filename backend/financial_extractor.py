"""
Financial Extractor Engine for Doclear
--------------------------------------
Flexible, multi-strategy extraction engine for Statement of Profit and Loss
tables in MCA financial reports (XBRL Ind AS, XBRL AS, Schedule III digital,
borderless whitespace-aligned, and scanned PDFs with optional OCR fallback).

Principles:
- Never hardcode company names, page numbers, financial years, or column counts.
- Extract EVERY line item appearing in the Statement of Profit and Loss table
  (never restrict to a predefined allowlist, never drop unfamiliar items).
- Never invent missing values or convert blank cells to zero.
- Preserve negative signs, parentheses negatives, decimal precision, units,
  parent-child hierarchy, and source page traceability.
- Cross-check extracted figures arithmetically and flag discrepancies as
  Needs Review instead of silently modifying figures.
"""

import os
import re
import uuid
import logging
import threading
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

import pymupdf

logger = logging.getLogger("financial_extractor")

# Optional libraries
try:
    import pdfplumber
    HAS_PDFPLUMBER = True
except ImportError:
    HAS_PDFPLUMBER = False

try:
    import pytesseract
    from PIL import Image
    import io as _io
    HAS_TESSERACT = True
except ImportError:
    HAS_TESSERACT = False


# ==============================================================================
# Regexes & Financial Domain Helpers (NOT a row allowlist!)
# ==============================================================================

CIN_REGEX = re.compile(r"\b([LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6})\b")
PAN_REGEX = re.compile(r"\b([A-Z]{5}\d{4}[A-Z])\b")

DATE_RANGE_REGEX = re.compile(
    r"(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{4})\s*(?:to|[-–—])\s*(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{4})",
    re.IGNORECASE,
)
SINGLE_DATE_REGEX = re.compile(
    r"\b(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{4})\b"
)
LONG_DATE_REGEX = re.compile(
    r"(?:(?:for\s+the\s+(?:year|period)\s+ended|as\s+at|period\s+ended|ended\s+on)\s*)?"
    r"(\d{1,2}(?:st|nd|rd|th)?\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*,?\s+\d{4}"
    r"|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\s+\d{1,2},?\s+\d{4})",
    re.IGNORECASE,
)
FY_TEXT_REGEX = re.compile(
    r"(?:FY|F\.Y\.?|Financial\s+Year)\s*['\"]?\s*(\d{2,4})\s*[-–/]\s*(\d{2,4})",
    re.IGNORECASE,
)
YEAR_SPAN_REGEX = re.compile(r"\b(20\d{2})\s*[-–/]\s*(\d{2}|20\d{2})\b")

UNIT_PATTERNS = [
    (re.compile(r"all\s+monetary\s+values\s+are\s+in\s+(crores?|lakhs?|lacs?|millions?|thousands?|billions?|rupees?|inr)\s*(?:of\s+([A-Z]{3}))?", re.I), True),
    (re.compile(r"(?:amounts?|figures?|values?)\s+(?:are\s+)?in\s+(?:(INR|USD|EUR|GBP|Rs\.?|₹)\s+)?(crores?|lakhs?|lacs?|millions?|thousands?|billions?)", re.I), False),
    (re.compile(r"(?:rs\.?|inr|₹)\s*(?:are\s+)?in\s+(crores?|lakhs?|lacs?|millions?|thousands?|billions?)", re.I), False),
    (re.compile(r"\(\s*(?:rs\.?|inr|₹)\s*in\s+(crores?|lakhs?|lacs?|millions?|thousands?|billions?)\s*\)", re.I), False),
    (re.compile(r"\b(crores?|lakhs?|lacs?|millions?|thousands?)\s+of\s+(INR|USD|EUR|GBP|JPY)\b", re.I), True),
    (re.compile(r"level\s+of\s+rounding\s+used\s+in\s+financial\s+statements\s*[:\-]?\s*(crores?|lakhs?|lacs?|millions?|thousands?|actuals?|absolute|ones?|hundreds?)", re.I), False),
]

CURRENCY_PATTERNS = [
    re.compile(r"description\s+of\s+presentation\s+currency\s*[:\-]?\s*([A-Z]{3})\b", re.I),
    re.compile(r"all\s+monetary\s+values\s+are\s+in\s+(?:crores?|lakhs?|lacs?|millions?|thousands?|billions?)\s+of\s+([A-Z]{3})\b", re.I),
    re.compile(r"\b(INR|USD|EUR|GBP|SGD|AUD|CAD|JPY)\b"),
]

# Contextual signals used ONLY to locate the P&L statement pages (NOT to filter rows)
PNL_PRIMARY_HEADINGS = [
    re.compile(r"\[\s*210000\s*\]\s*statement\s+of\s+profit\s+and\s+loss", re.I),
    re.compile(r"statement\s+of\s+profit\s+and\s+loss\s*\[abstract\]", re.I),
    re.compile(r"^\s*(?:standalone\s+|consolidated\s+)?statement\s+of\s+profit\s+and\s+loss\b", re.I | re.M),
    re.compile(r"^\s*(?:standalone\s+|consolidated\s+)?profit\s+and\s+loss\s+(?:statement|account)\b", re.I | re.M),
    re.compile(r"^\s*(?:standalone\s+|consolidated\s+)?income\s+statement\b", re.I | re.M),
    re.compile(r"^\s*(?:standalone\s+|consolidated\s+)?statement\s+of\s+income\s+and\s+expenditure\b", re.I | re.M),
]

PNL_ANCHOR_PHRASES = [
    "revenue from operations",
    "other income",
    "total income",
    "total revenue",
    "cost of materials consumed",
    "purchases of stock-in-trade",
    "changes in inventories",
    "employee benefit expense",
    "employee benefits expense",
    "finance costs",
    "depreciation",
    "amortisation expense",
    "amortization expense",
    "other expenses",
    "total expenses",
    "profit before exceptional items and tax",
    "profit before tax",
    "total profit before tax",
    "current tax",
    "deferred tax",
    "total tax expense",
    "profit (loss) for period",
    "profit for the year",
    "profit for the period",
    "other comprehensive income",
    "total comprehensive income",
    "basic earnings per share",
    "diluted earnings per share",
]

NON_PNL_SECTION_RE = re.compile(
    r"\[\s*(?:110000|210000a|320000|400\d{3}|500\d{3}|61\d{4}|700\d{3})\s*\]",
    re.I,
)

EXCLUDED_HEADING_PHRASES = [
    "disclosure in board of directors",
    "directors' report",
    "directors report",
    "financial performance",
    "significant accounting policies",
    "notes - subclassification",
    "notes - additional information",
    "subclassification and notes on income and expenses",
    "additional information statement of profit and loss",
    "textual information (",
    "independent auditor",
    "reconciliation of",
    "accounting ratios",
    "operating segments",
    "disclosure of income tax",
    "statement of changes in equity",
    "cash flow statement",
    "balance sheet",
]

UNIT_TAG_RE = re.compile(r"^\s*\[([^\]]+)\]\s*(.*)$", re.DOTALL)


def normalize_space(text: str) -> str:
    """Collapses internal whitespace/newlines cleanly while preserving original wording."""
    if not text:
        return ""
    return re.sub(r"\s+", " ", text).strip()


def normalize_unit_name(raw: str) -> str:
    if not raw:
        return ""
    u = raw.strip().lower()
    mapping = {
        "crore": "Crores",
        "crores": "Crores",
        "lakh": "Lakhs",
        "lakhs": "Lakhs",
        "lac": "Lakhs",
        "lacs": "Lakhs",
        "million": "Millions",
        "millions": "Millions",
        "thousand": "Thousands",
        "thousands": "Thousands",
        "billion": "Billions",
        "billions": "Billions",
        "hundred": "Hundreds",
        "hundreds": "Hundreds",
        "rupee": "INR (Actuals)",
        "rupees": "INR (Actuals)",
        "inr": "INR (Actuals)",
        "actual": "Actuals",
        "actuals": "Actuals",
        "absolute": "Actuals",
        "one": "Actuals",
        "ones": "Actuals",
    }
    return mapping.get(u, raw.strip().title())


def parse_period_label(raw_header: str) -> Dict[str, str]:
    """
    Converts a raw column header such as '01/04/2021 to 31/03/2022',
    'For the year ended 31 March 2022', or 'FY 2021-22' into a clean
    display label and subtitle without hardcoding any years.
    """
    cleaned = normalize_space(raw_header)
    if not cleaned:
        return {"label": "", "raw_header": "", "subtitle": ""}

    # Date range: 01/04/2021 to 31/03/2022
    m_range = DATE_RANGE_REGEX.search(cleaned)
    if m_range:
        start_str, end_str = m_range.group(1), m_range.group(2)
        sy = re.search(r"(\d{4})", start_str)
        ey = re.search(r"(\d{4})", end_str)
        sm = re.search(r"^\d{1,2}[/\-.](\d{1,2})[/\-.]\d{4}$", start_str)
        if sy and ey:
            y1 = int(sy.group(1))
            y2 = int(ey.group(1))
            # Indian FY (Apr to Mar) or cross-year span
            if y2 == y1 + 1:
                label = f"FY{y1}-{str(y2)[-2:]}"
            elif y1 == y2 and sm and int(sm.group(1)) >= 4:
                label = f"FY{y1}-{str(y1+1)[-2:]}"
            else:
                label = f"{start_str} – {end_str}"
            return {"label": label, "raw_header": cleaned, "subtitle": f"{start_str} to {end_str}"}

    # Explicit FY text
    m_fy = FY_TEXT_REGEX.search(cleaned)
    if m_fy:
        y1, y2 = m_fy.group(1), m_fy.group(2)
        y1_full = y1 if len(y1) == 4 else f"20{y1}"
        y2_short = y2[-2:]
        return {"label": f"FY{y1_full}-{y2_short}", "raw_header": cleaned, "subtitle": cleaned}

    # Year span like 2021-22 or 2021-2022
    m_ys = YEAR_SPAN_REGEX.search(cleaned)
    if m_ys:
        y1, y2 = m_ys.group(1), m_ys.group(2)
        return {"label": f"FY{y1}-{y2[-2:]}", "raw_header": cleaned, "subtitle": cleaned}

    # Single numeric date like 31/03/2022
    m_date = SINGLE_DATE_REGEX.search(cleaned)
    if m_date:
        d_str = m_date.group(1)
        parts = re.split(r"[/\-.]", d_str)
        if len(parts) == 3:
            month, year = int(parts[1]), int(parts[2])
            if month == 3:
                return {"label": f"FY{year-1}-{str(year)[-2:]}", "raw_header": cleaned, "subtitle": d_str}
            return {"label": d_str, "raw_header": cleaned, "subtitle": cleaned}

    # Long date like "For the year ended 31 March 2022"
    m_long = LONG_DATE_REGEX.search(cleaned)
    if m_long:
        date_text = m_long.group(1)
        yr = re.search(r"(\d{4})", date_text)
        if yr and re.search(r"mar(?:ch)?", date_text, re.I):
            year = int(yr.group(1))
            return {"label": f"FY{year-1}-{str(year)[-2:]}", "raw_header": cleaned, "subtitle": date_text}
        return {"label": date_text, "raw_header": cleaned, "subtitle": cleaned}

    return {"label": cleaned, "raw_header": cleaned, "subtitle": ""}


def is_period_header(text: str) -> bool:
    """Returns True if text looks like a financial year / reporting period header."""
    if not text:
        return False
    t = normalize_space(text)
    if len(t) > 90:
        return False
    if DATE_RANGE_REGEX.search(t):
        return True
    if FY_TEXT_REGEX.search(t):
        return True
    if YEAR_SPAN_REGEX.search(t):
        return True
    if SINGLE_DATE_REGEX.search(t) and len(t) <= 30:
        return True
    if LONG_DATE_REGEX.search(t) and re.search(r"20\d{2}|19\d{2}", t):
        return True
    if re.search(r"\b(current\s+year|previous\s+year|prior\s+year|comparative\s+year)\b", t, re.I):
        return True
    return False


def parse_cell_value(raw: Optional[str]) -> Dict[str, Any]:
    """
    Parses a cell value without ever inventing missing data or converting blanks to zero.
    Preserves negative values (leading '-', unicode '−', or accounting parentheses '(...)'),
    decimal precision, unit tags (e.g. '[INR/shares] 95.51'), and non-numeric disclosures.
    """
    if raw is None:
        return {
            "raw": "",
            "numeric": None,
            "unit": None,
            "type": "blank",
            "needs_review": False,
        }

    text = normalize_space(str(raw))
    if not text:
        return {
            "raw": "",
            "numeric": None,
            "unit": None,
            "type": "blank",
            "needs_review": False,
        }

    # Check XBRL inline unit tag like "[INR/shares] 95.51"
    unit_tag = None
    body = text
    m_unit = UNIT_TAG_RE.match(text)
    if m_unit and not m_unit.group(1).lower().startswith("see"):
        candidate_tag = m_unit.group(1).strip()
        if any(k in candidate_tag.lower() for k in ("inr", "usd", "eur", "gbp", "shares", "pure", "%", "rs")):
            unit_tag = candidate_tag
            body = m_unit.group(2).strip()

    # Boolean disclosures
    if body.lower() in ("yes", "no", "true", "false"):
        return {
            "raw": text,
            "numeric": None,
            "unit": unit_tag,
            "type": "boolean",
            "needs_review": False,
        }

    # Textual references (e.g., "Textual information (42) [See below]")
    if re.search(r"textual\s+information\s*\(\d+\)", body, re.I) or "[see below]" in body.lower():
        return {
            "raw": text,
            "numeric": None,
            "unit": unit_tag,
            "type": "text_ref",
            "needs_review": False,
        }

    # Dashes / Nil / N.A. -> preserve verbatim as non-numeric marker (DO NOT convert to 0!)
    if body in ("-", "—", "–", "--", "−") or body.lower() in ("nil", "n.a.", "na", "n/a", "not applicable", "none"):
        return {
            "raw": text,
            "numeric": None,
            "unit": unit_tag,
            "type": "dash",
            "needs_review": False,
        }

    # Normalize numeric candidate
    num_candidate = body.replace("−", "-").replace("–", "-").replace("₹", "").replace("Rs.", "").replace("Rs", "").strip()
    is_pct = False
    if num_candidate.endswith("%"):
        is_pct = True
        num_candidate = num_candidate[:-1].strip()

    # Accounting negative in parentheses: (1,260.82)
    is_neg = False
    if num_candidate.startswith("(") and num_candidate.endswith(")"):
        inner = num_candidate[1:-1].strip()
        if re.match(r"^\d[\d,]*\.?\d*$", inner):
            is_neg = True
            num_candidate = inner

    # Leading minus or plus
    if num_candidate.startswith("-"):
        is_neg = True
        num_candidate = num_candidate[1:].strip()
    elif num_candidate.startswith("+"):
        num_candidate = num_candidate[1:].strip()

    # Match valid number (supporting both Western 1,234,567.89 and Indian 12,34,567.89)
    if re.match(r"^\d{1,3}(?:,\d{2,3})+(?:\.\d+)?$|^\d+(?:\.\d+)?$", num_candidate):
        try:
            val = float(num_candidate.replace(",", ""))
            if is_neg and val != 0:
                val = -val
            decimals = len(num_candidate.split(".")[1]) if "." in num_candidate else 0
            return {
                "raw": text,
                "display_number": f"-{num_candidate}" if (is_neg and val != 0) else num_candidate,
                "numeric": val,
                "decimals": decimals,
                "unit": ("%" if is_pct else unit_tag),
                "type": "percent" if is_pct else "number",
                "needs_review": False,
            }
        except ValueError:
            pass

    # Fallback: text string (possibly ambiguous if it contains digits)
    has_digits = bool(re.search(r"\d", body))
    # Pure long text notes are not numbers to flag
    needs_review = has_digits and len(body) < 25 and not re.search(r"note\s*\d+|fy\s*\d+", body, re.I)
    return {
        "raw": text,
        "numeric": None,
        "unit": unit_tag,
        "type": "text",
        "needs_review": needs_review,
    }


def classify_row_type(label: str, parsed_values: List[Dict[str, Any]]) -> str:
    """Classifies a row for hierarchy styling without ever discarding it."""
    low = label.lower().strip()
    all_blank = all(v["type"] == "blank" for v in parsed_values)
    has_number = any(v["type"] in ("number", "percent") for v in parsed_values)
    has_bool = any(v["type"] == "boolean" for v in parsed_values)
    has_text_ref = any(v["type"] == "text_ref" for v in parsed_values)

    if "[abstract]" in low:
        return "abstract"
    if "[textblock]" in low or "[text block]" in low or has_text_ref:
        return "text_block"
    if has_bool and not has_number:
        return "boolean"
    if all_blank and not has_number:
        return "abstract"
    if re.search(r"earnings?\s*(?:\(loss\))?\s*per\s*(?:equity\s*)?share|\beps\b", low):
        return "eps"
    if (
        low.startswith("total ")
        or re.match(r"^(?:net\s+)?(?:profit|loss)\s+(?:before|after|for\s+the\s+period|for\s+the\s+year)", low)
        or "profit before exceptional" in low
        or "total comprehensive income" in low
        or "total other comprehensive income" in low
    ):
        return "total"
    return "item"


class FinancialExtractor:
    """
    Production-oriented Statement of Profit & Loss extraction engine
    for Indian MCA financial reports (XBRL, Schedule III, multi-year, scanned).
    """

    def extract_pdf(
        self,
        pdf_path: str,
        source_filename: Optional[str] = None,
        progress_callback: Optional[Callable[[int, str], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
        """Main entry point: extracts metadata, detects P&L, extracts ALL rows, validates."""
        def _progress(pct: int, msg: str):
            if progress_callback:
                progress_callback(pct, msg)

        if not os.path.exists(pdf_path):
            raise FileNotFoundError(f"PDF file not found: {pdf_path}")

        filename = source_filename or os.path.basename(pdf_path)
        _progress(5, "Opening PDF document...")

        doc = pymupdf.open(pdf_path)
        try:
            total_pages = len(doc)
            if total_pages == 0:
                return self._failed_result(filename, 0, "PDF contains 0 pages.")

            if cancel_event and cancel_event.is_set():
                return self._failed_result(filename, total_pages, "Extraction cancelled.")

            # Step 1: Fast text index across all pages (handles hundreds of pages fast)
            _progress(12, f"Scanning {total_pages} pages for Statement of Profit and Loss...")
            page_texts: List[str] = []
            scanned_pages: List[int] = []
            for idx in range(total_pages):
                if cancel_event and cancel_event.is_set():
                    return self._failed_result(filename, total_pages, "Extraction cancelled.")
                txt = doc[idx].get_text("text") or ""
                page_texts.append(txt)
                if len(txt.strip()) < 30:
                    scanned_pages.append(idx + 1)

            is_mostly_scanned = len(scanned_pages) >= max(1, int(total_pages * 0.7))

            # Step 2: Extract document metadata (first 12 pages)
            _progress(25, "Extracting company & reporting metadata...")
            metadata = self._extract_metadata(doc, page_texts, filename)

            # Step 3: Locate Statement of Profit and Loss page(s)
            _progress(38, "Detecting Statement of Profit and Loss section...")
            detection = self._detect_pnl_pages(page_texts, scanned_pages)
            primary_pages = detection["primary_pages"]
            eps_pages = detection["eps_pages"]
            all_candidate_pages = sorted(set(primary_pages + eps_pages))

            if not all_candidate_pages and is_mostly_scanned:
                # Attempt OCR scan on scanned PDFs if Tesseract is available
                if HAS_TESSERACT:
                    _progress(45, "Scanned PDF detected — running OCR to locate Statement of Profit and Loss...")
                    ocr_result = self._ocr_detect_and_extract(doc, metadata, filename, _progress)
                    if ocr_result:
                        return ocr_result
                return self._failed_result(
                    filename,
                    total_pages,
                    "This PDF appears to be scanned/image-based and no embedded text layer was found. "
                    + ("OCR did not find a readable Statement of Profit and Loss table." if HAS_TESSERACT else "Install Tesseract OCR (pytesseract + Tesseract binary) to extract scanned PDFs."),
                    metadata=metadata,
                    extraction_method="ocr_unavailable" if not HAS_TESSERACT else "ocr_failed",
                )

            if not all_candidate_pages:
                return self._failed_result(
                    filename,
                    total_pages,
                    "Could not automatically locate a Statement of Profit and Loss section in this PDF.",
                    metadata=metadata,
                )

            _progress(52, f"Extracting structured tables from page(s) {', '.join(map(str, all_candidate_pages))}...")

            # Step 4: Multi-strategy table extraction on detected pages
            columns: List[Dict[str, str]] = []
            main_rows: List[Dict[str, Any]] = []
            eps_rows: List[Dict[str, Any]] = []
            used_methods: List[str] = []
            page_units: List[str] = []
            page_currencies: List[str] = []
            raw_warnings: List[str] = []

            # Extract primary P&L pages first to establish canonical columns
            for p_num in primary_pages:
                if cancel_event and cancel_event.is_set():
                    return self._failed_result(filename, total_pages, "Extraction cancelled.")
                p_text = page_texts[p_num - 1]
                u, c = self._extract_unit_and_currency_from_text(p_text)
                if u:
                    page_units.append(u)
                if c:
                    page_currencies.append(c)

                extracted = self._extract_page_pnl_tables(
                    pdf_path=pdf_path,
                    doc=doc,
                    page_num=p_num,
                    existing_columns=columns,
                    table_role="main",
                )
                if extracted["rows"]:
                    if not columns and extracted["columns"]:
                        columns = extracted["columns"]
                    elif extracted["columns"] and len(extracted["columns"]) > len(columns):
                        columns = extracted["columns"]
                    main_rows.extend(extracted["rows"])
                    if extracted["method"] not in used_methods:
                        used_methods.append(extracted["method"])
                if extracted.get("warning"):
                    raw_warnings.append(extracted["warning"])

            # Extract companion EPS tables (e.g. page 40 [210000] Earnings per share [Table])
            for p_num in eps_pages:
                if cancel_event and cancel_event.is_set():
                    return self._failed_result(filename, total_pages, "Extraction cancelled.")
                extracted_eps = self._extract_page_pnl_tables(
                    pdf_path=pdf_path,
                    doc=doc,
                    page_num=p_num,
                    existing_columns=columns,
                    table_role="eps",
                )
                if extracted_eps["rows"]:
                    if not columns and extracted_eps["columns"]:
                        columns = extracted_eps["columns"]
                    eps_rows.extend(extracted_eps["rows"])
                    if extracted_eps["method"] not in used_methods:
                        used_methods.append(extracted_eps["method"])

            _progress(75, "Combining sections and rebuilding hierarchy...")

            # Combine main P&L rows + companion EPS rows cleanly without dropping anything
            combined_rows = self._merge_pnl_and_eps_rows(main_rows, eps_rows, columns)

            # Update metadata unit/currency/FY from P&L table headers if missing or more specific
            if page_units and (not metadata.get("unit") or metadata["unit"] == "Not Specified"):
                metadata["unit"] = page_units[0]
            if page_currencies and (not metadata.get("currency") or metadata["currency"] == "Not Specified"):
                metadata["currency"] = page_currencies[0]
            if columns and (not metadata.get("financial_year") or metadata["financial_year"] == "Not Specified"):
                metadata["financial_year"] = columns[0]["label"]
            elif columns and metadata.get("financial_year"):
                # Keep clean FY display aligned with primary column
                primary_col = columns[0]
                if primary_col.get("label", "").startswith("FY") and not metadata["financial_year"].startswith("FY"):
                    metadata["financial_year"] = f"{primary_col['label']} ({metadata['financial_year']})"

            # Normalize rows (ensure every row has exact column count, assign parent_section, unique IDs)
            final_rows = self._finalize_rows(combined_rows, columns)

            if not final_rows:
                return self._failed_result(
                    filename,
                    total_pages,
                    f"Statement of Profit and Loss appeared on page(s) {all_candidate_pages}, "
                    "but no structured table rows could be extracted reliably.",
                    metadata=metadata,
                    detected_pages=all_candidate_pages,
                )

            _progress(88, "Running accuracy & arithmetic validation checks...")

            # Step 5: Validation & accuracy audit
            validation = self._validate_extraction(final_rows, columns, metadata, raw_warnings, detection)
            status = validation["status"]

            _progress(100, "Extraction complete!")

            return {
                "source_filename": filename,
                "total_pages": total_pages,
                "status": status,
                "status_label": self._status_label(status),
                "metadata": metadata,
                "columns": columns,
                "rows": final_rows,
                "detected_pages": all_candidate_pages,
                "primary_pages": primary_pages,
                "eps_pages": eps_pages,
                "extraction_methods": used_methods,
                "validation": validation,
                "summary": {
                    "total_rows": len(final_rows),
                    "numeric_rows": sum(1 for r in final_rows if r["row_type"] in ("item", "total", "eps") and any(c["type"] in ("number", "percent") for c in r["cells"])),
                    "abstract_rows": sum(1 for r in final_rows if r["row_type"] == "abstract"),
                    "review_rows": sum(1 for r in final_rows if r.get("needs_review")),
                    "column_count": len(columns),
                    "checks_passed": sum(1 for chk in validation["checks"] if chk["status"] == "PASS"),
                    "checks_total": len(validation["checks"]),
                },
                "extracted_at": datetime.now(timezone.utc).isoformat(),
            }
        finally:
            doc.close()

    # --------------------------------------------------------------------------
    # Metadata Extraction
    # --------------------------------------------------------------------------
    def _extract_metadata(
        self, doc: pymupdf.Document, page_texts: List[str], filename: str
    ) -> Dict[str, str]:
        meta = {
            "company_name": "",
            "cin": "",
            "pan": "",
            "financial_year": "",
            "report_type": "",
            "currency": "",
            "unit": "",
            "board_approval_date": "",
            "source_filename": filename,
        }

        scan_limit = min(len(doc), 12)
        combined_head = "\n".join(page_texts[:scan_limit])

        # Try structured table extraction on pages 1-3 (MCA [700300] general info table)
        for p_idx in range(min(len(doc), 3)):
            try:
                tables = doc[p_idx].find_tables().tables
                for t in tables:
                    data = t.extract()
                    for row in data:
                        if not row or len(row) < 2:
                            continue
                        key = normalize_space(row[0] or "").lower()
                        val = normalize_space(next((c for c in row[1:] if c and normalize_space(c)), ""))
                        if not val:
                            continue
                        if not meta["company_name"] and re.search(r"^name\s+of\s+(?:the\s+)?company", key):
                            meta["company_name"] = val
                        elif not meta["cin"] and ("corporate identity number" in key or key == "cin"):
                            m_cin = CIN_REGEX.search(val)
                            meta["cin"] = m_cin.group(1) if m_cin else val
                        elif not meta["pan"] and "permanent account number" in key:
                            meta["pan"] = val
                        elif not meta["report_type"] and "nature of report" in key:
                            meta["report_type"] = val.title() if val.lower() in ("standalone", "consolidated") else val
                        elif not meta["currency"] and "presentation currency" in key:
                            meta["currency"] = val.upper() if len(val) <= 4 else val
                        elif not meta["unit"] and "level of rounding" in key:
                            meta["unit"] = normalize_unit_name(val)
                        elif not meta["board_approval_date"] and "date of board meeting" in key:
                            meta["board_approval_date"] = val
                        elif key.startswith("date of start of reporting period"):
                            meta["_start_date"] = val
                        elif key.startswith("date of end of reporting period"):
                            meta["_end_date"] = val
            except Exception:
                continue

        # Fallbacks from free text
        if not meta["cin"]:
            m = CIN_REGEX.search(combined_head)
            if m:
                meta["cin"] = m.group(1)

        if not meta["report_type"]:
            if re.search(r"\bconsolidated\s+(?:financial\s+statements?|statement\s+of\s+profit|profit\s+and\s+loss|income\s+statement|balance\s+sheet)\b", combined_head, re.I):
                meta["report_type"] = "Consolidated"
            elif re.search(r"\bstandalone\s+(?:financial\s+statements?|statement\s+of\s+profit|profit\s+and\s+loss|income\s+statement|balance\s+sheet)\b", combined_head, re.I):
                meta["report_type"] = "Standalone"

        if not meta["company_name"]:
            # Look at first non-empty lines of page 1
            for line in page_texts[0].splitlines()[:8]:
                ln = normalize_space(line)
                if len(ln) >= 5 and re.search(r"(?:limited|ltd\.?|private|pvt\.?|llp|inc\.?|corp\.?)", ln, re.I):
                    meta["company_name"] = ln
                    break

        if not meta["unit"] or not meta["currency"]:
            u, c = self._extract_unit_and_currency_from_text(combined_head)
            if not meta["unit"] and u:
                meta["unit"] = u
            if not meta["currency"] and c:
                meta["currency"] = c

        # Build FY string from start/end dates or text
        s_date = meta.pop("_start_date", "")
        e_date = meta.pop("_end_date", "")
        if s_date and e_date:
            parsed = parse_period_label(f"{s_date} to {e_date}")
            meta["financial_year"] = f"{parsed['label']} ({s_date} to {e_date})" if parsed["label"].startswith("FY") else f"{s_date} to {e_date}"
        else:
            m_rng = DATE_RANGE_REGEX.search(combined_head[:1500])
            if m_rng:
                rng = f"{m_rng.group(1)} to {m_rng.group(2)}"
                parsed = parse_period_label(rng)
                meta["financial_year"] = f"{parsed['label']} ({rng})" if parsed["label"].startswith("FY") else rng
            else:
                m_fy = FY_TEXT_REGEX.search(combined_head[:1500])
                if m_fy:
                    meta["financial_year"] = parse_period_label(m_fy.group(0))["label"]

        # Clean defaults
        for k in ("company_name", "cin", "financial_year", "report_type", "currency", "unit"):
            if not meta.get(k):
                meta[k] = "Not Specified"
        return meta

    def _extract_unit_and_currency_from_text(self, text: str) -> Tuple[str, str]:
        unit = ""
        currency = ""
        for pat, has_curr in UNIT_PATTERNS:
            m = pat.search(text)
            if m:
                groups = [g for g in m.groups() if g]
                # Handle patterns where currency appears before unit (e.g., "amounts in INR Lakhs")
                if len(groups) >= 2 and groups[0].upper().rstrip(".") in ("INR", "USD", "EUR", "GBP", "RS", "₹"):
                    currency = "INR" if groups[0].upper().rstrip(".") in ("RS", "₹") else groups[0].upper()
                    unit = normalize_unit_name(groups[1])
                elif groups:
                    unit = normalize_unit_name(groups[0])
                    if has_curr and len(groups) >= 2:
                        currency = groups[1].upper()
                break
        if not currency:
            for cpat in CURRENCY_PATTERNS:
                cm = cpat.search(text)
                if cm:
                    currency = cm.group(1).upper()
                    break
        return unit, currency

    # --------------------------------------------------------------------------
    # Section Detection (Finds Statement of Profit & Loss anywhere in PDF)
    # --------------------------------------------------------------------------
    def _detect_pnl_pages(self, page_texts: List[str], scanned_pages: List[int]) -> Dict[str, List[int]]:
        n = len(page_texts)
        scores: List[Dict[str, Any]] = []

        for idx, text in enumerate(page_texts):
            p_num = idx + 1
            low = text.lower()
            score = 0
            reasons: List[str] = []

            has_210000 = bool(re.search(r"\[\s*210000\s*\]\s*statement\s+of\s+profit\s+and\s+loss", low))
            has_210000a = bool(re.search(r"\[\s*210000a\s*\]", low))
            has_pnl_abstract = "statement of profit and loss [abstract]" in low
            has_eps_table = "earnings per share [table]" in low
            has_other_section_code = bool(NON_PNL_SECTION_RE.search(low)) and not has_210000

            # Primary heading check
            heading_hit = False
            for pat in PNL_PRIMARY_HEADINGS:
                if pat.search(text):
                    heading_hit = True
                    break

            # Anchor phrase count
            anchor_hits = sum(1 for phrase in PNL_ANCHOR_PHRASES if phrase in low)
            # Distinct core P&L income/expense/profit anchors (prevents notes from scoring high)
            core_groups = [
                any(k in low for k in ("revenue from operations", "total revenue", "sale of products")),
                "other income" in low,
                "total income" in low or "total revenue" in low,
                any(k in low for k in ("employee benefit", "finance costs", "depreciation")),
                "total expenses" in low,
                "profit before tax" in low or "profit before exceptional" in low,
                "current tax" in low or "deferred tax" in low or "total tax expense" in low,
                any(k in low for k in ("profit (loss) for period", "profit for the year", "profit for the period")),
                "comprehensive income" in low,
            ]
            core_count = sum(1 for g in core_groups if g)

            if has_210000:
                score += 60
                reasons.append("[210000] marker")
            if has_pnl_abstract:
                score += 50
                reasons.append("P&L [Abstract]")
            if heading_hit:
                score += 30
                reasons.append("P&L heading")

            score += core_count * 10
            score += min(anchor_hits, 15) * 2

            # Penalties for non-primary pages (notes, director's report, policies, etc.)
            if has_210000a:
                score -= 60
                reasons.append("[210000a] sub-note")
            if has_other_section_code:
                score -= 55
                reasons.append("other taxonomy code")
            # Long narrative pages are rarely the primary P&L face table
            if len(text) > 4500:
                score -= 25
            for ex in EXCLUDED_HEADING_PHRASES:
                if ex in low:
                    # Only apply strong penalty if it's NOT the main [210000] or P&L [Abstract]
                    if ex in ("balance sheet", "cash flow statement", "statement of changes in equity") and has_pnl_abstract:
                        continue
                    score -= 35 if ex in ("textual information (", "notes - subclassification", "notes - additional information", "significant accounting policies", "disclosure in board of directors") else 20

            # Avoid false positive on EPS-only page being treated as main table
            is_eps_only = has_eps_table and core_count < 4
            if is_eps_only and has_210000:
                score = max(score, 55)

            scores.append({
                "page": p_num,
                "score": score,
                "core_count": core_count,
                "anchor_hits": anchor_hits,
                "has_210000": has_210000,
                "has_pnl_abstract": has_pnl_abstract,
                "has_eps_table": has_eps_table,
                "is_eps_only": is_eps_only,
                "has_other_section_code": has_other_section_code or has_210000a,
                "reasons": reasons,
            })

        # Select primary P&L pages (must have strong core_count >= 5 OR exact [210000] + P&L [Abstract])
        main_candidates = [
            s for s in scores
            if not s["is_eps_only"]
            and not s["has_other_section_code"]
            and s["core_count"] >= 5
            and s["score"] >= 55
        ]
        main_candidates.sort(key=lambda x: (-x["score"], -x["core_count"], x["page"]))

        primary_pages: List[int] = []
        eps_pages: List[int] = []

        if main_candidates:
            best = main_candidates[0]
            best_p = best["page"]
            primary_pages.append(best_p)

            # Check immediate previous/next pages for multi-page continuation of the SAME P&L
            # Forward continuation (e.g., expenses/tax/OCI/EPS spilling onto page+1)
            for step in (1, 2, 3):
                nxt = best_p + step
                if nxt > n:
                    break
                ns = scores[nxt - 1]
                nlow = page_texts[nxt - 1].lower()
                if ns["has_other_section_code"] or "textual information (" in nlow:
                    break
                if any(stop in nlow for stop in ("statement of changes in equity", "cash flow statement", "balance sheet", "notes to financial statements", "significant accounting policies")):
                    break
                # Continue if it has P&L anchors/EPS or looks like a continuation table
                if ns["core_count"] >= 2 or ns["anchor_hits"] >= 3 or "earnings per share" in nlow or "comprehensive income" in nlow:
                    if ns["has_eps_table"] and ns["core_count"] < 4:
                        eps_pages.append(nxt)
                    else:
                        primary_pages.append(nxt)
                else:
                    break

            # Backward check for companion [210000] Earnings per share [Table] (like page 40 in Boehringer!)
            for step in (1, 2):
                prv = best_p - step
                if prv < 1:
                    break
                ps = scores[prv - 1]
                if ps["has_eps_table"] and (ps["has_210000"] or "statement of profit and loss" in page_texts[prv - 1].lower()):
                    eps_pages.append(prv)
                elif ps["has_210000"] and ps["core_count"] >= 4 and not ps["has_other_section_code"]:
                    primary_pages.insert(0, prv)
                else:
                    break
        else:
            # Relaxed fallback for non-standard / condensed P&L statements
            fallback = [
                s for s in scores
                if not s["has_other_section_code"] and s["core_count"] >= 4 and s["score"] >= 30
            ]
            fallback.sort(key=lambda x: (-x["score"], -x["core_count"], x["page"]))
            if fallback:
                best_p = fallback[0]["page"]
                primary_pages.append(best_p)
                # Check next page continuation
                if best_p + 1 <= n:
                    ns = scores[best_p]
                    if not ns["has_other_section_code"] and ns["anchor_hits"] >= 3:
                        primary_pages.append(best_p + 1)

        # Also check if there is a separate [210000] EPS table anywhere near primary_pages
        if not eps_pages and primary_pages:
            for s in scores:
                if s["has_eps_table"] and s["has_210000"] and s["page"] not in primary_pages:
                    eps_pages.append(s["page"])

        primary_pages = sorted(set(primary_pages))
        eps_pages = sorted(set(p for p in eps_pages if p not in primary_pages))

        return {
            "primary_pages": primary_pages,
            "eps_pages": eps_pages,
            "top_scores": sorted(scores, key=lambda x: -x["score"])[:8],
        }

    # --------------------------------------------------------------------------
    # Multi-Strategy Page Table Extraction
    # --------------------------------------------------------------------------
    def _extract_page_pnl_tables(
        self,
        pdf_path: str,
        doc: pymupdf.Document,
        page_num: int,
        existing_columns: List[Dict[str, str]],
        table_role: str = "main",
    ) -> Dict[str, Any]:
        page = doc[page_num - 1]
        warning = None

        # Strategy 1: PyMuPDF find_tables() with exact word x0 indentation
        try:
            res = self._extract_with_pymupdf_tables(page, page_num, existing_columns, table_role)
            if res and res["rows"]:
                return res
        except Exception as e:
            logger.warning(f"[FinancialExtractor] PyMuPDF table extraction failed on p.{page_num}: {e}")
            warning = f"PyMuPDF table strategy failed on page {page_num}: {e}"

        # Strategy 2: pdfplumber extract_tables()
        if HAS_PDFPLUMBER:
            try:
                res = self._extract_with_pdfplumber(pdf_path, page, page_num, existing_columns, table_role)
                if res and res["rows"]:
                    return res
            except Exception as e:
                logger.warning(f"[FinancialExtractor] pdfplumber failed on p.{page_num}: {e}")
                warning = f"pdfplumber strategy failed on page {page_num}: {e}"

        # Strategy 3: Borderless / whitespace-aligned coordinate-based clustering
        try:
            res = self._extract_borderless_by_coordinates(page, page_num, existing_columns, table_role)
            if res and res["rows"]:
                return res
        except Exception as e:
            logger.warning(f"[FinancialExtractor] Coordinate extraction failed on p.{page_num}: {e}")
            warning = f"Coordinate strategy failed on page {page_num}: {e}"

        return {"columns": existing_columns, "rows": [], "method": "none", "warning": warning}

    def _extract_with_pymupdf_tables(
        self,
        page: pymupdf.Page,
        page_num: int,
        existing_columns: List[Dict[str, str]],
        table_role: str,
    ) -> Optional[Dict[str, Any]]:
        finder = page.find_tables()
        if not finder.tables:
            return None

        # Choose the most relevant table(s) on this page
        all_words = page.get_text("words")  # (x0, y0, x1, y1, word, block, line, word_no)
        best_table_results = []

        for tbl in finder.tables:
            raw_matrix = tbl.extract()
            if not raw_matrix or len(raw_matrix) < 3:
                continue

            table_text_low = " ".join(
                str(c or "") for r in raw_matrix for c in r
            ).lower()

            if table_role == "eps":
                if "earnings" not in table_text_low and "eps" not in table_text_low:
                    continue
            else:
                # Filter out tiny metadata/unrelated tables on the same page
                anchor_hits = sum(1 for k in PNL_ANCHOR_PHRASES if k in table_text_low)
                if anchor_hits < 2 and len(raw_matrix) < 5:
                    continue

            # Compute exact left-edge x0 of text inside column 0 for each row
            row_x0s: List[Optional[float]] = []
            for r_obj in tbl.rows:
                c0 = r_obj.cells[0] if r_obj.cells else None
                if c0 is not None:
                    rx0, ry0, rx1, ry1 = c0
                    # Find words whose center falls inside column 0 bbox
                    cell_ws = [
                        w[0] for w in all_words
                        if (w[0] >= rx0 - 1.5 and w[0] <= rx1 + 1.5)
                        and (((w[1] + w[3]) / 2.0) >= ry0 - 1.0 and ((w[1] + w[3]) / 2.0) <= ry1 + 1.0)
                        and w[4].strip()
                    ]
                    row_x0s.append(round(min(cell_ws), 1) if cell_ws else None)
                else:
                    row_x0s.append(None)

            parsed = self._parse_table_matrix(
                raw_matrix=raw_matrix,
                row_x0s=row_x0s,
                page_num=page_num,
                existing_columns=existing_columns,
                table_role=table_role,
                source_table="Earnings per share [Table]" if table_role == "eps" else "Statement of Profit and Loss",
            )
            if parsed and parsed["rows"]:
                best_table_results.append(parsed)

        if not best_table_results:
            return None

        # Merge if multiple P&L tables sit on the same page
        merged_cols = best_table_results[0]["columns"] or existing_columns
        merged_rows: List[Dict[str, Any]] = []
        for res in best_table_results:
            if len(res["columns"]) > len(merged_cols):
                merged_cols = res["columns"]
            merged_rows.extend(res["rows"])

        return {"columns": merged_cols, "rows": merged_rows, "method": "pymupdf_table"}

    def _extract_with_pdfplumber(
        self,
        pdf_path: str,
        pymupdf_page: pymupdf.Page,
        page_num: int,
        existing_columns: List[Dict[str, str]],
        table_role: str,
    ) -> Optional[Dict[str, Any]]:
        if not HAS_PDFPLUMBER:
            return None

        with pdfplumber.open(pdf_path) as pdf:
            pl_page = pdf.pages[page_num - 1]
            # Use line-based bordered tables only; borderless PDFs fall through cleanly
            # to coordinate_layout so horizontal words are never chopped mid-token.
            tables = pl_page.extract_tables() or []

            for matrix in tables:
                if not matrix or len(matrix) < 3:
                    continue
                low = " ".join(str(c or "") for r in matrix for c in r).lower()
                if table_role == "eps" and "earnings" not in low:
                    continue
                if table_role == "main" and sum(1 for k in PNL_ANCHOR_PHRASES if k in low) < 2:
                    continue

                parsed = self._parse_table_matrix(
                    raw_matrix=matrix,
                    row_x0s=[None] * len(matrix),
                    page_num=page_num,
                    existing_columns=existing_columns,
                    table_role=table_role,
                    source_table="Earnings per share [Table]" if table_role == "eps" else "Statement of Profit and Loss",
                )
                if parsed and parsed["rows"]:
                    parsed["method"] = "pdfplumber_table"
                    return parsed
        return None

    def _extract_borderless_by_coordinates(
        self,
        page: pymupdf.Page,
        page_num: int,
        existing_columns: List[Dict[str, str]],
        table_role: str,
    ) -> Optional[Dict[str, Any]]:
        """
        Extracts borderless/whitespace-aligned P&L tables (common in annual report PDFs)
        by clustering words into visual rows and aligning values to numeric X-columns.
        """
        words = page.get_text("words")
        if not words:
            return None

        # Sort by y center, then x0
        words_sorted = sorted(words, key=lambda w: (round(((w[1] + w[3]) / 2.0) / 3.0), w[0]))
        lines: List[List[Tuple]] = []
        for w in words_sorted:
            yc = (w[1] + w[3]) / 2.0
            if not lines:
                lines.append([w])
            else:
                prev_yc = sum((pw[1] + pw[3]) / 2.0 for pw in lines[-1]) / len(lines[-1])
                if abs(yc - prev_yc) <= 4.0:
                    lines[-1].append(w)
                else:
                    lines.append([w])

        # Identify numeric right-aligned columns by clustering x1 positions of numeric tokens
        num_tokens: List[Tuple[float, float]] = []  # (x0, x1)
        for line in lines:
            for w in line:
                txt = w[4].strip()
                if re.match(r"^[\(\-]?\d[\d,]*\.?\d*[\)]?$", txt) and w[0] > page.rect.width * 0.35:
                    # Skip 4-digit standalone years like 2022/2021 when clustering value columns
                    if not re.match(r"^(?:19|20)\d{2}$", txt):
                        num_tokens.append((w[0], w[2]))

        if not num_tokens:
            return None

        # Cluster x1 values within 22pt tolerance
        clusters: List[List[Tuple[float, float]]] = []
        for tok in sorted(num_tokens, key=lambda t: t[1]):
            if not clusters or tok[1] - clusters[-1][-1][1] > 22.0:
                clusters.append([tok])
            else:
                clusters[-1].append(tok)

        # Keep clusters that hold >= 3 numbers (real financial columns)
        valid_clusters = [c for c in clusters if len(c) >= 3]
        if not valid_clusters:
            return None

        col_centers = [sum(t[1] for t in c) / len(c) for c in valid_clusters]
        first_col_min_x0 = min(t[0] for t in valid_clusters[0])

        # Infer period headers ONLY from lines that look like table column header rows
        # (not document titles like "Consolidated Statement of Profit and Loss for the year ended 31 March 2024")
        col_headers: List[Dict[str, str]] = []
        header_end_y = 0.0
        for line in lines[:25]:
            line_sorted = sorted(line, key=lambda x: x[0])
            joined = " ".join(w[4] for w in line_sorted)
            low_joined = joined.lower()

            # Skip title / unit / metadata lines
            if any(skip in low_joined for skip in (
                "statement of profit and loss", "income statement", "profit and loss account",
                "all amounts", "all monetary", "cin:", "limited", "private", "llp",
            )):
                continue

            period_hits = (
                len(YEAR_SPAN_REGEX.findall(joined))
                + len(DATE_RANGE_REGEX.findall(joined))
                + len(LONG_DATE_REGEX.findall(joined))
                + len(re.findall(r"\b(?:FY|F\.Y\.?)\b", joined, re.I))
            )
            has_particulars_hdr = bool(re.search(r"^\s*(?:particulars|description|line\s+items)\b", low_joined))
            is_table_hdr = has_particulars_hdr or period_hits >= max(2, len(col_centers)) or (
                header_end_y > 0 and period_hits >= 1 and min(w[1] for w in line_sorted) - header_end_y <= 16
            )

            if is_table_hdr:
                header_end_y = max(header_end_y, max(w[3] for w in line_sorted))
                if not col_headers:
                    col_headers = [{"raw": ""} for _ in col_centers]
                for w in line_sorted:
                    if w[2] >= first_col_min_x0 - 12.0:
                        nearest = min(range(len(col_centers)), key=lambda i: abs(w[2] - col_centers[i]))
                        if abs(w[2] - col_centers[nearest]) <= 65:
                            col_headers[nearest]["raw"] = (col_headers[nearest]["raw"] + " " + w[4]).strip()

        columns = [parse_period_label(h["raw"]) for h in col_headers if h["raw"]]
        if len(columns) != len(col_centers):
            columns = existing_columns[:len(col_centers)] if len(existing_columns) >= len(col_centers) else [
                {"label": f"Period {i+1}", "raw_header": f"Period {i+1}", "subtitle": ""}
                for i in range(len(col_centers))
            ]

        # Build matrix rows below headers using actual left edge of first numeric column
        label_cutoff_x = max(page.rect.width * 0.30, first_col_min_x0 - 8.0)
        rows: List[Dict[str, Any]] = []
        x0s: List[float] = []
        for line in lines:
            line_sorted = sorted(line, key=lambda x: x[0])
            line_y = min(w[1] for w in line_sorted)
            if header_end_y and line_y < header_end_y + 2:
                continue

            label_words = [w for w in line_sorted if w[2] < label_cutoff_x]
            val_words = [w for w in line_sorted if w[2] >= label_cutoff_x]
            label_text = normalize_space(" ".join(w[4] for w in label_words))
            if not label_text or len(label_text) <= 1:
                continue
            if label_text.lower() in ("particulars", "note", "notes", "schedule", "ref", "sr. no.", "sl. no."):
                continue
            # Filter page footers/headers
            if re.match(r"^\d+$", label_text) or "standalone financial statements for period" in label_text.lower():
                continue

            # Map value words to nearest column center (ignoring standalone note ref numbers far left)
            vals = [""] * len(col_centers)
            for vw in val_words:
                nearest = min(range(len(col_centers)), key=lambda i: abs(vw[2] - col_centers[i]))
                if abs(vw[2] - col_centers[nearest]) <= 38.0:
                    vals[nearest] = (vals[nearest] + " " + vw[4]).strip()

            parsed_cells = [parse_cell_value(v) for v in vals]
            row_type = classify_row_type(label_text, parsed_cells)
            x0s.append(round(label_words[0][0], 1))
            rows.append({
                "label": label_text,
                "cells": parsed_cells,
                "row_type": row_type,
                "indent_level": 0,
                "source_page": page_num,
                "source_table": "Earnings per share [Table]" if table_role == "eps" else "Statement of Profit and Loss",
                "raw_snippet": f"{label_text} | {' | '.join(vals)}".strip(" |"),
                "needs_review": any(c.get("needs_review") for c in parsed_cells),
                "_x0": round(label_words[0][0], 1),
            })

        self._assign_indent_levels(rows)
        return {"columns": columns, "rows": rows, "method": "coordinate_layout"}

    # --------------------------------------------------------------------------
    # Matrix Parser (Shared between PyMuPDF and pdfplumber)
    # --------------------------------------------------------------------------
    def _parse_table_matrix(
        self,
        raw_matrix: List[List[Optional[str]]],
        row_x0s: List[Optional[float]],
        page_num: int,
        existing_columns: List[Dict[str, str]],
        table_role: str,
        source_table: str,
    ) -> Optional[Dict[str, Any]]:
        if not raw_matrix:
            return None

        # Determine number of columns
        num_cols = max(len(r) for r in raw_matrix if r)
        if num_cols < 2:
            return None

        # Find which columns are Note / Reference columns (e.g., "Note No.") and skip from values
        # while identifying the Particulars column (usually col 0, or col 1 if col 0 is Sr.No.)
        particulars_col = 0
        sample_rows = raw_matrix[:10]
        header_row_indices: List[int] = []

        # Detect header rows at the top of the table (period headers, Axis/Member rows, Particulars row)
        for r_idx, row in enumerate(raw_matrix[:6]):
            cells_clean = [normalize_space(str(c or "")) for c in row]
            joined = " ".join(cells_clean).lower()
            has_period = any(is_period_header(c) for c in cells_clean[1:])
            is_axis_row = "[axis]" in joined or "[member]" in joined
            is_label_hdr = any(c.lower() in ("particulars", "description", "line items", "note", "note no.", "notes", "sch") for c in cells_clean if c)
            is_empty_leading_hdr = (not cells_clean[0]) and any(c for c in cells_clean[1:])

            if has_period or is_axis_row or is_label_hdr or is_empty_leading_hdr:
                header_row_indices.append(r_idx)
            else:
                break

        # Determine if col 0 is a serial number column ("Sl. No.", "I", "II", etc.)
        if len(sample_rows) > 1 and num_cols >= 3:
            c0_hdr = normalize_space(str(raw_matrix[0][0] or "")).lower()
            if c0_hdr in ("sl", "sl.", "sl. no", "sl. no.", "sr", "sr.", "sr. no.", "no.", ""):
                c1_hdr = normalize_space(str(raw_matrix[0][1] or "")).lower()
                if "particular" in c1_hdr or "description" in c1_hdr:
                    particulars_col = 1

        # Identify value columns (skip Note / Ref / empty spacer columns)
        value_col_indices: List[int] = []
        note_col_indices: List[int] = []
        for c_idx in range(particulars_col + 1, num_cols):
            hdr_text = " ".join(
                normalize_space(str(raw_matrix[ri][c_idx] or ""))
                for ri in header_row_indices
                if c_idx < len(raw_matrix[ri])
            ).strip()
            hdr_low = hdr_text.lower()

            if re.match(r"^(?:note|notes|note\s*no\.?|sch\.?|ref\.?|ind\s*as)$", hdr_low):
                note_col_indices.append(c_idx)
                continue

            # Check if column contains any non-empty content in data rows
            col_non_empty = any(
                c_idx < len(raw_matrix[ri]) and normalize_space(str(raw_matrix[ri][c_idx] or ""))
                for ri in range(len(raw_matrix))
                if ri not in header_row_indices
            )
            if hdr_text or col_non_empty:
                value_col_indices.append(c_idx)

        if not value_col_indices:
            return None

        # Build column metadata from header rows (ignoring [Axis]/[Member] descriptor rows)
        columns: List[Dict[str, str]] = []
        period_header_rows = [
            ri for ri in header_row_indices
            if "[axis]" not in " ".join(str(c or "") for c in raw_matrix[ri]).lower()
            and "[member]" not in " ".join(str(c or "") for c in raw_matrix[ri]).lower()
        ]
        # Prefer the row(s) that explicitly contain dates/FYs
        date_hdr_rows = [
            ri for ri in period_header_rows
            if any(is_period_header(str(c or "")) for c in raw_matrix[ri][particulars_col + 1:])
        ]
        chosen_hdr_rows = date_hdr_rows if date_hdr_rows else period_header_rows

        for c_idx in value_col_indices:
            parts = []
            for ri in chosen_hdr_rows:
                if c_idx < len(raw_matrix[ri]) and raw_matrix[ri][c_idx]:
                    txt = normalize_space(str(raw_matrix[ri][c_idx]))
                    if txt and txt.lower() not in ("amount", "rs.", "inr", "₹"):
                        parts.append(txt)
            raw_hdr = " ".join(parts).strip()
            if raw_hdr:
                columns.append(parse_period_label(raw_hdr))
            elif len(existing_columns) >= len(columns) + 1:
                columns.append(existing_columns[len(columns)])
            else:
                columns.append({
                    "label": f"Column {len(columns) + 1}",
                    "raw_header": f"Column {len(columns) + 1}",
                    "subtitle": "",
                })

        # Extract ALL data rows (never skip unfamiliar line items!)
        rows: List[Dict[str, Any]] = []
        data_start = max(header_row_indices) + 1 if header_row_indices else 0

        for r_idx in range(data_start, len(raw_matrix)):
            row = raw_matrix[r_idx]
            if not row:
                continue
            label_raw = row[particulars_col] if particulars_col < len(row) else ""
            label_text = normalize_space(str(label_raw or ""))

            raw_vals = [
                normalize_space(str(row[ci] or "")) if ci < len(row) else ""
                for ci in value_col_indices
            ]

            # Skip completely blank rows
            if not label_text and not any(raw_vals):
                continue

            # Guard: skip stray repeated header rows inside multi-page merged tables
            if label_text.lower() in ("particulars", "") and all(is_period_header(v) for v in raw_vals if v):
                continue

            # If label_text is empty but values exist, preserve as "(Unlabeled Row)" flagged for review
            needs_review_label = False
            if not label_text:
                label_text = "(Unlabeled row)"
                needs_review_label = True

            # Check note reference if present
            note_ref = ""
            if note_col_indices:
                ni = note_col_indices[0]
                if ni < len(row) and row[ni]:
                    note_ref = normalize_space(str(row[ni]))

            parsed_cells = [parse_cell_value(v) for v in raw_vals]
            row_type = classify_row_type(label_text, parsed_cells)
            x0_val = row_x0s[r_idx] if r_idx < len(row_x0s) else None

            snippet_parts = [label_text] + [v for v in raw_vals if v]
            rows.append({
                "label": label_text,
                "cells": parsed_cells,
                "row_type": row_type,
                "indent_level": 0,
                "note_ref": note_ref,
                "source_page": page_num,
                "source_table": source_table,
                "raw_snippet": " | ".join(snippet_parts),
                "needs_review": needs_review_label or any(c.get("needs_review") for c in parsed_cells),
                "_x0": x0_val,
            })

        self._assign_indent_levels(rows)
        return {"columns": columns, "rows": rows, "method": "table"}

    # --------------------------------------------------------------------------
    # Hierarchy / Indentation Reconstruction
    # --------------------------------------------------------------------------
    def _assign_indent_levels(self, rows: List[Dict[str, Any]]) -> None:
        """
        Determines parent-child indentation dynamically using actual PDF X0 coordinates.
        Clusters distinct X0 left positions (within 3pt tolerance) into levels 0, 1, 2, ...
        Falls back to structural Abstract nesting when X0 coordinates are unavailable.
        """
        x0s = sorted(set(r["_x0"] for r in rows if r.get("_x0") is not None))
        if len(x0s) >= 2:
            # Build level buckets with 3.0pt tolerance
            buckets: List[float] = []
            for x in x0s:
                if not buckets or (x - buckets[-1]) >= 3.0:
                    buckets.append(x)
            for r in rows:
                x = r.get("_x0")
                if x is None:
                    r["indent_level"] = 0
                else:
                    # Closest bucket index
                    lvl = min(range(len(buckets)), key=lambda i: abs(x - buckets[i]))
                    r["indent_level"] = min(lvl, 6)
        else:
            # Structural fallback based on [Abstract] and Total rows
            lvl = 0
            for r in rows:
                if r["row_type"] == "abstract":
                    low = r["label"].lower()
                    if "statement of profit and loss" in low:
                        r["indent_level"] = 0
                        lvl = 1
                    else:
                        r["indent_level"] = 1
                        lvl = 2
                elif r["row_type"] == "total":
                    r["indent_level"] = max(1, lvl - 1)
                else:
                    r["indent_level"] = lvl

        for r in rows:
            r.pop("_x0", None)

    # --------------------------------------------------------------------------
    # Merge Main P&L + Companion EPS Table (e.g., XBRL Page 40 + Page 41)
    # --------------------------------------------------------------------------
    def _merge_pnl_and_eps_rows(
        self,
        main_rows: List[Dict[str, Any]],
        eps_rows: List[Dict[str, Any]],
        columns: List[Dict[str, str]],
    ) -> List[Dict[str, Any]]:
        if not eps_rows:
            return main_rows
        if not main_rows:
            return eps_rows

        # Only append EPS value rows if main table lacks actual EPS numeric values
        main_has_eps_numbers = any(
            r["row_type"] == "eps" and any(c["type"] in ("number", "percent") for c in r["cells"])
            for r in main_rows
        )
        if main_has_eps_numbers:
            return main_rows

        # Check if main table ends with empty Basic/Diluted EPS [Abstract] rows
        useful_eps = [
            r for r in eps_rows
            if not r["label"].lower().startswith("statement of profit and loss")
            and r["label"].lower() not in ("earnings per share [line items]", "earnings per share [abstract]")
        ]

        # Match indent nicely under Earnings per share [Abstract]
        eps_anchor_idx = None
        for i, r in enumerate(main_rows):
            if "earnings per share [abstract]" in r["label"].lower():
                eps_anchor_idx = i
                break

        if eps_anchor_idx is not None:
            base_indent = main_rows[eps_anchor_idx]["indent_level"]
            # Insert right after the empty Basic/Diluted [Abstract] placeholders or replace empty placeholders while keeping labels
            # Keep every row from main_rows AND add the numeric EPS rows cleanly underneath
            for er in useful_eps:
                er["indent_level"] = max(er["indent_level"], base_indent + 1)
                if er["row_type"] == "item":
                    er["row_type"] = "eps"
            # Preserve Basic / Diluted sub-rows directly under their matching placeholders if present
            basic_rows = [r for r in useful_eps if "basic" in r["label"].lower() and r["row_type"] != "abstract"]
            diluted_rows = [r for r in useful_eps if "diluted" in r["label"].lower() and r["row_type"] != "abstract"]

            out: List[Dict[str, Any]] = []
            inserted_basic = False
            inserted_diluted = False
            for r in main_rows:
                out.append(r)
                low = r["label"].lower()
                if "basic earnings per share [abstract]" in low and basic_rows and not inserted_basic:
                    for br in basic_rows:
                        br["indent_level"] = r["indent_level"] + 1
                        out.append(br)
                    inserted_basic = True
                elif "diluted earnings per share [abstract]" in low and diluted_rows and not inserted_diluted:
                    for dr in diluted_rows:
                        dr["indent_level"] = r["indent_level"] + 1
                        out.append(dr)
                    inserted_diluted = True

            # Append any remaining EPS rows not placed yet
            placed_ids = {id(x) for x in out}
            for er in useful_eps:
                if id(er) not in placed_ids and er["row_type"] != "abstract":
                    out.append(er)
            return out

        return main_rows + useful_eps

    # --------------------------------------------------------------------------
    # Finalize Rows (IDs, Section Context, Fixed Column Alignment)
    # --------------------------------------------------------------------------
    def _finalize_rows(
        self, rows: List[Dict[str, Any]], columns: List[Dict[str, str]]
    ) -> List[Dict[str, Any]]:
        col_count = max(len(columns), max((len(r["cells"]) for r in rows), default=0))
        if col_count > len(columns):
            for i in range(len(columns), col_count):
                columns.append({"label": f"Column {i + 1}", "raw_header": f"Column {i + 1}", "subtitle": ""})

        section_stack: List[Tuple[int, str]] = []
        finalized: List[Dict[str, Any]] = []
        seen_signatures: Dict[str, int] = {}

        for idx, r in enumerate(rows):
            lvl = int(r.get("indent_level", 0))
            if r["row_type"] == "abstract":
                while section_stack and section_stack[-1][0] >= lvl:
                    section_stack.pop()
                clean_sec = re.sub(r"\s*\[abstract\]\s*", "", r["label"], flags=re.I).strip()
                section_stack.append((lvl, clean_sec))
                parent_section = section_stack[-2][1] if len(section_stack) >= 2 else ""
            else:
                parent_section = section_stack[-1][1] if section_stack else "Statement of Profit and Loss"

            # Pad cells to match exact column count without inventing zeroes
            cells = list(r["cells"])
            while len(cells) < col_count:
                cells.append({"raw": "", "numeric": None, "unit": None, "type": "blank", "needs_review": False})
            cells = cells[:col_count]

            # Track exact duplicates carefully (same section + label + values) without deleting legitimate repeats
            sig = f"{parent_section.lower()}::{r['label'].lower()}::{'|'.join(c['raw'] for c in cells)}"
            seen_signatures[sig] = seen_signatures.get(sig, 0) + 1
            is_duplicate_flag = seen_signatures[sig] > 1 and r["row_type"] != "abstract"

            finalized.append({
                "id": f"row_{idx + 1}_{uuid.uuid4().hex[:6]}",
                "order": idx + 1,
                "label": r["label"],
                "cells": cells,
                "row_type": r["row_type"],
                "indent_level": lvl,
                "parent_section": parent_section,
                "note_ref": r.get("note_ref", ""),
                "source_page": r.get("source_page"),
                "source_table": r.get("source_table", "Statement of Profit and Loss"),
                "raw_snippet": r.get("raw_snippet", ""),
                "needs_review": bool(r.get("needs_review") or is_duplicate_flag),
                "review_note": "Potential duplicate row — please verify against source PDF" if is_duplicate_flag else "",
                "edited": False,
            })

        return finalized

    # --------------------------------------------------------------------------
    # Arithmetic & Integrity Validation
    # --------------------------------------------------------------------------
    def _validate_extraction(
        self,
        rows: List[Dict[str, Any]],
        columns: List[Dict[str, str]],
        metadata: Dict[str, str],
        warnings: List[str],
        detection: Dict[str, Any],
    ) -> Dict[str, Any]:
        checks: List[Dict[str, Any]] = []
        tolerance = 0.05  # rounding tolerance

        def find_row(pattern: str, exclude_section: Optional[str] = None) -> Optional[Dict[str, Any]]:
            rx = re.compile(pattern, re.I)
            for r in rows:
                if exclude_section and exclude_section.lower() in r.get("parent_section", "").lower():
                    continue
                if rx.search(r["label"]) and any(c["type"] == "number" for c in r["cells"]):
                    return r
            return None

        def num(row: Optional[Dict[str, Any]], col_idx: int) -> Optional[float]:
            if not row or col_idx >= len(row["cells"]):
                return None
            return row["cells"][col_idx]["numeric"]

        rev = find_row(r"^revenue from operations$")
        oth_inc = find_row(r"^other income$")
        tot_inc = find_row(r"^total (?:income|revenue)$")
        tot_exp = find_row(r"^total expenses$")
        pbt_ex = find_row(r"^profit before exceptional")
        pbt = find_row(r"^(?:total\s+)?profit\s*(?:\(loss\))?\s*before tax$")
        curr_tax = find_row(r"^current tax$")
        def_tax = find_row(r"^deferred tax$")
        tot_tax = find_row(r"^total tax expense$")
        pat = find_row(r"^(?:total\s+)?profit\s*(?:\(loss\))?\s*for\s*(?:the\s+)?period$")

        for ci, col in enumerate(columns):
            cname = col["label"]

            # Check 1: Revenue + Other Income = Total Income
            v_rev, v_oth, v_ti = num(rev, ci), num(oth_inc, ci), num(tot_inc, ci)
            if v_rev is not None and v_oth is not None and v_ti is not None:
                diff = round((v_rev + v_oth) - v_ti, 4)
                checks.append({
                    "name": f"Total Income ({cname})",
                    "formula": "Revenue from operations + Other income = Total income",
                    "expected": round(v_ti, 2),
                    "computed": round(v_rev + v_oth, 2),
                    "diff": diff,
                    "status": "PASS" if abs(diff) <= tolerance else "REVIEW",
                })

            # Check 2: Total Income - Total Expenses = PBT (before exceptional)
            v_te = num(tot_exp, ci)
            v_pbt_ex = num(pbt_ex, ci)
            v_pbt = num(pbt, ci)
            target_pbt = v_pbt_ex if v_pbt_ex is not None else v_pbt
            if v_ti is not None and v_te is not None and target_pbt is not None:
                diff = round((v_ti - v_te) - target_pbt, 4)
                checks.append({
                    "name": f"Profit Before Tax ({cname})",
                    "formula": "Total income − Total expenses = Profit before tax",
                    "expected": round(target_pbt, 2),
                    "computed": round(v_ti - v_te, 2),
                    "diff": diff,
                    "status": "PASS" if abs(diff) <= tolerance else "REVIEW",
                })

            # Check 3: Current Tax + Deferred Tax = Total Tax Expense
            v_ct, v_dt, v_tt = num(curr_tax, ci), num(def_tax, ci), num(tot_tax, ci)
            if v_ct is not None and v_dt is not None and v_tt is not None:
                diff = round((v_ct + v_dt) - v_tt, 4)
                checks.append({
                    "name": f"Total Tax Expense ({cname})",
                    "formula": "Current tax + Deferred tax = Total tax expense",
                    "expected": round(v_tt, 2),
                    "computed": round(v_ct + v_dt, 2),
                    "diff": diff,
                    "status": "PASS" if abs(diff) <= tolerance else "REVIEW",
                })

            # Check 4: PBT - Total Tax = Profit for period
            v_pat = num(pat, ci)
            if v_pbt is not None and v_tt is not None and v_pat is not None:
                diff = round((v_pbt - v_tt) - v_pat, 4)
                checks.append({
                    "name": f"Profit for Period ({cname})",
                    "formula": "Profit before tax − Total tax expense = Profit for period",
                    "expected": round(v_pat, 2),
                    "computed": round(v_pbt - v_tt, 2),
                    "diff": diff,
                    "status": "PASS" if abs(diff) <= tolerance else "REVIEW",
                })

        review_count = sum(1 for r in rows if r.get("needs_review"))
        failed_checks = [c for c in checks if c["status"] != "PASS"]
        numeric_rows = sum(1 for r in rows if any(c["type"] in ("number", "percent") for c in r["cells"]))

        # Determine overall extraction status
        if numeric_rows == 0:
            status = "FAILED"
        elif failed_checks or review_count > 0 or warnings:
            status = "NEEDS_REVIEW"
        elif numeric_rows < 6:
            status = "PARTIAL"
        else:
            status = "SUCCESS"

        return {
            "status": status,
            "checks": checks,
            "warnings": warnings,
            "review_row_count": review_count,
            "failed_check_count": len(failed_checks),
            "numeric_row_count": numeric_rows,
            "detection_debug": detection.get("top_scores", [])[:5],
        }

    # --------------------------------------------------------------------------
    # Optional OCR Fallback for Scanned / Image-Only PDFs
    # --------------------------------------------------------------------------
    def _ocr_detect_and_extract(
        self,
        doc: pymupdf.Document,
        metadata: Dict[str, str],
        filename: str,
        progress_fn: Callable[[int, str], None],
    ) -> Optional[Dict[str, Any]]:
        if not HAS_TESSERACT:
            return None
        candidate_pages: List[int] = []
        ocr_texts: Dict[int, str] = {}
        # Sample up to first 60 pages at low DPI to detect P&L
        limit = min(len(doc), 60)
        for i in range(limit):
            pix = doc[i].get_pixmap(dpi=120)
            img = Image.open(_io.BytesIO(pix.tobytes("png")))
            txt = pytesseract.image_to_string(img) or ""
            ocr_texts[i + 1] = txt
            low = txt.lower()
            if ("statement of profit and loss" in low or "income statement" in low) and (
                "revenue from operations" in low or "total income" in low or "profit before tax" in low
            ):
                candidate_pages.append(i + 1)

        if not candidate_pages:
            return None

        # Basic OCR line-item extraction (marked NEEDS_REVIEW for human verification)
        rows: List[Dict[str, Any]] = []
        for p_num in candidate_pages[:2]:
            for line in ocr_texts[p_num].splitlines():
                ln = normalize_space(line)
                if len(ln) < 3:
                    continue
                m = re.match(r"^(.*?)\s+([\(\-]?\d[\d,]*\.?\d*[\)]?)\s+([\(\-]?\d[\d,]*\.?\d*[\)]?)$", ln)
                if m:
                    label, v1, v2 = m.group(1).strip(), m.group(2).strip(), m.group(3).strip()
                    cells = [parse_cell_value(v1), parse_cell_value(v2)]
                    rows.append({
                        "label": label,
                        "cells": cells,
                        "row_type": classify_row_type(label, cells),
                        "indent_level": 0,
                        "source_page": p_num,
                        "source_table": "OCR Statement of Profit and Loss",
                        "raw_snippet": ln,
                        "needs_review": True,
                    })

        if not rows:
            return None

        columns = [
            {"label": "Period 1", "raw_header": "Period 1", "subtitle": "Verify from PDF"},
            {"label": "Period 2", "raw_header": "Period 2", "subtitle": "Verify from PDF"},
        ]
        final_rows = self._finalize_rows(rows, columns)
        return {
            "source_filename": filename,
            "total_pages": len(doc),
            "status": "NEEDS_REVIEW",
            "status_label": self._status_label("NEEDS_REVIEW"),
            "metadata": metadata,
            "columns": columns,
            "rows": final_rows,
            "detected_pages": candidate_pages,
            "primary_pages": candidate_pages,
            "eps_pages": [],
            "extraction_methods": ["tesseract_ocr"],
            "validation": {
                "status": "NEEDS_REVIEW",
                "checks": [],
                "warnings": ["Extracted via OCR from a scanned PDF — please verify every figure against the source page."],
                "review_row_count": len(final_rows),
                "failed_check_count": 0,
                "numeric_row_count": len(final_rows),
            },
            "summary": {
                "total_rows": len(final_rows),
                "numeric_rows": len(final_rows),
                "abstract_rows": 0,
                "review_rows": len(final_rows),
                "column_count": 2,
                "checks_passed": 0,
                "checks_total": 0,
            },
            "extracted_at": datetime.now(timezone.utc).isoformat(),
        }

    def _status_label(self, status: str) -> str:
        return {
            "SUCCESS": "Successfully Extracted",
            "PARTIAL": "Partially Extracted",
            "NEEDS_REVIEW": "Needs Review",
            "FAILED": "Extraction Failed",
        }.get(status, status)

    def _failed_result(
        self,
        filename: str,
        total_pages: int,
        message: str,
        metadata: Optional[Dict[str, str]] = None,
        detected_pages: Optional[List[int]] = None,
        extraction_method: str = "none",
    ) -> Dict[str, Any]:
        return {
            "source_filename": filename,
            "total_pages": total_pages,
            "status": "FAILED",
            "status_label": "Extraction Failed",
            "error_message": message,
            "metadata": metadata or {
                "company_name": "Not Specified",
                "cin": "Not Specified",
                "financial_year": "Not Specified",
                "report_type": "Not Specified",
                "currency": "Not Specified",
                "unit": "Not Specified",
                "source_filename": filename,
            },
            "columns": [],
            "rows": [],
            "detected_pages": detected_pages or [],
            "primary_pages": [],
            "eps_pages": [],
            "extraction_methods": [extraction_method],
            "validation": {
                "status": "FAILED",
                "checks": [],
                "warnings": [message],
                "review_row_count": 0,
                "failed_check_count": 0,
                "numeric_row_count": 0,
            },
            "summary": {
                "total_rows": 0,
                "numeric_rows": 0,
                "abstract_rows": 0,
                "review_rows": 0,
                "column_count": 0,
                "checks_passed": 0,
                "checks_total": 0,
            },
            "extracted_at": datetime.now(timezone.utc).isoformat(),
        }

    def render_page_preview(self, pdf_path: str, page_num: int, dpi: int = 135) -> bytes:
        doc = pymupdf.open(pdf_path)
        try:
            idx = max(0, min(page_num - 1, len(doc) - 1))
            pix = doc[idx].get_pixmap(dpi=dpi)
            return pix.tobytes("png")
        finally:
            doc.close()
