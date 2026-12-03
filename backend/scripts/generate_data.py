import random
from datetime import timedelta, datetime, time
from app.config import settings
from app.clock import get_today
from app.database import engine, SessionLocal
from app.models import Base, Customer, Shipment, ShipmentPiece, DeliveryAttempt, BoxScan, DispatchBatch, HubOperation, CustomerContact
from app.services.auth import ensure_default_users

# (weight, segment, address_type, receiving_days, accepts_early, window, sunday_ok, heavy_ok)
PERSONAS = {
    "reliable_home": (.22, "B2C", "residential", [0,1,2,3,4,5,6], "yes", "any", True, True),
    "working_professional": (.22, "B2C", "residential", [5,6], "unknown", "evening", True, True),
    "b2b_weekday_office": (.10, "B2B", "commercial", [0,1,2,3,4], "no", "business_hours", False, True),
    "b2b_open_sunday": (.06, "B2B", "commercial", [0,1,2,3,4,5,6], "yes", "business_hours", True, True),
    "b2bc_corporate_dock": (.08, "B2BC", "commercial", [0,1,2,3,4], "no", "business_hours", False, True),
    "b2br_retail_shop": (.06, "B2BR", "commercial", [0,1,2,3,4,5], "unknown", "morning", False, True),
    "b2brc_regional_hub": (.06, "B2BRC", "warehouse", [0,1,2,3,4,5,6], "yes", "business_hours", True, True),
    "frequently_absent": (.08, "B2C", "residential", [5,6], "unknown", "evening", True, False),
    "cod_refuser": (.07, "B2C", "residential", [0,1,2,3,4,5], "unknown", "any", False, True),
    "early_accepter": (.05, "B2C", "residential", [0,1,2,3,4,5,6], "yes", "any", True, True),
}
PINCODES = ["560001","560037","560048","560066","560067","560076","560102","560103"]
SIZES = ["small","medium","large","bulky"]
ID_COUNTER = 0
def uid(prefix):
    global ID_COUNTER
    ID_COUNTER += 1
    return f"{prefix}-{ID_COUNTER:012d}"
def choose_persona(rng): return rng.choices(list(PERSONAS), [v[0] for v in PERSONAS.values()])[0]
def success_prob(persona, weekday, payment, pincode, rng):
    base = {
        "reliable_home": .90,
        "working_professional": .45 if weekday < 5 else .90,
        "b2b_weekday_office": .88 if weekday < 5 else .05,
        "b2b_open_sunday": .85,
        "b2bc_corporate_dock": .86 if weekday < 5 else .04,
        "b2br_retail_shop": .84 if weekday < 6 else .10,
        "b2brc_regional_hub": .87,
        "frequently_absent": .40,
        "cod_refuser": .80 if payment == "prepaid" else .36,
        "early_accepter": .85,
    }[persona]
    return max(.03, min(.97, base + (int(pincode[-1]) - 4) * .008 + rng.uniform(-.10, .10)))
def generate():
    global ID_COUNTER
    ID_COUNTER = 0
    rng = random.Random(settings.random_seed)
    today = get_today()
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        customers=[]
        for i in range(settings.synthetic_customer_count):
            persona=choose_persona(rng); _,seg,addr,days,early,window,sun_ok,hvy_ok=PERSONAS[persona]
            c=Customer(customer_id=f"CUST-{i+1:04d}", name=f"{rng.choice(['Aarav','Ananya','Rohan','Meera','Kabir','Isha','Arjun','Diya'])} {rng.choice(['Rao','Sharma','Patel','Reddy','Iyer','Nair'])} {i+1}",
                customer_type=seg, pincode=rng.choice(PINCODES),
                address_type=addr, receiving_days=days, accepts_early_delivery=early,
                preferred_time_window=window, sunday_delivery_allowed=sun_ok,
                accepts_heavy_deliveries=hvy_ok, persona=persona)
            customers.append(c)
        db.add_all(customers); db.flush()
        hub_id="HUB-BLR-01"
        db.add(HubOperation(hub_id=hub_id,name="Bengaluru Central Demonstration Hub",
                            max_capacity_units=280,congestion_threshold=settings.congestion_threshold))
        # Historical shipment and delivery-attempt records.
        for i in range(settings.synthetic_historical_shipments):
            c=rng.choice(customers); promised=today-timedelta(days=rng.randint(20,180))
            arrival=promised-timedelta(days=rng.randint(0,3)); pay=rng.choice(["cod","prepaid"])
            boxes=rng.choices([1,2,3,4],[.72,.16,.09,.03])[0]
            shipment_type_choice = "heavy" if (sz := rng.choice(SIZES)) == "bulky" else rng.choice(["standard","high_value","fragile"])
            s=Shipment(shipment_id=f"HIST-{i+1:05d}",master_awb=f"HISTAWB-{i+1:05d}",
                order_id=f"ORD-H-{i+1:05d}",customer_id=c.customer_id,promised_date=promised,
                sla_deadline=promised+timedelta(days=settings.sla_grace_days),hub_arrival_date=arrival,
                shipment_type=shipment_type_choice,payment_mode=pay,
                cod_amount=rng.randint(300,4500) if pay=="cod" else 0,order_value=rng.randint(250,12000),
                shipment_size=sz,weight_kg=round(rng.uniform(16,32),1) if sz=="bulky" else round(rng.uniform(.2,14),1),
                expected_box_count=boxes,lifecycle_state="DELIVERED")
            db.add(s); db.flush()
            for b in range(1,boxes+1):
                db.add(ShipmentPiece(piece_id=uid("PIECE"),shipment_id=s.shipment_id,
                    child_awb=f"{s.master_awb}-B{b}",piece_number=b,scan_status="scanned"))
            delivered = False
            for a in range(3):
                day=promised+timedelta(days=a); p=success_prob(c.persona,day.weekday(),pay,c.pincode,rng)
                if rng.random()<.08: p-=.15
                outcome="success" if rng.random()<p else rng.choices(["customer_unavailable","refused","address_issue"],[.65,.25,.10], k=1)[0]
                db.add(DeliveryAttempt(attempt_id=uid("ATT"),shipment_id=s.shipment_id,
                    attempt_date=day,day_of_week=day.weekday(),outcome=outcome,
                    rider_id=f"RIDER-{rng.randint(1,35):03d}",failure_reason=None if outcome=="success" else outcome))
                if outcome=="success":
                    delivered = True
                    break
            if not delivered:
                s.lifecycle_state = "RTO"
        # Current synthetic inventory.
        for i in range(settings.synthetic_active_shipments):
            c=rng.choice(customers)
            if rng.random() < 0.25:
                # Roughly one quarter entered the hub 2–7 days before promise.
                # A weighted age distribution creates a few older early arrivals.
                age_days=rng.choices([0,1,2,3,5,7,8],[25,20,20,15,10,7,3],k=1)[0]
                arrival=today-timedelta(days=age_days)
                promised=arrival+timedelta(days=rng.randint(2,7))
            else:
                # Most other parcels arrived today; a smaller share arrived yesterday.
                age_days=1 if rng.random()<0.15 else 0
                arrival=today-timedelta(days=age_days)
                promised=arrival
            boxes=rng.choices([1,2,3],[.72,.18,.10])[0]; pay=rng.choice(["cod","prepaid"])
            s=Shipment(shipment_id=f"ACTIVE-{i+1:03d}",master_awb=f"SLM-{5000+i}",
                order_id=f"ORD-{5000+i}",customer_id=c.customer_id,promised_date=promised,
                sla_deadline=promised+timedelta(days=settings.sla_grace_days),hub_arrival_date=arrival,
                shipment_type=rng.choice(["standard","high_value","fragile"]),payment_mode=pay,
                cod_amount=rng.randint(500,5000) if pay=="cod" else 0,order_value=rng.randint(300,15000),
                shipment_size=rng.choice(SIZES),weight_kg=round(rng.uniform(.2,32),1),
                expected_box_count=boxes,lifecycle_state="AT_HUB")
            db.add(s); db.flush()
            for b in range(1,boxes+1):
                db.add(ShipmentPiece(piece_id=uid("PIECE"),shipment_id=s.shipment_id,
                    child_awb=f"{s.master_awb}-B{b}",piece_number=b,scan_status="unscanned"))
        # Explicit demo records: Saturday B2B closed, 8-day aging, early COD, confirmed shipments.
        office=next(c for c in customers if c.persona=="b2b_weekday_office")
        corp_b2bc=next((c for c in customers if c.persona=="b2bc_corporate_dock"), office)
        cod_customer=next(c for c in customers if c.persona=="cod_refuser")
        reliable=next(c for c in customers if c.persona=="reliable_home")
        batch=DispatchBatch(
            batch_id="BATCH-001",hub_id=hub_id,dispatch_date=today,cut_off_time="09:00",
            status="open",validation_status="pending",default_rider_id="RIDER-BLR-01",bag_seal_no="SEAL-BLR-001"
        )
        db.add(batch)
        special=Shipment(shipment_id="DEMO-4471",master_awb="SLM-4471",order_id="ORDER-4471",
            customer_id=reliable.customer_id,promised_date=today+timedelta(days=3),sla_deadline=today+timedelta(days=4),
            hub_arrival_date=today-timedelta(days=1),shipment_type="standard",payment_mode="prepaid",
            cod_amount=0,order_value=2800,shipment_size="medium",weight_kg=4.2,
            expected_box_count=3,lifecycle_state="AT_HUB",dispatch_batch_id=batch.batch_id,
            assigned_rider="RIDER-BLR-01",bag_seal_no="SEAL-BLR-001")
        db.add(special); db.flush()
        for b in range(1,4):
            p=ShipmentPiece(piece_id=f"PIECE-4471-{b}",shipment_id=special.shipment_id,
                child_awb=f"SLM-4471-B{b}",piece_number=b,scan_status="scanned" if b<3 else "unscanned")
            db.add(p); db.flush()
            if b<3:
                db.add(BoxScan(scan_id=uid("SCAN"),shipment_id=special.shipment_id,piece_id=p.piece_id,
                    barcode=p.child_awb,scan_time=datetime.combine(today,time(7,15)),
                    dispatch_batch_id=batch.batch_id,scan_outcome="matched"))
        extras=[
          Shipment(shipment_id="DEMO-B2B-SAT",master_awb="SLM-B2B-SAT",order_id="ORD-B2B-SAT",customer_id=office.customer_id,
            promised_date=today,sla_deadline=today+timedelta(days=1),hub_arrival_date=today-timedelta(days=1),
            shipment_type="standard",payment_mode="prepaid",cod_amount=0,order_value=3200,shipment_size="large",
            weight_kg=12,expected_box_count=1,lifecycle_state="AT_HUB"),
          Shipment(shipment_id="DEMO-AGED-8",master_awb="SLM-AGED-8",order_id="ORD-AGED-8",customer_id=reliable.customer_id,
            promised_date=today-timedelta(days=2),sla_deadline=today-timedelta(days=1),hub_arrival_date=today-timedelta(days=8),
            shipment_type="standard",payment_mode="prepaid",cod_amount=0,order_value=900,shipment_size="small",
            weight_kg=.8,expected_box_count=1,lifecycle_state="AT_HUB"),
          Shipment(shipment_id="DEMO-EARLY-COD",master_awb="SLM-EARLY-COD",order_id="ORD-EARLY-COD",customer_id=cod_customer.customer_id,
            promised_date=today+timedelta(days=4),sla_deadline=today+timedelta(days=5),hub_arrival_date=today,
            shipment_type="high_value",payment_mode="cod",cod_amount=3900,order_value=3900,shipment_size="medium",
            weight_kg=3.5,expected_box_count=1,lifecycle_state="AT_HUB"),
          Shipment(shipment_id="DEMO-HEAVY-2041",master_awb="SLM-HEAVY-2041",order_id="ORD-HEAVY-2041",customer_id=corp_b2bc.customer_id,
            promised_date=today+timedelta(days=3),sla_deadline=today+timedelta(days=4),hub_arrival_date=today-timedelta(days=2),
            shipment_type="heavy",payment_mode="cod",cod_amount=4200,order_value=14800,shipment_size="bulky",
            weight_kg=26.5,expected_box_count=1,lifecycle_state="AT_HUB"),
        ]
        for s in extras:
            db.add(s); db.flush()
            db.add(ShipmentPiece(piece_id=uid("PIECE"),shipment_id=s.shipment_id,
                child_awb=f"{s.master_awb}-B1",piece_number=1,scan_status="scanned" if s.shipment_id=="DEMO-HEAVY-2041" else "unscanned"))
            if s.shipment_id == "DEMO-HEAVY-2041":
                db.add(DeliveryAttempt(
                    attempt_id=uid("ATT"),shipment_id=s.shipment_id,
                    attempt_date=today-timedelta(days=1),day_of_week=(today-timedelta(days=1)).weekday(),
                    outcome="customer_unavailable",rider_id="RIDER-007",failure_reason="customer_unavailable"
                ))
        batch_ready=DispatchBatch(
            batch_id="BATCH-002",hub_id=hub_id,dispatch_date=today,cut_off_time="10:30",
            status="open",validation_status="pending",default_rider_id="RIDER-BLR-02",bag_seal_no="SEAL-BLR-002"
        )
        db.add(batch_ready); db.flush()
        for i in range(2):
            rider_code = f"RIDER-BLR-0{i+2}"
            seal_code = f"SEAL-BLR-002{'A' if i == 0 else 'B'}"
            s=Shipment(shipment_id=f"DEMO-CONF-{i+1}",master_awb=f"SLM-CONF-{i+1}",order_id=f"ORD-CONF-{i+1}",
                customer_id=reliable.customer_id,promised_date=today,sla_deadline=today+timedelta(days=1),
                hub_arrival_date=today-timedelta(days=1),shipment_type="standard",
                payment_mode="cod" if i == 1 else "prepaid",
                cod_amount=1450 if i == 1 else 0,order_value=1500,shipment_size="small",weight_kg=1,expected_box_count=1,
                lifecycle_state="CUSTOMER_CONFIRMED",confirmed_delivery_date=today,
                dispatch_batch_id=batch_ready.batch_id,assigned_rider=rider_code,bag_seal_no=seal_code)
            db.add(s); db.flush()
            p=ShipmentPiece(piece_id=uid("PIECE"),shipment_id=s.shipment_id,child_awb=f"{s.master_awb}-B1",
                piece_number=1,scan_status="scanned"); db.add(p); db.flush()
            db.add(BoxScan(scan_id=uid("SCAN"),shipment_id=s.shipment_id,piece_id=p.piece_id,barcode=p.child_awb,
                scan_time=datetime.combine(today,time(7,20)),dispatch_batch_id=batch_ready.batch_id,scan_outcome="matched"))
        db.add(CustomerContact(contact_id=uid("CONTACT"),shipment_id="DEMO-EARLY-COD",
            contact_time=datetime.combine(today,time(7,30)),channel="whatsapp",response="no_response"))
        ensure_default_users(db)
        db.commit()
        print(f"Seeded {len(customers)} customers, {settings.synthetic_historical_shipments} historical shipments, "
              f"{settings.synthetic_active_shipments + 7} demo/current shipments for {today}.")
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

if __name__ == "__main__":
    generate()
