import csv
import io
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.database import get_db, init_db
from app.main import app
from app.models import HubOperation
from app.services.delhivery_csv import DELHIVERY_COLUMNS


@pytest.fixture()
def client(tmp_path):
    db_file = tmp_path / "delhivery_test.db"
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
                name="Bengaluru Test Hub",
                max_capacity_units=120,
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
        tok = tc.post(
            "/auth/login",
            json={"username": "admin.ops", "password": "admin123"},
        ).json()["access_token"]
        tc.headers.update({"Authorization": f"Bearer {tok}"})
        yield tc
    app.dependency_overrides.clear()
    test_engine.dispose()


def test_delhivery_117_column_template_and_columns_endpoint(client: TestClient):
    cols_resp = client.get("/integrations/delhivery/columns")
    assert cols_resp.status_code == 200
    data = cols_resp.json()
    assert data["count"] == 117
    assert data["columns"] == list(DELHIVERY_COLUMNS)
    assert "Lonitude" in data["columns"]
    assert "Master waybill number" in data["columns"]

    tpl_resp = client.get("/integrations/delhivery/export?template_only=true")
    assert tpl_resp.status_code == 200
    reader = csv.reader(io.StringIO(tpl_resp.text))
    header = next(reader)
    assert header == list(DELHIVERY_COLUMNS)


def test_delhivery_tsv_mps_import_upsert_and_roundtrip_export(client: TestClient):
    # Tab-separated export with 1 single-piece COD shipment + 2 of 3 rows of an MPS shipment
    headers = [
        "Waybill",
        "Client",
        "Order #",
        "Incoming date",
        "Client Promise Date",
        "City",
        "PIN",
        "Payment Type",
        "COD Amount",
        "Amount",
        "Weight",
        "Dispatch Num",
        "Bag seal no",
        "NSL Current Code",
        "Master waybill number",
        "MPS Amount",
        "MPS Count",
        "Attempt Count",
        "Lonitude",
    ]
    rows = [
        [
            "DLV-SINGLE-01",
            "Acme Electronics",
            "ORD-DLV-1",
            "2025-08-08",
            "2025-08-09",
            "Bengaluru",
            "560001",
            "COD",
            "1450",
            "1450",
            "2500",
            "BATCH-DLV-1",
            "BAG-881",
            "X-PI",
            "",
            "",
            "1",
            "1",
            "77.5946",
        ],
        [
            "DLV-MPS-B1",
            "B2B Retail Office",
            "ORD-DLV-2",
            "08-08-2025",
            "09-08-2025",
            "Bengaluru",
            "560037",
            "Pre-paid",
            "0",
            "6200",
            "4.5",
            "BATCH-DLV-1",
            "BAG-882",
            "X-PI",
            "DLV-MPS-M1",
            "6200",
            "3",
            "0",
            "77.7010",
        ],
        [
            "DLV-MPS-B2",
            "B2B Retail Office",
            "ORD-DLV-2",
            "08-08-2025",
            "09-08-2025",
            "Bengaluru",
            "560037",
            "Pre-paid",
            "0",
            "6200",
            "4.5",
            "BATCH-DLV-1",
            "BAG-882",
            "X-PI",
            "DLV-MPS-M1",
            "6200",
            "3",
            "0",
            "77.7010",
        ],
    ]
    tsv_text = "\n".join("\t".join(r) for r in [headers, *rows])

    imp1 = client.post(
        "/integrations/delhivery/import",
        json={
            "csv_text": tsv_text,
            "filename": "delhivery_morning.tsv",
            "actor": "ops.lead",
            "auto_assign_batches": True,
        },
    )
    assert imp1.status_code == 200, imp1.text
    res1 = imp1.json()
    assert res1["rows_processed"] == 3
    assert res1["created_shipments"] == 2
    assert res1["mps_shipments"] == 1
    assert res1["missing_piece_placeholders"] == 1

    # Batch should exist with 2 shipments and 4 expected boxes (1 + 3)
    batch = client.get("/batches/BATCH-DLV-1").json()
    assert batch["shipment_count"] == 2
    assert batch["total_expected_pieces"] == 4
    assert batch["missing_piece_count"] == 4

    # Upsert the 3rd MPS child row -> replaces placeholder without creating duplicate shipment
    row3_csv = "\n".join(
        [
            ",".join(headers),
            ",".join(
                [
                    "DLV-MPS-B3",
                    "B2B Retail Office",
                    "ORD-DLV-2",
                    "2025-08-08",
                    "2025-08-09",
                    "Bengaluru",
                    "560037",
                    "Pre-paid",
                    "0",
                    "6200",
                    "4.5",
                    "BATCH-DLV-1",
                    "BAG-882",
                    "X-PI",
                    "DLV-MPS-M1",
                    "6200",
                    "3",
                    "0",
                    "77.7010",
                ]
            ),
        ]
    )
    imp2 = client.post(
        "/integrations/delhivery/import",
        json={"csv_text": row3_csv, "filename": "delhivery_patch.csv", "actor": "ops.lead"},
    )
    assert imp2.status_code == 200
    assert imp2.json()["created_shipments"] == 0
    assert imp2.json()["updated_shipments"] == 1

    # Scan all 4 real Delhivery Waybills into BATCH-DLV-1 and close batch
    for code in ["DLV-SINGLE-01", "DLV-MPS-B1", "DLV-MPS-B2", "DLV-MPS-B3"]:
        scan_r = client.post("/batches/BATCH-DLV-1/scan", json={"barcode": code, "actor": "scanner"})
        assert scan_r.status_code == 200
        assert scan_r.json()["scan_outcome"] == "matched"

    close_r = client.post("/batches/BATCH-DLV-1/close", json={"actor": "ops.lead"})
    assert close_r.status_code == 200
    assert close_r.json()["status"] == "closed"

    # Export batch CSV and verify 117 columns + preserved Delhivery fields + Dispatched status
    exp = client.get("/integrations/delhivery/export?batch_id=BATCH-DLV-1")
    assert exp.status_code == 200
    parsed = list(csv.DictReader(io.StringIO(exp.text)))
    assert len(parsed) == 4
    assert list(parsed[0].keys()) == list(DELHIVERY_COLUMNS)
    single_row = next(r for r in parsed if r["Waybill"] == "DLV-SINGLE-01")
    assert single_row["City"] == "Bengaluru"
    assert single_row["Bag seal no"] == "BAG-881"
    assert single_row["Lonitude"] == "77.5946"
    assert single_row["Dispatched"] == "1"
    assert single_row["Closed"] == "1"
    assert single_row["Attempt Count"] == "1"


def test_delhivery_schema_migration_on_legacy_sqlite(tmp_path):
    db_file = tmp_path / "legacy_dlv.db"
    eng = create_engine(f"sqlite:///{db_file}", future=True)
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE shipments (shipment_id VARCHAR(36) PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE shipment_pieces (piece_id VARCHAR(36) PRIMARY KEY)"))
    init_db(eng)
    with eng.begin() as conn:
        shp_cols = {r[1] for r in conn.execute(text("PRAGMA table_info(shipments)")).fetchall()}
        pc_cols = {r[1] for r in conn.execute(text("PRAGMA table_info(shipment_pieces)")).fetchall()}
    assert {"external_source", "external_payload"}.issubset(shp_cols)
    assert "external_payload" in pc_cols
    eng.dispose()


def test_delhivery_none_literals_us_dates_and_scientific_waybill(client: TestClient):
    headers = [
        "Waybill",
        "Client",
        "Order #",
        "Incoming date",
        "Expected date",
        "City",
        "PIN",
        "Type",
        "Amount",
        "COD Amount",
        "Weight",
        "Dispatch Center",
        "Current Status",
        "Status Type",
        "Dispatch Num",
        "Master waybill number",
    ]
    row = [
        "9.87654E+12",
        "SYNTH TEST CLIENT",
        "SYNTH-ORD-99",
        "11/20/2026 5:44",
        "11/23/2026 23:59",
        "Bengaluru",
        "560001",
        "Pre-paid",
        "2400.50",
        "0",
        "4500",
        "BLR_Central_L (Karnataka)",
        "Pending",
        "Undelivered",
        "None",
        "None",
    ]
    tsv = "\n".join("\t".join(r) for r in [headers, row])
    res = client.post(
        "/integrations/delhivery/import",
        json={"csv_text": tsv, "filename": "none_test.tsv", "actor": "ops.lead"},
    )
    assert res.status_code == 200, res.text
    # "None" in Master waybill number must NOT become master_awb="NONE", and "None" in Dispatch Num must NOT create batch "NONE"
    assert res.json()["master_awbs"] == ["9876540000000"]
    assert client.get("/batches").json() == []
    shipments = client.get("/shipments?search=9876540000000").json()
    assert len(shipments) == 1
    assert shipments[0]["hub_arrival_date"] == "2026-11-20"
    assert shipments[0]["promised_date"] == "2026-11-23"
    assert shipments[0]["payment_mode"] == "prepaid"
    assert shipments[0]["dws_weight_g"] == 4500
