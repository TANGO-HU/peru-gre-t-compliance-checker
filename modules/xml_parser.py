"""SUNAT UBL 2.1 GRE-Transportista (Tipo 31) XML parser."""

from __future__ import annotations

from pathlib import Path

from lxml import etree

from modules.models import GRERecord
from modules.normalizer import clean_html_text, normalize_plate, normalize_ruc

UBL_NS = {
    "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
    "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
}


def _to_localname_xpath(xpath_expr: str) -> str:
    """Convert a prefixed XPath like './cac:Shipment/cbc:ID' to a namespace-agnostic XPath."""
    parts = xpath_expr.split("/")
    converted: list[str] = []
    for part in parts:
        if not part or part in (".", ".."):
            converted.append(part)
        elif ":" in part and not part.startswith("@"):
            local = part.split(":", 1)[1]
            converted.append(f"*[local-name()='{local}']")
        else:
            converted.append(part)
    return "/".join(converted)


def _extract_texts(root: etree._Element, xpaths: list[str]) -> list[str]:
    """Return all non-empty cleaned texts matching the first XPath that yields results."""
    for expr in xpaths:
        nodes = root.xpath(expr, namespaces=UBL_NS)
        if not nodes:
            nodes = root.xpath(_to_localname_xpath(expr))
        values: list[str] = []
        for node in nodes:
            text = clean_html_text(node.text if isinstance(node, etree._Element) else str(node))
            if text:
                values.append(text)
        if values:
            return values
    return []


def _extract_first(root: etree._Element, xpaths: list[str]) -> str:
    values = _extract_texts(root, xpaths)
    return values[0] if values else ""


def parse_gre_xml_bytes(xml_bytes: bytes, filename: str = "") -> GRERecord:
    """Parse a single SUNAT UBL 2.1 GRE-T XML document from bytes."""
    if not xml_bytes or not xml_bytes.strip():
        raise ValueError("XML 文件内容为空")

    parser = etree.XMLParser(resolve_entities=False, no_network=True, recover=False)
    try:
        root = etree.fromstring(xml_bytes, parser=parser)
    except etree.XMLSyntaxError as exc:
        # Retry with latin-1 decoding fallback if header/encoding mismatched
        try:
            text = xml_bytes.decode("latin-1")
            root = etree.fromstring(text.encode("utf-8"), parser=parser)
        except Exception:
            raise ValueError(f"XML 语法解析失败: {exc}") from exc

    warnings: list[str] = []

    gre_number = _extract_first(root, ["./cbc:ID"])
    doc_type = _extract_first(root, ["./cbc:DespatchAdviceTypeCode"])
    issue_date = _extract_first(root, ["./cbc:IssueDate"])

    if doc_type and doc_type != "31":
        warnings.append(f"单据类型为 {doc_type}，非标准 GRE-Transportista (31)")

    issuer_ruc = normalize_ruc(
        _extract_first(
            root,
            [
                "./cac:DespatchSupplierParty/cac:Party/cac:PartyIdentification/cbc:ID",
                "./cac:DespatchSupplierParty/cbc:CustomerAssignedAccountID",
            ],
        )
    )
    issuer_name = _extract_first(
        root,
        [
            "./cac:DespatchSupplierParty/cac:Party/cac:PartyLegalEntity/cbc:RegistrationName",
            "./cac:DespatchSupplierParty/cac:Party/cac:PartyName/cbc:Name",
        ],
    )

    # Primary vehicle plate (RS 123-2022 Anexo VII item 35)
    all_equipment_plates = [
        normalize_plate(p)
        for p in _extract_texts(
            root,
            [
                "./cac:Shipment/cac:TransportHandlingUnit/cac:TransportEquipment/cbc:ID",
                "./cac:Shipment/cac:ShipmentStage/cac:TransportMeans/cac:RoadTransport/cbc:LicensePlateID",
            ],
        )
        if normalize_plate(p)
    ]
    main_plate = all_equipment_plates[0] if all_equipment_plates else ""

    # Secondary / trailer plates (RS 123-2022 Anexo VII item 38)
    attached_plates = [
        normalize_plate(p)
        for p in _extract_texts(
            root,
            [
                "./cac:Shipment/cac:TransportHandlingUnit/cac:TransportEquipment/cac:AttachedTransportEquipment/cbc:ID",
            ],
        )
        if normalize_plate(p)
    ]
    trailer_plates: list[str] = []
    for p in attached_plates + all_equipment_plates[1:]:
        if p and p != main_plate and p not in trailer_plates:
            trailer_plates.append(p)

    # TUCE / Constancia declared inside XML (RS 123-2022 item 36 & UBL 2.1 variants)
    xml_tuce = _extract_first(
        root,
        [
            "./cac:Shipment/cac:TransportHandlingUnit/cac:TransportEquipment/cac:ApplicableTransportMeans/cbc:RegistrationNationalityID",
            "./cac:Shipment/cac:TransportHandlingUnit/cac:TransportEquipment/cac:ShipmentDocumentReference/cbc:ID",
        ],
    )

    # Subcontracting indicator (note SUNAT RS 123-2022 exact spelling 'Trasporte')
    special_instructions = _extract_texts(
        root, ["./cac:Shipment/cbc:SpecialInstructions"]
    )
    is_subcontracted_flag = any(
        "subcontrat" in instr.lower() for instr in special_instructions
    )

    # Subcontractor RUC & Name (supports both RS 123-2022 original and OSE PartyIdentification paths)
    subcontractor_ruc = normalize_ruc(
        _extract_first(
            root,
            [
                "./cac:Shipment/cac:Consignment/cac:LogisticsOperatorParty/cac:PartyIdentification/cbc:ID",
                "./cac:Shipment/cac:Consignment/cac:LogisticsOperatorParty/cbc:CustomerAssignedAccountID",
                "./cac:Shipment/cac:Consignment/cac:LogisticsOperatorParty/cac:Party/cac:PartyIdentification/cbc:ID",
            ],
        )
    )
    subcontractor_name = _extract_first(
        root,
        [
            "./cac:Shipment/cac:Consignment/cac:LogisticsOperatorParty/cac:Party/cac:PartyLegalEntity/cbc:RegistrationName",
            "./cac:Shipment/cac:Consignment/cac:LogisticsOperatorParty/cac:PartyLegalEntity/cbc:RegistrationName",
            "./cac:Shipment/cac:Consignment/cac:LogisticsOperatorParty/cac:Party/cac:PartyName/cbc:Name",
        ],
    )

    if not gre_number:
        warnings.append("未提取到 GRE 单号 (cbc:ID)")
    if not issuer_ruc:
        warnings.append("未提取到开具方 RUC")
    if not main_plate:
        warnings.append("未提取到主车牌")

    return GRERecord(
        source_file=filename,
        gre_number=gre_number or Path(filename).stem,
        doc_type=doc_type or "31",
        issue_date=issue_date,
        issuer_ruc=issuer_ruc,
        issuer_name=issuer_name,
        main_plate=main_plate,
        trailer_plates=trailer_plates,
        subcontractor_ruc=subcontractor_ruc,
        subcontractor_name=subcontractor_name,
        is_subcontracted_flag=is_subcontracted_flag,
        xml_tuce=xml_tuce,
        parse_warnings=warnings,
    )


def parse_gre_xml_files(
    files: list[tuple[str, bytes]],
) -> tuple[list[GRERecord], list[tuple[str, str]]]:
    """Batch-parse multiple XML files. Returns (records, errors)."""
    records: list[GRERecord] = []
    errors: list[tuple[str, str]] = []
    for filename, content in files:
        try:
            records.append(parse_gre_xml_bytes(content, filename=filename))
        except Exception as exc:
            errors.append((filename, str(exc)))
    return records, errors


def load_xml_samples_from_dir(directory: Path | str) -> tuple[list[GRERecord], list[tuple[str, str]]]:
    """Load all .xml files from a local directory (e.g., samples/)."""
    dir_path = Path(directory)
    if not dir_path.exists():
        return [], []
    xml_paths = sorted(dir_path.glob("*.xml"))
    payload = [(p.name, p.read_bytes()) for p in xml_paths]
    return parse_gre_xml_files(payload)
