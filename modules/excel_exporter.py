"""OpenPyXL Excel report generator with automatic risk-based row highlighting."""

from __future__ import annotations

import io
from collections import Counter
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from config import ALL_CONCLUSIONS, CONCLUSION_TO_RISK, RISK_HIGH, RISK_OK, RISK_WARN
from modules.models import AuditResult

# Color fills & fonts matching standard compliance traffic-light palette
HEADER_FILL = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
HEADER_FONT = Font(name="Calibri", size=11, bold=True, color="FFFFFF")

RISK_STYLES = {
    RISK_HIGH: (
        PatternFill(start_color="FFC7CE", end_color="FFC7CE", fill_type="solid"),
        Font(name="Calibri", size=10, color="9C0006"),
    ),
    RISK_WARN: (
        PatternFill(start_color="FFEB9C", end_color="FFEB9C", fill_type="solid"),
        Font(name="Calibri", size=10, color="9C6500"),
    ),
    RISK_OK: (
        PatternFill(start_color="C6EFCE", end_color="C6EFCE", fill_type="solid"),
        Font(name="Calibri", size=10, color="006100"),
    ),
}

THIN_BORDER = Border(
    left=Side(style="thin", color="D9D9D9"),
    right=Side(style="thin", color="D9D9D9"),
    top=Side(style="thin", color="D9D9D9"),
    bottom=Side(style="thin", color="D9D9D9"),
)

TEXT_COLUMNS = {
    "GRE单号",
    "GRE开具方RUC",
    "MTC车牌所属RUC",
    "XML转包方RUC",
    "签约供应商RUC(A)",
    "挂车MTC所属RUC",
    "MTC Constancia(TUCE)",
    "挂车Constancia(TUCE)",
    "XML申报TUCE",
}

WRAP_COLUMNS = {"核查说明与建议", "挂车核查备注", "MTC车牌所属公司", "GRE开具方名称", "解析提示"}


def export_audit_to_excel(results: list[AuditResult]) -> bytes:
    """Export compliance audit results into a formatted .xlsx workbook bytes buffer."""
    wb = Workbook()

    # --- Sheet 1: 合规核对明细 ---
    ws = wb.active
    ws.title = "合规核对明细"

    rows = [r.to_display_dict() for r in results]
    headers = list(rows[0].keys()) if rows else [
        "核对结论",
        "风险等级",
        "GRE单号",
        "开具日期",
        "GRE开具方RUC",
        "GRE开具方名称",
        "主车牌",
        "MTC车牌所属RUC",
        "MTC车牌所属公司",
        "MTC车辆状态",
        "MTC有效期至",
        "MTC Constancia(TUCE)",
        "XML转包方RUC",
        "签约供应商RUC(A)",
        "核查说明与建议",
    ]

    ws.append(headers)
    ws.row_dimensions[1].height = 28
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = THIN_BORDER

    for row_idx, (res, row_dict) in enumerate(zip(results, rows), start=2):
        fill, font = RISK_STYLES.get(res.risk_level, (None, Font(name="Calibri", size=10)))
        for col_idx, col_name in enumerate(headers, start=1):
            val = row_dict.get(col_name, "")
            cell = ws.cell(row=row_idx, column=col_idx, value=val)
            if fill is not None:
                cell.fill = fill
            cell.font = Font(
                name=font.name,
                size=font.size,
                bold=(col_idx in (1, 2)),
                color=font.color,
            )
            cell.border = THIN_BORDER
            if col_name in TEXT_COLUMNS:
                cell.number_format = "@"
            cell.alignment = Alignment(
                horizontal="center" if col_idx <= 4 else "left",
                vertical="center",
                wrap_text=(col_name in WRAP_COLUMNS),
            )
        ws.row_dimensions[row_idx].height = 24

    # Auto-fit column widths
    for col_idx, col_name in enumerate(headers, start=1):
        max_len = _display_width(col_name)
        for row_dict in rows[:500]:
            max_len = max(max_len, _display_width(str(row_dict.get(col_name, ""))))
        cap = 46 if col_name in WRAP_COLUMNS else 28
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max(max_len + 4, 12), cap)

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions

    # --- Sheet 2: 汇总统计 ---
    ws_sum = wb.create_sheet(title="汇总统计")
    ws_sum.append(["秘鲁 GRE-T 车牌归属与转包合规核对汇总报告"])
    ws_sum["A1"].font = Font(name="Calibri", size=14, bold=True, color="1F4E78")
    ws_sum.append(["导出时间", datetime.now().strftime("%Y-%m-%d %H:%M:%S")])
    ws_sum.append(["核对总单数", len(results)])
    ws_sum.append([])

    # Risk-level summary table
    ws_sum.append(["风险等级", "单据数量", "占比"])
    for col_idx in range(1, 4):
        c = ws_sum.cell(row=5, column=col_idx)
        c.fill = HEADER_FILL
        c.font = HEADER_FONT
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border = THIN_BORDER

    total = len(results)
    risk_counts = Counter(r.risk_level for r in results)
    for r_idx, risk_name in enumerate([RISK_OK, RISK_WARN, RISK_HIGH], start=6):
        cnt = risk_counts.get(risk_name, 0)
        pct = f"{(cnt / total * 100):.1f}%" if total else "0.0%"
        ws_sum.append([risk_name, cnt, pct])
        fill, font = RISK_STYLES[risk_name]
        for col_idx in range(1, 4):
            c = ws_sum.cell(row=r_idx, column=col_idx)
            c.fill = fill
            c.font = Font(name="Calibri", size=10, bold=(col_idx == 1), color=font.color)
            c.border = THIN_BORDER
            c.alignment = Alignment(horizontal="center", vertical="center")

    ws_sum.append([])
    start_detail_header = ws_sum.max_row + 1
    ws_sum.append(["核对结论（细分场景）", "对应风险等级", "单据数量", "占比"])
    for col_idx in range(1, 5):
        c = ws_sum.cell(row=start_detail_header, column=col_idx)
        c.fill = HEADER_FILL
        c.font = HEADER_FONT
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border = THIN_BORDER

    conc_counts = Counter(r.conclusion for r in results)
    for offset, conc in enumerate(ALL_CONCLUSIONS, start=1):
        row_num = start_detail_header + offset
        risk_name = CONCLUSION_TO_RISK[conc]
        cnt = conc_counts.get(conc, 0)
        pct = f"{(cnt / total * 100):.1f}%" if total else "0.0%"
        ws_sum.append([conc, risk_name, cnt, pct])
        fill, font = RISK_STYLES[risk_name]
        for col_idx in range(1, 5):
            c = ws_sum.cell(row=row_num, column=col_idx)
            c.fill = fill
            c.font = Font(name="Calibri", size=10, color=font.color)
            c.border = THIN_BORDER
            c.alignment = Alignment(horizontal="left" if col_idx == 1 else "center", vertical="center")

    for col_letter, width in [("A", 30), ("B", 18), ("C", 14), ("D", 14)]:
        ws_sum.column_dimensions[col_letter].width = width

    output = io.BytesIO()
    wb.save(output)
    return output.getvalue()


def _display_width(text: str) -> int:
    """Estimate Excel character width (CJK chars count as ~2)."""
    width = 0
    for ch in text:
        width += 2 if ord(ch) > 127 else 1
    return width
