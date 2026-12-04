import base64
import io
import zipfile
from datetime import date, timedelta
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import get_db, init_db
from app.main import app
from app.models import Customer, HubOperation, Recommendation, Shipment, SupervisorAuditLog
from app.services.xlsx_parser import parse_xlsx_rows


def _build_shared_strings_sparse_xlsx() -> bytes:
    """Create a realistic .xlsx workbook using sharedStrings.xml and sparse cell coordinates."""
    headers = [
        "AWB",
        "Master AWB",
        "Boxes",
        "Consignee",
        "Pincode",
        "Segment",
        "Arrival Date",
        "Promise Date",
        "Weight (kg)",
        "Payment Mode",
        "COD Amount",
    ]
    # Note: Promise Date uses Excel integer serial 45880 (2025-08-11), Arrival Date 45878 (2025-08-09)
    rows_raw = [
        ["XLSX-901-B1", "XLSX-901", "2", "Atlas Logistics Ltd", "560037", "B2BC", "45878", "45881", "22.5", "cod", "4200"],
        ["XLSX-901-B2", "XLSX-901", "2", "Atlas Logistics Ltd", "560037", "B2BC", "45878", "45881", "22.5", "cod", "4200"],
        ["XLSX-902-B1", "", "1", "Meera Krishnan", "560001", "B2C", "2025-08-09", "2025-08-09", "1.4", "prepaid", "0"],
    ]

    # Collect unique shared strings for cells except numeric columns (Boxes=2, Arrival=6, Promise=7, Weight=8, COD=10 when numeric)
    strings: list[str] = []
    str_idx: dict[str, int] = {}

    def add_s(val: str) -> int:
        if val not in str_idx:
            str_idx[val] = len(strings)
            strings.append(val)
        return str_idx[val]

    col_letters = "ABCDEFGHIJK"
    sheet_rows_xml = []
    header_cells = "".join(
        f'<c r="{col_letters[i]}1" t="s"><v>{add_s(h)}</v></c>' for i, h in enumerate(headers)
    )
    sheet_rows_xml.append(f'<row r="1">{header_cells}</row>')

    for r_idx, row in enumerate(rows_raw, start=2):
        cells = []
        for c_idx, val in enumerate(row):
            if val == "":
                continue  # sparse blank cell!
            ref = f"{col_letters[c_idx]}{r_idx}"
            if c_idx in {2, 8, 10} or (c_idx in {6, 7} and val.isdigit()):
                cells.append(f'<c r="{ref}"><v>{val}</v></c>')
            else:
                cells.append(f'<c r="{ref}" t="s"><v>{add_s(val)}</v></c>')
        sheet_rows_xml.append(f'<row r="{r_idx}">{"".join(cells)}</row>')

    shared_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="{len(strings)}" uniqueCount="{len(strings)}">'
        + "".join(f"<si><t>{s}</t></si>" for s in strings)
        + "</sst>"
    )
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(sheet_rows_xml)}</sheetData>'
        "</worksheet>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-officedocument.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.sharedStrings+xml"/>'
        "</Types>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    wb_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="CarrierExport" sheetId="1" r:id="rId1"/></sheets>'
        "</workbook>"
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>'
        "</Relationships>"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", wb_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/sharedStrings.xml", shared_xml)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return buf.getvalue()


@pytest.fixture()
def int_client(tmp_path):
    db_file = tmp_path / "integrations_m2.db"
    test_engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    TestingSession = sessionmaker(bind=test_engine, autoflush=False, autocommit=False, future=True)
    init_db(test_engine)

    with TestingSession() as db:
        db.add(
            HubOperation(
                hub_id="HUB-BLR-01",
                name="Bengaluru Hub",
                max_capacity_units=200,
                congestion_threshold=0.85,
            )
        )
        db.commit()

    def override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as tc:
        sup_tok = tc.post("/auth/login", json={"username": "supervisor.ops", "password": "supervisor123"}).json()["access_token"]
        scan_tok = tc.post("/auth/login", json={"username": "scanner.dock", "password": "scanner123"}).json()["access_token"]
        yield tc, {"Authorization": f"Bearer {sup_tok}"}, {"Authorization": f"Bearer {scan_tok}"}, TestingSession
    app.dependency_overrides.clear()
    test_engine.dispose()


def test_xlsx_template_and_carrier_sheet_import(int_client):
    tc, sup_h, scan_h, TestingSession = int_client

    # 1. Template .xlsx downloads as a valid workbook and round-trips through parse_xlsx_rows
    tmpl_resp = tc.get("/integrations/sheets/template.xlsx", headers=scan_h)
    assert tmpl_resp.status_code == 200
    assert tmpl_resp.content[:4] == b"PK\x03\x04"
    parsed_tmpl = parse_xlsx_rows(tmpl_resp.content)
    assert len(parsed_tmpl) == 1
    assert parsed_tmpl[0]["Master AWB"] == "EXT-DEMO-1001"

    # 2. Realistic sharedStrings + sparse column + Excel date serial .xlsx upload
    xlsx_bytes = _build_shared_strings_sparse_xlsx()
    b64 = base64.b64encode(xlsx_bytes).decode("ascii")

    # Scanner role blocked from importing
    forbidden = tc.post(
        "/integrations/sheets/import",
        json={"filename": "dispatch_sheet.xlsx", "content_base64": b64},
        headers=scan_h,
    )
    assert forbidden.status_code == 403

    imp = tc.post(
        "/integrations/sheets/import",
        json={"filename": "dispatch_sheet.xlsx", "content_base64": b64},
        headers=sup_h,
    )
    assert imp.status_code == 200, imp.text
    res = imp.json()
    assert res["rows_processed"] == 3
    assert res["created_shipments"] == 2
    assert res["mps_shipments"] == 1
    assert set(res["master_awbs"]) == {"XLSX-901", "XLSX-902-B1"}

    # Verify DB fields including Excel serial dates (45878 -> 2025-08-09, 45881 -> 2025-08-12), heavy B2BC, and sparse cell alignment
    with TestingSession() as db:
        s901 = db.query(Shipment).filter(Shipment.master_awb == "XLSX-901").first()
        assert s901 is not None
        assert s901.expected_box_count == 2
        assert s901.weight_kg == 22.5
        assert s901.payment_mode == "cod"
        assert s901.cod_amount == 4200
        assert s901.hub_arrival_date == date(2025, 8, 9)
        assert s901.promised_date == date(2025, 8, 12)
        assert s901.external_source == "excel_xlsx"
        c901 = db.query(Customer).filter(Customer.customer_id == s901.customer_id).first()
        assert c901 is not None and c901.customer_type == "B2BC"

        s902 = db.query(Shipment).filter(Shipment.master_awb == "XLSX-902-B1").first()
        assert s902 is not None
        assert s902.weight_kg == 1.4
        assert s902.payment_mode == "prepaid"
        c902 = db.query(Customer).filter(Customer.customer_id == s902.customer_id).first()
        assert c902 is not None and c902.name == "Meera Krishnan" and c902.pincode == "560001"

    # 3. Flexible alias CSV import with Status = dispatch_blocked
    csv_payload = (
        "AWB,Customer Name,Zip,EDD,Status\n"
        "CSV-ALIAS-1,Delta Retail,560048,2025-08-10,dispatch_blocked\n"
    )
    csv_imp = tc.post(
        "/integrations/sheets/import",
        json={"filename": "custom_export.csv", "csv_text": csv_payload},
        headers=sup_h,
    )
    assert csv_imp.status_code == 200, csv_imp.text
    with TestingSession() as db:
        scsv = db.query(Shipment).filter(Shipment.master_awb == "CSV-ALIAS-1").first()
        assert scsv is not None
        assert scsv.lifecycle_state == "DISPATCH_BLOCKED"

    # 4. Corrupt zip / legacy .xls validation
    bad_xlsx = tc.post(
        "/integrations/sheets/import",
        json={"filename": "bad.xlsx", "content_base64": base64.b64encode(b"not-a-zip").decode()},
        headers=sup_h,
    )
    assert bad_xlsx.status_code == 400
    bad_xls = tc.post(
        "/integrations/sheets/import",
        json={"filename": "legacy.xls", "csv_text": "a,b\n1,2"},
        headers=sup_h,
    )
    assert bad_xls.status_code == 400


def test_external_live_decision_api_stateless_and_persisted(int_client):
    tc, sup_h, scan_h, TestingSession = int_client
    today = date(2025, 8, 9)  # Saturday

    payload = {
        "mode": "hybrid",
        "target_date": today.isoformat(),
        "persist": False,
        "shipments": [
            {
                "master_awb": "API-SAT-B2BC",
                "customer_name": "Orion Aerospace",
                "customer_type": "B2BC",
                "promised_date": (today + timedelta(days=2)).isoformat(),
                "sla_deadline": (today + timedelta(days=4)).isoformat(),
                "hub_arrival_date": today.isoformat(),
                "weight_kg": 18.0,
                "shipment_size": "bulky",
                "shipment_type": "heavy",
            },
            {
                "master_awb": "API-MPS-GAP",
                "customer_name": "Kiran Rao",
                "customer_type": "B2C",
                "expected_box_count": 3,
                "scanned_box_count": 1,
            },
            {
                "master_awb": "API-CV-DMG",
                "customer_name": "Kiran Rao",
                "customer_type": "B2C",
                "cv_condition_grade": "DAMAGED_HOLD",
                "cv_damage_probability": 0.88,
                "cv_flags": ["wet_stain"],
            },
            {
                "master_awb": "API-AGING-SLA",
                "customer_name": "Priya Nair",
                "customer_type": "B2C",
                "promised_date": (today - timedelta(days=1)).isoformat(),
                "sla_deadline": (today - timedelta(days=1)).isoformat(),
                "hub_arrival_date": (today - timedelta(days=6)).isoformat(),
            },
        ],
    }

    # Stateless evaluation works even for read/scanner clients and touches zero DB tables
    stateless_resp = tc.post("/integrations/v1/evaluate", json=payload, headers=scan_h)
    assert stateless_resp.status_code == 200, stateless_resp.text
    s_body = stateless_resp.json()
    assert s_body["persisted"] is False
    assert s_body["count"] == 4

    by_awb = {d["master_awb"]: d for d in s_body["decisions"]}
    assert by_awb["API-SAT-B2BC"]["action"] == "HOLD_WEEKEND_B2B"
    assert by_awb["API-MPS-GAP"]["action"] == "RESOLVE_PIECES"
    assert by_awb["API-CV-DMG"]["action"] == "INSPECT_DAMAGE"
    assert by_awb["API-AGING-SLA"]["action"] == "ESCALATE_AGING"

    with TestingSession() as db:
        assert db.query(Shipment).filter(Shipment.master_awb.like("API-%")).count() == 0

    # Scanner forbidden when persist=True
    scan_persist = tc.post("/integrations/v1/evaluate", json={**payload, "persist": True}, headers=scan_h)
    assert scan_persist.status_code == 403

    # Supervisor persist=True saves Shipment, Recommendations, and Audit entry
    sup_persist = tc.post(
        "/integrations/v1/evaluate",
        json={**payload, "shipments": [payload["shipments"][0]], "persist": True},
        headers=sup_h,
    )
    assert sup_persist.status_code == 200, sup_persist.text
    assert sup_persist.json()["persisted"] is True

    with TestingSession() as db:
        saved = db.query(Shipment).filter(Shipment.master_awb == "API-SAT-B2BC").first()
        assert saved is not None
        assert saved.external_source == "external_api"
        assert db.query(Recommendation).filter(Recommendation.shipment_id == saved.shipment_id).count() == 1
        assert (
            db.query(SupervisorAuditLog)
            .filter(SupervisorAuditLog.supervisor_action == "EXTERNAL_API_EVALUATE")
            .count()
            == 1
        )
