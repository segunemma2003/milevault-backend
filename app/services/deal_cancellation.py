"""
Mutual cancellation of a deal that has started.

Before the invitation is accepted, the initiator can still withdraw it alone (DELETE /transactions/{id}).
Once it is accepted the deal has started and neither party can cancel it alone:

  1. Either party asks to cancel, with a reason          → request is `pending`
  2. The OTHER party accepts                             → deal `cancelled`, escrow refunded
     …or rejects (the deal carries on)                   → request `rejected`
     …or the requester takes it back                     → request `withdrawn`

On acceptance every milestone that has not been released gives its escrowed money (price + the buyer's
fee share, i.e. exactly what was escrowed) back to the buyer's available balance, and any held agent fee is
refunded. Milestones already released stay paid — that money belongs to the seller.
A deal under dispute can't be cancelled this way; the admin settles it through the dispute.
"""
from __future__ import annotations

from datetime import datetime
from typing import Dict

from sqlalchemy.orm import Session

from app.models.dispute import Dispute
from app.models.transaction import CancellationRequest, Milestone, Transaction
from app.models.wallet import WalletTransaction
from app.services import ledger

# Invitation not accepted yet — the initiator may still withdraw it alone.
PRE_START_STATUSES = ("draft", "pending_acceptance", "pending_approval")
FINAL_STATUSES = ("completed", "cancelled", "refunded", "declined", "expired")


class CancellationError(Exception):
    def __init__(self, status_code: int, error: str, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.error = error
        self.message = message


def has_started(tx: Transaction) -> bool:
    return tx.status not in PRE_START_STATUSES and tx.status not in FINAL_STATUSES


def pending_request(db: Session, tx_id: str) -> CancellationRequest | None:
    return (
        db.query(CancellationRequest)
        .filter(CancellationRequest.transaction_id == tx_id, CancellationRequest.status == "pending")
        .first()
    )


def latest_request(db: Session, tx_id: str) -> CancellationRequest | None:
    return (db.query(CancellationRequest).filter(CancellationRequest.transaction_id == tx_id)
            .order_by(CancellationRequest.created_at.desc()).first())


def other_party(tx: Transaction, user_id: str) -> str | None:
    return tx.seller_id if user_id == tx.buyer_id else tx.buyer_id


def _require_party(tx: Transaction, user_id: str) -> None:
    if user_id not in (tx.buyer_id, tx.seller_id):
        raise CancellationError(403, "ACCESS_DENIED", "Only the buyer or the seller of this deal can do this.")


def _has_open_dispute(db: Session, tx: Transaction) -> bool:
    if tx.status == "disputed":
        return True
    return (
        db.query(Dispute)
        .filter(Dispute.transaction_id == tx.id, Dispute.status.in_(("open", "in_review")))
        .first()
        is not None
    )


def create_request(db: Session, tx: Transaction, user_id: str, reason: str,
                   seller_payout: float | None = None, evidence_keys: list | None = None) -> CancellationRequest:
    _require_party(tx, user_id)
    if tx.status in FINAL_STATUSES:
        raise CancellationError(409, "DEAL_CLOSED", f"This deal is already {tx.status}.")
    if tx.status in PRE_START_STATUSES:
        raise CancellationError(
            409, "NOT_STARTED",
            "This invitation hasn't been accepted yet — the sender can cancel it, or you can decline it.",
        )
    if _has_open_dispute(db, tx):
        raise CancellationError(409, "DEAL_DISPUTED", "This deal is under dispute. It will be settled through the dispute.")
    if not tx.buyer_id or not tx.seller_id:
        raise CancellationError(409, "PARTY_MISSING", "Both parties must be on the deal.")
    reason = (reason or "").strip()
    if len(reason) < 5:
        raise CancellationError(422, "REASON_REQUIRED", "Please give a reason for cancelling (at least 5 characters).")
    if pending_request(db, tx.id):
        raise CancellationError(409, "REQUEST_PENDING", "There is already a cancellation request waiting for a response.")

    payout = _check_payout(db, tx, seller_payout)
    req = CancellationRequest(transaction_id=tx.id, requested_by=user_id, reason=reason[:2000], status="pending",
                              seller_payout=payout or None, evidence=[])
    db.add(req)
    db.flush()
    if evidence_keys:
        add_evidence(db, tx, user_id, evidence_keys, req=req)
    return req


# ─── Paying the seller part of the escrow as part of the cancellation ────────

def _price_part(m: Milestone) -> float:
    """How much of a milestone's escrow is its price (the rest is the buyer's fee share)."""
    funded = float(m.funded_amount or 0)
    amount = float(m.amount or 0)
    bf = float(m.buyer_fee or 0)
    if funded <= 0 or amount <= 0:
        return 0.0
    return funded * amount / (amount + bf)


def max_seller_payout(db: Session, tx: Transaction) -> float:
    """The most the buyer can pay the seller on cancellation: the price part of unreleased escrow."""
    ms = db.query(Milestone).filter(Milestone.transaction_id == tx.id).all()
    return round(sum(_price_part(m) for m in ms if m.status != "completed"), 2)


def _check_payout(db: Session, tx: Transaction, amount) -> float:
    if amount in (None, "", 0):
        return 0.0
    try:
        amt = round(float(amount), 2)
    except (TypeError, ValueError):
        raise CancellationError(422, "INVALID_AMOUNT", "Enter the amount to pay the seller as a number.")
    if amt < 0:
        raise CancellationError(422, "INVALID_AMOUNT", "The amount can't be negative.")
    cap = max_seller_payout(db, tx)
    if amt > cap + 0.005:
        raise CancellationError(422, "PAYOUT_TOO_HIGH",
                                f"Only {tx.currency} {cap:,.2f} of this deal's price is in escrow, so the seller can be paid at most that.")
    return amt


# ─── Photos from both parties ─────────────────────────────────────────────────

EVIDENCE_FOLDER = "cancellation_evidence"
MAX_EVIDENCE_PER_PARTY = 10


def add_evidence(db: Session, tx: Transaction, user_id: str, keys: list, req: CancellationRequest | None = None) -> CancellationRequest:
    """Attach uploaded photos to the pending request. Only files this user uploaded to the cancellation folder."""
    from app.services.s3_service import owns_key
    _require_party(tx, user_id)
    req = req or _get_pending(db, tx)
    items = list(req.evidence or [])
    mine = sum(1 for e in items if e.get("by") == user_id)
    role = "buyer" if user_id == tx.buyer_id else "seller"
    for k in keys or []:
        key = str((k.get("key") if isinstance(k, dict) else k) or "").strip()
        name = (k.get("name") if isinstance(k, dict) else None) or None
        if not owns_key(key, EVIDENCE_FOLDER, str(user_id)):
            raise CancellationError(422, "INVALID_FILE", "One of the photos wasn't uploaded correctly. Please upload it again.")
        if any(e.get("key") == key for e in items):
            continue
        if mine >= MAX_EVIDENCE_PER_PARTY:
            raise CancellationError(422, "TOO_MANY_FILES", f"You can attach up to {MAX_EVIDENCE_PER_PARTY} photos.")
        items.append({"key": key, "by": user_id, "role": role, "name": (name or "")[:120] or None,
                      "at": datetime.utcnow().isoformat() + "Z"})
        mine += 1
    req.evidence = items   # reassign so the JSON change is saved
    db.flush()
    return req


def _get_pending(db: Session, tx: Transaction) -> CancellationRequest:
    req = (
        db.query(CancellationRequest)
        .filter(CancellationRequest.transaction_id == tx.id, CancellationRequest.status == "pending")
        .with_for_update()
        .first()
    )
    if not req:
        raise CancellationError(404, "NO_PENDING_REQUEST", "There is no cancellation request waiting for a response.")
    return req


def _close(req: CancellationRequest, status: str, user_id: str, note: str | None) -> None:
    req.status = status
    req.responded_by = user_id
    req.response_note = (note or "").strip()[:2000] or None
    req.responded_at = datetime.utcnow()


def withdraw_request(db: Session, tx: Transaction, user_id: str) -> CancellationRequest:
    _require_party(tx, user_id)
    req = _get_pending(db, tx)
    if req.requested_by != user_id:
        raise CancellationError(403, "NOT_REQUESTER", "Only the person who asked to cancel can withdraw the request.")
    _close(req, "withdrawn", user_id, None)
    return req


def reject_request(db: Session, tx: Transaction, user_id: str, note: str | None) -> CancellationRequest:
    _require_party(tx, user_id)
    req = _get_pending(db, tx)
    if req.requested_by == user_id:
        raise CancellationError(403, "OWN_REQUEST", "The other party has to respond to your request. You can withdraw it instead.")
    _close(req, "rejected", user_id, note)
    return req


def refund_unreleased_escrow(db: Session, tx: Transaction, seller_payout: float = 0.0,
                             req: CancellationRequest | None = None) -> Dict[str, float]:
    """
    Return every unreleased milestone's escrow to the buyer. Exactly once per milestone
    (idempotency key), and only what was escrowed FOR THIS DEAL — never the buyer's other escrow.
    Returns {currency: amount_refunded}.
    """
    refunded: Dict[str, float] = {}
    milestones = (
        db.query(Milestone)
        .filter(Milestone.transaction_id == tx.id)
        .with_for_update()
        .all()
    )
    milestones.sort(key=lambda m: (m.created_at or datetime.min, m.id))
    to_pay = round(float(seller_payout or 0), 8)
    settle_fee_total = 0.0
    for m in milestones:
        if m.status == "completed":
            continue  # released to the seller — stays paid
        amt = float(m.funded_amount or 0)
        currency = (m.currency or tx.currency).upper()
        # Pay the agreed part to the seller first, exactly like a partial release (Bondrova's fee pro rata).
        price = float(m.amount or 0)
        p = round(min(to_pay, _price_part(m)), 8) if to_pay > 0 and price > 0 else 0.0
        if p > 0:
            buyer_fee_p = round(p * float(m.buyer_fee or 0) / price, 8)
            seller_fee_p = round(p * float(m.seller_fee or 0) / price, 8)
            net = round(p - seller_fee_p, 8)
            ledger.transfer(
                db, currency=currency, amount=net,
                from_user_id=tx.buyer_id, from_bucket="escrow", to_user_id=tx.seller_id, to_bucket="available",
                reference_type="cancellation_settlement", reference_id=m.id,
                description=f"Paid to seller on cancellation: '{m.title}'", idempotency_key=f"{m.id}:settle",
            )
            fee = round(buyer_fee_p + seller_fee_p, 8)
            if fee > 0:
                from app.services import fees
                fees.collect(db, user_id=tx.buyer_id, currency=currency, amount=fee, from_bucket="escrow",
                             reference_type="escrow_fee", reference_id=f"{m.id}:settle",
                             description=f"Bondrova fee on cancellation payment for '{m.title}'",
                             idempotency_key=f"{m.id}:settle")
            db.add(WalletTransaction(
                user_id=tx.seller_id, type="escrow_release", amount=net, currency=currency, status="completed",
                transaction_id=tx.id, milestone_id=m.id,
                description=f"Paid on cancellation (agreed with the buyer): {m.title}",
            ))
            to_pay = round(to_pay - p, 8)
            settle_fee_total += fee
            amt = round(amt - p - buyer_fee_p, 8)
        if amt > 0:
            applied = ledger.move(
                db, user_id=tx.buyer_id, currency=currency, amount=amt,
                from_bucket="escrow", to_bucket="available",
                reference_type="cancellation_refund", reference_id=m.id,
                description=f"Refund — deal cancelled by agreement: '{m.title}'",
                idempotency_key=m.id,
            )
            if applied:
                db.add(WalletTransaction(
                    user_id=tx.buyer_id, type="escrow_refund", amount=amt, currency=currency,
                    status="completed", transaction_id=tx.id, milestone_id=m.id,
                    description=f"Refund (deal cancelled): {m.title}",
                ))
                refunded[currency] = round(refunded.get(currency, 0.0) + amt, 8)
        m.funded_amount = 0.0
        m.is_funded = False
        m.auto_release_at = None
        m.status = "cancelled"
    if req is not None:
        req.settlement_fee = round(settle_fee_total, 2) or None
    return refunded


def accept_request(db: Session, tx: Transaction, user_id: str, note: str | None,
                   seller_payout: float | None = None, evidence_keys: list | None = None) -> Dict[str, float]:
    """The other party agrees: cancel the deal and refund the buyer. Raises InsufficientFunds if the
    buyer's escrow can't cover this deal's funded milestones (caller rolls back)."""
    _require_party(tx, user_id)
    req = _get_pending(db, tx)
    if req.requested_by == user_id:
        raise CancellationError(403, "OWN_REQUEST", "The other party has to accept your request.")
    if tx.status in FINAL_STATUSES:
        raise CancellationError(409, "DEAL_CLOSED", f"This deal is already {tx.status}.")
    if _has_open_dispute(db, tx):
        raise CancellationError(409, "DEAL_DISPUTED", "This deal is under dispute. It will be settled through the dispute.")

    if evidence_keys:
        add_evidence(db, tx, user_id, evidence_keys, req=req)
    payout = float(req.seller_payout or 0)
    if seller_payout not in (None, ""):
        if user_id != tx.buyer_id:
            raise CancellationError(403, "BUYER_ONLY", "Only the buyer decides how much of the escrow goes to the seller.")
        offered = _check_payout(db, tx, seller_payout)
        if offered + 0.005 < payout:
            raise CancellationError(422, "BELOW_REQUESTED",
                                    f"The seller asked for {tx.currency} {payout:,.2f}. To pay less, decline and send your own "
                                    f"cancellation request with the amount you offer.")
        payout = offered
    else:
        payout = _check_payout(db, tx, payout) if payout else 0.0
    req.seller_payout = payout or None

    refunded = refund_unreleased_escrow(db, tx, payout, req)

    # A verification agent who finished the work and gave their report is paid; otherwise their fee is refunded.
    from app.services.agent_fee_service import settle_held_agent_fees_on_cancellation
    settle_held_agent_fees_on_cancellation(db, tx)

    _close(req, "accepted", user_id, note)
    tx.status = "cancelled"
    tx.funded_milestones = 0
    tx.funding_deadline = None
    if refunded:
        from app.services.deal_documents import queue_receipt_email
        queue_receipt_email(db, tx, "The deal was cancelled by agreement and the money still in escrow was returned to the buyer.")
    return refunded


def request_to_dict(req: CancellationRequest | None) -> dict | None:
    if not req:
        return None
    return {
        "id": req.id,
        "requested_by": req.requested_by,
        "reason": req.reason,
        "status": req.status,
        "responded_by": req.responded_by,
        "response_note": req.response_note,
        "created_at": req.created_at.isoformat() if req.created_at else None,
        "responded_at": req.responded_at.isoformat() if req.responded_at else None,
        "seller_payout": float(req.seller_payout) if req.seller_payout else None,
        "settlement_fee": float(req.settlement_fee) if req.settlement_fee else None,
        "evidence": [{"key": e.get("key"), "role": e.get("role"), "name": e.get("name"), "at": e.get("at")}
                     for e in (req.evidence or [])],
    }
