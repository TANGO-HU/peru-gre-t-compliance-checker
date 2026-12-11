"""Normalization and validation utilities for Peruvian RUCs, plates, and MTC dates."""

from __future__ import annotations

import re
from datetime import date, datetime


def clean_html_text(text: str | None) -> str:
    """Normalize extracted HTML/XML text by removing NBSP and collapsing whitespace."""
    if text is None:
        return ""
    cleaned = str(text).replace("\u00a0", " ")
    return re.sub(r"\s+", " ", cleaned).strip()


def normalize_plate(plate: str | None) -> str:
    """Normalize a Peruvian license plate for MTC queries (uppercase alphanumeric, no hyphens).

    Note: MTC's client-side `ValidaForm` rejects hyphenated plates like `A6G-989` with a JS alert.
    """
    if plate is None:
        return ""
    raw = str(plate).strip()
    if raw.lower() in {"nan", "none", "null", "-", "n/a"}:
        return ""
    return re.sub(r"[^A-Za-z0-9]", "", raw).upper()


def split_plates(raw: str | None) -> list[str]:
    """Split a cell containing one or more plates separated by commas, semicolons, slashes, or spaces."""
    if raw is None:
        return []
    text = str(raw).strip()
    if not text or text.lower() in {"nan", "none", "null", "-", "n/a"}:
        return []
    parts = re.split(r"[,;/|\n]+", text)
    seen: list[str] = []
    for part in parts:
        p = normalize_plate(part)
        if p and p not in seen:
            seen.append(p)
    return seen


def normalize_ruc(ruc: str | None) -> str:
    """Normalize a Peruvian RUC string, handling Excel float artifacts like '20100039207.0'."""
    if ruc is None:
        return ""
    raw = str(ruc).strip()
    if not raw or raw.lower() in {"nan", "none", "null", "-", "n/a"}:
        return ""
    # Strip trailing .0 from pandas/Excel numeric reads
    if re.fullmatch(r"\d+\.0+", raw):
        raw = raw.split(".", 1)[0]
    digits = re.sub(r"\D", "", raw)
    return digits


def parse_ruc_list(raw: str | None) -> list[str]:
    """Parse one or more RUCs separated by commas, semicolons, newlines, or spaces."""
    if not raw:
        return []
    parts = re.split(r"[,;|\s]+", str(raw).strip())
    result: list[str] = []
    for part in parts:
        ruc = normalize_ruc(part)
        if ruc and ruc not in result:
            result.append(ruc)
    return result


def parse_mtc_date(date_str: str | None) -> date | None:
    """Parse MTC expiration date strings (typically DD/MM/YYYY)."""
    text = clean_html_text(date_str)
    if not text:
        return None
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def evaluate_mtc_validity(
    estado: str | None,
    vigente_hasta: str | None,
    today: date | None = None,
) -> tuple[bool, str]:
    """Check whether an MTC authorization is both Habilitado/Vigente and not expired."""
    ref_today = today or date.today()
    status_norm = clean_html_text(estado).lower()
    if not status_norm:
        return False, "MTC 状态为空"

    valid_status_keywords = ("habilitado", "vigente", "activo")
    invalid_status_keywords = (
        "cancelado",
        "suspendido",
        "baja",
        "inactivo",
        "inhabilitado",
        "vencido",
        "caducado",
    )

    if any(k in status_norm for k in invalid_status_keywords):
        return False, f"MTC 状态异常：{clean_html_text(estado)}"
    if not any(k in status_norm for k in valid_status_keywords):
        return False, f"MTC 状态非有效：{clean_html_text(estado)}"

    exp_date = parse_mtc_date(vigente_hasta)
    if exp_date is not None and exp_date < ref_today:
        return False, f"MTC 授权已于 {clean_html_text(vigente_hasta)} 过期"

    return True, "有效"
