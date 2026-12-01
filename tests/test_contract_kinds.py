"""The agreement is written for what the deal is: goods (items) or a project, never a mix."""
from app.routers import deal_documents as D
from app.routers import transactions as T
from app.schemas.transaction import DealItem, TransactionCreate
from tests.test_deal_rules import db, deal, mk  # noqa: F401 — db is a fixture

import pytest
from fastapi import HTTPException


def _goods(db, b, s, items, amount):
    out = T.create_transaction(TransactionCreate(title="Phones for my shop", amount=amount, currency="USD", deal_kind="goods",
                                                 items=items, counterparty_email=s.email), b, db)
    tid = out["id"] if isinstance(out, dict) else out.id
    T.accept_transaction(tid, s, db)
    return tid


def test_goods_deal_lists_items_and_contract_talks_about_goods(db):
    b, s = mk(db, "b@x.com"), mk(db, "s@x.com")
    items = [DealItem(name="iPhone 14 Pro 256GB", quantity=2, unit_price=700, condition="used", description="IMEI on box"),
             DealItem(name="MagSafe charger", quantity=3, unit_price=20, condition="new")]
    tid = _goods(db, b, s, items, 1460)
    d = T.get_transaction(tid, b, db)
    assert d["deal_kind"] == "goods" and len(d["items"]) == 2 and len(d["milestones"]) == 1
    page = D.contract_document(tid, b, db).body.decode()
    open("/private/tmp/claude-503/-Users-mac-Desktop-desktop2-untitled-folder-2-sideproject-milevault-milevault-backend/40bdedf1-da77-453e-9816-b0b1b55ce08f/scratchpad/contract_goods.html", "w").write(page)
    assert "Sale of Goods" in page and "iPhone 14 Pro 256GB" in page and "Ownership and Risk" in page
    assert "Milestone" not in page


def test_goods_items_must_add_up_and_exist(db):
    b, s = mk(db, "b@x.com"), mk(db, "s@x.com")
    with pytest.raises(HTTPException) as e:
        _goods(db, b, s, [DealItem(name="Laptop", quantity=1, unit_price=500)], 600)
    assert e.value.detail["error"] == "ITEMS_DONT_ADD_UP"
    with pytest.raises(HTTPException) as e:
        _goods(db, b, s, [], 600)
    assert e.value.detail["error"] == "ITEMS_REQUIRED"


def test_one_payment_project_has_no_milestone_wording_staged_project_does(db):
    b, s = mk(db, "b@x.com"), mk(db, "s@x.com")
    tx, _ = deal(db, b, s, 300)
    one = D.contract_document(tx.id, b, db).body.decode()
    assert "Milestone" not in one and "the Work" in one
    tx2, _ = deal(db, b, s, 300, [("Design", 100), ("Build", 200)])
    staged = D.contract_document(tx2.id, b, db).body.decode()
    open("/private/tmp/claude-503/-Users-mac-Desktop-desktop2-untitled-folder-2-sideproject-milevault-milevault-backend/40bdedf1-da77-453e-9816-b0b1b55ce08f/scratchpad/contract_staged.html", "w").write(staged)
    assert "Milestone" in staged and "Goods" not in staged
