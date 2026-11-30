"""
Mutual cancellation: once a deal has started neither party can cancel it alone. One asks, the other
accepts (deal cancelled, unreleased escrow back to the buyer) or declines (deal carries on).
"""
from decimal import Decimal

import pytest
from fastapi import HTTPException

from app.models.dispute import Dispute
from app.models.transaction import Milestone, Transaction
from app.routers import transactions as T
from app.schemas.transaction import FundMilestoneBody, TransactionUpdate
from tests.test_deal_rules import avail, db, deal, deposit, mk, notes  # noqa: F401 — db is a fixture

ask = lambda db, tx, u, reason="Scope changed, can't continue": T.request_cancellation(  # noqa: E731
    tx.id, T.CancelRequestBody(reason=reason), u, db)
accept = lambda db, tx, u: T.accept_cancellation(tx.id, T.CancelResponseBody(), u, db)  # noqa: E731
reject = lambda db, tx, u, note=None: T.reject_cancellation(tx.id, T.CancelResponseBody(note=note), u, db)  # noqa: E731


def err(e):
    return e.value.detail["error"] if isinstance(e.value.detail, dict) else e.value.detail


def test_started_deal_cannot_be_cancelled_alone(db):
    b, s = mk(db, "buyer@x.com"), mk(db, "seller@x.com")
    tx, _ = deal(db, b, s, 100)
    deposit(db, b, "USD", 100)
    T.fund_deal(tx.id, FundMilestoneBody(), b, db)      # money in escrow → can't walk away alone
    with pytest.raises(HTTPException) as e:
        T.cancel_transaction(tx.id, b, db)
    assert e.value.status_code == 409 and err(e) == "CANCEL_REQUIRES_AGREEMENT"
    with pytest.raises(HTTPException) as e:
        T.withdraw_deal(tx.id, T.WithdrawDealBody(reason="x"), s, db)
    assert err(e) == "CANCEL_REQUIRES_AGREEMENT"
    with pytest.raises(HTTPException) as e:
        T.update_transaction(tx.id, TransactionUpdate(status="cancelled"), s, db)
    assert err(e) == "STATUS_NOT_EDITABLE"
    db.refresh(tx)
    assert tx.status not in ("cancelled",)


def test_invitation_not_yet_accepted_can_still_be_withdrawn(db):
    b, s = mk(db, "buyer@x.com"), mk(db, "seller@x.com")
    from app.schemas.transaction import TransactionCreate
    out = T.create_transaction(TransactionCreate(title="Logo", amount=50, currency="USD",
                                                 counterparty_email=s.email, milestones=[]), b, db)
    tid = out["id"] if isinstance(out, dict) else out.id
    with pytest.raises(HTTPException) as e:
        ask(db, db.get(Transaction, tid), b)
    assert err(e) == "NOT_STARTED"
    T.cancel_transaction(tid, b, db)
    assert db.get(Transaction, tid).status == "cancelled"


def test_accept_refunds_unreleased_escrow_and_keeps_released_milestones_paid(db):
    b, s = mk(db, "buyer@x.com"), mk(db, "seller@x.com")
    other_seller = mk(db, "other@x.com")
    tx, (m1, m2) = deal(db, b, s, 100, [("Design", 40), ("Build", 60)])
    other, _ = deal(db, b, other_seller, 25)          # buyer's escrow for ANOTHER deal must be untouched
    deposit(db, b, "USD", 125)
    T.fund_deal(tx.id, FundMilestoneBody(), b, db)
    T.fund_deal(other.id, FundMilestoneBody(), b, db)
    T.start_milestone(tx.id, m1.id, s, db)
    T._release_milestone_escrow(db, tx, db.get(Milestone, m1.id)); db.commit()
    assert avail(db, b, "USD") == (Decimal("0"), Decimal("85"))   # 60 for m2 + 25 other deal

    ask(db, tx, s)
    assert "Cancellation requested" in notes(db, b)
    with pytest.raises(HTTPException) as e:
        accept(db, tx, s)                               # requester can't accept their own request
    assert err(e) == "OWN_REQUEST"

    out = accept(db, tx, b)
    assert out["refunded"] == {"USD": 60.0}
    db.refresh(tx)
    assert tx.status == "cancelled"
    assert avail(db, b, "USD") == (Decimal("60"), Decimal("25"))  # other deal's escrow still locked
    assert avail(db, s, "USD")[0] == Decimal("40")                # released milestone stays paid
    assert db.get(Milestone, m1.id).status == "completed"
    m2r = db.get(Milestone, m2.id)
    assert m2r.status == "cancelled" and m2r.funded_amount == 0 and not m2r.is_funded
    assert "Deal cancelled" in notes(db, s) and "Deal cancelled — refund issued" in notes(db, b)
    assert T.transaction_to_dict(tx)["cancellation_request"]["status"] == "accepted"


def test_reject_keeps_deal_running_and_allows_a_new_request(db):
    b, s = mk(db, "buyer@x.com"), mk(db, "seller@x.com")
    tx, _ = deal(db, b, s, 50)
    deposit(db, b, "USD", 50)
    T.fund_deal(tx.id, FundMilestoneBody(), b, db)
    ask(db, tx, b)
    with pytest.raises(HTTPException) as e:
        ask(db, tx, s)
    assert err(e) == "REQUEST_PENDING"
    reject(db, tx, s, note="Almost done, let me finish")
    db.refresh(tx)
    assert tx.status == "active" and avail(db, b, "USD") == (Decimal("0"), Decimal("50"))
    assert "Cancellation declined" in notes(db, b)
    ask(db, tx, b, reason="Asking again after a call")   # a new request is allowed after a rejection
    T.withdraw_cancellation(tx.id, b, db)
    assert T.transaction_to_dict(db.get(Transaction, tx.id))["cancellation_request"]["status"] == "withdrawn"


def test_outsiders_and_disputed_deals_are_blocked(db):
    b, s, x = mk(db, "buyer@x.com"), mk(db, "seller@x.com"), mk(db, "x@x.com")
    tx, _ = deal(db, b, s, 50)
    with pytest.raises(HTTPException) as e:
        ask(db, tx, x)
    assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e:
        ask(db, tx, b, reason="no")
    assert err(e) == "REASON_REQUIRED"
    ask(db, tx, b)
    db.add(Dispute(transaction_id=tx.id, raised_by=b.id, title="Bad work", description="x", reason="quality", status="open"))
    db.commit()
    with pytest.raises(HTTPException) as e:
        accept(db, tx, s)
    assert err(e) == "DEAL_DISPUTED"


def test_started_deal_cannot_be_ended_by_declining_it(db):
    b, s = mk(db, "buyer@x.com"), mk(db, "seller@x.com")
    tx, _ = deal(db, b, s, 50)
    deposit(db, b, "USD", 50)
    T.fund_deal(tx.id, FundMilestoneBody(), b, db)
    with pytest.raises(HTTPException) as e:
        T.decline_transaction(tx.id, None, s, db)
    assert err(e) == "CANCEL_REQUIRES_AGREEMENT"
    db.refresh(tx)
    assert tx.status == "active" and avail(db, b, "USD") == (Decimal("0"), Decimal("50"))


# ─── Paying the seller part of the escrow on cancellation; photos; agent fee ──

from app.services import deal_cancellation as DC  # noqa: E402
from app.services.s3_service import key_prefix  # noqa: E402


def _photo(u):
    return f"{key_prefix()}cancellation_evidence/{u.id}/abc123.jpg"


def test_buyer_can_pay_the_seller_part_of_the_escrow_when_cancelling(db):
    b, s = mk(db, "buyer@x.com"), mk(db, "seller@x.com")
    tx, (m1, m2) = deal(db, b, s, 100, [("Design", 40), ("Build", 60)])
    deposit(db, b, "USD", 100)
    T.fund_deal(tx.id, FundMilestoneBody(), b, db)
    assert T.cancellation_options(tx.id, b, db)["max_seller_payout"] == 100

    T.request_cancellation(tx.id, T.CancelRequestBody(reason="Changed plans, sorry", seller_payout=50), b, db)
    assert any("offer to pay the seller USD 50.00" in n for n in
               [x.message for x in db.query(__import__("app.models.notification", fromlist=["Notification"]).Notification)
                .filter_by(user_id=s.id)])
    out = T.accept_cancellation(tx.id, T.CancelResponseBody(), s, db)
    assert out["refunded"] == {"USD": 50.0}
    assert avail(db, s, "USD")[0] == Decimal("50") and avail(db, b, "USD") == (Decimal("50"), Decimal("0"))
    assert T.transaction_to_dict(db.get(Transaction, tx.id))["cancellation_request"]["seller_payout"] == 50


def test_cancellation_payment_pays_bondrova_fee_like_a_release(db):
    from app.services import deal_documents as DD
    b, s = mk(db, "buyer@x.com"), mk(db, "seller@x.com")
    tx, (m1,) = deal(db, b, s, 100, [("Build", 100)])
    mm = db.get(Milestone, m1.id); mm.buyer_fee, mm.seller_fee = 4, 2; db.commit()
    deposit(db, b, "USD", 104)
    T.fund_deal(tx.id, FundMilestoneBody(), b, db)
    T.request_cancellation(tx.id, T.CancelRequestBody(reason="Half done, stopping here", seller_payout=50), s, db)
    out = T.accept_cancellation(tx.id, T.CancelResponseBody(), b, db)
    # seller gets 50 − 1 (their fee share); Bondrova keeps 2 + 1; buyer gets 104 − 50 − 2 = 52
    assert avail(db, s, "USD")[0] == Decimal("49") and out["refunded"] == {"USD": 52.0}
    sm = DD.receipt_summary(db, db.get(Transaction, tx.id))
    assert sm["paid_into_escrow"] == sm["released_to_seller"] + sm["bondrova_fees"] + sm["refunded_to_buyer"] + sm["held_in_escrow"]
    assert sm["bondrova_fees"] == 3 and sm["held_in_escrow"] == 0


def test_seller_asks_buyer_decides(db):
    b, s = mk(db, "buyer@x.com"), mk(db, "seller@x.com")
    tx, _ = deal(db, b, s, 100)
    deposit(db, b, "USD", 100)
    T.fund_deal(tx.id, FundMilestoneBody(), b, db)
    with pytest.raises(HTTPException) as e:
        T.request_cancellation(tx.id, T.CancelRequestBody(reason="Work partly done", seller_payout=150), s, db)
    assert err(e) == "PAYOUT_TOO_HIGH"
    T.request_cancellation(tx.id, T.CancelRequestBody(reason="Work partly done", seller_payout=30), s, db)
    with pytest.raises(HTTPException) as e:
        T.accept_cancellation(tx.id, T.CancelResponseBody(seller_payout=10), b, db)      # can't cut what was asked
    assert err(e) == "BELOW_REQUESTED"
    T.accept_cancellation(tx.id, T.CancelResponseBody(seller_payout=40), b, db)          # buyer may give more
    assert avail(db, s, "USD")[0] == Decimal("40") and avail(db, b, "USD")[0] == Decimal("60")


def test_only_the_buyer_sets_the_amount_when_accepting(db):
    b, s = mk(db, "buyer@x.com"), mk(db, "seller@x.com")
    tx, _ = deal(db, b, s, 100)
    deposit(db, b, "USD", 100)
    T.fund_deal(tx.id, FundMilestoneBody(), b, db)
    ask(db, tx, b)
    with pytest.raises(HTTPException) as e:
        T.accept_cancellation(tx.id, T.CancelResponseBody(seller_payout=80), s, db)
    assert err(e) == "BUYER_ONLY"


def test_both_parties_can_attach_photos_and_only_their_own_uploads(db):
    b, s, x = mk(db, "buyer@x.com"), mk(db, "seller@x.com"), mk(db, "x@x.com")
    tx, _ = deal(db, b, s, 50)
    deposit(db, b, "USD", 50)
    T.fund_deal(tx.id, FundMilestoneBody(), b, db)
    T.request_cancellation(tx.id, T.CancelRequestBody(reason="Item arrived damaged", evidence=[_photo(b)]), b, db)
    T.add_cancellation_evidence(tx.id, T.CancelEvidenceBody(evidence=[{"key": _photo(s), "name": "packing.jpg"}]), s, db)
    with pytest.raises(HTTPException) as e:
        T.add_cancellation_evidence(tx.id, T.CancelEvidenceBody(evidence=[_photo(b)]), s, db)   # someone else's file
    assert err(e) == "INVALID_FILE"
    ev = T.transaction_to_dict(db.get(Transaction, tx.id))["cancellation_request"]["evidence"]
    assert [e["role"] for e in ev] == ["buyer", "seller"]
    with pytest.raises(HTTPException) as e:
        T.cancellation_evidence_url(tx.id, _photo(b), x, db)                                    # outsiders can't view
    assert e.value.status_code == 404
    with pytest.raises(HTTPException) as e:
        T.cancellation_evidence_url(tx.id, f"{key_prefix()}kyc_documents/{b.id}/id.jpg", s, db)  # not on this request
    assert e.value.status_code == 404


def test_agent_who_finished_and_reported_keeps_the_fee_on_cancellation(db, monkeypatch):
    calls = []
    import app.services.agent_fee_service as A
    monkeypatch.setattr(A, "settle_held_agent_fees_on_transaction_completed",
                        lambda db_, tx_: calls.append(tx_.id) or {"paid": 1, "refunded": 0})
    b, s = mk(db, "buyer@x.com"), mk(db, "seller@x.com")
    tx, _ = deal(db, b, s, 50)
    ask(db, tx, b)
    accept(db, tx, s)
    assert calls == [tx.id]          # same rule as completion: completed verification → paid, otherwise refunded


@pytest.mark.parametrize("finished, agent_paid, buyer_back", [(True, "8", "0"), (False, "0", "10")])
def test_agent_fee_on_cancellation_real_ledger(db, finished, agent_paid, buyer_back):
    from app.models.agent import Agent, AgentEarning, AgentRequest, AgentRequestStatus, AgentSpecialty, AgentStatus
    from app.services import agent_fee_service as A
    b, s, au = mk(db, "buyer@x.com"), mk(db, "seller@x.com"), mk(db, "agent@x.com")
    tx, _ = deal(db, b, s, 50)
    agent = Agent(user_id=au.id, specialty=list(AgentSpecialty)[0], specialty_details="x", status=AgentStatus.approved)
    db.add(agent); db.flush()
    req = AgentRequest(transaction_id=tx.id, buyer_id=b.id, agent_id=agent.id, fee_charged=10, fee_currency="USD",
                       agent_payout_amount=8, status=AgentRequestStatus.active)
    db.add(req); db.flush()
    deposit(db, b, "USD", 10)
    A.hold_agent_fee_on_agent_accept(db, req); db.commit()
    if finished:
        req.status = AgentRequestStatus.completed; db.commit()
    ask(db, tx, b)
    accept(db, tx, s)
    assert avail(db, au, "USD")[0] == Decimal(agent_paid)
    assert avail(db, b, "USD")[0] == Decimal(buyer_back)
    e = db.query(AgentEarning).filter_by(request_id=req.id).one()
    assert e.status == ("paid" if finished else "refunded")


def test_accepted_but_unfunded_deal_either_party_can_withdraw_and_other_is_told(db):
    b, s = mk(db, "buyer@x.com"), mk(db, "seller@x.com")
    tx, _ = deal(db, b, s, 100)
    out = T.withdraw_deal(tx.id, T.WithdrawDealBody(reason="Found another supplier"), s, db)
    assert out["status"] == "cancelled"
    db.refresh(tx)
    assert tx.status == "cancelled"
    assert any(t.startswith("Deal withdrawn") for t in notes(db, b))
    assert not any(t.startswith("Deal withdrawn") for t in notes(db, s))
    with pytest.raises(HTTPException) as e:
        T.withdraw_deal(tx.id, T.WithdrawDealBody(), b, db)
    assert err(e) == "DEAL_CLOSED"


def test_invitee_cannot_withdraw_unaccepted_invitation_and_outsider_cannot_touch_it(db):
    b, s, x = mk(db, "buyer@x.com"), mk(db, "seller@x.com"), mk(db, "x@x.com")
    from app.schemas.transaction import TransactionCreate
    out = T.create_transaction(TransactionCreate(title="Logo", amount=50, currency="USD",
                                                 counterparty_email=s.email), b, db)
    tid = out["id"] if isinstance(out, dict) else out.id
    with pytest.raises(HTTPException) as e:
        T.withdraw_deal(tid, T.WithdrawDealBody(), x, db)
    assert e.value.status_code == 404
