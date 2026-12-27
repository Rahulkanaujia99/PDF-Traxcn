"""
Financial Exporter for Doclear Financial Extractor
--------------------------------------------------
Generates professional Excel (.xlsx) and multi-page PDF exports containing
the COMPLETE extracted Statement of Profit and Loss table, metadata, hierarchy,
true numeric Excel cells, frozen headers, AutoFilter, and source page refs.
"""

import io
import re
from datetime import datetime
from typing import Any, Dict, List, Tuple

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    HRFlowable,
    LongTable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)


def _safe_filename(name: str, suffix: str) -> str:
    base = re.sub(r"\.pdf$", "", name or "financial_statement", flags=re.I)
    clean = re.sub(r"[^a-zA-Z0-9_\-]", "_", base)
    clean = re.sub(r"_+", "_", clean).strip("_") or "financial_statement"
    return f"{clean}_PnL{suffix}"


# ==============================================================================
# EXCEL (.xlsx) EXPORT
# ==============================================================================

def export_to_excel(result: Dict[str, Any]) -> Tuple[bytes, str]:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Statement of Profit & Loss"
    ws.views.sheetView[0].showGridLines = True

    meta = result.get("metadata", {})
    columns = result.get("columns", [])
    rows = result.get("rows", [])
    total_cols = 1 + len(columns) + 2  # Particulars + FY cols + Source Page + Status/Notes

    # Color Palette (Corporate Navy / Doclear Blue)
    NAVY = "0F1E3E"
    BLUE = "1D4ED8"
    SLATE_HEADER = "E8EEF8"
    TOTAL_FILL = "EEF2FF"
    ABSTRACT_FILL = "F8FAFC"
    META_BG = "F1F5F9"
    BORDER_LIGHT = "CBD5E1"
    BORDER_DARK = "334155"
    TEXT_DARK = "0F172A"
    TEXT_MUTED = "475569"
    RED_NEG = "B91C1C"

    thin_light = Side(style="thin", color=BORDER_LIGHT)
    thin_dark = Side(style="thin", color=BORDER_DARK)
    double_bottom = Side(style="double", color=BORDER_DARK)

    # Title Banner
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=total_cols)
    title_cell = ws.cell(row=1, column=1, value=f"{meta.get('company_name', 'Statement of Profit and Loss')}")
    title_cell.font = Font(name="Calibri", size=16, bold=True, color="FFFFFF")
    title_cell.fill = PatternFill("solid", fgColor=NAVY)
    title_cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[1].height = 30

    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=total_cols)
    sub_text = f"Statement of Profit and Loss  •  {meta.get('report_type', '')}  •  {meta.get('financial_year', '')}"
    sub_cell = ws.cell(row=2, column=1, value=sub_text.strip(" •"))
    sub_cell.font = Font(name="Calibri", size=10, italic=True, color="DBEAFE")
    sub_cell.fill = PatternFill("solid", fgColor=BLUE)
    sub_cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[2].height = 20

    # Metadata Block
    meta_pairs = [
        ("CIN", meta.get("cin", "Not Specified"), "Currency", meta.get("currency", "Not Specified")),
        ("Report Type", meta.get("report_type", "Not Specified"), "Reporting Unit", meta.get("unit", "Not Specified")),
        ("Financial Year", meta.get("financial_year", "Not Specified"), "Extraction Status", result.get("status_label", result.get("status", ""))),
        ("Source PDF", result.get("source_filename", ""), "Generated On", datetime.now().strftime("%Y-%m-%d %H:%M")),
    ]
    curr_row = 4
    for k1, v1, k2, v2 in meta_pairs:
        c_k1 = ws.cell(row=curr_row, column=1, value=k1)
        c_k1.font = Font(name="Calibri", size=10, bold=True, color=TEXT_DARK)
        c_k1.fill = PatternFill("solid", fgColor=META_BG)
        c_k1.alignment = Alignment(horizontal="left", vertical="center", indent=1)
        c_k1.border = Border(left=thin_light, right=thin_light, top=thin_light, bottom=thin_light)

        mid_end = max(2, total_cols - 2)
        if mid_end > 2:
            ws.merge_cells(start_row=curr_row, start_column=2, end_row=curr_row, end_column=mid_end)
        c_v1 = ws.cell(row=curr_row, column=2, value=v1)
        c_v1.font = Font(name="Calibri", size=10, color=TEXT_DARK)
        c_v1.alignment = Alignment(horizontal="left", vertical="center")
        for ci in range(2, mid_end + 1):
            ws.cell(row=curr_row, column=ci).border = Border(left=thin_light, right=thin_light, top=thin_light, bottom=thin_light)

        if total_cols >= 4:
            c_k2 = ws.cell(row=curr_row, column=total_cols - 1, value=k2)
            c_k2.font = Font(name="Calibri", size=10, bold=True, color=TEXT_DARK)
            c_k2.fill = PatternFill("solid", fgColor=META_BG)
            c_k2.alignment = Alignment(horizontal="left", vertical="center")
            c_k2.border = Border(left=thin_light, right=thin_light, top=thin_light, bottom=thin_light)

            c_v2 = ws.cell(row=curr_row, column=total_cols, value=v2)
            c_v2.font = Font(name="Calibri", size=10, color=TEXT_DARK)
            c_v2.alignment = Alignment(horizontal="left", vertical="center")
            c_v2.border = Border(left=thin_light, right=thin_light, top=thin_light, bottom=thin_light)

        ws.row_dimensions[curr_row].height = 19
        curr_row += 1

    # Unit caption row
    unit_caption = f"Unless otherwise specified, all monetary values are in {meta.get('unit', 'Units')} of {meta.get('currency', 'Currency')}"
    curr_row += 1
    ws.merge_cells(start_row=curr_row, start_column=1, end_row=curr_row, end_column=total_cols)
    uc = ws.cell(row=curr_row, column=1, value=unit_caption)
    uc.font = Font(name="Calibri", size=9, italic=True, color=TEXT_MUTED)
    uc.alignment = Alignment(horizontal="right", vertical="center")
    ws.row_dimensions[curr_row].height = 18

    # Table Header Row
    header_row = curr_row + 1
    headers = ["Financial Particulars"]
    for col in columns:
        sub = col.get("subtitle", "")
        lbl = col.get("label", "")
        headers.append(f"{lbl}\n({sub})" if (sub and sub != lbl and lbl.startswith("FY")) else lbl)
    headers.extend(["Source Page", "Row Type / Notes"])

    for ci, h in enumerate(headers, start=1):
        cell = ws.cell(row=header_row, column=ci, value=h)
        cell.font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=NAVY)
        cell.alignment = Alignment(
            horizontal="left" if ci == 1 else ("center" if ci >= total_cols - 1 else "right"),
            vertical="center",
            wrap_text=True,
        )
        cell.border = Border(left=thin_dark, right=thin_dark, top=thin_dark, bottom=thin_dark)
    ws.row_dimensions[header_row].height = 30

    # Data Rows
    data_row_idx = header_row + 1
    for r in rows:
        rtype = r.get("row_type", "item")
        indent = min(int(r.get("indent_level", 0)), 8)
        is_abstract = rtype == "abstract"
        is_total = rtype == "total"
        is_eps = rtype == "eps"
        needs_review = bool(r.get("needs_review"))

        row_fill = None
        if needs_review:
            row_fill = PatternFill("solid", fgColor="FEF3C7")
        elif is_total:
            row_fill = PatternFill("solid", fgColor=TOTAL_FILL)
        elif is_abstract:
            row_fill = PatternFill("solid", fgColor=ABSTRACT_FILL)

        row_border = Border(
            left=thin_light,
            right=thin_light,
            top=thin_dark if is_total else thin_light,
            bottom=double_bottom if (is_total and "total profit (loss) for period" in r["label"].lower() and "continuing" not in r["label"].lower()) else (thin_dark if is_total else thin_light),
        )

        # Col 1: Particulars
        p_cell = ws.cell(row=data_row_idx, column=1, value=r.get("label", ""))
        p_cell.font = Font(
            name="Calibri",
            size=10,
            bold=(is_abstract or is_total),
            color=NAVY if is_abstract else TEXT_DARK,
        )
        p_cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True, indent=indent)
        p_cell.border = row_border
        if row_fill:
            p_cell.fill = row_fill

        # Value columns (TRUE numbers stored as float/int, NOT text!)
        cells = r.get("cells", [])
        for vi in range(len(columns)):
            c_obj = cells[vi] if vi < len(cells) else {"raw": "", "numeric": None, "type": "blank"}
            excel_col = 2 + vi
            cell = ws.cell(row=data_row_idx, column=excel_col)
            cell.border = row_border
            if row_fill:
                cell.fill = row_fill

            if c_obj.get("numeric") is not None and c_obj.get("type") in ("number", "percent"):
                num_val = float(c_obj["numeric"])
                cell.value = num_val
                if c_obj.get("type") == "percent":
                    cell.value = num_val / 100.0
                    cell.number_format = "0.00%"
                else:
                    decimals = c_obj.get("decimals", 2)
                    if decimals == 0 and num_val == int(num_val):
                        cell.value = int(num_val)
                        cell.number_format = "#,##0;-#,##0;0"
                    else:
                        fmt = f"#,##0.{'0' * max(2, min(decimals, 4))}"
                        cell.number_format = f"{fmt};-{fmt};0.00"
                cell.font = Font(
                    name="Calibri",
                    size=10,
                    bold=is_total,
                    color=RED_NEG if num_val < 0 else TEXT_DARK,
                )
                cell.alignment = Alignment(horizontal="right", vertical="center")
            elif c_obj.get("raw"):
                cell.value = str(c_obj["raw"])
                cell.font = Font(name="Calibri", size=9.5, italic=(c_obj.get("type") == "text_ref"), color=TEXT_MUTED if c_obj.get("type") in ("dash", "text_ref") else TEXT_DARK)
                cell.alignment = Alignment(horizontal="center" if c_obj.get("type") in ("boolean", "dash") else "left", vertical="center", wrap_text=True)
            else:
                cell.value = None
                cell.alignment = Alignment(horizontal="right", vertical="center")

        # Source Page column
        src_p = r.get("source_page")
        sp_cell = ws.cell(row=data_row_idx, column=2 + len(columns), value=int(src_p) if src_p else "")
        sp_cell.font = Font(name="Calibri", size=9, color=TEXT_MUTED)
        sp_cell.alignment = Alignment(horizontal="center", vertical="center")
        sp_cell.border = row_border
        if row_fill:
            sp_cell.fill = row_fill

        # Status / Notes column
        note_bits = []
        if is_eps:
            unit_lbl = next((c.get("unit") for c in cells if c.get("unit")), "")
            note_bits.append(f"EPS ({unit_lbl})" if unit_lbl else "EPS")
        elif is_abstract:
            note_bits.append("Section Header")
        elif is_total:
            note_bits.append("Subtotal / Total")
        if r.get("edited"):
            note_bits.append("Manually Edited")
        if r.get("review_note"):
            note_bits.append(r["review_note"])
        elif needs_review:
            note_bits.append("Needs Review")

        nt_cell = ws.cell(row=data_row_idx, column=3 + len(columns), value=" | ".join(note_bits))
        nt_cell.font = Font(name="Calibri", size=9, color="92400E" if needs_review else TEXT_MUTED)
        nt_cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        nt_cell.border = row_border
        if row_fill:
            nt_cell.fill = row_fill

        # Comfortable row height for wrapped multi-line particulars
        est_lines = max(1, (len(str(r.get("label", ""))) // 58) + 1)
        ws.row_dimensions[data_row_idx].height = max(19, est_lines * 14)
        data_row_idx += 1

    # Enable AutoFilter & Freeze Panes below the table header
    last_data_row = max(header_row + 1, data_row_idx - 1)
    ws.auto_filter.ref = f"A{header_row}:{get_column_letter(total_cols)}{last_data_row}"
    ws.freeze_panes = f"B{header_row + 1}"

    # Set clean column widths
    ws.column_dimensions["A"].width = 62
    for vi in range(len(columns)):
        ws.column_dimensions[get_column_letter(2 + vi)].width = 20
    ws.column_dimensions[get_column_letter(2 + len(columns))].width = 13
    ws.column_dimensions[get_column_letter(3 + len(columns))].width = 26

    # Sheet 2: Validation & Audit Summary
    vs = wb.create_sheet(title="Validation & Metadata")
    vs.merge_cells("A1:E1")
    vt = vs.cell(row=1, column=1, value="Doclear Financial Extractor — Audit & Validation Summary")
    vt.font = Font(name="Calibri", size=14, bold=True, color="FFFFFF")
    vt.fill = PatternFill("solid", fgColor=NAVY)
    vt.alignment = Alignment(horizontal="left", vertical="center", indent=1)
    vs.row_dimensions[1].height = 26

    vr = 3
    for label, value in [
        ("Company Name", meta.get("company_name", "")),
        ("CIN", meta.get("cin", "")),
        ("Financial Year", meta.get("financial_year", "")),
        ("Report Type", meta.get("report_type", "")),
        ("Currency", meta.get("currency", "")),
        ("Reporting Unit", meta.get("unit", "")),
        ("Source PDF", result.get("source_filename", "")),
        ("Detected P&L Pages", ", ".join(map(str, result.get("detected_pages", [])))),
        ("Extraction Methods", ", ".join(result.get("extraction_methods", []))),
        ("Extraction Status", result.get("status_label", result.get("status", ""))),
        ("Total Extracted Rows", len(rows)),
    ]:
        vs.cell(row=vr, column=1, value=label).font = Font(bold=True, color=TEXT_DARK)
        vs.cell(row=vr, column=2, value=value).font = Font(color=TEXT_DARK)
        vr += 1

    vr += 1
    vs.cell(row=vr, column=1, value="Arithmetic Cross-Checks").font = Font(size=12, bold=True, color=NAVY)
    vr += 1
    chk_headers = ["Check", "Formula", "Expected", "Computed", "Diff / Status"]
    for ci, ch in enumerate(chk_headers, start=1):
        hc = vs.cell(row=vr, column=ci, value=ch)
        hc.font = Font(bold=True, color="FFFFFF")
        hc.fill = PatternFill("solid", fgColor=BLUE)
        hc.alignment = Alignment(horizontal="center" if ci >= 3 else "left")
    vr += 1

    validation = result.get("validation", {})
    for chk in validation.get("checks", []):
        vs.cell(row=vr, column=1, value=chk.get("name", ""))
        vs.cell(row=vr, column=2, value=chk.get("formula", ""))
        vs.cell(row=vr, column=3, value=chk.get("expected"))
        vs.cell(row=vr, column=4, value=chk.get("computed"))
        st = chk.get("status", "")
        sc = vs.cell(row=vr, column=5, value=f"{st} (diff: {chk.get('diff', 0)})")
        sc.font = Font(bold=True, color="047857" if st == "PASS" else "B45309")
        vr += 1

    vs.column_dimensions["A"].width = 30
    vs.column_dimensions["B"].width = 48
    vs.column_dimensions["C"].width = 16
    vs.column_dimensions["D"].width = 16
    vs.column_dimensions["E"].width = 22

    # Page setup for clean printing
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE if len(columns) >= 3 else ws.ORIENTATION_PORTRAIT
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue(), _safe_filename(result.get("source_filename", ""), ".xlsx")


# ==============================================================================
# PDF EXPORT (Multi-page LongTable with repeated headers & zero cut-off rows)
# ==============================================================================

def export_to_pdf(result: Dict[str, Any]) -> Tuple[bytes, str]:
    meta = result.get("metadata", {})
    columns = result.get("columns", [])
    rows = result.get("rows", [])

    # Switch to landscape automatically when there are 4+ period columns
    page_size = landscape(A4) if len(columns) >= 4 else A4
    page_w, page_h = page_size
    left_margin = 14 * mm
    right_margin = 14 * mm
    top_margin = 16 * mm
    bottom_margin = 16 * mm
    usable_w = page_w - left_margin - right_margin

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=page_size,
        leftMargin=left_margin,
        rightMargin=right_margin,
        topMargin=top_margin,
        bottomMargin=bottom_margin,
        title=f"Statement of Profit & Loss - {meta.get('company_name', '')}",
        author="Doclear Financial Extractor",
    )

    styles = getSampleStyleSheet()
    navy = colors.HexColor("#0F1E3E")
    blue = colors.HexColor("#1D4ED8")
    light_bg = colors.HexColor("#F1F5F9")
    total_bg = colors.HexColor("#EEF2FF")
    abstract_bg = colors.HexColor("#F8FAFC")
    amber_bg = colors.HexColor("#FEF3C7")
    border_col = colors.HexColor("#CBD5E1")
    dark_border = colors.HexColor("#334155")
    text_dark = colors.HexColor("#0F172A")
    text_muted = colors.HexColor("#475569")
    neg_red = colors.HexColor("#B91C1C")

    title_style = ParagraphStyle(
        "DocTitle", parent=styles["Heading1"],
        fontName="Helvetica-Bold", fontSize=14, textColor=navy, spaceAfter=2, leading=17,
    )
    subtitle_style = ParagraphStyle(
        "DocSubtitle", parent=styles["Normal"],
        fontName="Helvetica-Bold", fontSize=9.5, textColor=blue, spaceAfter=6,
    )
    meta_label_style = ParagraphStyle(
        "MetaLbl", parent=styles["Normal"],
        fontName="Helvetica-Bold", fontSize=7.5, textColor=text_muted, leading=10,
    )
    meta_val_style = ParagraphStyle(
        "MetaVal", parent=styles["Normal"],
        fontName="Helvetica", fontSize=8, textColor=text_dark, leading=10.5,
    )
    hdr_left_style = ParagraphStyle(
        "HdrL", parent=styles["Normal"],
        fontName="Helvetica-Bold", fontSize=8, textColor=colors.white, leading=10,
    )
    hdr_right_style = ParagraphStyle(
        "HdrR", parent=styles["Normal"],
        fontName="Helvetica-Bold", fontSize=8, textColor=colors.white, alignment=2, leading=10,
    )
    hdr_center_style = ParagraphStyle(
        "HdrC", parent=styles["Normal"],
        fontName="Helvetica-Bold", fontSize=7.5, textColor=colors.white, alignment=1, leading=9.5,
    )
    cell_num_style = ParagraphStyle(
        "CellNum", parent=styles["Normal"],
        fontName="Helvetica", fontSize=7.8, textColor=text_dark, alignment=2, leading=10,
    )
    cell_num_bold = ParagraphStyle(
        "CellNumB", parent=cell_num_style, fontName="Helvetica-Bold",
    )
    cell_num_neg = ParagraphStyle(
        "CellNumN", parent=cell_num_style, textColor=neg_red,
    )
    cell_txt_style = ParagraphStyle(
        "CellTxt", parent=styles["Normal"],
        fontName="Helvetica", fontSize=7.2, textColor=text_muted, alignment=1, leading=9.5,
    )
    cell_pg_style = ParagraphStyle(
        "CellPg", parent=styles["Normal"],
        fontName="Helvetica", fontSize=7.2, textColor=text_muted, alignment=1, leading=9.5,
    )

    story: List[Any] = []

    # Header Title Block
    story.append(Paragraph(_xml_esc(meta.get("company_name", "Statement of Profit and Loss")), title_style))
    story.append(Paragraph(
        _xml_esc(f"Statement of Profit and Loss  •  {meta.get('report_type', '')}  •  {meta.get('financial_year', '')}"),
        subtitle_style,
    ))
    story.append(HRFlowable(width="100%", thickness=1.5, color=blue, spaceAfter=6))

    # Metadata Grid
    meta_tbl = Table([
        [
            Paragraph("CIN", meta_label_style),
            Paragraph(_xml_esc(meta.get("cin", "Not Specified")), meta_val_style),
            Paragraph("Currency / Unit", meta_label_style),
            Paragraph(_xml_esc(f"{meta.get('currency', '')} • {meta.get('unit', '')}"), meta_val_style),
        ],
        [
            Paragraph("Source PDF", meta_label_style),
            Paragraph(_xml_esc(result.get("source_filename", "")), meta_val_style),
            Paragraph("Extraction Status", meta_label_style),
            Paragraph(_xml_esc(result.get("status_label", result.get("status", ""))), meta_val_style),
        ],
    ], colWidths=[usable_w * 0.14, usable_w * 0.42, usable_w * 0.16, usable_w * 0.28])
    meta_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), light_bg),
        ("BOX", (0, 0), (-1, -1), 0.5, border_col),
        ("INNERGRID", (0, 0), (-1, -1), 0.4, border_col),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(meta_tbl)
    story.append(Spacer(1, 5))

    unit_line = Paragraph(
        f"<i>Unless otherwise specified, all monetary values are in {_xml_esc(meta.get('unit', 'Units'))} of {_xml_esc(meta.get('currency', 'Currency'))}.</i>",
        ParagraphStyle("UnitLine", parent=styles["Normal"], fontSize=7.5, textColor=text_muted, alignment=2, spaceAfter=4),
    )
    story.append(unit_line)

    # Calculate dynamic column widths
    pg_col_w = 13 * mm
    num_col_count = max(1, len(columns))
    val_col_w = min(30 * mm, (usable_w * 0.44) / num_col_count)
    label_col_w = usable_w - pg_col_w - (val_col_w * num_col_count)
    col_widths = [label_col_w] + ([val_col_w] * num_col_count) + [pg_col_w]

    # Table Header Row (repeats automatically on every page!)
    hdr_row = [Paragraph("Financial Particulars", hdr_left_style)]
    for col in columns:
        lbl = _xml_esc(col.get("label", ""))
        sub = _xml_esc(col.get("subtitle", ""))
        if sub and sub != lbl and lbl.startswith("FY"):
            hdr_row.append(Paragraph(f"{lbl}<br/><font size='6.3' color='#CBD5E1'>{sub}</font>", hdr_right_style))
        else:
            hdr_row.append(Paragraph(lbl, hdr_right_style))
    hdr_row.append(Paragraph("Pg.", hdr_center_style))

    table_data: List[List[Any]] = [hdr_row]
    table_style_cmds: List[Tuple] = [
        ("BACKGROUND", (0, 0), (-1, 0), navy),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, 0), 6),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 1), (-1, -1), 3.2),
        ("BOTTOMPADDING", (0, 1), (-1, -1), 3.2),
        ("GRID", (0, 0), (-1, -1), 0.35, border_col),
        ("BOX", (0, 0), (-1, -1), 0.8, dark_border),
    ]

    for r_offset, r in enumerate(rows, start=1):
        rtype = r.get("row_type", "item")
        indent_pts = min(int(r.get("indent_level", 0)), 6) * 8
        is_abs = rtype == "abstract"
        is_tot = rtype == "total"
        needs_rev = bool(r.get("needs_review"))

        lbl_style = ParagraphStyle(
            f"Lbl_{r_offset}",
            parent=styles["Normal"],
            fontName="Helvetica-Bold" if (is_abs or is_tot) else "Helvetica",
            fontSize=7.8,
            leading=9.8,
            textColor=navy if is_abs else text_dark,
            leftIndent=indent_pts,
        )
        row_cells = [Paragraph(_xml_esc(r.get("label", "")), lbl_style)]

        cells = r.get("cells", [])
        for vi in range(len(columns)):
            c_obj = cells[vi] if vi < len(cells) else {"raw": "", "numeric": None, "type": "blank"}
            raw_str = c_obj.get("raw", "")
            num_val = c_obj.get("numeric")
            if num_val is not None and c_obj.get("type") in ("number", "percent"):
                disp = _xml_esc(c_obj.get("display_number") or raw_str)
                if num_val < 0:
                    st = ParagraphStyle("NegB", parent=cell_num_neg, fontName="Helvetica-Bold") if is_tot else cell_num_neg
                else:
                    st = cell_num_bold if is_tot else cell_num_style
                row_cells.append(Paragraph(disp, st))
            else:
                row_cells.append(Paragraph(_xml_esc(raw_str), cell_txt_style))

        pg_txt = str(r["source_page"]) if r.get("source_page") else ""
        row_cells.append(Paragraph(pg_txt, cell_pg_style))
        table_data.append(row_cells)

        if needs_rev:
            table_style_cmds.append(("BACKGROUND", (0, r_offset), (-1, r_offset), amber_bg))
        elif is_tot:
            table_style_cmds.append(("BACKGROUND", (0, r_offset), (-1, r_offset), total_bg))
            table_style_cmds.append(("LINEABOVE", (0, r_offset), (-1, r_offset), 0.7, dark_border))
            table_style_cmds.append(("LINEBELOW", (0, r_offset), (-1, r_offset), 0.7, dark_border))
        elif is_abs:
            table_style_cmds.append(("BACKGROUND", (0, r_offset), (-1, r_offset), abstract_bg))

    long_tbl = LongTable(table_data, colWidths=col_widths, repeatRows=1, splitByRow=1)
    long_tbl.setStyle(TableStyle(table_style_cmds))
    story.append(long_tbl)

    # Compact Validation Summary Footer Block
    checks = result.get("validation", {}).get("checks", [])
    if checks:
        story.append(Spacer(1, 10))
        story.append(Paragraph(
            "Arithmetic Validation Summary",
            ParagraphStyle("ValH", parent=styles["Heading3"], fontName="Helvetica-Bold", fontSize=9.5, textColor=navy, spaceAfter=4),
        ))
        val_rows = [[
            Paragraph("Check", hdr_left_style),
            Paragraph("Expected", hdr_right_style),
            Paragraph("Computed", hdr_right_style),
            Paragraph("Diff", hdr_right_style),
            Paragraph("Status", hdr_center_style),
        ]]
        for chk in checks:
            st = chk.get("status", "")
            val_rows.append([
                Paragraph(_xml_esc(chk.get("name", "")), meta_val_style),
                Paragraph(str(chk.get("expected", "")), cell_num_style),
                Paragraph(str(chk.get("computed", "")), cell_num_style),
                Paragraph(str(chk.get("diff", "")), cell_num_style),
                Paragraph(
                    f"<b><font color='{'#047857' if st == 'PASS' else '#B45309'}'>{st}</font></b>",
                    cell_pg_style,
                ),
            ])
        vtbl = Table(val_rows, colWidths=[usable_w * 0.44, usable_w * 0.14, usable_w * 0.14, usable_w * 0.13, usable_w * 0.15])
        vtbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), blue),
            ("GRID", (0, 0), (-1, -1), 0.35, border_col),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]))
        story.append(vtbl)

    def _draw_footer(canvas, _doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(text_muted)
        footer_y = 9 * mm
        canvas.drawString(left_margin, footer_y, f"Generated by Doclear Financial Extractor  •  Source: {result.get('source_filename', '')[:55]}")
        canvas.drawRightString(page_w - right_margin, footer_y, f"Page {canvas.getPageNumber()}")
        canvas.restoreState()

    doc.build(story, onFirstPage=_draw_footer, onLaterPages=_draw_footer)
    buf.seek(0)
    return buf.getvalue(), _safe_filename(result.get("source_filename", ""), ".pdf")


def _xml_esc(text: Any) -> str:
    s = str(text or "")
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
