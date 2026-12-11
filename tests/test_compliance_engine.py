"""Unit tests for all 5 compliance scenarios, multi-auth handling, and trailer checks."""

from datetime import date

from config import (
    CONCLUSION_HIGH_RISK_MISMATCH,
    CONCLUSION_MISSING_SUBCONTRACTOR,
    CONCLUSION_MTC_INVALID,
    CONCLUSION_OWN_OK,
    CONCLUSION_SUBCONTRACT_OK,
    CONCLUSION_WRONG_SUBCONTRACTOR,
    RISK_HIGH,
    RISK_OK,
    RISK_WARN,
)
from modules.compliance_engine import evaluate_record
from modules.models import GRERecord, MTCAuthRecord, MTCQueryResult


def _valid_mtc(plate: str, ruc: str, name: str, vigencia: str = "02/03/2028") -> MTCQueryResult:
    auth = MTCAuthRecord(
        codigo="150491CNG",
        ruc=ruc,
        razon_social=name,
        modalidad="Mercancias en general",
        estado="Habilitado",
        vigente_hasta=vigencia,
        is_valid=True,
        placa=plate,
        constancia_tuce="15M22024974E",
    )
    return MTCQueryResult(
        plate=plate,
        found=True,
        owner_ruc=ruc,
        owner_name=name,
        status="Habilitado",
        vigente_hasta=vigencia,
        is_valid=True,
        constancia_tuce="15M22024974E",
        codigo_mtc="150491CNG",
        modalidad="Mercancias en general",
        all_records=[auth],
    )


TODAY = date(2026, 12, 11)
RUC_A = "20111111111"
RUC_B = "20222222222"
RUC_C = "20333333333"


def test_scenario_1_own_ok():
    rec = GRERecord(gre_number="V001-1", issuer_ruc=RUC_A, main_plate="AAA111")
    res = evaluate_record(rec, [RUC_A], {"AAA111": _valid_mtc("AAA111", RUC_A, "EMPRESA A")}, today=TODAY)
    assert res.conclusion == CONCLUSION_OWN_OK
    assert res.risk_level == RISK_OK


def test_scenario_2_subcontract_ok():
    rec = GRERecord(
        gre_number="V001-2",
        issuer_ruc=RUC_B,
        main_plate="BBB222",
        subcontractor_ruc=RUC_A,
    )
    res = evaluate_record(rec, [RUC_A], {"BBB222": _valid_mtc("BBB222", RUC_B, "EMPRESA B")}, today=TODAY)
    assert res.conclusion == CONCLUSION_SUBCONTRACT_OK
    assert res.risk_level == RISK_OK


def test_scenario_3_missing_subcontractor():
    rec = GRERecord(
        gre_number="V001-3",
        issuer_ruc=RUC_B,
        main_plate="BBB222",
        subcontractor_ruc="",
    )
    res = evaluate_record(rec, [RUC_A], {"BBB222": _valid_mtc("BBB222", RUC_B, "EMPRESA B")}, today=TODAY)
    assert res.conclusion == CONCLUSION_MISSING_SUBCONTRACTOR
    assert res.risk_level == RISK_WARN


def test_scenario_3b_wrong_subcontractor():
    rec = GRERecord(
        gre_number="V001-3B",
        issuer_ruc=RUC_B,
        main_plate="BBB222",
        subcontractor_ruc=RUC_C,
    )
    res = evaluate_record(rec, [RUC_A], {"BBB222": _valid_mtc("BBB222", RUC_B, "EMPRESA B")}, today=TODAY)
    assert res.conclusion == CONCLUSION_WRONG_SUBCONTRACTOR
    assert res.risk_level == RISK_WARN


def test_scenario_4_high_risk_mismatch():
    rec = GRERecord(
        gre_number="V001-4",
        issuer_ruc=RUC_A,
        main_plate="BBB222",
    )
    res = evaluate_record(rec, [RUC_A], {"BBB222": _valid_mtc("BBB222", RUC_B, "EMPRESA B")}, today=TODAY)
    assert res.conclusion == CONCLUSION_HIGH_RISK_MISMATCH
    assert res.risk_level == RISK_HIGH
    assert RUC_B in res.audit_detail
    assert RUC_A in res.audit_detail


def test_scenario_5_not_found_and_expired():
    rec1 = GRERecord(gre_number="V001-5A", issuer_ruc=RUC_A, main_plate="ZZZ999")
    mtc_not_found = MTCQueryResult(plate="ZZZ999", found=False, status="No encontrado", is_valid=False)
    res1 = evaluate_record(rec1, [RUC_A], {"ZZZ999": mtc_not_found}, today=TODAY)
    assert res1.conclusion == CONCLUSION_MTC_INVALID
    assert res1.risk_level == RISK_HIGH

    rec2 = GRERecord(gre_number="V001-5B", issuer_ruc=RUC_A, main_plate="EXP001")
    mtc_expired = _valid_mtc("EXP001", RUC_A, "EMPRESA A", vigencia="01/01/2025")
    res2 = evaluate_record(rec2, [RUC_A], {"EXP001": mtc_expired}, today=TODAY)
    assert res2.conclusion == CONCLUSION_MTC_INVALID
    assert "过期" in res2.audit_detail


def test_trailer_strict_vs_default_mode():
    rec = GRERecord(
        gre_number="V001-6",
        issuer_ruc=RUC_A,
        main_plate="AAA111",
        trailer_plates=["ZZZ999"],
    )
    mtc_map = {
        "AAA111": _valid_mtc("AAA111", RUC_A, "EMPRESA A"),
        "ZZZ999": MTCQueryResult(plate="ZZZ999", found=False, status="No encontrado", is_valid=False),
    }

    res_default = evaluate_record(rec, [RUC_A], mtc_map, strict_trailer_check=False, today=TODAY)
    assert res_default.conclusion == CONCLUSION_OWN_OK
    assert "ZZZ999" in res_default.trailer_check_note

    res_strict = evaluate_record(rec, [RUC_A], mtc_map, strict_trailer_check=True, today=TODAY)
    assert res_strict.conclusion == CONCLUSION_MTC_INVALID
    assert res_strict.risk_level == RISK_HIGH
