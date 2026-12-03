"""
Requests sent exactly as the app sends them, through FastAPI's request parsing (the other tests call the
functions directly, which skips it). Every action with a single reason/note field takes {"reason": "..."}.
"""
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.database import get_db
from app.dependencies import get_current_admin, get_current_user
from app.models.wallet import WalletTransaction
from app.routers import admin as A
from app.routers import transactions as T
from app.routers import wallet as W
from app.schemas.wallet import WithdrawRequest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.database import Base
from tests.test_money_flows import bal, fund, user


@pytest.fixture()
def db():
    # Requests run in FastAPI's worker thread, so the test database must be shareable across threads.
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def _no_autobegin(dbapi_conn, _rec):
        dbapi_conn.isolation_level = None

    @event.listens_for(engine, "begin")
    def _begin(conn):
        conn.exec_driver_sql("BEGIN")

    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine)()
    yield s
    s.close()


@pytest.fixture()
def client(db):
    app = FastAPI()
    app.include_router(A.router, prefix="/api/v1")
    app.include_router(T.router, prefix="/api/v1")
    me = {}
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: me["u"]
    app.dependency_overrides[get_current_admin] = lambda: me["u"]
    c = TestClient(app)
    c.login = lambda u: me.__setitem__("u", u)
    return c


def _withdrawal(db, u, amt=200):
    fund(db, u, "NGN", "1000")
    return W.withdraw(WithdrawRequest(amount=amt, currency="NGN", method="bank_transfer"), u, db)["wallet_transaction_id"]


def test_reject_withdrawal_with_the_apps_body(db, client):
    u, admin = user(db), user(db, is_admin=True)
    wid = _withdrawal(db, u)
    client.login(admin)
    r = client.put(f"/api/v1/admin/withdrawals/{wid}/reject", json={"reason": "no money yet"})
    assert r.status_code == 200, r.text
    assert bal(db, u, "NGN")[0] == Decimal("1000") and db.get(WalletTransaction, wid).status == "failed"


def test_approve_withdrawal_with_and_without_notes(db, client):
    u, admin = user(db), user(db, is_admin=True)
    client.login(admin)
    for body in ({}, {"notes": "GTB ref 123"}):
        wid = _withdrawal(db, u, 100)
        r = client.put(f"/api/v1/admin/withdrawals/{wid}/approve", json=body)
        assert r.status_code == 200, r.text


@pytest.mark.parametrize("path", ["deactivate", "freeze-wallet", "block-withdrawals"])
def test_admin_user_actions_with_the_apps_body(db, client, path):
    u, admin = user(db), user(db, is_admin=True)
    client.login(admin)
    r = client.put(f"/api/v1/admin/users/{u.id}/{path}", json={"reason": "Suspicious activity reported"})
    assert r.status_code == 200, r.text


def test_decline_invitation_with_the_apps_body(db, client):
    from app.models.currency import Currency
    from app.schemas.transaction import TransactionCreate
    db.add(Currency(code="USD", name="US Dollar", symbol="$", decimal_places=2)); db.commit()
    b, s = user(db), user(db)
    out = T.create_transaction(TransactionCreate(title="Logo", amount=50, currency="USD", counterparty_email=s.email), b, db)
    tid = out["id"] if isinstance(out, dict) else out.id
    client.login(s)
    r = client.post(f"/api/v1/transactions/{tid}/decline", json={"reason": "Not available this month"})
    assert r.status_code == 200, r.text
