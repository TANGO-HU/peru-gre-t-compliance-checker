"""Data models for GRE-T records, MTC query results, and compliance audit outcomes."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class GRERecord:
    """Normalized GRE-Transportista document extracted from XML or tabular upload."""

    source_file: str = ""
    gre_number: str = ""
    doc_type: str = "31"
    issue_date: str = ""
    issuer_ruc: str = ""
    issuer_name: str = ""
    main_plate: str = ""
    trailer_plates: list[str] = field(default_factory=list)
    subcontractor_ruc: str = ""
    subcontractor_name: str = ""
    is_subcontracted_flag: bool = False
    xml_tuce: str = ""
    contracted_ruc_override: str = ""
    parse_warnings: list[str] = field(default_factory=list)


@dataclass
class MTCAuthRecord:
    """A single MTC authorization entry returned for a vehicle plate."""

    codigo: str = ""
    ruc: str = ""
    razon_social: str = ""
    modalidad: str = ""
    estado: str = ""
    vigente_hasta: str = ""
    is_valid: bool = False
    validity_reason: str = ""
    placa: str = ""
    constancia_tuce: str = ""
    categoria: str = ""
    serie_chasis: str = ""
    anio_fabricacion: str = ""
    ejes: str = ""
    carga_util: str = ""
    peso_seco: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MTCAuthRecord:
        allowed = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in allowed}
        return cls(**filtered)


@dataclass
class MTCQueryResult:
    """Aggregated MTC lookup result for a single normalized license plate."""

    plate: str
    found: bool = False
    owner_ruc: str = ""
    owner_name: str = ""
    status: str = ""
    vigente_hasta: str = ""
    is_valid: bool = False
    constancia_tuce: str = ""
    codigo_mtc: str = ""
    modalidad: str = ""
    all_records: list[MTCAuthRecord] = field(default_factory=list)
    queried_at: str = ""
    source: str = "实时查询"  # "缓存命中" | "实时查询" | "查询失败"
    error_msg: str = ""


@dataclass
class AuditResult:
    """Final compliance evaluation row for one GRE-T record."""

    source_file: str
    gre_number: str
    issue_date: str
    issuer_ruc: str
    issuer_name: str
    main_plate: str
    trailer_plates_str: str
    subcontractor_ruc: str
    subcontractor_name: str
    contracted_supplier_ruc: str
    # Primary vehicle MTC data
    mtc_owner_ruc: str
    mtc_owner_name: str
    mtc_status: str
    mtc_vigente_hasta: str
    mtc_constancia_tuce: str
    mtc_codigo: str
    mtc_modalidad: str
    mtc_data_source: str
    # Trailer vehicle MTC summary
    trailer_mtc_owner_ruc: str
    trailer_mtc_owner_name: str
    trailer_mtc_status: str
    trailer_mtc_constancia: str
    trailer_check_note: str
    # Compliance conclusion
    conclusion: str
    risk_level: str
    audit_detail: str
    xml_tuce: str = ""
    parse_warnings: str = ""

    def to_display_dict(self) -> dict[str, Any]:
        return {
            "核对结论": self.conclusion,
            "风险等级": self.risk_level,
            "GRE单号": self.gre_number,
            "开具日期": self.issue_date,
            "GRE开具方RUC": self.issuer_ruc,
            "GRE开具方名称": self.issuer_name,
            "主车牌": self.main_plate,
            "MTC车牌所属RUC": self.mtc_owner_ruc,
            "MTC车牌所属公司": self.mtc_owner_name,
            "MTC车辆状态": self.mtc_status,
            "MTC有效期至": self.mtc_vigente_hasta,
            "MTC Constancia(TUCE)": self.mtc_constancia_tuce,
            "MTC授权代码": self.mtc_codigo,
            "XML转包方RUC": self.subcontractor_ruc,
            "XML转包方名称": self.subcontractor_name,
            "签约供应商RUC(A)": self.contracted_supplier_ruc,
            "核查说明与建议": self.audit_detail,
            "挂车牌": self.trailer_plates_str,
            "挂车MTC所属RUC": self.trailer_mtc_owner_ruc,
            "挂车MTC所属公司": self.trailer_mtc_owner_name,
            "挂车MTC状态": self.trailer_mtc_status,
            "挂车Constancia(TUCE)": self.trailer_mtc_constancia,
            "挂车核查备注": self.trailer_check_note,
            "XML申报TUCE": self.xml_tuce,
            "MTC数据来源": self.mtc_data_source,
            "来源文件": self.source_file,
            "解析提示": self.parse_warnings,
        }
