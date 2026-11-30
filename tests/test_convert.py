"""Converting between your own currency balances at Bondrova's rate."""
from decimal import Decimal

import pytest
from fastapi import HTTPException

from app.models.currency import Currency, CurrencyType, ExchangeRate
from app.routers import wallet as W
from app.schemas.wallet import ConvertRequest
from tests.test_deal_rules import avail, db, deposit, mk  # noqa: F401


def _rate(db, a, b, rate, spread=0.0):
    ids = {c.code: c.id for c in db.query(Currency).all()}
    for code in (a, b):
        if code not in ids:
            c = Currency(code=code, name=code, symbol=code, type=CurrencyType.fiat, decimal_places=2, is_active=True)
            db.add(c); db.flush(); ids[code] = c.id
    db.query(ExchangeRate).filter_by(from_currency_id=ids[a], to_currency_id=ids[b]).delete()
    db.add(ExchangeRate(from_currency_id=ids[a], to_currency_id=ids[b], rate=rate, spread_percent=spread, is_active=True))
    db.commit()


def test_quote_then_convert_moves_balances_at_the_quoted_rate(db):
    u = mk(db, "u@x.com")
    deposit(db, u, "USD", 100)
    q = W.convert_quote("usd", "ngn", 10, u, db)
    out = W.convert_currency(ConvertRequest(from_currency="USD", to_currency="NGN", amount=10, expected_rate=q["rate"]), u, db)
    assert out["converted_amount"] == q["converted_amount"]
    assert avail(db, u, "USD")[0] == Decimal("90")
    assert avail(db, u, "NGN")[0] == Decimal(str(q["converted_amount"]))


def test_rate_changed_since_the_quote_is_refused(db):
    u = mk(db, "u@x.com")
    deposit(db, u, "USD", 100)
    q = W.convert_quote("USD", "NGN", 10, u, db)
    with pytest.raises(HTTPException) as e:
        W.convert_currency(ConvertRequest(from_currency="USD", to_currency="NGN", amount=10, expected_rate=q["rate"] * 1.1), u, db)
    assert e.value.detail["error"] == "RATE_CHANGED"
    assert avail(db, u, "USD")[0] == Decimal("100")


def test_insufficient_balance_and_frozen_wallet(db):
    u = mk(db, "u@x.com")
    with pytest.raises(HTTPException) as e:
        W.convert_currency(ConvertRequest(from_currency="USD", to_currency="NGN", amount=10), u, db)
    assert e.value.detail["error"] == "INSUFFICIENT_BALANCE"
    u.wallet_frozen = True; db.commit()
    with pytest.raises(HTTPException) as e:
        W.convert_currency(ConvertRequest(from_currency="USD", to_currency="NGN", amount=1), u, db)
    assert e.value.status_code == 403


def test_pairs_without_a_direct_rate_go_through_usd(db):
    u = mk(db, "u@x.com")
    _rate(db, "GBP", "USD", 1.25)
    _rate(db, "USD", "NGN", 1500)
    q = W.convert_quote("GBP", "NGN", 2, u, db)
    assert q["rate"] == pytest.approx(1875) and q["converted_amount"] == 3750


def _bank(db, u):
    from datetime import datetime, timedelta
    from app.models.payments import PayoutDestination
    d = PayoutDestination(user_id=u.id, kind="bank", currency="NGN", bank_name="Test Bank", account_number="0123456789",
                          account_name="U X", status="confirmed", usable_from=datetime.utcnow() - timedelta(days=1))
    db.add(d); db.commit()
    return d


def test_withdraw_from_usd_balance_to_naira_bank_converts_at_the_rate(db, monkeypatch):
    import app.routers.wallet as Wm
    from app.routers import payments as P
    monkeypatch.setattr(Wm, "check_withdrawal_allowed", lambda *a, **k: None)
    u = mk(db, "u@x.com")
    deposit(db, u, "USD", 50)
    d = _bank(db, u)
    q = W.convert_quote("USD", "NGN", 20, u, db)
    out = P.withdraw(P.WithdrawToDestinationRequest(destination_id=d.id, amount=20, from_currency="USD",
                                                    expected_rate=q["rate"]), u, db)
    assert out["currency"] == "NGN" and out["amount"] == q["converted_amount"] and out["converted"]["from"] == "USD"
    assert avail(db, u, "USD")[0] == Decimal("30") and avail(db, u, "NGN")[0] == Decimal("0")   # all of it is pending payout


def test_failed_withdrawal_does_not_leave_a_conversion_behind(db, monkeypatch):
    import app.routers.wallet as Wm
    from app.routers import payments as P
    monkeypatch.setattr(Wm, "check_withdrawal_allowed", lambda *a, **k: None)
    u = mk(db, "u@x.com")
    deposit(db, u, "USD", 50)
    d = _bank(db, u)
    d.status = "pending_confirmation"; db.commit()                     # destination not confirmed → withdrawal refused
    with pytest.raises(HTTPException):
        P.withdraw(P.WithdrawToDestinationRequest(destination_id=d.id, amount=20, from_currency="USD"), u, db)
    assert avail(db, u, "USD")[0] == Decimal("50") and avail(db, u, "NGN")[0] == Decimal("0")
