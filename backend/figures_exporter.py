"""
Excel & PDF Exporter for Doclear Figures Extractor
--------------------------------------------------
Generates polished Excel (.xlsx) and multi-page PDF reports containing ONLY
the user-selected financial figures across one or multiple companies.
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
from reportlab.lib.styles import ParagraphStyle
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


def _safe_name(base: str, suffix: str) -> str:
    clean = re.sub(r"\.pdf$", "", base or "Doclear_Figures", flags=re.I)
    clean = re.sub(r"[^a-zA-Z0-9_\-]", "_", clean)
    clean = re.sub(r"_+", "_", clean).strip("_") or "Doclear_Figures"
    return f"{clean}_Figures{suffix}"


def _xml_esc(text: Any) -> str:
    return str(text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ==============================================================================
# EXCEL EXPORT (.xlsx) — Single Company & Consolidated Multi-Company Sheets
# ==============================================================================

def export_figures_to_excel(
    results: List[Dict[str, Any]],
    export_title: str = "Selected_Financial_Figures",
) -> Tuple[bytes, str]:
    wb = openpyxl.Workbook()

    NAVY = "0F1E3E"
    BLUE = "1D4ED8"
    SLATE_HDR = "E8EEF8"
    META_BG = "F1F5F9"
    CALC_BG = "EFF6FF"
    MISS_BG = "FEF2F2"
    BORDER_LIGHT = "CBD5E1"
    BORDER_DARK = "334155"
    TEXT_DARK = "0F172A"
    TEXT_MUTED = "475569"
    RED_NEG = "B91C1C"

    thin_light = Side(style="thin", color=BORDER_LIGHT)
    thin_dark = Side(style="thin", color=BORDER_DARK)
    border_cell = Border(left=thin_light, right=thin_light, top=thin_light, bottom=thin_light)
    border_hdr = Border(left=thin_light, right=thin_light, top=thin_dark, bottom=thin_dark)

    # Sheet 1: Per-Company Detailed Figures (or Consolidated Comparison first if multiple companies)
    if len(results) > 1:
        ws_cons = wb.active
        ws_cons.title = "Consolidated Summary"
        _build_consolidated_sheet(
            ws_cons, results, NAVY, BLUE, SLATE_HDR, border_cell, border_hdr, TEXT_DARK, TEXT_MUTED, RED_NEG
        )
        ws_detail = wb.create_sheet(title="Detailed Figures")
    else:
        ws_detail = wb.active
        ws_detail.title = "Selected Financial Figures"

    # Build Detailed Sheet (all companies stacked cleanly with full metadata, source refs & formulas)
    ws_detail.views.sheetView[0].showGridLines = True

    all_fys: List[str] = []
    for res in results:
        for col in res.get("columns", []):
            lbl = col.get("label", "")
            if lbl and lbl not in all_fys:
                all_fys.append(lbl)

    total_cols = 2 + len(all_fys) + 4  # Company | Metric | FYs... | Unit | Status | Source Section & Page | Formula

    ws_detail.merge_cells(start_row=1, start_column=1, end_row=1, end_column=total_cols)
    t_cell = ws_detail.cell(row=1, column=1, value="Doclear Figures Extractor — Selected Financial Metrics")
    t_cell.font = Font(name="Calibri", size=16, bold=True, color="FFFFFF")
    t_cell.fill = PatternFill("solid", fgColor=NAVY)
    t_cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws_detail.row_dimensions[1].height = 30

    ws_detail.merge_cells(start_row=2, start_column=1, end_row=2, end_column=total_cols)
    sub = f"Companies: {len(results)}  •  Reporting Periods: {', '.join(all_fys) or 'N/A'}  •  Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')}"
    s_cell = ws_detail.cell(row=2, column=1, value=sub)
    s_cell.font = Font(name="Calibri", size=10, italic=True, color="DBEAFE")
    s_cell.fill = PatternFill("solid", fgColor=BLUE)
    s_cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws_detail.row_dimensions[2].height = 20

    hdr_row = 4
    headers = ["Company", "Financial Metric", *all_fys, "Currency / Unit", "Status", "Source Reference", "Formula / Notes"]
    for ci, h_text in enumerate(headers, start=1):
        c = ws_detail.cell(row=hdr_row, column=ci, value=h_text)
        c.font = Font(name="Calibri", size=10, bold=True, color=NAVY)
        c.fill = PatternFill("solid", fgColor=SLATE_HDR)
        c.alignment = Alignment(horizontal="right" if (3 <= ci <= 2 + len(all_fys)) else "left", vertical="center", wrap_text=True)
        c.border = border_hdr
    ws_detail.row_dimensions[hdr_row].height = 26

    curr_row = hdr_row + 1
    for res in results:
        meta = res.get("metadata", {})
        company = meta.get("company_name") or res.get("source_filename", "Unknown")
        unit_str = " ".join(x for x in (meta.get("currency", ""), meta.get("unit", "")) if x and x != "Not Specified") or "Not Specified"

        for m in res.get("metrics", []):
            status = m.get("status", "NOT_FOUND")
            row_fill = PatternFill("solid", fgColor=CALC_BG) if status == "CALCULATED" else (
                PatternFill("solid", fgColor=MISS_BG) if status == "NOT_FOUND" else None
            )

            c_comp = ws_detail.cell(row=curr_row, column=1, value=company)
            c_comp.font = Font(name="Calibri", size=10, bold=True, color=TEXT_DARK)
            c_comp.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
            c_comp.border = border_cell

            c_lbl = ws_detail.cell(row=curr_row, column=2, value=m.get("metric_label", ""))
            c_lbl.font = Font(name="Calibri", size=10, color=TEXT_DARK)
            c_lbl.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
            c_lbl.border = border_cell
            if row_fill:
                c_comp.fill = row_fill
                c_lbl.fill = row_fill

            vals = m.get("values", {})
            for fi, fy in enumerate(all_fys):
                v_obj = vals.get(fy, {})
                num = v_obj.get("numeric")
                raw = v_obj.get("raw", "")
                cell = ws_detail.cell(row=curr_row, column=3 + fi)
                if num is not None and v_obj.get("type") in ("number", "percent"):
                    if v_obj.get("type") == "percent":
                        cell.value = num / 100.0
                        cell.number_format = "0.00%"
                    else:
                        cell.value = num
                        cell.number_format = "#,##0.00;(#,##0.00);\"0.00\""
                    cell.font = Font(name="Calibri", size=10, color=RED_NEG if num < 0 else TEXT_DARK)
                    cell.alignment = Alignment(horizontal="right", vertical="center")
                else:
                    cell.value = raw if raw else "—"
                    cell.font = Font(name="Calibri", size=9, italic=True, color=TEXT_MUTED)
                    cell.alignment = Alignment(horizontal="right", vertical="center")
                cell.border = border_cell
                if row_fill:
                    cell.fill = row_fill

            unit_col = 3 + len(all_fys)
            c_u = ws_detail.cell(row=curr_row, column=unit_col, value="%" if m.get("value_type") == "percent" else unit_str)
            c_u.font = Font(name="Calibri", size=9, color=TEXT_MUTED)
            c_u.alignment = Alignment(horizontal="left", vertical="center")
            c_u.border = border_cell

            c_st = ws_detail.cell(row=curr_row, column=unit_col + 1, value=m.get("status_label", status))
            c_st.font = Font(name="Calibri", size=9, bold=True, color=TEXT_DARK)
            c_st.alignment = Alignment(horizontal="left", vertical="center")
            c_st.border = border_cell

            src_parts = []
            if m.get("source_section"):
                src_parts.append(m["source_section"])
            if m.get("source_page"):
                src_parts.append(f"p.{m['source_page']}")
            src_text = " • ".join(src_parts) if src_parts else "—"
            c_src = ws_detail.cell(row=curr_row, column=unit_col + 2, value=src_text)
            c_src.font = Font(name="Calibri", size=9, color=TEXT_MUTED)
            c_src.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
            c_src.border = border_cell

            note = m.get("formula") or (f"Matched: {m['matched_label']}" if m.get("matched_label") and m["matched_label"] != m.get("metric_label") else "")
            c_note = ws_detail.cell(row=curr_row, column=unit_col + 3, value=note)
            c_note.font = Font(name="Calibri", size=9, italic=True, color=TEXT_MUTED)
            c_note.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
            c_note.border = border_cell

            if row_fill:
                for cc in (c_u, c_st, c_src, c_note):
                    cc.fill = row_fill

            ws_detail.row_dimensions[curr_row].height = 20
            curr_row += 1

    # AutoFilter, Freeze Panes, Column Widths
    last_col_letter = get_column_letter(total_cols)
    ws_detail.auto_filter.ref = f"A{hdr_row}:{last_col_letter}{max(hdr_row, curr_row - 1)}"
    ws_detail.freeze_panes = f"C{hdr_row + 1}"

    ws_detail.column_dimensions["A"].width = 30
    ws_detail.column_dimensions["B"].width = 34
    for fi in range(len(all_fys)):
        ws_detail.column_dimensions[get_column_letter(3 + fi)].width = 16
    ws_detail.column_dimensions[get_column_letter(3 + len(all_fys))].width = 15
    ws_detail.column_dimensions[get_column_letter(4 + len(all_fys))].width = 14
    ws_detail.column_dimensions[get_column_letter(5 + len(all_fys))].width = 28
    ws_detail.column_dimensions[get_column_letter(6 + len(all_fys))].width = 34

    # Sheet: Sources & Metadata
    ws_meta = wb.create_sheet(title="Companies & Metadata")
    ws_meta.views.sheetView[0].showGridLines = True
    m_headers = ["Company Name", "CIN", "Report Type", "Financial Year", "Currency", "Unit", "Source PDF", "Status", "Pages Scanned"]
    for ci, h in enumerate(m_headers, start=1):
        c = ws_meta.cell(row=1, column=ci, value=h)
        c.font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=NAVY)
        c.border = border_hdr
    for ri, res in enumerate(results, start=2):
        meta = res.get("metadata", {})
        secs = res.get("detected_sections", {})
        vals = [
            meta.get("company_name", "Not Specified"),
            meta.get("cin", "Not Specified"),
            meta.get("report_type", "Not Specified"),
            meta.get("financial_year", "Not Specified"),
            meta.get("currency", "Not Specified"),
            meta.get("unit", "Not Specified"),
            res.get("source_filename", ""),
            res.get("status_label", res.get("status", "")),
            f"P&L:{secs.get('pnl', [])} | BS:{secs.get('balance_sheet', [])} | CF:{secs.get('cash_flow', [])}",
        ]
        for ci, v in enumerate(vals, start=1):
            cell = ws_meta.cell(row=ri, column=ci, value=v)
            cell.font = Font(name="Calibri", size=10, color=TEXT_DARK)
            cell.fill = PatternFill("solid", fgColor=META_BG if ri % 2 == 0 else "FFFFFF")
            cell.border = border_cell
    for ci, w in enumerate([34, 24, 15, 22, 10, 12, 30, 18, 34], start=1):
        ws_meta.column_dimensions[get_column_letter(ci)].width = w

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue(), _safe_name(export_title, ".xlsx")


def _build_consolidated_sheet(ws, results, NAVY, BLUE, SLATE_HDR, border_cell, border_hdr, TEXT_DARK, TEXT_MUTED, RED_NEG):
    ws.views.sheetView[0].showGridLines = True
    # Unique ordered metric labels across results
    metric_labels: List[str] = []
    metric_types: Dict[str, str] = {}
    for res in results:
        for m in res.get("metrics", []):
            lbl = m.get("metric_label", "")
            if lbl and lbl not in metric_labels:
                metric_labels.append(lbl)
                metric_types[lbl] = m.get("value_type", "number")

    total_cols = 2 + len(metric_labels)
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=max(3, total_cols))
    t = ws.cell(row=1, column=1, value="Consolidated Company-Year Financial Comparison")
    t.font = Font(name="Calibri", size=15, bold=True, color="FFFFFF")
    t.fill = PatternFill("solid", fgColor=NAVY)
    t.alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[1].height = 28

    headers = ["Company", "Financial Year", *metric_labels]
    for ci, h in enumerate(headers, start=1):
        c = ws.cell(row=3, column=ci, value=h)
        c.font = Font(name="Calibri", size=10, bold=True, color=NAVY)
        c.fill = PatternFill("solid", fgColor=SLATE_HDR)
        c.alignment = Alignment(horizontal="right" if ci >= 3 else "left", vertical="center", wrap_text=True)
        c.border = border_hdr
    ws.row_dimensions[3].height = 26

    curr_row = 4
    for res in results:
        meta = res.get("metadata", {})
        company = meta.get("company_name") or res.get("source_filename", "Unknown")
        metric_map = {m.get("metric_label", ""): m for m in res.get("metrics", [])}
        for col in res.get("columns", []):
            fy = col.get("label", "")
            c_comp = ws.cell(row=curr_row, column=1, value=company)
            c_comp.font = Font(name="Calibri", size=10, bold=True, color=TEXT_DARK)
            c_comp.border = border_cell

            c_fy = ws.cell(row=curr_row, column=2, value=fy)
            c_fy.font = Font(name="Calibri", size=10, color=TEXT_DARK)
            c_fy.border = border_cell

            for mi, ml in enumerate(metric_labels):
                m_obj = metric_map.get(ml, {})
                v_obj = (m_obj.get("values") or {}).get(fy, {})
                num = v_obj.get("numeric")
                cell = ws.cell(row=curr_row, column=3 + mi)
                if num is not None and v_obj.get("type") in ("number", "percent"):
                    if v_obj.get("type") == "percent":
                        cell.value = num / 100.0
                        cell.number_format = "0.00%"
                    else:
                        cell.value = num
                        cell.number_format = "#,##0.00;(#,##0.00);\"0.00\""
                    cell.font = Font(name="Calibri", size=10, color=RED_NEG if num < 0 else TEXT_DARK)
                    cell.alignment = Alignment(horizontal="right", vertical="center")
                else:
                    cell.value = v_obj.get("raw") or "Not Found"
                    cell.font = Font(name="Calibri", size=9, italic=True, color=TEXT_MUTED)
                    cell.alignment = Alignment(horizontal="right", vertical="center")
                cell.border = border_cell
            curr_row += 1

    ws.freeze_panes = "C4"
    ws.auto_filter.ref = f"A3:{get_column_letter(max(3, total_cols))}{max(3, curr_row - 1)}"
    ws.column_dimensions["A"].width = 32
    ws.column_dimensions["B"].width = 14
    for mi in range(len(metric_labels)):
        ws.column_dimensions[get_column_letter(3 + mi)].width = 18


# ==============================================================================
# PDF EXPORT (Multi-page ReportLab Report with Repeating Headers)
# ==============================================================================

def export_figures_to_pdf(
    results: List[Dict[str, Any]],
    export_title: str = "Selected_Financial_Figures",
) -> Tuple[bytes, str]:
    buf = io.BytesIO()
    all_fys: List[str] = []
    for res in results:
        for col in res.get("columns", []):
            lbl = col.get("label", "")
            if lbl and lbl not in all_fys:
                all_fys.append(lbl)

    use_landscape = len(all_fys) >= 3 or len(results) > 1
    page_size = landscape(A4) if use_landscape else A4
    page_w, page_h = page_size
    left_m, right_m, top_m, bot_m = 14 * mm, 14 * mm, 14 * mm, 16 * mm
    usable_w = page_w - left_m - right_m

    doc = SimpleDocTemplate(
        buf,
        pagesize=page_size,
        leftMargin=left_m,
        rightMargin=right_m,
        topMargin=top_m,
        bottomMargin=bot_m,
        title="Doclear Selected Financial Figures Report",
    )

    navy = colors.HexColor("#0F1E3E")
    blue = colors.HexColor("#1D4ED8")
    slate_bg = colors.HexColor("#EEF2FF")
    calc_bg = colors.HexColor("#F0F9FF")
    border_c = colors.HexColor("#CBD5E1")
    text_dark = colors.HexColor("#0F172A")
    text_muted = colors.HexColor("#475569")
    neg_red = colors.HexColor("#B91C1C")

    s_title = ParagraphStyle("Title", fontName="Helvetica-Bold", fontSize=14, textColor=colors.white, leading=18)
    s_sub = ParagraphStyle("Sub", fontName="Helvetica", fontSize=8.5, textColor=colors.HexColor("#DBEAFE"), leading=11)
    s_sec = ParagraphStyle("Sec", fontName="Helvetica-Bold", fontSize=10.5, textColor=navy, spaceBefore=8, spaceAfter=4)
    s_meta = ParagraphStyle("Meta", fontName="Helvetica", fontSize=7.8, textColor=text_muted, leading=10)
    s_cell = ParagraphStyle("Cell", fontName="Helvetica", fontSize=8, textColor=text_dark, leading=10)
    s_cell_num = ParagraphStyle("Num", fontName="Helvetica", fontSize=8, textColor=text_dark, alignment=2, leading=10)
    s_cell_neg = ParagraphStyle("Neg", fontName="Helvetica", fontSize=8, textColor=neg_red, alignment=2, leading=10)
    s_hdr = ParagraphStyle("Hdr", fontName="Helvetica-Bold", fontSize=8, textColor=colors.white, leading=10)
    s_hdr_num = ParagraphStyle("HdrN", fontName="Helvetica-Bold", fontSize=8, textColor=colors.white, alignment=2, leading=10)
    s_note = ParagraphStyle("Note", fontName="Helvetica-Oblique", fontSize=7, textColor=text_muted, leading=9)

    story: List[Any] = []

    banner = Table(
        [[Paragraph("Doclear Figures Extractor — Financial Metrics Report", s_title)],
         [Paragraph(f"Selected Financial Figures  •  {len(results)} Company Report(s)  •  Generated {datetime.now().strftime('%d %b %Y, %H:%M')}", s_sub)]],
        colWidths=[usable_w],
    )
    banner.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), navy),
        ("BACKGROUND", (0, 1), (-1, 1), blue),
        ("TOPPADDING", (0, 0), (-1, 0), 9),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 7),
        ("TOPPADDING", (0, 1), (-1, 1), 4),
        ("BOTTOMPADDING", (0, 1), (-1, 1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
    ]))
    story.append(banner)
    story.append(Spacer(1, 8))

    for res in results:
        meta = res.get("metadata", {})
        cols = [c.get("label", "") for c in res.get("columns", [])] or all_fys
        company = meta.get("company_name") or res.get("source_filename", "Company")
        story.append(Paragraph(_xml_esc(company), s_sec))
        meta_line = (
            f"<b>CIN:</b> {_xml_esc(meta.get('cin', 'Not Specified'))}  •  "
            f"<b>Type:</b> {_xml_esc(meta.get('report_type', 'Not Specified'))}  •  "
            f"<b>Currency/Unit:</b> {_xml_esc(meta.get('currency', ''))} {_xml_esc(meta.get('unit', ''))}  •  "
            f"<b>Source:</b> {_xml_esc(res.get('source_filename', ''))}"
        )
        story.append(Paragraph(meta_line, s_meta))
        story.append(Spacer(1, 4))

        num_fy = max(1, len(cols))
        col_w_metric = usable_w * (0.34 if num_fy <= 3 else 0.28)
        col_w_src = usable_w * 0.20
        col_w_status = usable_w * 0.11
        col_w_fy = (usable_w - col_w_metric - col_w_src - col_w_status) / num_fy
        col_widths = [col_w_metric] + [col_w_fy] * num_fy + [col_w_status, col_w_src]

        t_data: List[List[Any]] = [[
            Paragraph("Financial Metric", s_hdr),
            *[Paragraph(_xml_esc(fy), s_hdr_num) for fy in cols],
            Paragraph("Type", s_hdr),
            Paragraph("Source / Formula", s_hdr),
        ]]

        row_styles = [
            ("BACKGROUND", (0, 0), (-1, 0), navy),
            ("GRID", (0, 0), (-1, -1), 0.4, border_c),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 0), (-1, -1), 4.5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4.5),
        ]

        for r_idx, m in enumerate(res.get("metrics", []), start=1):
            is_calc = m.get("status") == "CALCULATED"
            if is_calc:
                row_styles.append(("BACKGROUND", (0, r_idx), (-1, r_idx), calc_bg))
            elif r_idx % 2 == 0:
                row_styles.append(("BACKGROUND", (0, r_idx), (-1, r_idx), slate_bg))

            row_cells = [Paragraph(_xml_esc(m.get("metric_label", "")), s_cell)]
            for fy in cols:
                v_obj = (m.get("values") or {}).get(fy, {})
                raw = v_obj.get("raw") or "—"
                num = v_obj.get("numeric")
                st = s_cell_neg if (isinstance(num, (int, float)) and num < 0) else s_cell_num
                row_cells.append(Paragraph(_xml_esc(raw), st))

            row_cells.append(Paragraph(_xml_esc(m.get("status_label", m.get("status", ""))), s_note))
            src_txt = ""
            if m.get("formula"):
                src_txt = f"Formula: {m['formula']}"
            elif m.get("source_section"):
                src_txt = f"{m['source_section']}" + (f" (p.{m['source_page']})" if m.get("source_page") else "")
            row_cells.append(Paragraph(_xml_esc(src_txt or "—"), s_note))
            t_data.append(row_cells)

        tbl = LongTable(t_data, colWidths=col_widths, repeatRows=1, splitByRow=1)
        tbl.setStyle(TableStyle(row_styles))
        story.append(tbl)
        story.append(Spacer(1, 10))
        story.append(HRFlowable(width="100%", thickness=0.5, color=border_c))

    def _footer(canvas, _doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(text_muted)
        canvas.drawString(left_m, 9 * mm, f"Generated by Doclear Figures Extractor  •  {datetime.now().strftime('%Y-%m-%d %H:%M')}")
        canvas.drawRightString(page_w - right_m, 9 * mm, f"Page {canvas.getPageNumber()}")
        canvas.restoreState()

    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    buf.seek(0)
    return buf.getvalue(), _safe_name(export_title, ".pdf")
