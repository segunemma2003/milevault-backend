"""Optional Bondrova delivery (Shipbubble): quotes, who pays, 2.5% fee, booking, tracking, delivered → review."""
import hashlib
import hmac
import json
from decimal import Decimal

import pytest
from fastapi import HTTPException

from app.config import settings
from app.models.currency import PlatformSettings
from app.models.delivery import Shipment
from app.models.transaction import Milestone, Transaction
from app.routers import delivery as R
from app.routers import transactions as T
from app.schemas.transaction import FundMilestoneBody
from app.services import delivery as DL
from tests.test_deal_rules import avail, db, deal, deposit, mk, notes  # noqa: F401


class FakeSB:
    def __init__(self):
        self.labels, self.cancelled, self.fail_label = [], [], False

    def validate_address(self, a):
        return {"address_code": abs(hash(a["address"])) % 10**8, "formatted_address": a["address"] + ", Lagos", "city": "Lagos"}

    def categories(self):
        return [{"category_id": 3035980, "category": "Electronics"}]

    def rates(self, payload):
        assert payload["package_items"][0]["unit_weight"] == "1.5"
        return {"request_token": "tok-1", "couriers": [
            {"courier_id": "gigl", "service_code": "gigl", "courier_name": "GIG Logistics", "total": 4000,
             "delivery_eta": "Within 2 days"},
            {"courier_id": "kwik", "service_code": "kwik", "courier_name": "Kwik", "total": 2000,
             "delivery_eta": "Same day delivery", "on_demand": True},
        ]}

    def create_label(self, token, service_code, courier_id):
        if self.fail_label:
            raise DL.DeliveryError(422, "COURIER_ERROR", "Courier unavailable")
        self.labels.append((token, service_code, courier_id))
        return {"order_id": "SB-1", "status": "pending", "tracking_url": "https://track/SB-1",
                "courier": {"tracking_code": "TRK1"}}

    def cancel(self, order_id):
        self.cancelled.append(order_id)
        return {"status": "success"}

    def track(self, ids):
        return [{"order_id": "SB-1", "status": "in_transit"}]


@pytest.fixture
def sb(monkeypatch, db):
    fake = FakeSB()
    monkeypatch.setattr(DL, "client", lambda: fake)
    monkeypatch.setattr(settings, "SHIPBUBBLE_API_KEY", "sb_sandbox_test")
    s = db.get(PlatformSettings, "default") or PlatformSettings(id="default")
    s.delivery_enabled, s.delivery_fee_percent = True, 2.5
    db.add(s); db.commit()
    return fake


ADDR_S = {"name": "Seller S", "email": "seller@x.com", "phone": "08000000001", "address": "12 Allen Avenue, Ikeja"}
ADDR_B = {"name": "Buyer B", "email": "buyer@x.com", "phone": "08000000002", "address": "5 Admiralty Way, Lekki"}


def _quote(db, tx, u, milestone_id=None, direction="to_buyer"):
    body = R.QuoteBody(direction=direction, milestone_id=milestone_id, sender=R.Address(**ADDR_S), receiver=R.Address(**ADDR_B),
                       category_id=3035980, items=[R.Item(name="Phone", weight_kg=1.5, value=200000, quantity=1)])
    return R.quote_delivery(tx.id, body, u, db)


def _funded_deal(db):
    b, s = mk(db, "buyer@x.com"), mk(db, "seller@x.com")
    tx, ms = deal(db, b, s, 50)
    deposit(db, b, "USD", 50)
    T.fund_deal(tx.id, FundMilestoneBody(), b, db)
    return b, s, tx, ms[0]


def test_quote_lists_same_day_first_with_bondrova_fee(db, sb):
    b, s, tx, m = _funded_deal(db)
    q = _quote(db, tx, s, m.id)
    assert [o["courier_name"] for o in q["options"]] == ["Kwik", "GIG Logistics"]
    kwik = q["options"][0]
    assert kwik["same_day"] and kwik["courier_cost"] == 2000 and kwik["service_fee"] == 50 and kwik["total"] == 2050


def test_seller_pays_and_books_now(db, sb):
    b, s, tx, m = _funded_deal(db)
    deposit(db, s, "NGN", 5000)
    q = _quote(db, tx, s, m.id)
    out = R.choose_courier(q["id"], R.ChooseBody(service_code="kwik", courier_id="kwik", payer="seller"), s, db)
    assert out["status"] == "pending" and out["tracking_url"] == "https://track/SB-1"
    assert sb.labels == [("tok-1", "kwik", "kwik")]
    assert avail(db, s, "NGN")[0] == Decimal("2950")                         # 2000 courier + 50 Bondrova fee
    assert "Delivery booked" in notes(db, b)


def test_buyer_can_be_asked_to_pay_then_booking_happens(db, sb):
    b, s, tx, m = _funded_deal(db)
    q = _quote(db, tx, s, m.id)
    out = R.choose_courier(q["id"], R.ChooseBody(service_code="gigl", courier_id="gigl", payer="buyer"), s, db)
    assert out["status"] == "awaiting_payment" and sb.labels == [] and "Please pay for delivery" in notes(db, b)
    with pytest.raises(HTTPException) as e:
        R.pay_delivery(q["id"], s, db)                                           # only the payer pays
    assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e:
        R.pay_delivery(q["id"], b, db)                                           # buyer has no NGN and no USD left
    assert e.value.detail["error"] == "INSUFFICIENT_FUNDS"
    deposit(db, b, "NGN", 4100)
    assert R.pay_delivery(q["id"], b, db)["status"] == "pending"
    assert avail(db, b, "NGN")[0] == Decimal("0")                            # 4000 + 2.5%


def test_prices_come_from_the_server_quote_only(db, sb):
    b, s, tx, m = _funded_deal(db)
    q = _quote(db, tx, s, m.id)
    with pytest.raises(HTTPException) as e:
        R.choose_courier(q["id"], R.ChooseBody(service_code="dhl", courier_id="dhl", payer="seller"), s, db)
    assert e.value.detail["error"] == "UNKNOWN_COURIER"


def test_failed_booking_refunds_the_payer(db, sb):
    b, s, tx, m = _funded_deal(db)
    deposit(db, s, "NGN", 5000)
    sb.fail_label = True
    q = _quote(db, tx, s, m.id)
    out = R.choose_courier(q["id"], R.ChooseBody(service_code="kwik", courier_id="kwik", payer="seller"), s, db)
    assert out["status"] == "failed" and avail(db, s, "NGN")[0] == Decimal("5000")


def test_cancel_before_pickup_refunds_and_after_pickup_is_blocked(db, sb):
    b, s, tx, m = _funded_deal(db)
    deposit(db, s, "NGN", 5000)
    q = _quote(db, tx, s, m.id)
    R.choose_courier(q["id"], R.ChooseBody(service_code="kwik", courier_id="kwik", payer="seller"), s, db)
    assert R.cancel_delivery(q["id"], b, db)["status"] == "cancelled"
    assert sb.cancelled == ["SB-1"] and avail(db, s, "NGN")[0] == Decimal("5000")

    q2 = _quote(db, tx, s, m.id)
    R.choose_courier(q2["id"], R.ChooseBody(service_code="kwik", courier_id="kwik", payer="seller"), s, db)
    db.query(Shipment).filter_by(id=q2["id"]).one().provider_order_id = "SB-2"; db.commit()
    DL.apply_update(db, {"order_id": "SB-2", "status": "picked_up"}); db.commit()
    with pytest.raises(HTTPException) as e:
        R.cancel_delivery(q2["id"], s, db)
    assert e.value.detail["error"] == "TOO_LATE"


def test_webhook_tracks_and_delivery_starts_the_buyers_review(db, sb):
    b, s, tx, m = _funded_deal(db)
    deposit(db, s, "NGN", 5000)
    q = _quote(db, tx, s, m.id)
    R.choose_courier(q["id"], R.ChooseBody(service_code="kwik", courier_id="kwik", payer="seller"), s, db)

    import asyncio

    class Req:
        def __init__(self, body): self._b = body
        async def body(self): return self._b

    def send(payload):
        raw = json.dumps(payload).encode()
        sig = hmac.new(b"sb_sandbox_test", raw, hashlib.sha512).hexdigest()
        return asyncio.run(R.shipbubble_webhook(Req(raw), sig, db))

    with pytest.raises(HTTPException) as e:
        asyncio.run(R.shipbubble_webhook(Req(b'{"order_id":"SB-1","status":"completed"}'), "bad", db))
    assert e.value.status_code == 401

    send({"event": "shipment.status.changed", "order_id": "SB-1", "status": "picked_up",
          "courier": {"tracking_message": "Rider has your parcel"}})
    assert R.list_deliveries(tx.id, b, db)[0]["status"] == "picked_up"
    send({"event": "shipment.status.changed", "order_id": "SB-1", "status": "in_transit"})
    send({"event": "shipment.status.changed", "order_id": "SB-1", "status": "picked_up"})        # stale, ignored
    assert R.list_deliveries(tx.id, b, db)[0]["status"] == "in_transit"
    send({"event": "shipment.status.changed", "order_id": "SB-1", "status": "completed"})
    mm = db.get(Milestone, m.id)
    assert mm.status == "under_review" and mm.auto_release_at is not None and "Kwik" in mm.delivery_title
    assert "Delivered — please check and approve" in notes(db, b)
    assert avail(db, s, "USD")[0] == Decimal("0")                            # money still in escrow until approval


def test_return_to_seller_is_supported(db, sb):
    b, s, tx, m = _funded_deal(db)
    deposit(db, b, "NGN", 5000)
    q = _quote(db, tx, b, m.id, direction="to_seller")
    out = R.choose_courier(q["id"], R.ChooseBody(service_code="gigl", courier_id="gigl", payer="buyer"), b, db)
    assert out["direction"] == "to_seller" and out["status"] == "pending"


def test_admin_can_switch_delivery_off_and_outsiders_are_blocked(db, sb):
    b, s, tx, m = _funded_deal(db)
    x = mk(db, "x@x.com")
    with pytest.raises(HTTPException):
        _quote(db, tx, x, m.id)
    db.get(PlatformSettings, "default").delivery_enabled = False; db.commit()
    with pytest.raises(HTTPException) as e:
        _quote(db, tx, s, m.id)
    assert e.value.detail["error"] == "DELIVERY_OFF"
