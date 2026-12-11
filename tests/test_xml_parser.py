"""Unit tests for SUNAT UBL 2.1 GRE-T XML parser and tabular loader."""

import io
import pandas as pd

from modules.tabular_loader import dataframe_to_gre_records, guess_column_mapping, read_tabular_bytes
from modules.xml_parser import parse_gre_xml_bytes

XML_SUBCONTRACT_PARTY_ID = b"""<?xml version="1.0" encoding="UTF-8"?>
<DespatchAdvice xmlns="urn:oasis:names:specification:ubl:schema:xsd:DespatchAdvice-2"
                xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
                xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
    <cbc:ID>V005-00008888</cbc:ID>
    <cbc:IssueDate>2026-12-01</cbc:IssueDate>
    <cbc:DespatchAdviceTypeCode>31</cbc:DespatchAdviceTypeCode>
    <cac:DespatchSupplierParty>
        <cac:Party>
            <cac:PartyIdentification><cbc:ID schemeID="6">20999888777</cbc:ID></cac:PartyIdentification>
            <cac:PartyLegalEntity><cbc:RegistrationName>TRANSPORTES B S.A.C.</cbc:RegistrationName></cac:PartyLegalEntity>
        </cac:Party>
    </cac:DespatchSupplierParty>
    <cac:Shipment>
        <cbc:ID>SUNAT_Envio</cbc:ID>
        <cbc:SpecialInstructions>SUNAT_Envio_IndicadorTrasporteSubcontratado</cbc:SpecialInstructions>
        <cac:Consignment>
            <cbc:ID>SUNAT_Envio</cbc:ID>
            <cac:LogisticsOperatorParty>
                <cac:PartyIdentification><cbc:ID schemeID="6">20111222333</cbc:ID></cac:PartyIdentification>
                <cac:PartyLegalEntity><cbc:RegistrationName>OPERADOR A S.A.C.</cbc:RegistrationName></cac:PartyLegalEntity>
            </cac:LogisticsOperatorParty>
        </cac:Consignment>
        <cac:TransportHandlingUnit>
            <cac:TransportEquipment>
                <cbc:ID>ABC-123</cbc:ID>
                <cac:ApplicableTransportMeans>
                    <cbc:RegistrationNationalityID>15M99988877E</cbc:RegistrationNationalityID>
                </cac:ApplicableTransportMeans>
                <cac:AttachedTransportEquipment>
                    <cbc:ID>DEF-456</cbc:ID>
                </cac:AttachedTransportEquipment>
                <cac:AttachedTransportEquipment>
                    <cbc:ID>GHI-789</cbc:ID>
                </cac:AttachedTransportEquipment>
            </cac:TransportEquipment>
        </cac:TransportHandlingUnit>
    </cac:Shipment>
</DespatchAdvice>
"""


def test_parse_gre_xml_party_id_subcontractor_and_trailers():
    rec = parse_gre_xml_bytes(XML_SUBCONTRACT_PARTY_ID, filename="test.xml")
    assert rec.gre_number == "V005-00008888"
    assert rec.issue_date == "2026-12-01"
    assert rec.issuer_ruc == "20999888777"
    assert rec.issuer_name == "TRANSPORTES B S.A.C."
    assert rec.main_plate == "ABC123"
    assert rec.trailer_plates == ["DEF456", "GHI789"]
    assert rec.subcontractor_ruc == "20111222333"
    assert rec.subcontractor_name == "OPERADOR A S.A.C."
    assert rec.is_subcontracted_flag is True
    assert rec.xml_tuce == "15M99988877E"
    assert rec.parse_warnings == []


def test_parse_sample_customer_assigned_account_id():
    from config import SAMPLES_DIR

    sample_path = SAMPLES_DIR / "20100039207-31-V001-00001002.xml"
    rec = parse_gre_xml_bytes(sample_path.read_bytes(), filename=sample_path.name)
    assert rec.gre_number == "V001-00001002"
    assert rec.issuer_ruc == "20100039207"
    assert rec.main_plate == "A6G989"
    assert rec.trailer_plates == ["ZZZ999"]
    assert rec.subcontractor_ruc == "20555111222"
    assert rec.subcontractor_name == "PROVEEDOR CONTRATADO A S.A.C."
    assert rec.xml_tuce == "15M22024974E"


def test_tabular_csv_loader_and_mapping():
    csv_data = (
        "GRE单号;GRE开具方RUC;主车牌;挂车牌;XML转包方RUC;签约供应商RUC\n"
        "V001-1;20100039207.0;a6g-989;zzz-999;;20100039207\n"
    ).encode("utf-8")
    df = read_tabular_bytes(csv_data, "demo.csv")
    mapping = guess_column_mapping(list(df.columns))
    assert mapping["gre_number"] == "GRE单号"
    assert mapping["issuer_ruc"] == "GRE开具方RUC"
    assert mapping["main_plate"] == "主车牌"
    assert mapping["trailer_plates"] == "挂车牌"
    assert mapping["subcontractor_ruc"] == "XML转包方RUC"
    assert mapping["contracted_ruc_override"] == "签约供应商RUC"

    recs = dataframe_to_gre_records(df, mapping, source_name="demo.csv")
    assert len(recs) == 1
    assert recs[0].issuer_ruc == "20100039207"
    assert recs[0].main_plate == "A6G989"
    assert recs[0].trailer_plates == ["ZZZ999"]
    assert recs[0].contracted_ruc_override == "20100039207"
