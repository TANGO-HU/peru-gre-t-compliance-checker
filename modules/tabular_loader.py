"""Excel and CSV loader with smart column mapping for Mode B tabular imports."""

from __future__ import annotations

import io
from pathlib import Path

import pandas as pd

from modules.models import GRERecord
from modules.normalizer import clean_html_text, normalize_plate, normalize_ruc, split_plates

NONE_OPTION = "（不映射 / 留空）"

FIELD_KEYWORDS: dict[str, list[str]] = {
    "gre_number": ["gre", "guia", "guía", "numero", "número", "单号", "serie", "doc", "comprobante"],
    "issuer_ruc": ["emisor", "开具方ruc", "开具ruc", "transportista_ruc", "ruc_emisor", "ruc emisor", "issuer", "ruc"],
    "issuer_name": ["razon", "razón", "开具方名称", "开具公司", "emisor_nombre", "transportista", "issuer_name"],
    "main_plate": ["主车牌", "placa_principal", "placa principal", "tracto", "main_plate", "placa", "车牌"],
    "trailer_plates": ["挂车", "carreta", "semirremolque", "remolque", "secundari", "trailer", "次车牌"],
    "subcontractor_ruc": ["转包方ruc", "转包ruc", "subcontrat", "operador", "subcontractor"],
    "subcontractor_name": ["转包方名称", "转包公司", "subcontrat_nombre", "subcontractor_name"],
    "issue_date": ["fecha", "日期", "emision", "emisión", "date"],
    "contracted_ruc_override": ["签约", "供应商ruc", "proveedor", "contracted", "supplier_ruc", "甲方"],
}


def read_tabular_bytes(file_bytes: bytes, filename: str) -> pd.DataFrame:
    """Read an uploaded .xlsx, .xls, or .csv file into a string-typed DataFrame."""
    suffix = Path(filename).suffix.lower()
    buf = io.BytesIO(file_bytes)

    if suffix in (".xlsx", ".xls"):
        df = pd.read_excel(buf, dtype=str)
    elif suffix == ".csv":
        df = _read_csv_flexible(file_bytes)
    else:
        raise ValueError(f"不支持的文件格式: {suffix}（仅支持 .xlsx / .xls / .csv）")

    df = df.dropna(how="all").reset_index(drop=True)
    df.columns = [clean_html_text(str(c)) for c in df.columns]
    return df


def _read_csv_flexible(file_bytes: bytes) -> pd.DataFrame:
    """Try common encodings and delimiters (comma / semicolon) for Latin American CSVs."""
    last_err: Exception | None = None
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            text = file_bytes.decode(encoding)
        except UnicodeDecodeError as exc:
            last_err = exc
            continue
        first_line = text.splitlines()[0] if text.splitlines() else ""
        sep = ";" if first_line.count(";") > first_line.count(",") else ","
        try:
            return pd.read_csv(io.StringIO(text), sep=sep, dtype=str)
        except Exception as exc:
            last_err = exc
    raise ValueError(f"CSV 文件读取失败: {last_err}")


def guess_column_mapping(columns: list[str]) -> dict[str, str | None]:
    """Guess sensible default column mappings based on header names."""
    used: set[str] = set()
    mapping: dict[str, str | None] = {}
    lower_cols = [(col, col.lower()) for col in columns]

    # Order matters: more specific fields first so generic "ruc" doesn't steal subcontractor_ruc
    ordered_fields = [
        "gre_number",
        "subcontractor_ruc",
        "subcontractor_name",
        "contracted_ruc_override",
        "trailer_plates",
        "main_plate",
        "issuer_ruc",
        "issuer_name",
        "issue_date",
    ]

    for field in ordered_fields:
        keywords = FIELD_KEYWORDS[field]
        matched: str | None = None
        for kw in keywords:
            for col, low in lower_cols:
                if col in used:
                    continue
                if kw in low:
                    matched = col
                    break
            if matched:
                break
        mapping[field] = matched
        if matched:
            used.add(matched)

    return mapping


def dataframe_to_gre_records(
    df: pd.DataFrame,
    mapping: dict[str, str | None],
    source_name: str = "uploaded_table",
) -> list[GRERecord]:
    """Convert mapped DataFrame rows into normalized GRERecord instances."""

    def _cell(row: pd.Series, field: str) -> str:
        col = mapping.get(field)
        if not col or col == NONE_OPTION or col not in row.index:
            return ""
        val = row[col]
        if pd.isna(val):
            return ""
        return clean_html_text(str(val))

    records: list[GRERecord] = []
    for idx, row in df.iterrows():
        gre_number = _cell(row, "gre_number") or f"ROW-{idx + 1}"
        issuer_ruc = normalize_ruc(_cell(row, "issuer_ruc"))
        issuer_name = _cell(row, "issuer_name")
        main_plate = normalize_plate(_cell(row, "main_plate"))
        trailer_plates = [
            p for p in split_plates(_cell(row, "trailer_plates")) if p != main_plate
        ]
        subcontractor_ruc = normalize_ruc(_cell(row, "subcontractor_ruc"))
        subcontractor_name = _cell(row, "subcontractor_name")
        issue_date = _cell(row, "issue_date")
        contracted_override = normalize_ruc(_cell(row, "contracted_ruc_override"))

        # Skip completely blank rows
        if not issuer_ruc and not main_plate and not _cell(row, "gre_number"):
            continue

        warnings: list[str] = []
        if not issuer_ruc:
            warnings.append("开具方 RUC 为空")
        if not main_plate:
            warnings.append("主车牌为空")

        records.append(
            GRERecord(
                source_file=source_name,
                gre_number=gre_number,
                doc_type="31",
                issue_date=issue_date,
                issuer_ruc=issuer_ruc,
                issuer_name=issuer_name,
                main_plate=main_plate,
                trailer_plates=trailer_plates,
                subcontractor_ruc=subcontractor_ruc,
                subcontractor_name=subcontractor_name,
                is_subcontracted_flag=bool(subcontractor_ruc),
                contracted_ruc_override=contracted_override,
                parse_warnings=warnings,
            )
        )
    return records
