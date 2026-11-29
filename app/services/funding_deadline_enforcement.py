"""
Funding deadline enforcement — callable from Celery tasks and from API handlers (lazy evaluation).
Returns a small status dict; mutates DB and commits are the caller's responsibility (this module commits internally for simplicity).
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict

from sqlalchemy.orm import Session

from app.models.transaction import Transaction, Milestone
from app.models.wallet import WalletBalance, WalletTransaction, LedgerEntry
from app.services.notification_service import create_notification


def enforce_funding_deadline_if_due(db: Session, transaction_id: str) -> Dict[str, Any]:
    """
    If funding_deadline has passed and transaction is still in a funding phase, apply the same rules as the Celery task.
    Idempotent per transaction state. Commits on success paths.
    """
    tx = db.query(Transaction).filter(Transaction.id == transaction_id).first()
    if not tx:
        return {"status": "not_found", "commit": False}
    if tx.status in ("completed", "cancelled", "refunded"):
        return {"status": "skipped", "reason": tx.status, "commit": False}
    if tx.status not in ("funding_in_progress", "partially_funded", "active", "approved"):
        return {"status": "skipped", "reason": f"status={tx.status}", "commit": False}
    now = datetime.utcnow()
    if not tx.funding_deadline or now < tx.funding_deadline:
        return {"status": "not_yet_due", "commit": False}

    milestones = db.query(Milestone).filter(Milestone.transaction_id == tx.id).all()
    any_fully_funded = any(m.is_funded for m in milestones)

    # Missed deadline with nothing fully paid: give a grace period (and tell both parties) before cancelling.
    if not any_fully_funded:
        from app.services.platform_timeline import get_funding_grace_days
        grace = get_funding_grace_days(db)
        if grace > 0 and tx.funding_grace_until is None:
            # Counted from when they're told, so a late check never shortens the grace period.
            tx.funding_grace_until = now + timedelta(days=grace)
            _mark(tx, "grace")
            _notify_grace_started(db, tx, milestones)
            return {"status": "grace_started", "grace_until": tx.funding_grace_until.isoformat(), "commit": True}
        if tx.funding_grace_until is not None and now < tx.funding_grace_until:
            return {"status": "in_grace", "commit": False}

    def refund_milestone_escrow_to_buyer(m: Milestone) -> float:
        amt = float(m.funded_amount or 0)
        if amt <= 0:
            return 0.0
        currency = m.currency or tx.currency
        from app.services import ledger
        applied = ledger.move(
            db, user_id=tx.buyer_id, currency=currency, amount=amt,
            from_bucket="escrow", to_bucket="available",
            reference_type="funding_deadline_refund", reference_id=m.id,
            description=f"Funding deadline refund for milestone '{m.title}'",
            idempotency_key=m.id,
        )
        if not applied:
            return 0.0
        db.add(
            WalletTransaction(
                user_id=tx.buyer_id,
                type="escrow_refund",
                amount=amt,
                currency=currency,
                status="completed",
                transaction_id=tx.id,
                milestone_id=m.id,
                description=f"Deadline refund: {m.title}",
            )
        )
        m.funded_amount = 0.0
        m.is_funded = False
        m.status = "pending"
        return amt

    if not any_fully_funded:
        refunded = 0.0
        for m in milestones:
            refunded += refund_milestone_escrow_to_buyer(m)
        tx.funded_milestones = 0
        tx.status = "cancelled"
        from app.services import trust_score
        db.flush()
        trust_score.recompute_ids(db, [tx.buyer_id], "Deal not funded before the deadline")
        if refunded > 0:
            from app.services.deal_documents import queue_receipt_email
            queue_receipt_email(db, tx, "The deal was cancelled because it wasn't fully funded by the deadline, "
                                        "and the part-payment was returned to the buyer.")
        tx.funding_deadline = None
        create_notification(
            db,
            tx.buyer_id,
            "Funding deadline — transaction cancelled",
            f"'{tx.title}' had no fully funded milestones by the deadline. Held funds were returned to your wallet.",
            "transaction",
            related_item_id=tx.id,
            related_item_type="transaction",
        )
        if tx.seller_id:
            create_notification(
                db,
                tx.seller_id,
                "Transaction cancelled (funding deadline)",
                f"'{tx.title}' was cancelled because no milestone was fully funded in time.",
                "transaction",
                related_item_id=tx.id,
                related_item_type="transaction",
            )
        from app.services.agent_fee_service import refund_held_agent_fees_for_transaction

        refund_held_agent_fees_for_transaction(db, tx)
        return {"status": "cancelled", "refunded": refunded, "commit": True}

    for m in milestones:
        if not m.is_funded and (m.funded_amount or 0) > 0:
            refund_milestone_escrow_to_buyer(m)
    tx.funding_deadline = None
    create_notification(
        db,
        tx.buyer_id,
        "Funding deadline — partial refunds",
        f"Unfunded portions on '{tx.title}' were returned to your wallet. Funded milestones are unchanged.",
        "transaction",
        related_item_id=tx.id,
        related_item_type="transaction",
    )
    return {"status": "partial_refunds", "transaction_id": transaction_id, "commit": True}



# ─── Reminders ───────────────────────────────────────────────────────────────

FUNDING_STATUSES = ("funding_in_progress", "partially_funded", "active", "approved")
_PRE_DEADLINE = (("1d", 1), ("3d", 3))   # most urgent first


def _when(d: datetime) -> str:
    return d.strftime("%d %b %Y, %H:%M UTC")


def _mark(tx: Transaction, *stages: str) -> None:
    sent = list(tx.funding_reminders or [])
    for st in stages:
        if st not in sent:
            sent.append(st)
    tx.funding_reminders = sent   # reassign so the JSON change is saved


def _due_now(milestones) -> tuple[str, float, str] | None:
    """The first open milestone and what's still due on it (price + buyer fee − paid)."""
    from app.services.fees import fund_target
    open_ms = [m for m in sorted(milestones, key=lambda m: (m.created_at or datetime.min, m.id))
               if m.status not in ("completed", "cancelled")]
    if not open_ms:
        return None
    m = open_ms[0]
    return m.title, round(max(0.0, fund_target(m) - float(m.funded_amount or 0)), 2), (m.currency or "")


def _notify_both(db: Session, tx: Transaction, buyer_title: str, buyer_msg: str, seller_title: str, seller_msg: str) -> None:
    create_notification(db, tx.buyer_id, buyer_title, buyer_msg, "payment",
                        related_item_id=tx.id, related_item_type="transaction")
    if tx.seller_id:
        create_notification(db, tx.seller_id, seller_title, seller_msg, "payment",
                            related_item_id=tx.id, related_item_type="transaction")


def _first_due_text(tx: Transaction, milestones) -> str:
    d = _due_now(milestones)
    if not d:
        return ""
    title, due, cur = d
    return f" Pay '{title}' in full ({(cur or tx.currency)} {due:,.2f}) to start the deal."


def _notify_grace_started(db: Session, tx: Transaction, milestones) -> None:
    final = _when(tx.funding_grace_until)
    _notify_both(
        db, tx,
        "Funding deadline passed — grace period",
        f"No milestone in '{tx.title}' was fully paid by the deadline. You have a grace period until {final}."
        f"{_first_due_text(tx, milestones)} If nothing is fully paid by then, the deal will be cancelled and any part-payment "
        f"returned to your wallet.",
        "Buyer missed the funding deadline — grace period",
        f"The buyer hasn't fully paid any milestone in '{tx.title}'. They have a grace period until {final}. "
        f"If nothing is fully paid by then, the deal will be cancelled. Don't start work until a milestone is fully paid.",
    )


def send_funding_reminders(db: Session, tx: Transaction, now: datetime | None = None) -> bool:
    """Reminders before the deadline (3 days, 1 day) and on the last day of the grace period. Once each."""
    now = now or datetime.utcnow()
    if tx.status not in FUNDING_STATUSES or not tx.funding_deadline:
        return False
    milestones = db.query(Milestone).filter(Milestone.transaction_id == tx.id).all()
    if any(m.is_funded for m in milestones):
        return False   # the deal has started; nothing to remind about
    sent = set(tx.funding_reminders or [])
    if tx.funding_grace_until is None:
        left = tx.funding_deadline - now
        if left <= timedelta(0):
            return False
        for i, (stage, days) in enumerate(_PRE_DEADLINE):
            if left <= timedelta(days=days):
                if stage in sent:
                    return False
                _mark(tx, *[st for st, _ in _PRE_DEADLINE[i:]])   # don't send the earlier one afterwards
                deadline = _when(tx.funding_deadline)
                _notify_both(
                    db, tx,
                    "Reminder: fund your deal",
                    f"'{tx.title}' needs a fully paid milestone by {deadline}.{_first_due_text(tx, milestones)} "
                    f"If nothing is fully paid by then, you'll get a short grace period, after which the deal is cancelled.",
                    "Waiting for the buyer to fund",
                    f"The buyer hasn't fully paid any milestone in '{tx.title}' yet. Their deadline is {deadline}. "
                    f"We've reminded them.",
                )
                return True
        return False
    left = tx.funding_grace_until - now
    if timedelta(0) < left <= timedelta(days=1) and "grace_1d" not in sent and "grace" in sent:
        grace_len = tx.funding_grace_until - (tx.funding_deadline or tx.funding_grace_until)
        if grace_len > timedelta(days=1):   # a one-day grace period already got its notice
            _mark(tx, "grace_1d")
            final = _when(tx.funding_grace_until)
            _notify_both(
                db, tx,
                "Last day to fund your deal",
                f"The grace period for '{tx.title}' ends {final}.{_first_due_text(tx, milestones)} "
                f"After that the deal is cancelled and any part-payment returned to your wallet.",
                "Deal may be cancelled tomorrow",
                f"The buyer's grace period for '{tx.title}' ends {final}. If no milestone is fully paid by then, the deal is cancelled.",
            )
            return True
    return False


def sweep(db: Session) -> dict:
    """Hourly: send due reminders and apply deadlines/grace periods for every deal still waiting for funding."""
    ids = [r[0] for r in db.query(Transaction.id).filter(
        Transaction.status.in_(FUNDING_STATUSES), Transaction.funding_deadline.isnot(None)).all()]
    out = {"checked": len(ids), "reminded": 0, "enforced": 0}
    for tid in ids:
        try:
            tx = db.query(Transaction).filter(Transaction.id == tid).with_for_update().first()
            if tx is None:
                continue
            if send_funding_reminders(db, tx):
                out["reminded"] += 1
            r = enforce_funding_deadline_if_due(db, tid)
            if r.get("commit"):
                out["enforced"] += 1
            db.commit()
        except Exception:  # noqa: BLE001 — one bad deal must not stop the sweep
            db.rollback()
            import logging
            logging.getLogger("bondrova.funding").exception("funding sweep failed for %s", tid)
    return out
