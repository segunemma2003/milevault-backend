"""A user can take back a withdrawal that hasn't been sent; the money comes back exactly once."""
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from fastapi import HTTPException

from app.models.payments import PayoutDestination
from app.models.wallet import WalletTransaction
from app.routers import admin as A
from app.routers import wallet as W
from app.schemas.wallet import WithdrawRequest
from app.services import payment_flows as PF
from tests.test_money_flows import bal, db, fund, user  # noqa: F401 — db is a fixture


def _to_bank(db, u, amount="300"):
    d = PayoutDestination(user_id=u.id, kind="bank", currency="NGN", bank_code="058", bank_name="GTBank",
                          account_number="0123456789", account_name="A B", status="confirmed",
                          usable_from=datetime.utcnow() - timedelta(days=1))
    db.add(d); db.commit()
    return PF.create_withdrawal(db, u, destination_id=d.id, amount=amount)


def test_cancel_saved_destination_withdrawal_returns_money_once(db):
    u = user(db)
    fund(db, u, "NGN", "1000")
    txn = _to_bank(db, u)
    assert bal(db, u, "NGN") == (Decimal("700"), Decimal("0"), Decimal("300"))
    listed = [t for t in W.get_wallet_transactions(type="withdrawal", currency=None, limit=50, offset=0, current_user=u, db=db) if t["id"] == txn.id][0]
    assert listed["can_cancel"] is True and listed["cancel_until"] is None        # any time until it's sent
    W.cancel_my_withdrawal(txn.id, u, db)
    assert bal(db, u, "NGN") == (Decimal("1000"), Decimal("0"), Decimal("0"))
    with pytest.raises(HTTPException) as e:
        W.cancel_my_withdrawal(txn.id, u, db)                                    # not twice
    assert e.value.status_code == 409
    admin = user(db, is_admin=True)
    with pytest.raises(HTTPException):
        A.approve_withdrawal(txn.id, None, db, admin)                            # and it can't be sent now
    assert PF.settle_payout(db, txn.id, success=False, reason="late webhook") == "already_cancelled"
    assert bal(db, u, "NGN") == (Decimal("1000"), Decimal("0"), Decimal("0"))  # no second refund


def test_only_the_owner_and_never_after_a_payout_attempt(db):
    u, other = user(db), user(db)
    fund(db, u, "NGN", "1000")
    txn = _to_bank(db, u)
    with pytest.raises(HTTPException) as e:
        W.cancel_my_withdrawal(txn.id, other, db)
    assert e.value.status_code == 404
    db.get(WalletTransaction, txn.id).failure_reason = "paystack rejected payout: timeout"; db.commit()
    with pytest.raises(HTTPException) as e:
        W.cancel_my_withdrawal(txn.id, u, db)
    assert e.value.status_code == 409 and "started sending" in e.value.detail["message"]
    assert bal(db, u, "NGN")[2] == Decimal("300")


def test_hand_paid_withdrawal_can_be_cancelled_only_in_the_first_minutes(db):
    u = user(db)
    fund(db, u, "USDT", "100")
    r = W.withdraw(WithdrawRequest(amount=40, currency="USDT", method="crypto"), u, db)
    listed = A.list_withdrawals(status="pending", db=db, _=user(db, is_admin=True))["withdrawals"][0]
    assert listed["user_can_cancel_until"]                                       # admin is told when it's safe to pay
    W.cancel_my_withdrawal(r["wallet_transaction_id"], u, db)
    assert bal(db, u, "USDT")[0] == Decimal("100")

    r2 = W.withdraw(WithdrawRequest(amount=40, currency="USDT", method="crypto"), u, db)
    t = db.get(WalletTransaction, r2["wallet_transaction_id"])
    t.created_at = datetime.utcnow() - timedelta(minutes=PF.MANUAL_CANCEL_MINUTES + 1); db.commit()
    with pytest.raises(HTTPException) as e:
        W.cancel_my_withdrawal(t.id, u, db)
    assert e.value.status_code == 409 and "first" in e.value.detail["message"]


def test_admin_withdrawals_list_puts_pending_first(db):
    admin, u = user(db, is_admin=True), user(db)
    fund(db, u, "NGN", "1000")
    first = _to_bank(db, u, "100")
    _to_bank(db, u, "200")
    PF.cancel_withdrawal(db, u, first.id)                                        # older one is no longer pending
    _to_bank(db, u, "50")
    rows = A.list_withdrawals(status="all", db=db, _=admin)["withdrawals"]
    assert [r["status"] for r in rows] == ["pending", "pending", "cancelled"]


def test_new_withdrawal_tells_the_customer_and_money_admins_only(db, monkeypatch):
    from app.models.notification import Notification
    import app.routers.contact as C
    import app.services.notification_dispatch as ND
    mails = []
    monkeypatch.setattr(C, "_send", lambda to, subject, body, **kw: mails.append((to, subject)))
    monkeypatch.setattr(ND, "_pool", type("P", (), {"submit": staticmethod(lambda f, *a, **k: f(*a, **k))})())
    u = user(db)
    finance = user(db, is_admin=True); finance.admin_role = "finance"
    support = user(db, is_admin=True); support.admin_role = "support"
    db.commit()
    fund(db, u, "NGN", "1000")
    _to_bank(db, u, "200")
    titles = lambda x: [n.title for n in db.query(Notification).filter_by(user_id=x.id).all()]
    assert titles(u) == ["Withdrawal requested"]
    assert titles(finance) == ["Withdrawal to review: NGN 200.00"]
    assert titles(support) == []                       # support admins can't approve money, so no alert
    assert mails == [("support@bondrova.com", "Withdrawal to review: NGN 200.00 — A B")]   # one email, to the support inbox
