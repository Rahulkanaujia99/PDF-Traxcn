"""
Figures Extractor Engine for Doclear
------------------------------------
Independent selective financial metric extraction engine supporting:
- Statement of Profit and Loss ([210000] / generic)
- Balance Sheet ([110000] / generic)
- Cash Flow Statement ([310000] / [320000] / generic)
- Notes to Accounts ([401100], [401200], [500100], [500200], generic tables)
- Dynamic multi-year alignment by canonical FY key (never hardcoded years/cols)
- Exact reported value lookup + transparent derived calculations (EBITDA, EBIT,
  margins, COGS, Gross Profit, Total Liabilities, Total Debt) clearly marked as
  "Calculated" with formula & source components disclosed
- Custom metric fuzzy/synonym search across the entire document
- Ambiguity preservation (candidates list for analyst review)
- Source verification page preview with PyMuPDF bounding-box highlighting
"""

import io
import logging
import re
import threading
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

import pymupdf

from financial_extractor import (
    CIN_REGEX,
    DATE_RANGE_REGEX,
    FinancialExtractor,
    LONG_DATE_REGEX,
    SINGLE_DATE_REGEX,
    YEAR_SPAN_REGEX,
    normalize_space,
    normalize_unit_name,
    parse_cell_value,
    parse_period_label,
)

logger = logging.getLogger("figures_extractor")

try:
    import pytesseract
    from PIL import Image
    HAS_TESSERACT = True
except ImportError:
    HAS_TESSERACT = False


# ==============================================================================
# Canonical Metric Catalog (aligned with UI categories)
# ==============================================================================
# Priority: primary statements (P&L / Balance Sheet / Cash Flow) ALWAYS beat Notes
# and narrative commentary (Directors' Report / Auditors' Report).

METRIC_CATALOG: List[Dict[str, Any]] = [
    # --- Revenue & Income ---
    {
        "id": "revenue_from_operations",
        "label": "Revenue from Operations",
        "category": "Revenue & Income",
        "preferred_sections": ["pnl"],
        "patterns": [
            r"^revenue\s+from\s+operations$",
            r"^total\s+revenue\s+from\s+operations$",
            r"^income\s+from\s+operations$",
            r"^net\s+sales$",
            r"^turnover$",
            r"^operating\s+revenue$",
        ],
    },
    {
        "id": "total_revenue",
        "label": "Total Revenue",
        "category": "Revenue & Income",
        "preferred_sections": ["pnl"],
        "patterns": [
            r"^total\s+revenue$",
            r"^total\s+income$",
            r"^total\s+revenue\s+from\s+operations\s+and\s+other\s+income$",
        ],
    },
    {
        "id": "other_income",
        "label": "Other Income",
        "category": "Revenue & Income",
        "preferred_sections": ["pnl"],
        "patterns": [
            r"^other\s+income$",
            r"^non[- ]?operating\s+income$",
            r"^miscellaneous\s+income$",
        ],
    },
    {
        "id": "gross_revenue",
        "label": "Gross Revenue",
        "category": "Revenue & Income",
        "preferred_sections": ["pnl", "notes"],
        "patterns": [
            r"^gross\s+revenue$",
            r"^gross\s+turnover$",
            r"^revenue\s+from\s+operations\s*\(?gross\)?$",
            r"^gross\s+sales$",
        ],
    },
    # --- Profitability ---
    {
        "id": "gross_profit",
        "label": "Gross Profit",
        "category": "Profitability",
        "preferred_sections": ["pnl"],
        "patterns": [
            r"^gross\s+profit$",
            r"^gross\s+margin\s*\(amount\)$",
        ],
        "derived": "gross_profit",
    },
    {
        "id": "gross_profit_margin",
        "label": "Gross Profit Margin",
        "category": "Profitability",
        "preferred_sections": ["pnl"],
        "patterns": [
            r"^gross\s+profit\s+margin",
            r"^gross\s+margin\s*\(?%?\)?$",
        ],
        "derived": "gross_profit_margin",
        "is_percent": True,
    },
    {
        "id": "ebitda",
        "label": "EBITDA",
        "category": "Profitability",
        "preferred_sections": ["pnl", "notes"],
        "patterns": [
            r"^ebitda$",
            r"^earnings\s+before\s+interest,?\s+tax(?:es)?,?\s+depreciation\s+and\s+amorti[sz]ation$",
            r"^operating\s+profit\s+before\s+depreciation",
        ],
        "derived": "ebitda",
    },
    {
        "id": "ebitda_margin",
        "label": "EBITDA Margin",
        "category": "Profitability",
        "preferred_sections": ["pnl", "notes"],
        "patterns": [
            r"^ebitda\s+margin",
        ],
        "derived": "ebitda_margin",
        "is_percent": True,
    },
    {
        "id": "ebit",
        "label": "EBIT",
        "category": "Profitability",
        "preferred_sections": ["pnl", "notes"],
        "patterns": [
            r"^ebit$",
            r"^earnings\s+before\s+interest\s+and\s+tax(?:es)?$",
            r"^operating\s+profit$",
            r"^profit\s+before\s+finance\s+costs\s+and\s+tax$",
        ],
        "derived": "ebit",
    },
    {
        "id": "ebit_margin",
        "label": "EBIT Margin",
        "category": "Profitability",
        "preferred_sections": ["pnl", "notes"],
        "patterns": [
            r"^ebit\s+margin",
            r"^operating\s+profit\s+margin",
        ],
        "derived": "ebit_margin",
        "is_percent": True,
    },
    {
        "id": "pbt",
        "label": "Profit Before Tax (PBT)",
        "category": "Profitability",
        "preferred_sections": ["pnl"],
        "patterns": [
            r"^total\s+profit\s*(?:\(loss\))?\s*before\s+tax$",
            r"^profit\s*(?:\(loss\))?\s*before\s+tax$",
            r"^profit\s*/\s*\(loss\)\s*before\s+tax$",
            r"^profit\s+before\s+income\s+tax$",
            r"^pbt$",
        ],
    },
    {
        "id": "pat",
        "label": "Profit After Tax (PAT)",
        "category": "Profitability",
        "preferred_sections": ["pnl"],
        "patterns": [
            r"^total\s+profit\s*(?:\(loss\))?\s*for\s+(?:the\s+)?period$",
            r"^profit\s*(?:\(loss\))?\s*for\s+(?:the\s+)?(?:period|year)$",
            r"^profit\s+after\s+tax$",
            r"^net\s+profit\s*(?:\(loss\))?\s*(?:for\s+the\s+(?:period|year)|after\s+tax)?$",
            r"^total\s+profit\s*(?:\(loss\))?\s*for\s+(?:the\s+)?period\s+from\s+continuing\s+operations$",
            r"^pat$",
        ],
    },
    {
        "id": "net_profit_margin",
        "label": "Net Profit Margin",
        "category": "Profitability",
        "preferred_sections": ["pnl", "notes"],
        "patterns": [
            r"^net\s+profit\s+margin",
            r"^net\s+profit\s+ratio",
            r"^pat\s+margin",
        ],
        "derived": "net_profit_margin",
        "is_percent": True,
    },
    {
        "id": "pbt_before_exceptional",
        "label": "Profit Before Exceptional Items and Tax",
        "category": "Profitability",
        "preferred_sections": ["pnl"],
        "patterns": [
            r"^profit\s*(?:\(loss\))?\s*before\s+exceptional\s+(?:and\s+extraordinary\s+)?items\s+and\s+tax$",
            r"^profit\s+before\s+exceptional\s+items",
        ],
    },
    # --- Expenses ---
    {
        "id": "cogs",
        "label": "Cost of Goods Sold (COGS)",
        "category": "Expenses",
        "preferred_sections": ["pnl", "notes"],
        "patterns": [
            r"^cost\s+of\s+goods\s+sold$",
            r"^cost\s+of\s+sales$",
            r"^cost\s+of\s+revenue$",
            r"^cogs$",
        ],
        "derived": "cogs",
    },
    {
        "id": "cost_of_materials",
        "label": "Cost of Materials Consumed",
        "category": "Expenses",
        "preferred_sections": ["pnl", "notes"],
        "patterns": [
            r"^cost\s+of\s+materials?\s+consumed$",
            r"^raw\s+materials?\s+consumed$",
        ],
    },
    {
        "id": "purchases_stock_in_trade",
        "label": "Purchases of Stock-in-Trade",
        "category": "Expenses",
        "preferred_sections": ["pnl", "notes"],
        "patterns": [
            r"^purchases?\s+of\s+stock[- ]in[- ]trade$",
            r"^purchase\s+of\s+traded\s+goods$",
        ],
    },
    {
        "id": "changes_in_inventories",
        "label": "Changes in Inventories",
        "category": "Expenses",
        "preferred_sections": ["pnl"],
        "patterns": [
            r"^changes?\s+in\s+inventories\s+of\s+finished\s+goods",
            r"^changes?\s+in\s+inventories$",
            r"^\(increase\)\s*/?\s*decrease\s+in\s+inventories",
        ],
    },
    {
        "id": "employee_benefit",
        "label": "Employee Benefit Expenses",
        "category": "Expenses",
        "preferred_sections": ["pnl", "notes"],
        "patterns": [
            r"^employee\s+benefits?\s+expenses?$",
            r"^staff\s+(?:cost|expenses)$",
            r"^salaries?\s+and\s+wages$",
        ],
    },
    {
        "id": "finance_costs",
        "label": "Finance Costs",
        "category": "Expenses",
        "preferred_sections": ["pnl", "notes"],
        "patterns": [
            r"^finance\s+costs?$",
            r"^financial\s+charges$",
            r"^interest\s+expense$",
            r"^borrowing\s+costs?$",
        ],
    },
    {
        "id": "depreciation_amortisation",
        "label": "Depreciation and Amortisation",
        "category": "Expenses",
        "preferred_sections": ["pnl", "notes"],
        "patterns": [
            r"^depreciation,?\s+(?:depletion\s+)?and\s+amorti[sz]ation\s+expenses?$",
            r"^depreciation\s+and\s+amorti[sz]ation$",
            r"^depreciation,?\s+amorti[sz]ation\s+and\s+impairment",
        ],
    },
    {
        "id": "other_expenses",
        "label": "Other Expenses",
        "category": "Expenses",
        "preferred_sections": ["pnl", "notes"],
        "patterns": [
            r"^other\s+expenses?$",
            r"^total\s+other\s+expenses?$",
        ],
    },
    {
        "id": "total_expenses",
        "label": "Total Expenses",
        "category": "Expenses",
        "preferred_sections": ["pnl"],
        "patterns": [
            r"^total\s+expenses?$",
            r"^total\s+expenditure$",
        ],
    },
    # --- Balance Sheet Metrics ---
    {
        "id": "total_assets",
        "label": "Total Assets",
        "category": "Balance Sheet Metrics",
        "preferred_sections": ["balance_sheet"],
        "patterns": [
            r"^total\s+assets$",
        ],
    },
    {
        "id": "current_assets",
        "label": "Current Assets",
        "category": "Balance Sheet Metrics",
        "preferred_sections": ["balance_sheet"],
        "patterns": [
            r"^total\s+current\s+assets$",
            r"^current\s+assets$",
        ],
    },
    {
        "id": "non_current_assets",
        "label": "Non-Current Assets",
        "category": "Balance Sheet Metrics",
        "preferred_sections": ["balance_sheet"],
        "patterns": [
            r"^total\s+non[- ]?current\s+assets$",
            r"^non[- ]?current\s+assets$",
        ],
    },
    {
        "id": "current_liabilities",
        "label": "Current Liabilities",
        "category": "Balance Sheet Metrics",
        "preferred_sections": ["balance_sheet"],
        "patterns": [
            r"^total\s+current\s+liabilities$",
            r"^current\s+liabilities$",
        ],
    },
    {
        "id": "non_current_liabilities",
        "label": "Non-Current Liabilities",
        "category": "Balance Sheet Metrics",
        "preferred_sections": ["balance_sheet"],
        "patterns": [
            r"^total\s+non[- ]?current\s+liabilities$",
            r"^non[- ]?current\s+liabilities$",
        ],
    },
    {
        "id": "total_liabilities",
        "label": "Total Liabilities",
        "category": "Balance Sheet Metrics",
        "preferred_sections": ["balance_sheet"],
        "patterns": [
            r"^total\s+liabilities$",
        ],
        "derived": "total_liabilities",
    },
    {
        "id": "shareholders_equity",
        "label": "Shareholders' Equity",
        "category": "Balance Sheet Metrics",
        "preferred_sections": ["balance_sheet"],
        "patterns": [
            r"^total\s+equity$",
            r"^total\s+equity\s+attributable\s+to\s+owners\s+of\s+parent$",
            r"^total\s+shareholders'?\s+(?:equity|funds)$",
            r"^shareholders'?\s+funds$",
            r"^net\s+worth$",
        ],
    },
    {
        "id": "total_debt",
        "label": "Total Debt",
        "category": "Balance Sheet Metrics",
        "preferred_sections": ["balance_sheet", "notes"],
        "patterns": [
            r"^total\s+debt$",
            r"^total\s+borrowings?$",
        ],
        "derived": "total_debt",
    },
    {
        "id": "trade_receivables",
        "label": "Trade Receivables",
        "category": "Balance Sheet Metrics",
        "preferred_sections": ["balance_sheet", "notes"],
        "patterns": [
            r"^trade\s+receivables,?\s*current$",
            r"^trade\s+receivables$",
            r"^sundry\s+debtors$",
            r"^accounts?\s+receivables?$",
        ],
    },
    {
        "id": "inventories",
        "label": "Inventories",
        "category": "Balance Sheet Metrics",
        "preferred_sections": ["balance_sheet", "notes"],
        "patterns": [
            r"^inventories$",
            r"^total\s+inventories$",
        ],
    },
    {
        "id": "cash_and_equivalents",
        "label": "Cash and Cash Equivalents",
        "category": "Balance Sheet Metrics",
        "preferred_sections": ["balance_sheet", "cash_flow"],
        "patterns": [
            r"^cash\s+and\s+cash\s+equivalents$",
            r"^cash\s+and\s+bank\s+balances$",
            r"^cash\s+and\s+cash\s+equivalents\s+cash\s+flow\s+statement",
        ],
    },
    # --- Cash Flow Metrics ---
    {
        "id": "cfo",
        "label": "Cash Flow from Operating Activities",
        "category": "Cash Flow Metrics",
        "preferred_sections": ["cash_flow"],
        "patterns": [
            r"^net\s+cash\s+flows?\s+from\s*(?:\(used\s+in\))?\s*operating\s+activities$",
            r"^net\s+cash\s+(?:generated\s+from|from|used\s+in)\s+operating\s+activities",
            r"^cash\s+flows?\s+from\s+operating\s+activities$",
        ],
    },
    {
        "id": "cfi",
        "label": "Cash Flow from Investing Activities",
        "category": "Cash Flow Metrics",
        "preferred_sections": ["cash_flow"],
        "patterns": [
            r"^net\s+cash\s+flows?\s+from\s*(?:\(used\s+in\))?\s*investing\s+activities$",
            r"^net\s+cash\s+(?:generated\s+from|from|used\s+in)\s+investing\s+activities",
            r"^cash\s+flows?\s+from\s+investing\s+activities$",
        ],
    },
    {
        "id": "cff",
        "label": "Cash Flow from Financing Activities",
        "category": "Cash Flow Metrics",
        "preferred_sections": ["cash_flow"],
        "patterns": [
            r"^net\s+cash\s+flows?\s+from\s*(?:\(used\s+in\))?\s*financing\s+activities$",
            r"^net\s+cash\s+(?:generated\s+from|from|used\s+in)\s+financing\s+activities",
            r"^cash\s+flows?\s+from\s+financing\s+activities$",
        ],
    },
    {
        "id": "net_cash_flow",
        "label": "Net Cash Flow",
        "category": "Cash Flow Metrics",
        "preferred_sections": ["cash_flow"],
        "patterns": [
            r"^net\s+increase\s*\(?decrease\)?\s+in\s+cash\s+and\s+cash\s+equivalents$",
            r"^net\s+increase\s*\(?decrease\)?\s+in\s+cash\s+and\s+cash\s+equivalents\s+before\s+effect",
            r"^net\s+cash\s+flow$",
        ],
    },
    # --- Other Metrics ---
    {
        "id": "basic_eps",
        "label": "Basic Earnings Per Share",
        "category": "Other Metrics",
        "preferred_sections": ["pnl", "notes"],
        "patterns": [
            r"^total\s+basic\s+earnings\s*\(?loss\)?\s*per\s+share$",
            r"^basic\s+earnings\s*\(?loss\)?\s*per\s+share\s+from\s+continuing\s+operations$",
            r"^basic\s+earnings\s*\(?loss\)?\s*per\s+share$",
            r"^basic\s+eps$",
        ],
    },
    {
        "id": "diluted_eps",
        "label": "Diluted Earnings Per Share",
        "category": "Other Metrics",
        "preferred_sections": ["pnl", "notes"],
        "patterns": [
            r"^total\s+diluted\s+earnings\s*\(?loss\)?\s*per\s+share$",
            r"^diluted\s+earnings\s*\(?loss\)?\s*per\s+share\s+from\s+continuing\s+operations$",
            r"^diluted\s+earnings\s*\(?loss\)?\s*per\s+share$",
            r"^diluted\s+eps$",
        ],
    },
    {
        "id": "tax_expense",
        "label": "Tax Expense",
        "category": "Other Metrics",
        "preferred_sections": ["pnl", "notes"],
        "patterns": [
            r"^total\s+tax\s+expenses?$",
            r"^tax\s+expenses?$",
            r"^income\s+tax\s+expenses?$",
        ],
    },
    {
        "id": "current_tax",
        "label": "Current Tax",
        "category": "Other Metrics",
        "preferred_sections": ["pnl", "notes"],
        "patterns": [
            r"^current\s+tax$",
            r"^current\s+income\s+tax$",
        ],
    },
    {
        "id": "deferred_tax",
        "label": "Deferred Tax",
        "category": "Other Metrics",
        "preferred_sections": ["pnl", "notes"],
        "patterns": [
            r"^deferred\s+tax$",
            r"^deferred\s+income\s+tax$",
        ],
    },
    {
        "id": "depreciation",
        "label": "Depreciation",
        "category": "Other Metrics",
        "preferred_sections": ["pnl", "notes"],
        "patterns": [
            r"^depreciation\s+(?:expense|on\s+property|on\s+tangible)$",
            r"^depreciation,?\s+(?:depletion\s+)?and\s+amorti[sz]ation\s+expenses?$",
            r"^depreciation\s+and\s+amorti[sz]ation$",
            r"^depreciation$",
        ],
    },
]

METRIC_BY_ID: Dict[str, Dict[str, Any]] = {m["id"]: m for m in METRIC_CATALOG}

# Custom metric synonym hints to boost semantic recall
SYNONYM_GROUPS: List[List[str]] = [
    ["royalty", "royalties", "technical know-how", "licence fee", "license fee"],
    ["selling and distribution", "selling & distribution", "marketing expenses", "advertising", "sales promotion"],
    ["research and development", "research & development", "r&d", "r & d"],
    ["foreign exchange", "forex", "exchange gain", "exchange loss", "exchange differences", "fx gain", "fx loss"],
    ["impairment", "impairment loss", "write off", "write-off", "written off"],
    ["capital expenditure", "capex", "purchase of property, plant and equipment", "additions to fixed assets"],
    ["borrowings", "debt", "loans", "long term borrowings", "short term borrowings"],
    ["csr", "corporate social responsibility"],
    ["dividend", "dividends paid", "proposed dividend"],
    ["lease", "lease liabilities", "right-of-use", "rou"],
]

SECTION_DISPLAY_NAMES = {
    "pnl": "Statement of Profit and Loss",
    "balance_sheet": "Balance Sheet",
    "cash_flow": "Cash Flow Statement",
    "notes": "Notes to Accounts",
    "other": "Financial Disclosures",
}

# Stopwords for custom metric token overlap
_STOPWORDS = {
    "of", "and", "or", "the", "in", "on", "to", "for", "from", "by", "with", "a", "an",
    "net", "total", "per", "other", "all", "under", "as", "at", "during", "year", "period",
}


def _clean_label(text: str) -> str:
    s = normalize_space(text or "").lower()
    s = re.sub(r"\[abstract\]|\[line items\]|\[table\]|\[textblock\]", "", s, flags=re.I)
    s = re.sub(r"\s+", " ", s).strip(" :-•.")
    return s


def _canonical_fy_key(raw_header: str) -> str:
    """
    Maps any period header format to a canonical FY key so figures across
    P&L ('01/04/2021 to 31/03/2022'), Balance Sheet ('31/03/2022'), and
    Cash Flow ('FY 2021-22') align into the exact same column.
    """
    parsed = parse_period_label(raw_header)
    lbl = parsed.get("label", "").strip()
    if re.match(r"^FY\d{4}-\d{2}$", lbl):
        return lbl
    # Handle single balance sheet dates like "31/03/2022" or "31 March 2022"
    m_d = re.search(r"(\d{1,2})[/\-.](\d{1,2})[/\-.](20\d{2})", raw_header)
    if m_d:
        day, month, yr = int(m_d.group(1)), int(m_d.group(2)), int(m_d.group(3))
        if month <= 3:
            return f"FY{yr - 1}-{str(yr)[-2:]}"
        return f"FY{yr}-{str(yr + 1)[-2:]}"
    m_long = re.search(
        r"(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*,?\s+(20\d{2})",
        raw_header,
        re.I,
    )
    if m_long:
        mon = m_long.group(1).lower()[:3]
        yr = int(m_long.group(2))
        if mon in ("jan", "feb", "mar"):
            return f"FY{yr - 1}-{str(yr)[-2:]}"
        return f"FY{yr}-{str(yr + 1)[-2:]}"
    return lbl or normalize_space(raw_header)


def _fy_sort_key(fy: str) -> Tuple[int, str]:
    m = re.match(r"^FY(\d{4})-(\d{2})$", fy)
    if m:
        return (-int(m.group(1)), fy)
    return (0, fy)


def _format_num(val: float, decimals: int = 2) -> str:
    return f"{val:,.{decimals}f}"


def _tokenize(text: str) -> set:
    words = re.findall(r"[a-z0-9]+", _clean_label(text))
    return {w for w in words if len(w) > 1 and w not in _STOPWORDS}


class FiguresExtractor:
    """
    Independent selective financial figures extractor built on top of Doclear's
    reusable PyMuPDF / multi-strategy table utilities.
    """

    def __init__(self) -> None:
        self._base = FinancialExtractor()

    @staticmethod
    def get_metric_catalog() -> List[Dict[str, Any]]:
        """Public catalog sent to the frontend UI (excludes internal regexes)."""
        return [
            {
                "id": m["id"],
                "label": m["label"],
                "category": m["category"],
                "is_derived_capable": bool(m.get("derived")),
                "is_percent": bool(m.get("is_percent")),
            }
            for m in METRIC_CATALOG
            # Exclude internal helper row from selectable UI checklist unless desired
            if m["id"] != "changes_in_inventories"
        ]

    # --------------------------------------------------------------------------
    # Public Extraction API
    # --------------------------------------------------------------------------
    def extract_figures(
        self,
        pdf_path: str,
        source_filename: str,
        selected_metric_ids: List[str],
        custom_metrics: Optional[List[str]] = None,
        progress_callback: Optional[Callable[[int, str], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
        custom_metrics = [normalize_space(c) for c in (custom_metrics or []) if normalize_space(c)]

        def _prog(pct: int, msg: str) -> None:
            if progress_callback:
                progress_callback(pct, msg)

        _prog(5, "Opening PDF and scanning document structure...")
        doc = pymupdf.open(pdf_path)
        try:
            total_pages = len(doc)
            page_texts: List[str] = []
            scanned_pages: List[int] = []
            for idx in range(total_pages):
                if cancel_event and cancel_event.is_set():
                    return self._failed_result(source_filename, total_pages, "Extraction cancelled.")
                txt = doc[idx].get_text("text") or ""
                page_texts.append(txt)
                if len(txt.strip()) < 40:
                    scanned_pages.append(idx + 1)

            is_mostly_scanned = len(scanned_pages) > max(1, int(total_pages * 0.85))
            if is_mostly_scanned and not HAS_TESSERACT:
                return self._failed_result(
                    source_filename,
                    total_pages,
                    "This PDF appears to be scanned/image-based. Install Tesseract OCR (pytesseract + Tesseract binary) to extract figures from scanned PDFs.",
                )

            _prog(16, "Identifying company metadata and reporting units...")
            metadata = self._base._extract_metadata(doc, page_texts, source_filename)

            _prog(26, "Locating Balance Sheet, Profit & Loss, Cash Flow & Notes...")
            sections = self._detect_all_statement_pages(page_texts, scanned_pages)

            # Parse structured rows from primary statements
            statement_rows: Dict[str, List[Dict[str, Any]]] = {
                "pnl": [],
                "balance_sheet": [],
                "cash_flow": [],
                "notes": [],
            }
            all_fy_keys: List[str] = []

            def _record_fys(cols: List[Dict[str, str]]) -> None:
                for c in cols:
                    raw = c.get("subtitle") or c.get("raw_header") or c.get("label") or ""
                    fy = _canonical_fy_key(raw)
                    if fy and fy not in ("Column 1", "Column 2", "Period 1") and not fy.startswith("Column "):
                        if fy not in all_fy_keys:
                            all_fy_keys.append(fy)

            # 1. Statement of Profit & Loss (reuse battle-tested extractor)
            pnl_pages = sections["pnl"]
            eps_pages = sections["eps"]
            if pnl_pages:
                _prog(38, f"Parsing Statement of Profit and Loss (p.{', '.join(map(str, pnl_pages))})...")
                cols: List[Dict[str, str]] = []
                for p_num in pnl_pages:
                    ext = self._base._extract_page_pnl_tables(pdf_path, doc, p_num, cols, table_role="main")
                    if ext.get("columns") and len(ext["columns"]) >= len(cols):
                        cols = ext["columns"]
                    if ext.get("rows"):
                        _record_fys(ext.get("columns") or cols)
                        for r in ext["rows"]:
                            statement_rows["pnl"].append(self._tag_row(r, "pnl", ext.get("columns") or cols))
                    u, curr = self._base._extract_unit_and_currency_from_text(page_texts[p_num - 1])
                    if u and metadata.get("unit") == "Not Specified":
                        metadata["unit"] = u
                    if curr and metadata.get("currency") == "Not Specified":
                        metadata["currency"] = curr

                # Companion EPS tables (e.g., XBRL page 40)
                for p_num in eps_pages:
                    ext_eps = self._base._extract_page_pnl_tables(pdf_path, doc, p_num, cols, table_role="eps")
                    if ext_eps.get("rows"):
                        _record_fys(ext_eps.get("columns") or cols)
                        for r in ext_eps["rows"]:
                            statement_rows["pnl"].append(self._tag_row(r, "pnl", ext_eps.get("columns") or cols))

            # 2. Balance Sheet
            bs_pages = sections["balance_sheet"]
            if bs_pages:
                _prog(52, f"Parsing Balance Sheet (p.{', '.join(map(str, bs_pages))})...")
                bs_cols: List[Dict[str, str]] = []
                for p_num in bs_pages:
                    rows, c_out = self._extract_generic_statement_page(doc, p_num, bs_cols, section_hint="balance_sheet")
                    if c_out and len(c_out) >= len(bs_cols):
                        bs_cols = c_out
                    if rows:
                        _record_fys(c_out or bs_cols)
                        for r in rows:
                            statement_rows["balance_sheet"].append(self._tag_row(r, "balance_sheet", c_out or bs_cols))

            # 3. Cash Flow Statement
            cf_pages = sections["cash_flow"]
            if cf_pages:
                _prog(64, f"Parsing Cash Flow Statement (p.{', '.join(map(str, cf_pages))})...")
                cf_cols: List[Dict[str, str]] = []
                for p_num in cf_pages:
                    rows, c_out = self._extract_generic_statement_page(doc, p_num, cf_cols, section_hint="cash_flow")
                    if c_out and len(c_out) >= len(cf_cols):
                        cf_cols = c_out
                    if rows:
                        _record_fys(c_out or cf_cols)
                        for r in rows:
                            statement_rows["cash_flow"].append(self._tag_row(r, "cash_flow", c_out or cf_cols))

            # Determine if any requested metric still needs Notes scanning (or custom metrics requested)
            need_notes = bool(custom_metrics) or any(
                mid in ("total_debt", "gross_revenue", "depreciation", "ebitda", "ebit", "cogs")
                for mid in selected_metric_ids
            )
            notes_pages = sections["notes"] if need_notes else []

            if notes_pages:
                _prog(74, f"Scanning {len(notes_pages)} relevant Notes to Accounts pages...")
                search_terms = self._build_notes_search_terms(selected_metric_ids, custom_metrics)
                for p_num in notes_pages:
                    if cancel_event and cancel_event.is_set():
                        return self._failed_result(source_filename, total_pages, "Extraction cancelled.")
                    low_txt = page_texts[p_num - 1].lower()
                    if not any(t in low_txt for t in search_terms):
                        continue
                    rows, c_out = self._extract_generic_statement_page(doc, p_num, [], section_hint="notes")
                    if rows:
                        for r in rows:
                            statement_rows["notes"].append(self._tag_row(r, "notes", c_out))

            # Sort canonical financial years newest first (keep only genuine FY columns)
            fy_columns = sorted(
                {fy for fy in all_fy_keys if fy and len(fy) >= 4},
                key=_fy_sort_key,
            )
            # If no FY columns were found from headers, fall back to metadata FY
            if not fy_columns and metadata.get("financial_year") and metadata["financial_year"] != "Not Specified":
                fy_columns = [_canonical_fy_key(metadata["financial_year"])]

            # Update metadata FY display nicely
            if fy_columns and (not metadata.get("financial_year") or metadata["financial_year"] == "Not Specified"):
                metadata["financial_year"] = fy_columns[0]

            _prog(86, "Extracting selected metrics and computing derived figures...")

            # Pre-extract helper components needed for transparent derived calculations
            helper_values = self._resolve_helper_components(statement_rows, fy_columns)

            results: List[Dict[str, Any]] = []
            seen_ids = set()

            # Built-in selected metrics (preserve catalog order or requested order)
            for mid in selected_metric_ids:
                if mid in seen_ids or mid not in METRIC_BY_ID:
                    continue
                seen_ids.add(mid)
                spec = METRIC_BY_ID[mid]
                item = self._resolve_metric(spec, statement_rows, fy_columns, helper_values)
                results.append(item)

            # Custom metrics added by analyst
            for idx, c_label in enumerate(custom_metrics):
                cid = f"custom_{idx + 1}_{re.sub(r'[^a-z0-9]+', '_', c_label.lower()).strip('_')[:24]}"
                item = self._resolve_custom_metric(cid, c_label, statement_rows, fy_columns)
                results.append(item)

            # Overall status
            found_count = sum(1 for r in results if r["status"] in ("FOUND", "CALCULATED", "REVIEW"))
            total_req = len(results)
            if total_req == 0:
                status = "NEEDS_REVIEW"
                status_label = "No Metrics Selected"
            elif found_count == total_req and all(r["status"] != "REVIEW" for r in results):
                status = "SUCCESS"
                status_label = "Successfully Extracted"
            elif found_count > 0:
                status = "PARTIAL"
                status_label = "Partially Extracted"
            else:
                status = "NOT_FOUND"
                status_label = "Metrics Not Found"

            _prog(100, "Selected figures extraction complete!")

            return {
                "source_filename": source_filename,
                "total_pages": total_pages,
                "status": status,
                "status_label": status_label,
                "metadata": metadata,
                "columns": [{"label": fy} for fy in fy_columns],
                "metrics": results,
                "detected_sections": {
                    "pnl": pnl_pages + eps_pages,
                    "balance_sheet": bs_pages,
                    "cash_flow": cf_pages,
                    "notes_scanned": len(notes_pages),
                },
                "summary": {
                    "requested": total_req,
                    "found_reported": sum(1 for r in results if r["status"] == "FOUND"),
                    "calculated": sum(1 for r in results if r["status"] == "CALCULATED"),
                    "needs_review": sum(1 for r in results if r["status"] == "REVIEW"),
                    "not_found": sum(1 for r in results if r["status"] == "NOT_FOUND"),
                    "column_count": len(fy_columns),
                },
                "extracted_at": datetime.now(timezone.utc).isoformat(),
            }
        finally:
            doc.close()

    # --------------------------------------------------------------------------
    # Section Page Detection (P&L, Balance Sheet, Cash Flow, Notes)
    # --------------------------------------------------------------------------
    def _detect_all_statement_pages(
        self, page_texts: List[str], scanned_pages: List[int]
    ) -> Dict[str, List[int]]:
        n = len(page_texts)

        # P&L via existing FinancialExtractor detector (handles [210000], EPS companion, non-XBRL)
        pnl_det = self._base._detect_pnl_pages(page_texts, scanned_pages)
        pnl_pages = pnl_det.get("primary_pages", [])
        eps_pages = pnl_det.get("eps_pages", [])

        # Score Balance Sheet & Cash Flow pages
        bs_scores: List[Tuple[int, int]] = []
        cf_scores: List[Tuple[int, int]] = []
        notes_pages: List[int] = []

        for idx, text in enumerate(page_texts):
            p_num = idx + 1
            low = text.lower()
            has_110000 = bool(re.search(r"\[\s*110000\s*\]\s*balance\s+sheet", low))
            has_310320 = bool(re.search(r"\[\s*3[12]0000\s*\]\s*cash\s+flow\s+statement", low))
            has_other_note_code = bool(re.search(r"\[\s*(?:400|401|500|610|611|612|613|700)\d{3}[a-z]?\s*\]", low))
            is_directors_or_audit = any(
                k in low for k in (
                    "disclosure in board of directors",
                    "auditors report",
                    "independent auditor",
                    "secretarial audit",
                    "textual information (",
                )
            )

            # Balance Sheet scoring
            bs_score = 0
            if has_110000:
                bs_score += 80
            if "balance sheet [abstract]" in low:
                bs_score += 50
            elif re.search(r"^\s*(?:standalone\s+|consolidated\s+)?balance\s+sheet\b", low, re.M):
                bs_score += 25
            bs_anchors = sum(
                1 for k in (
                    "non-current assets", "current assets", "total assets",
                    "non-current liabilities", "current liabilities", "total equity",
                    "shareholders' funds", "equity and liabilities", "inventories",
                    "trade receivables", "cash and cash equivalents",
                ) if k in low
            )
            if bs_anchors >= 4:
                bs_score += bs_anchors * 8
            if has_other_note_code or is_directors_or_audit:
                bs_score -= 60
            if p_num in pnl_pages or p_num in eps_pages:
                bs_score -= 40
            if bs_score >= 45:
                bs_scores.append((bs_score, p_num))

            # Cash Flow scoring
            cf_score = 0
            if has_310320:
                cf_score += 80
            if "statement of cash flows [abstract]" in low or "cash flow statement [abstract]" in low:
                cf_score += 50
            elif re.search(r"^\s*(?:standalone\s+|consolidated\s+)?(?:statement\s+of\s+cash\s+flows?|cash\s+flow\s+statement)\b", low, re.M):
                cf_score += 25
            cf_anchors = sum(
                1 for k in (
                    "operating activities", "investing activities", "financing activities",
                    "cash and cash equivalents", "profit before tax", "net increase",
                ) if k in low
            )
            if cf_anchors >= 3:
                cf_score += cf_anchors * 10
            if has_other_note_code or is_directors_or_audit:
                cf_score -= 60
            if cf_score >= 45:
                cf_scores.append((cf_score, p_num))

            # Notes to Accounts pages (for custom metrics, total debt, depreciation breakdown, etc.)
            if re.search(r"\[\s*(?:401100|401200|500100|500200|611800|612600|612700|612800|613000|613100|613200)\s*\]", low):
                notes_pages.append(p_num)
            elif "notes to financial statements" in low or "notes forming part" in low or "notes to the financial" in low:
                if not is_directors_or_audit and len(notes_pages) < 60:
                    notes_pages.append(p_num)

        # Pick best Balance Sheet page + immediate continuation if needed
        bs_pages: List[int] = []
        if bs_scores:
            bs_scores.sort(key=lambda x: (-x[0], x[1]))
            best_bs = bs_scores[0][1]
            bs_pages.append(best_bs)
            if best_bs + 1 <= n and (best_bs + 1) not in pnl_pages and (best_bs + 1) not in eps_pages:
                nxt_low = page_texts[best_bs].lower()
                if "current liabilities" in nxt_low and "statement of profit and loss" not in nxt_low:
                    bs_pages.append(best_bs + 1)

        # Pick best Cash Flow page + immediate continuation if needed
        cf_pages: List[int] = []
        if cf_scores:
            cf_scores.sort(key=lambda x: (-x[0], x[1]))
            best_cf = cf_scores[0][1]
            cf_pages.append(best_cf)
            if best_cf + 1 <= n:
                nxt_low = page_texts[best_cf].lower()
                if ("investing activities" in nxt_low or "financing activities" in nxt_low) and "notes -" not in nxt_low:
                    cf_pages.append(best_cf + 1)

        # Also expand notes_pages slightly (continuation pages following key note taxonomy headers)
        expanded_notes = set(notes_pages)
        for p in list(notes_pages):
            if p + 1 <= n and len(expanded_notes) < 75:
                nxt_low = page_texts[p].lower()
                if "textual information" not in nxt_low and "directors report" not in nxt_low:
                    expanded_notes.add(p + 1)

        return {
            "pnl": pnl_pages,
            "eps": eps_pages,
            "balance_sheet": sorted(set(bs_pages)),
            "cash_flow": sorted(set(cf_pages)),
            "notes": sorted(p for p in expanded_notes if p not in pnl_pages and p not in bs_pages and p not in cf_pages),
        }

    # --------------------------------------------------------------------------
    # Generic Table Extractor for Balance Sheet / Cash Flow / Notes
    # --------------------------------------------------------------------------
    def _extract_generic_statement_page(
        self,
        doc: pymupdf.Document,
        page_num: int,
        existing_columns: List[Dict[str, str]],
        section_hint: str = "other",
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
        page = doc[page_num - 1]
        extracted_rows: List[Dict[str, Any]] = []
        best_cols: List[Dict[str, str]] = list(existing_columns)

        try:
            tables = page.find_tables().tables
        except Exception:
            tables = []

        for tbl in tables:
            raw_matrix = tbl.extract()
            if not raw_matrix or len(raw_matrix) < 3:
                continue

            cols, rows = self._parse_generic_matrix(raw_matrix, page_num, best_cols, section_hint)
            if rows:
                if len(cols) > len(best_cols):
                    best_cols = cols
                extracted_rows.extend(rows)

        # Borderless fallback for non-XBRL annual reports (reuse coordinate extractor for BS/CF)
        if not extracted_rows and section_hint in ("balance_sheet", "cash_flow"):
            try:
                coord_res = self._base._extract_borderless_by_coordinates(
                    page, page_num, existing_columns, table_role="main"
                )
                if coord_res and coord_res.get("rows"):
                    return coord_res["rows"], coord_res.get("columns") or best_cols
            except Exception as e:
                logger.warning(f"[FiguresExtractor] coordinate fallback failed p.{page_num}: {e}")

        return extracted_rows, best_cols

    def _parse_generic_matrix(
        self,
        raw_matrix: List[List[Optional[str]]],
        page_num: int,
        existing_columns: List[Dict[str, str]],
        section_hint: str,
    ) -> Tuple[List[Dict[str, str]], List[Dict[str, Any]]]:
        num_cols = max(len(r) for r in raw_matrix if r)
        if num_cols < 2:
            return existing_columns, []

        # Detect header rows containing period/year labels
        header_indices: List[int] = []
        col_headers: Dict[int, str] = {}
        particulars_col = 0

        for r_idx, row in enumerate(raw_matrix[:6]):
            clean_row = [normalize_space(str(c or "")) for c in row]
            has_date = any(
                DATE_RANGE_REGEX.search(c) or SINGLE_DATE_REGEX.search(c) or YEAR_SPAN_REGEX.search(c) or LONG_DATE_REGEX.search(c)
                for c in clean_row[1:]
            )
            has_hdr_word = any(c.lower() in ("particulars", "description", "assets", "liabilities", "line items") for c in clean_row[:2] if c)
            is_axis = any("[axis]" in c.lower() or "[member]" in c.lower() for c in clean_row)
            if has_date or is_axis or (has_hdr_word and r_idx <= 1 and not any(parse_cell_value(c)["type"] == "number" for c in clean_row[1:])):
                header_indices.append(r_idx)
                for ci, val in enumerate(clean_row):
                    if ci > 0 and val and (
                        DATE_RANGE_REGEX.search(val) or SINGLE_DATE_REGEX.search(val) or YEAR_SPAN_REGEX.search(val) or LONG_DATE_REGEX.search(val)
                    ):
                        col_headers[ci] = val
                # Check if column 0 is serial number / note no
                if len(clean_row) > 2 and clean_row[0].lower() in ("sr", "sr. no.", "sl. no.", "s.no."):
                    particulars_col = 1

        # Determine value column indices (skip pure Note No. columns)
        value_col_indices: List[int] = []
        for ci in range(particulars_col + 1, num_cols):
            hdr_low = (col_headers.get(ci) or normalize_space(str(raw_matrix[0][ci] or "")) if raw_matrix[0] and ci < len(raw_matrix[0]) else "").lower()
            if hdr_low in ("note", "note no", "note no.", "notes", "sch", "schedule", "ref"):
                continue
            value_col_indices.append(ci)

        if not value_col_indices:
            return existing_columns, []

        # Build column descriptors
        columns: List[Dict[str, str]] = []
        for idx, ci in enumerate(value_col_indices):
            raw_h = col_headers.get(ci, "")
            if raw_h:
                columns.append(parse_period_label(raw_h))
            elif idx < len(existing_columns):
                columns.append(existing_columns[idx])
            else:
                columns.append({"label": f"Column {idx + 1}", "raw_header": f"Column {idx + 1}", "subtitle": ""})

        # Extract rows
        rows: List[Dict[str, Any]] = []
        for r_idx, row in enumerate(raw_matrix):
            if r_idx in header_indices:
                continue
            label = normalize_space(str(row[particulars_col] or "")) if particulars_col < len(row) else ""
            if not label:
                continue
            vals = [
                normalize_space(str(row[ci] or "")) if ci < len(row) else ""
                for ci in value_col_indices
            ]
            parsed_cells = [parse_cell_value(v) for v in vals]
            # Keep only rows that have at least one usable value or meaningful label
            if not any(c["type"] in ("number", "percent", "boolean", "text", "nil") for c in parsed_cells):
                continue
            # Ignore XBRL textual placeholders
            if all(c["raw"].lower().startswith("textual information") for c in parsed_cells if c["raw"]):
                continue

            rows.append({
                "label": label,
                "cells": parsed_cells,
                "source_page": page_num,
                "source_table": SECTION_DISPLAY_NAMES.get(section_hint, "Financial Disclosures"),
                "raw_snippet": f"{label} | {' | '.join(v for v in vals if v)}",
            })

        return columns, rows

    def _tag_row(
        self,
        row: Dict[str, Any],
        section: str,
        columns: List[Dict[str, str]],
    ) -> Dict[str, Any]:
        """Attaches a canonical FY -> cell dictionary to each extracted row."""
        by_fy: Dict[str, Dict[str, Any]] = {}
        cells = row.get("cells", [])
        for idx, col in enumerate(columns):
            if idx >= len(cells):
                break
            raw_h = col.get("subtitle") or col.get("raw_header") or col.get("label") or ""
            fy = _canonical_fy_key(raw_h)
            if not fy or fy.startswith("Column "):
                continue
            # Preserve first non-blank value for this FY key
            if fy not in by_fy or (not by_fy[fy].get("raw") and cells[idx].get("raw")):
                by_fy[fy] = cells[idx]

        return {
            "label": row.get("label", ""),
            "clean_label": _clean_label(row.get("label", "")),
            "by_fy": by_fy,
            "cells": cells,
            "source_page": row.get("source_page"),
            "source_table": row.get("source_table") or SECTION_DISPLAY_NAMES.get(section, "Financial Disclosures"),
            "section": section,
            "raw_snippet": row.get("raw_snippet", ""),
        }

    # --------------------------------------------------------------------------
    # Notes Search Keyword Builder
    # --------------------------------------------------------------------------
    def _build_notes_search_terms(
        self, selected_metric_ids: List[str], custom_metrics: List[str]
    ) -> List[str]:
        terms = {"depreciation", "borrowing", "debt", "gross revenue", "royalty", "research", "foreign exchange"}
        for mid in selected_metric_ids:
            spec = METRIC_BY_ID.get(mid)
            if spec:
                terms.update(_tokenize(spec["label"]))
        for cm in custom_metrics:
            low = _clean_label(cm)
            if low:
                terms.add(low)
                terms.update(_tokenize(low))
                for group in SYNONYM_GROUPS:
                    if any(g in low for g in group):
                        terms.update(group)
        return [t for t in terms if len(t) >= 3]

    # --------------------------------------------------------------------------
    # Metric Matching & Transparent Derived Calculations
    # --------------------------------------------------------------------------
    def _find_best_matches(
        self,
        patterns: List[str],
        preferred_sections: List[str],
        statement_rows: Dict[str, List[Dict[str, Any]]],
    ) -> List[Dict[str, Any]]:
        """
        Searches preferred primary statements FIRST, then other primary statements,
        then Notes to Accounts. Returns scored matches sorted best-first.
        """
        compiled = [re.compile(p, re.I) for p in patterns]
        section_order = list(preferred_sections)
        for s in ("pnl", "balance_sheet", "cash_flow", "notes"):
            if s not in section_order:
                section_order.append(s)

        matches: List[Tuple[int, Dict[str, Any]]] = []
        for s_idx, sec in enumerate(section_order):
            sec_bonus = 40 if sec in preferred_sections else (15 if sec != "notes" else 0)
            for row in statement_rows.get(sec, []):
                if not any(c.get("type") in ("number", "percent") for c in row.get("by_fy", {}).values()):
                    continue
                cl = row["clean_label"]
                for p_idx, rx in enumerate(compiled):
                    if rx.search(cl):
                        # Higher score for earlier pattern & preferred primary statement
                        score = 100 + sec_bonus - (p_idx * 8) - (s_idx * 5)
                        # Slight boost for exact full match
                        if rx.pattern.startswith("^") and rx.pattern.endswith("$"):
                            score += 10
                        # Slight boost if row label doesn't have "continuing operations" when a cleaner total exists
                        matches.append((score, row))
                        break

        matches.sort(key=lambda x: -x[0])
        return [m[1] for m in matches]

    def _resolve_helper_components(
        self,
        statement_rows: Dict[str, List[Dict[str, Any]]],
        fy_columns: List[str],
    ) -> Dict[str, Dict[str, Any]]:
        """Pre-resolves atomic line items used for derived metrics (EBITDA, EBIT, COGS, Margins, etc.)."""
        needed = [
            "revenue_from_operations",
            "pbt",
            "pat",
            "finance_costs",
            "depreciation_amortisation",
            "cost_of_materials",
            "purchases_stock_in_trade",
            "changes_in_inventories",
            "non_current_liabilities",
            "current_liabilities",
        ]
        helpers: Dict[str, Dict[str, Any]] = {}
        for nid in needed:
            spec = METRIC_BY_ID[nid]
            best_list = self._find_best_matches(spec["patterns"], spec["preferred_sections"], statement_rows)
            if best_list:
                helpers[nid] = best_list[0]

        # Borrowings (non-current & current) for Total Debt calculation
        nc_borr = self._find_best_matches([r"^borrowings,?\s*non[- ]?current$", r"^long[- ]?term\s+borrowings$"], ["balance_sheet"], statement_rows)
        c_borr = self._find_best_matches([r"^borrowings,?\s*current$", r"^short[- ]?term\s+borrowings$"], ["balance_sheet"], statement_rows)
        if nc_borr:
            helpers["_nc_borrowings"] = nc_borr[0]
        if c_borr:
            helpers["_c_borrowings"] = c_borr[0]

        return helpers

    def _resolve_metric(
        self,
        spec: Dict[str, Any],
        statement_rows: Dict[str, List[Dict[str, Any]]],
        fy_columns: List[str],
        helpers: Dict[str, Dict[str, Any]],
    ) -> Dict[str, Any]:
        mid = spec["id"]
        label = spec["label"]
        category = spec["category"]
        is_pct = bool(spec.get("is_percent"))

        # 1. Try direct reported match first
        matches = self._find_best_matches(spec["patterns"], spec["preferred_sections"], statement_rows)
        if matches:
            best = matches[0]
            values: Dict[str, Dict[str, Any]] = {}
            any_numeric = False
            for fy in fy_columns:
                c = best["by_fy"].get(fy)
                if c and c.get("raw"):
                    if c.get("type") in ("number", "percent"):
                        any_numeric = True
                    values[fy] = {
                        "raw": c["raw"],
                        "numeric": c.get("numeric"),
                        "unit": c.get("unit"),
                        "type": c.get("type"),
                        "is_calculated": False,
                    }
                else:
                    values[fy] = {"raw": "", "numeric": None, "type": "blank", "is_calculated": False}

            if any_numeric:
                # Track distinct alternative candidates (if multiple different values exist on primary statements)
                candidates = self._build_candidates(matches[1:4], fy_columns)
                return {
                    "metric_id": mid,
                    "metric_label": label,
                    "category": category,
                    "is_custom": False,
                    "value_type": "percent" if is_pct else "number",
                    "status": "FOUND",
                    "status_label": "Reported",
                    "matched_label": best["label"],
                    "values": values,
                    "source_section": best["source_table"],
                    "source_page": best["source_page"],
                    "raw_snippet": best.get("raw_snippet", ""),
                    "formula": "",
                    "components": [],
                    "candidates": candidates,
                    "edited": False,
                }

        # 2. If not directly reported, attempt transparent derived formula (if applicable)
        derived_key = spec.get("derived")
        if derived_key:
            derived = self._compute_derived(derived_key, spec, fy_columns, helpers)
            if derived:
                return derived

        # 3. Not found — never invent or substitute zero!
        return {
            "metric_id": mid,
            "metric_label": label,
            "category": category,
            "is_custom": False,
            "value_type": "percent" if is_pct else "number",
            "status": "NOT_FOUND",
            "status_label": "Not Found",
            "matched_label": "",
            "values": {fy: {"raw": "Not Found", "numeric": None, "type": "missing", "is_calculated": False} for fy in fy_columns},
            "source_section": "",
            "source_page": None,
            "raw_snippet": "",
            "formula": "",
            "components": [],
            "candidates": [],
            "edited": False,
        }

    def _compute_derived(
        self,
        derived_key: str,
        spec: Dict[str, Any],
        fy_columns: List[str],
        helpers: Dict[str, Dict[str, Any]],
    ) -> Optional[Dict[str, Any]]:
        def get_num(key: str, fy: str) -> Optional[float]:
            row = helpers.get(key)
            if not row:
                return None
            c = row["by_fy"].get(fy)
            if not c or c.get("numeric") is None:
                return None
            return float(c["numeric"])

        def comp_meta(key: str, name: str) -> Optional[Dict[str, Any]]:
            row = helpers.get(key)
            if not row:
                return None
            return {"name": name, "source_page": row.get("source_page"), "section": row.get("source_table")}

        values: Dict[str, Dict[str, Any]] = {}
        formula = ""
        components: List[Dict[str, Any]] = []
        primary_page: Optional[int] = None
        primary_section = "Derived from Financial Statements"
        has_any = False

        for fy in fy_columns:
            val: Optional[float] = None
            is_pct = False

            if derived_key == "ebit":
                pbt, fin = get_num("pbt", fy), get_num("finance_costs", fy)
                if pbt is not None and fin is not None:
                    val = round(pbt + fin, 2)
                    formula = "PBT + Finance Costs"
                    primary_page = (helpers.get("pbt") or {}).get("source_page")
                    primary_section = "Statement of Profit and Loss (Calculated)"
                    if not components:
                        components = [c for c in (comp_meta("pbt", "PBT"), comp_meta("finance_costs", "Finance Costs")) if c]

            elif derived_key == "ebitda":
                pbt, fin, da = get_num("pbt", fy), get_num("finance_costs", fy), get_num("depreciation_amortisation", fy)
                if pbt is not None and fin is not None and da is not None:
                    val = round(pbt + fin + da, 2)
                    formula = "PBT + Finance Costs + Depreciation & Amortisation"
                    primary_page = (helpers.get("pbt") or {}).get("source_page")
                    primary_section = "Statement of Profit and Loss (Calculated)"
                    if not components:
                        components = [c for c in (
                            comp_meta("pbt", "PBT"),
                            comp_meta("finance_costs", "Finance Costs"),
                            comp_meta("depreciation_amortisation", "Depreciation & Amortisation"),
                        ) if c]

            elif derived_key == "cogs":
                cm = get_num("cost_of_materials", fy)
                pu = get_num("purchases_stock_in_trade", fy)
                ci = get_num("changes_in_inventories", fy)
                if any(x is not None for x in (cm, pu, ci)):
                    val = round((cm or 0.0) + (pu or 0.0) + (ci or 0.0), 2)
                    formula = "Cost of Materials Consumed + Purchases of Stock-in-Trade + Changes in Inventories"
                    primary_page = (helpers.get("purchases_stock_in_trade") or helpers.get("cost_of_materials") or {}).get("source_page")
                    primary_section = "Statement of Profit and Loss (Calculated)"
                    if not components:
                        components = [c for c in (
                            comp_meta("cost_of_materials", "Cost of Materials Consumed"),
                            comp_meta("purchases_stock_in_trade", "Purchases of Stock-in-Trade"),
                            comp_meta("changes_in_inventories", "Changes in Inventories"),
                        ) if c]

            elif derived_key == "gross_profit":
                rev = get_num("revenue_from_operations", fy)
                cm = get_num("cost_of_materials", fy)
                pu = get_num("purchases_stock_in_trade", fy)
                ci = get_num("changes_in_inventories", fy)
                if rev is not None and any(x is not None for x in (cm, pu, ci)):
                    cogs_v = (cm or 0.0) + (pu or 0.0) + (ci or 0.0)
                    val = round(rev - cogs_v, 2)
                    formula = "Revenue from Operations − COGS (Materials + Purchases + Inventory Change)"
                    primary_page = (helpers.get("revenue_from_operations") or {}).get("source_page")
                    primary_section = "Statement of Profit and Loss (Calculated)"
                    if not components:
                        components = [c for c in (
                            comp_meta("revenue_from_operations", "Revenue from Operations"),
                            comp_meta("cost_of_materials", "Cost of Materials Consumed"),
                            comp_meta("purchases_stock_in_trade", "Purchases of Stock-in-Trade"),
                            comp_meta("changes_in_inventories", "Changes in Inventories"),
                        ) if c]

            elif derived_key == "gross_profit_margin":
                rev = get_num("revenue_from_operations", fy)
                cm = get_num("cost_of_materials", fy)
                pu = get_num("purchases_stock_in_trade", fy)
                ci = get_num("changes_in_inventories", fy)
                if rev is not None and rev != 0 and any(x is not None for x in (cm, pu, ci)):
                    gp = rev - ((cm or 0.0) + (pu or 0.0) + (ci or 0.0))
                    val = round((gp / rev) * 100.0, 2)
                    is_pct = True
                    formula = "(Gross Profit ÷ Revenue from Operations) × 100"
                    primary_page = (helpers.get("revenue_from_operations") or {}).get("source_page")
                    primary_section = "Statement of Profit and Loss (Calculated)"

            elif derived_key == "ebitda_margin":
                rev = get_num("revenue_from_operations", fy)
                pbt, fin, da = get_num("pbt", fy), get_num("finance_costs", fy), get_num("depreciation_amortisation", fy)
                if rev is not None and rev != 0 and pbt is not None and fin is not None and da is not None:
                    val = round(((pbt + fin + da) / rev) * 100.0, 2)
                    is_pct = True
                    formula = "(EBITDA ÷ Revenue from Operations) × 100"
                    primary_page = (helpers.get("revenue_from_operations") or {}).get("source_page")
                    primary_section = "Statement of Profit and Loss (Calculated)"

            elif derived_key == "ebit_margin":
                rev = get_num("revenue_from_operations", fy)
                pbt, fin = get_num("pbt", fy), get_num("finance_costs", fy)
                if rev is not None and rev != 0 and pbt is not None and fin is not None:
                    val = round(((pbt + fin) / rev) * 100.0, 2)
                    is_pct = True
                    formula = "(EBIT ÷ Revenue from Operations) × 100"
                    primary_page = (helpers.get("revenue_from_operations") or {}).get("source_page")
                    primary_section = "Statement of Profit and Loss (Calculated)"

            elif derived_key == "net_profit_margin":
                rev = get_num("revenue_from_operations", fy)
                pat = get_num("pat", fy)
                if rev is not None and rev != 0 and pat is not None:
                    val = round((pat / rev) * 100.0, 2)
                    is_pct = True
                    formula = "(PAT ÷ Revenue from Operations) × 100"
                    primary_page = (helpers.get("pat") or {}).get("source_page")
                    primary_section = "Statement of Profit and Loss (Calculated)"

            elif derived_key == "total_liabilities":
                ncl, cl = get_num("non_current_liabilities", fy), get_num("current_liabilities", fy)
                if ncl is not None and cl is not None:
                    val = round(ncl + cl, 2)
                    formula = "Total Non-Current Liabilities + Total Current Liabilities"
                    primary_page = (helpers.get("non_current_liabilities") or helpers.get("current_liabilities") or {}).get("source_page")
                    primary_section = "Balance Sheet (Calculated)"
                    if not components:
                        components = [c for c in (
                            comp_meta("non_current_liabilities", "Non-Current Liabilities"),
                            comp_meta("current_liabilities", "Current Liabilities"),
                        ) if c]

            elif derived_key == "total_debt":
                ncb, cb = get_num("_nc_borrowings", fy), get_num("_c_borrowings", fy)
                if ncb is not None or cb is not None:
                    val = round((ncb or 0.0) + (cb or 0.0), 2)
                    formula = "Non-Current Borrowings + Current Borrowings"
                    primary_page = (helpers.get("_nc_borrowings") or helpers.get("_c_borrowings") or {}).get("source_page")
                    primary_section = "Balance Sheet (Calculated)"
                    if not components:
                        components = [c for c in (
                            comp_meta("_nc_borrowings", "Non-Current Borrowings"),
                            comp_meta("_c_borrowings", "Current Borrowings"),
                        ) if c]

            if val is not None:
                has_any = True
                values[fy] = {
                    "raw": f"{_format_num(val)}%" if is_pct else _format_num(val),
                    "numeric": val,
                    "type": "percent" if is_pct else "number",
                    "is_calculated": True,
                }
            else:
                values[fy] = {"raw": "Not Found", "numeric": None, "type": "missing", "is_calculated": False}

        if not has_any:
            return None

        return {
            "metric_id": spec["id"],
            "metric_label": spec["label"],
            "category": spec["category"],
            "is_custom": False,
            "value_type": "percent" if spec.get("is_percent") else "number",
            "status": "CALCULATED",
            "status_label": "Calculated",
            "matched_label": f"Derived ({formula})",
            "values": values,
            "source_section": primary_section,
            "source_page": primary_page,
            "raw_snippet": f"Formula: {formula}",
            "formula": formula,
            "components": components,
            "candidates": [],
            "edited": False,
        }

    def _resolve_custom_metric(
        self,
        metric_id: str,
        user_label: str,
        statement_rows: Dict[str, List[Dict[str, Any]]],
        fy_columns: List[str],
    ) -> Dict[str, Any]:
        clean_q = _clean_label(user_label)
        q_tokens = _tokenize(clean_q)

        # Expand query synonyms
        expanded_phrases = {clean_q}
        for group in SYNONYM_GROUPS:
            if any(g in clean_q for g in group):
                expanded_phrases.update(group)

        scored: List[Tuple[int, Dict[str, Any]]] = []
        for sec in ("pnl", "balance_sheet", "cash_flow", "notes"):
            sec_bonus = 25 if sec != "notes" else 0
            for row in statement_rows.get(sec, []):
                if not any(c.get("type") in ("number", "percent") for c in row.get("by_fy", {}).values()):
                    continue
                cl = row["clean_label"]
                score = 0
                if cl == clean_q:
                    score = 120 + sec_bonus
                elif clean_q and clean_q in cl:
                    score = 88 + sec_bonus
                elif any(ph and ph in cl for ph in expanded_phrases):
                    score = 72 + sec_bonus
                elif q_tokens:
                    r_tokens = _tokenize(cl)
                    overlap = len(q_tokens & r_tokens)
                    if overlap > 0:
                        ratio = overlap / len(q_tokens)
                        if ratio >= 0.6:
                            score = int(ratio * 65) + sec_bonus
                if score >= 50:
                    scored.append((score, row))

        scored.sort(key=lambda x: -x[0])

        if scored:
            best_score, best = scored[0]
            values: Dict[str, Dict[str, Any]] = {}
            for fy in fy_columns:
                c = best["by_fy"].get(fy)
                if c and c.get("raw"):
                    values[fy] = {
                        "raw": c["raw"],
                        "numeric": c.get("numeric"),
                        "unit": c.get("unit"),
                        "type": c.get("type"),
                        "is_calculated": False,
                    }
                else:
                    values[fy] = {"raw": "", "numeric": None, "type": "blank", "is_calculated": False}

            is_ambiguous = len(scored) > 1 and (best_score - scored[1][0] <= 10) and scored[1][1]["clean_label"] != best["clean_label"]
            candidates = self._build_candidates([m[1] for m in scored[1:4]], fy_columns)
            return {
                "metric_id": metric_id,
                "metric_label": user_label,
                "category": "Custom Metrics",
                "is_custom": True,
                "value_type": "number",
                "status": "REVIEW" if is_ambiguous else "FOUND",
                "status_label": "Needs Review" if is_ambiguous else "Reported",
                "matched_label": best["label"],
                "values": values,
                "source_section": best["source_table"],
                "source_page": best["source_page"],
                "raw_snippet": best.get("raw_snippet", ""),
                "formula": "",
                "components": [],
                "candidates": candidates,
                "edited": False,
            }

        return {
            "metric_id": metric_id,
            "metric_label": user_label,
            "category": "Custom Metrics",
            "is_custom": True,
            "value_type": "number",
            "status": "NOT_FOUND",
            "status_label": "Not Found",
            "matched_label": "",
            "values": {fy: {"raw": "Not Found", "numeric": None, "type": "missing", "is_calculated": False} for fy in fy_columns},
            "source_section": "",
            "source_page": None,
            "raw_snippet": "",
            "formula": "",
            "components": [],
            "candidates": [],
            "edited": False,
        }

    def _build_candidates(
        self, rows: List[Dict[str, Any]], fy_columns: List[str]
    ) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        seen = set()
        for r in rows:
            key = f"{r['clean_label']}_{r.get('source_page')}"
            if key in seen:
                continue
            seen.add(key)
            sample_vals = {fy: (r["by_fy"].get(fy) or {}).get("raw", "") for fy in fy_columns}
            out.append({
                "label": r["label"],
                "section": r["source_table"],
                "source_page": r.get("source_page"),
                "values": sample_vals,
            })
        return out

    # --------------------------------------------------------------------------
    # Source Page Highlighted Preview Renderer
    # --------------------------------------------------------------------------
    def render_highlighted_preview(
        self,
        pdf_path: str,
        page_num: int,
        highlight_query: str = "",
        value_hint: str = "",
        dpi: int = 140,
    ) -> bytes:
        """Renders the PDF page PNG with a crisp translucent blue/amber highlight around the matched row/value."""
        doc = pymupdf.open(pdf_path)
        try:
            idx = max(0, min(len(doc) - 1, page_num - 1))
            page = doc[idx]

            rects_to_draw: List[pymupdf.Rect] = []
            # Search exact matched label first
            q = normalize_space(highlight_query)
            if q and len(q) >= 3:
                found = page.search_for(q)
                if not found and len(q) > 28:
                    found = page.search_for(q[:28])
                if found:
                    rects_to_draw.extend(found[:2])

            # Highlight exact numeric value if it lies on a matched line (or standalone fallback)
            vh = normalize_space(value_hint).replace("%", "")
            if vh and len(vh) >= 2 and vh.lower() not in ("not found", "calculated"):
                v_found = page.search_for(vh)
                if rects_to_draw and v_found:
                    y_ref = (rects_to_draw[0].y0 + rects_to_draw[0].y1) / 2.0
                    same_line = [r for r in v_found if abs(((r.y0 + r.y1) / 2.0) - y_ref) <= 18]
                    rects_to_draw.extend(same_line[:3] if same_line else v_found[:1])
                elif v_found:
                    rects_to_draw.extend(v_found[:2])

            if rects_to_draw:
                shape = page.new_shape()
                # Subtle row band highlight for easy visual verification
                first = rects_to_draw[0]
                band = pymupdf.Rect(page.rect.x0 + 24, first.y0 - 4, page.rect.x1 - 24, first.y1 + 4)
                shape.draw_rect(band)
                shape.finish(color=(0.11, 0.31, 0.85), fill=(0.22, 0.74, 0.97), fill_opacity=0.14, width=0.8)
                for r in rects_to_draw:
                    pad = pymupdf.Rect(r.x0 - 2, r.y0 - 2, r.x1 + 2, r.y1 + 2)
                    shape.draw_rect(pad)
                    shape.finish(color=(0.96, 0.62, 0.04), fill=(0.98, 0.75, 0.14), fill_opacity=0.28, width=1.4)
                shape.commit()

            mat = pymupdf.Matrix(dpi / 72.0, dpi / 72.0)
            pix = page.get_pixmap(matrix=mat, alpha=False)
            return pix.tobytes("png")
        finally:
            doc.close()

    def _failed_result(
        self, filename: str, total_pages: int, message: str
    ) -> Dict[str, Any]:
        return {
            "source_filename": filename,
            "total_pages": total_pages,
            "status": "FAILED",
            "status_label": "Extraction Failed",
            "error_message": message,
            "metadata": {
                "company_name": "Not Specified",
                "cin": "Not Specified",
                "financial_year": "Not Specified",
                "report_type": "Not Specified",
                "currency": "Not Specified",
                "unit": "Not Specified",
                "source_filename": filename,
            },
            "columns": [],
            "metrics": [],
            "detected_sections": {},
            "summary": {
                "requested": 0,
                "found_reported": 0,
                "calculated": 0,
                "needs_review": 0,
                "not_found": 0,
                "column_count": 0,
            },
            "extracted_at": datetime.now(timezone.utc).isoformat(),
        }
