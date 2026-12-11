"""Unit tests for SQLite cache TTL/force-refresh and openpyxl color-coded Excel export."""

import io
from datetime import datetime, timedelta, timezone

from openpyxl import load_workbook

from config import (
    CONCLUSION_HIGH_RISK_MISMATCH,
    CONCLUSION_MISSING_SUBCONTRACTOR,
    CONCLUSION_OWN_OK,
    RISK_HIGH,
    RISK_OK,
    RISK_WARN,
)
from modules.cache_db import MTCCacheDB
from modules.excel_exporter import export_audit_to_excel
from modules.models import AuditResult, MTCAuthRecord, MTCQueryResult


def test_sqlite_cache_ttl_and_force_refresh(tmp_path):
    db = MTCCacheDB(tmp_path / "cache.db")
    fresh_ts = datetime.now(timezone.utc).isoformat()
    stale_ts = (datetime.now(timezone.utc) - timedelta(days=20)).isoformat()

    res_fresh = MTCQueryResult(
        plate="A6G989",
        found=True,
        owner_ruc="20100039207",
        owner_name="RANSA COMERCIAL S.A.C",
        status="Habilitado",
        vigente_hasta="02/03/2028",
        is_valid=True,
        constancia_tuce="15M22024974E",
        codigo_mtc="150491CNG",
        all_records=[
            MTCAuthRecord(
                codigo="150491CNG",
                ruc="20100039207",
                razon_social="RANSA COMERCIAL S.A.C",
                estado="Habilitado",
                vigente_hasta="02/03/2028",
                is_valid=True,
                placa="A6G989",
                constancia_tuce="15M22024974E",
            )
        ],
        queried_at=fresh_ts,
    )
    res_stale = MTCQueryResult(
        plate="OLD123",
        found=False,
        status="No encontrado",
        is_valid=False,
        queried_at=stale_ts,
    )
    res_error = MTCQueryResult(
        plate="ERR999",
        found=False,
        status="查询失败",
        error_msg="timeout",
        queried_at=fresh_ts,
    )

    db.upsert_plate(res_fresh)
    db.upsert_plate(res_stale)
    db.upsert_plate(res_error)  # Must NOT be cached

    hit = db.get_plate("a6g-989", ttl_days=15)
    assert hit is not None
    assert hit.source == "缓存命中"
    assert hit.owner_ruc == "20100039207"
    assert hit.constancia_tuce == "15M22024974E"

    assert db.get_plate("A6G989", ttl_days=15, force_refresh=True) is None
    assert db.get_plate("OLD123", ttl_days=15) is None
    assert db.get_plate("OLD123", ttl_days=30) is not None
    assert db.get_plate("ERR999", ttl_days=15) is None


def test_excel_exporter_row_colors():
    def _mk(gre: str, conc: str, risk: str) -> AuditResult:
        return AuditResult(
            source_file="f.xml",
            gre_number=gre,
            issue_date="2026-12-11",
            issuer_ruc="20100039207",
            issuer_name="RANSA",
            main_plate="A6G989",
            trailer_plates_str="",
            subcontractor_ruc="",
            subcontractor_name="",
            contracted_supplier_ruc="20100039207",
            mtc_owner_ruc="20100039207",
            mtc_owner_name="RANSA",
            mtc_status="Habilitado",
            mtc_vigente_hasta="02/03/2028",
            mtc_constancia_tuce="15M22024974E",
            mtc_codigo="150491CNG",
            mtc_modalidad="Mercancias en general",
            mtc_data_source="实时查询",
            trailer_mtc_owner_ruc="",
            trailer_mtc_owner_name="",
            trailer_mtc_status="",
            trailer_mtc_constancia="",
            trailer_check_note="无挂车牌",
            conclusion=conc,
            risk_level=risk,
            audit_detail="测试明细",
        )

    xlsx_bytes = export_audit_to_excel(
        [
            _mk("V001-1", CONCLUSION_OWN_OK, RISK_OK),
            _mk("V001-2", CONCLUSION_MISSING_SUBCONTRACTOR, RISK_WARN),
            _mk("V001-3", CONCLUSION_HIGH_RISK_MISMATCH, RISK_HIGH),
        ]
    )
    wb = load_workbook(io.BytesIO(xlsx_bytes))
    assert wb.sheetnames == ["合规核对明细", "汇总统计"]
    ws = wb["合规核对明细"]
    assert ws["A2"].fill.start_color.rgb.endswith("C6EFCE")  # Green
    assert ws["A3"].fill.start_color.rgb.endswith("FFEB9C")  # Yellow
    assert ws["A4"].fill.start_color.rgb.endswith("FFC7CE")  # Red
