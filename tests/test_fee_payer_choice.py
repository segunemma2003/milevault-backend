"""Who pays the escrow fee is chosen on the deal (buyer, seller or a split); default = the admin setting."""
import pytest
from app.models.currency import PlatformSettings
from app.routers import transactions as T
from app.schemas.transaction import TransactionCreate
from tests.test_deal_rules import db, mk  # noqa: F401 — db is a fixture


def _fees(db, pct=2.0, default="buyer"):
    s = db.get(PlatformSettings, "default")
    s.escrow_fee_percent, s.fee_paid_by, s.min_fee_amount, s.max_fee_amount = pct, default, 0, None
    db.commit()


def _make(db, b, s, **kw):
    out = T.create_transaction(TransactionCreate(title="Sofa", amount=1000, currency="USD",
                                                 counterparty_email=s.email, **kw), b, db)
    tid = out["id"] if isinstance(out, dict) else out.id
    return T._ordered_milestones(db, tid), out


@pytest.mark.parametrize("kw,buyer,seller,label", [
    ({}, 20, 0, "buyer"),                                               # admin default
    ({"service_fee_payment": "seller"}, 0, 20, "seller"),
    ({"service_fee_payment": "split"}, 10, 10, "split"),                # 50/50 when no % given
    ({"service_fee_payment": "split", "buyer_fee_ratio": 30}, 6, 14, "split"),
    ({"service_fee_payment": "split", "buyer_fee_ratio": 250}, 20, 0, "buyer"),   # clamped to 100% → buyer
])
def test_creator_chooses_who_pays(db, kw, buyer, seller, label):
    _fees(db)
    b, s = mk(db, "b@x.com"), mk(db, "s@x.com")
    ms, _ = _make(db, b, s, **kw)
    assert (round(sum(m.buyer_fee for m in ms), 2), round(sum(m.seller_fee for m in ms), 2)) == (buyer, seller)
    assert ms[0].transaction.service_fee_payment == label


def test_admin_default_seller_used_when_not_chosen(db):
    _fees(db, default="seller")
    b, s = mk(db, "b@x.com"), mk(db, "s@x.com")
    ms, _ = _make(db, b, s)
    assert ms[0].buyer_fee == 0 and ms[0].seller_fee == 20
