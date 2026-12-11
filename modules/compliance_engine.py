"""Compliance rule engine implementing the 5 Peru GRE-T verification scenarios."""

from __future__ import annotations

from datetime import date

from config import (
    CONCLUSION_HIGH_RISK_MISMATCH,
    CONCLUSION_MISSING_SUBCONTRACTOR,
    CONCLUSION_MTC_INVALID,
    CONCLUSION_OWN_OK,
    CONCLUSION_SUBCONTRACT_OK,
    CONCLUSION_TO_RISK,
    CONCLUSION_WRONG_SUBCONTRACTOR,
    RISK_HIGH,
    RISK_OK,
    RISK_WARN,
)
from modules.models import AuditResult, GRERecord, MTCAuthRecord, MTCQueryResult
from modules.normalizer import evaluate_mtc_validity, normalize_plate, normalize_ruc


def _effective_auth_records(
    mtc_res: MTCQueryResult,
    today: date | None = None,
) -> list[MTCAuthRecord]:
    """Return normalized auth records with up-to-date validity evaluation."""
    if mtc_res.all_records:
        evaluated: list[MTCAuthRecord] = []
        for rec in mtc_res.all_records:
            is_valid, reason = evaluate_mtc_validity(
                rec.estado, rec.vigente_hasta, today=today
            )
            evaluated.append(
                MTCAuthRecord(
                    codigo=rec.codigo,
                    ruc=normalize_ruc(rec.ruc),
                    razon_social=rec.razon_social,
                    modalidad=rec.modalidad,
                    estado=rec.estado,
                    vigente_hasta=rec.vigente_hasta,
                    is_valid=is_valid,
                    validity_reason=reason,
                    placa=rec.placa,
                    constancia_tuce=rec.constancia_tuce,
                    categoria=rec.categoria,
                    serie_chasis=rec.serie_chasis,
                    anio_fabricacion=rec.anio_fabricacion,
                    ejes=rec.ejes,
                    carga_util=rec.carga_util,
                    peso_seco=rec.peso_seco,
                )
            )
        return evaluated

    if mtc_res.found:
        is_valid, reason = evaluate_mtc_validity(
            mtc_res.status, mtc_res.vigente_hasta, today=today
        )
        return [
            MTCAuthRecord(
                codigo=mtc_res.codigo_mtc,
                ruc=normalize_ruc(mtc_res.owner_ruc),
                razon_social=mtc_res.owner_name,
                modalidad=mtc_res.modalidad,
                estado=mtc_res.status,
                vigente_hasta=mtc_res.vigente_hasta,
                is_valid=is_valid,
                validity_reason=reason,
                placa=mtc_res.plate,
                constancia_tuce=mtc_res.constancia_tuce,
            )
        ]
    return []


def _select_best_auth_for_issuer(
    auths: list[MTCAuthRecord],
    issuer_ruc: str,
) -> tuple[MTCAuthRecord | None, bool]:
    """Select the most relevant MTC record for evaluating against a specific GRE issuer.

    Returns (chosen_record, has_any_valid_record).
    """
    valid_auths = [a for a in auths if a.is_valid]
    if not valid_auths:
        return (auths[0] if auths else None), False

    for rec in valid_auths:
        if rec.ruc and rec.ruc == issuer_ruc:
            return rec, True
    return valid_auths[0], True


def _evaluate_trailers(
    trailer_plates: list[str],
    issuer_ruc: str,
    mtc_map: dict[str, MTCQueryResult],
    today: date | None = None,
) -> tuple[str, str, str, str, str, bool]:
    """Inspect trailer plates against MTC results.

    Returns:
        (owner_rucs_str, owner_names_str, statuses_str, constancias_str, check_note, has_issue)
    """
    if not trailer_plates:
        return "", "", "", "", "无挂车牌", False

    owner_rucs: list[str] = []
    owner_names: list[str] = []
    statuses: list[str] = []
    constancias: list[str] = []
    notes: list[str] = []
    has_issue = False

    for raw_plate in trailer_plates:
        plate = normalize_plate(raw_plate)
        mtc_res = mtc_map.get(plate)
        if mtc_res is None:
            owner_rucs.append("-")
            owner_names.append("-")
            statuses.append("未查询")
            constancias.append("-")
            notes.append(f"⚠️ 挂车 {plate} 未执行 MTC 查询")
            has_issue = True
            continue

        if mtc_res.error_msg:
            owner_rucs.append("-")
            owner_names.append("-")
            statuses.append("查询失败")
            constancias.append("-")
            notes.append(f"❌ 挂车 {plate} MTC查询失败: {mtc_res.error_msg}")
            has_issue = True
            continue

        auths = _effective_auth_records(mtc_res, today=today)
        chosen, has_valid = _select_best_auth_for_issuer(auths, issuer_ruc)

        if not mtc_res.found or chosen is None:
            owner_rucs.append("-")
            owner_names.append("-")
            statuses.append("No encontrado")
            constancias.append("-")
            notes.append(f"❌ 挂车 {plate} 在 MTC 无登记记录")
            has_issue = True
            continue

        owner_rucs.append(chosen.ruc or "-")
        owner_names.append(chosen.razon_social or "-")
        statuses.append(
            f"{chosen.estado} ({chosen.vigente_hasta})" if chosen.vigente_hasta else chosen.estado
        )
        constancias.append(chosen.constancia_tuce or "-")

        if not has_valid:
            notes.append(f"❌ 挂车 {plate} 状态异常：{chosen.validity_reason}")
            has_issue = True
        elif issuer_ruc and chosen.ruc and chosen.ruc != issuer_ruc:
            notes.append(
                f"⚠️ 挂车 {plate} 归属 {chosen.ruc}（{chosen.razon_social}），与开具方 {issuer_ruc} 不一致"
            )
            has_issue = True
        else:
            notes.append(
                f"✅ 挂车 {plate} 有效（属 {chosen.ruc}，Constancia: {chosen.constancia_tuce or '无'}）"
            )

    return (
        " / ".join(owner_rucs),
        " / ".join(owner_names),
        " / ".join(statuses),
        " / ".join(constancias),
        "；".join(notes),
        has_issue,
    )


def evaluate_record(
    record: GRERecord,
    global_contracted_rucs: list[str],
    mtc_map: dict[str, MTCQueryResult],
    strict_trailer_check: bool = False,
    today: date | None = None,
) -> AuditResult:
    """Evaluate a single GRERecord against MTC results and the 5 compliance scenarios."""
    issuer_ruc = normalize_ruc(record.issuer_ruc)
    sub_ruc = normalize_ruc(record.subcontractor_ruc)
    main_plate = normalize_plate(record.main_plate)

    if record.contracted_ruc_override:
        contracted_rucs = [normalize_ruc(record.contracted_ruc_override)]
    else:
        contracted_rucs = [normalize_ruc(r) for r in global_contracted_rucs if normalize_ruc(r)]
    contracted_display = ", ".join(contracted_rucs)

    mtc_res = mtc_map.get(main_plate) if main_plate else None

    # Trailer evaluation (always run when trailer plates are present)
    (
        t_rucs,
        t_names,
        t_statuses,
        t_constancias,
        t_note,
        trailer_has_issue,
    ) = _evaluate_trailers(record.trailer_plates, issuer_ruc, mtc_map, today=today)

    # Default MTC display fields
    mtc_owner_ruc = ""
    mtc_owner_name = ""
    mtc_status = ""
    mtc_vigente_hasta = ""
    mtc_constancia = ""
    mtc_codigo = ""
    mtc_modalidad = ""
    mtc_source = mtc_res.source if mtc_res else "未查询"

    # --- Scenario 5 checks: missing plate / query error / not found / invalid status or expired ---
    if not main_plate:
        conclusion = CONCLUSION_MTC_INVALID
        detail = "GRE 记录中缺少主车牌号，无法核对 MTC 归属。"
        mtc_status = "车牌缺失"
    elif mtc_res is None:
        conclusion = CONCLUSION_MTC_INVALID
        detail = f"主车牌 {main_plate} 未获取到 MTC 查询结果。"
        mtc_status = "未查询"
    elif mtc_res.error_msg:
        conclusion = CONCLUSION_MTC_INVALID
        detail = f"主车牌 {main_plate} 查询 MTC 失败：{mtc_res.error_msg}"
        mtc_status = mtc_res.status or "查询失败"
    elif not mtc_res.found:
        conclusion = CONCLUSION_MTC_INVALID
        detail = f"主车牌 {main_plate} 在 MTC 货运登记系统中无记录（No se encontraron resultados）。"
        mtc_status = mtc_res.status or "No encontrado"
    else:
        auths = _effective_auth_records(mtc_res, today=today)
        chosen, has_valid = _select_best_auth_for_issuer(auths, issuer_ruc)

        if chosen is not None:
            mtc_owner_ruc = chosen.ruc
            mtc_owner_name = chosen.razon_social
            mtc_status = chosen.estado
            mtc_vigente_hasta = chosen.vigente_hasta
            mtc_constancia = chosen.constancia_tuce
            mtc_codigo = chosen.codigo
            mtc_modalidad = chosen.modalidad

        if not has_valid or chosen is None:
            conclusion = CONCLUSION_MTC_INVALID
            reason = chosen.validity_reason if chosen else "无有效授权"
            detail = f"主车牌 {main_plate} 的 MTC 资质无效或已过期（{reason}）。"
        elif not issuer_ruc:
            conclusion = CONCLUSION_HIGH_RISK_MISMATCH
            detail = (
                f"GRE 缺少开具方 RUC；主车牌 {main_plate} 在 MTC 登记归属 "
                f"{mtc_owner_ruc}（{mtc_owner_name}）。"
            )
        elif issuer_ruc != mtc_owner_ruc:
            # --- Scenario 4: GRE issuer != MTC owner ---
            conclusion = CONCLUSION_HIGH_RISK_MISMATCH
            a_hint = contracted_display or "签约供应商A"
            detail = (
                f"GRE开具方({issuer_ruc})与MTC登记车主({mtc_owner_ruc} - {mtc_owner_name})不符！"
                f"应由 {mtc_owner_ruc}（{mtc_owner_name}）开具 GRE-T 并注明 {a_hint} 转包。"
            )
        elif mtc_owner_ruc in contracted_rucs:
            # --- Scenario 1: GRE issuer == MTC owner == Contracted Supplier A ---
            conclusion = CONCLUSION_OWN_OK
            detail = (
                f"签约供应商 {mtc_owner_ruc}（{mtc_owner_name}）自有车辆承运，"
                f"状态 {mtc_status}（有效期至 {mtc_vigente_hasta or '未标注'}）。"
            )
        else:
            # GRE issuer == MTC owner (B), and B != A
            if sub_ruc and sub_ruc in contracted_rucs:
                # --- Scenario 2: Valid subcontracting ---
                conclusion = CONCLUSION_SUBCONTRACT_OK
                detail = (
                    f"实际承运人 {mtc_owner_ruc}（{mtc_owner_name}）开具 GRE-T，"
                    f"且 XML 已正确注明转包方为签约供应商 {sub_ruc}。"
                )
            elif not sub_ruc:
                # --- Scenario 3: Missing subcontractor ---
                conclusion = CONCLUSION_MISSING_SUBCONTRACTOR
                a_hint = contracted_display or "签约供应商A"
                detail = (
                    f"实际承运人 {mtc_owner_ruc}（{mtc_owner_name}）已正确开具 GRE-T，"
                    f"但与签约供应商({a_hint})不一致且 XML 未填写转包方 RUC，存在漏填转包方风险。"
                )
            else:
                # --- Scenario 3 extension: Subcontractor filled, but != Supplier A ---
                conclusion = CONCLUSION_WRONG_SUBCONTRACTOR
                a_hint = contracted_display or "签约供应商A"
                detail = (
                    f"实际承运人 {mtc_owner_ruc}（{mtc_owner_name}）已开具 GRE-T，"
                    f"但 XML 填报的转包方 RUC({sub_ruc}) 与签约供应商({a_hint})不一致，请人工核实。"
                )

        # Append multi-authorization info when a plate holds multiple MTC authorizations
        if len(auths) > 1:
            other_codes = ", ".join(f"{a.codigo}({a.estado})" for a in auths)
            detail += f" [共查到 {len(auths)} 条MTC授权: {other_codes}]"

    # Optional strict trailer escalation
    risk_level = CONCLUSION_TO_RISK[conclusion]
    if trailer_has_issue:
        if strict_trailer_check and risk_level == RISK_OK:
            conclusion = CONCLUSION_MTC_INVALID if "❌" in t_note else CONCLUSION_WRONG_SUBCONTRACTOR
            risk_level = CONCLUSION_TO_RISK[conclusion]
            detail += f" | 挂车联动拦截：{t_note}"
        else:
            detail += f" | 挂车提示：{t_note}"

    return AuditResult(
        source_file=record.source_file,
        gre_number=record.gre_number,
        issue_date=record.issue_date,
        issuer_ruc=issuer_ruc,
        issuer_name=record.issuer_name,
        main_plate=main_plate,
        trailer_plates_str=", ".join(record.trailer_plates),
        subcontractor_ruc=sub_ruc,
        subcontractor_name=record.subcontractor_name,
        contracted_supplier_ruc=contracted_display,
        mtc_owner_ruc=mtc_owner_ruc,
        mtc_owner_name=mtc_owner_name,
        mtc_status=mtc_status,
        mtc_vigente_hasta=mtc_vigente_hasta,
        mtc_constancia_tuce=mtc_constancia,
        mtc_codigo=mtc_codigo,
        mtc_modalidad=mtc_modalidad,
        mtc_data_source=mtc_source,
        trailer_mtc_owner_ruc=t_rucs,
        trailer_mtc_owner_name=t_names,
        trailer_mtc_status=t_statuses,
        trailer_mtc_constancia=t_constancias,
        trailer_check_note=t_note,
        conclusion=conclusion,
        risk_level=risk_level,
        audit_detail=detail,
        xml_tuce=record.xml_tuce,
        parse_warnings="；".join(record.parse_warnings),
    )


def evaluate_batch(
    records: list[GRERecord],
    global_contracted_rucs: list[str],
    mtc_map: dict[str, MTCQueryResult],
    strict_trailer_check: bool = False,
    today: date | None = None,
) -> list[AuditResult]:
    """Evaluate all GRE-T records in a batch."""
    return [
        evaluate_record(
            rec,
            global_contracted_rucs=global_contracted_rucs,
            mtc_map=mtc_map,
            strict_trailer_check=strict_trailer_check,
            today=today,
        )
        for rec in records
    ]


def summarize_results(results: list[AuditResult]) -> dict[str, int]:
    """Compute top-level KPI metrics from evaluated results."""
    total = len(results)
    ok_cnt = sum(1 for r in results if r.risk_level == RISK_OK)
    warn_cnt = sum(1 for r in results if r.risk_level == RISK_WARN)
    high_cnt = sum(1 for r in results if r.risk_level == RISK_HIGH)
    return {
        "total": total,
        "ok": ok_cnt,
        "warn": warn_cnt,
        "high": high_cnt,
    }
