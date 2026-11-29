"""
Referrals. A user who brings someone to Bondrova — with their invite link, or by inviting a new person into a
deal by email — earns a share (admin setting, default 1%) of that person's FIRST completed deal. Bondrova pays it
from its revenue; it is never taken from the buyer or the seller. Once per invited user.
Guards: no self-referral, the invited user must be identity-verified when the deal completes, and the deal must
have actually completed (money released through escrow).
"""
from __future__ import annotations

import secrets
from typing import Optional

from sqlalchemy.orm import Session

from app.models.transaction import Transaction
from app.models.user import User

_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def _ps(db: Session):
    from app.models.currency import PlatformSettings
    return db.query(PlatformSettings).filter(PlatformSettings.id == "default").first()


def percent(db: Session) -> float:
    v = getattr(_ps(db), "referral_percent", None)
    return 1.0 if v is None else max(0.0, min(20.0, float(v)))


def enabled(db: Session) -> bool:
    v = getattr(_ps(db), "referral_enabled", None)
    return True if v is None else bool(v)


def code_for(db: Session, user: User) -> str:
    """The user's invite code (created on first use)."""
    if user.referral_code:
        return user.referral_code
    for _ in range(10):
        c = "".join(secrets.choice(_ALPHABET) for _ in range(8))
        if not db.query(User.id).filter(User.referral_code == c).first():
            user.referral_code = c
            db.flush()
            return c
    raise RuntimeError("could not allocate a referral code")


def link_for(db: Session, user: User) -> str:
    from app.config import settings
    return f"{settings.FRONTEND_URL.rstrip('/')}/register?ref={code_for(db, user)}"


def attach_on_signup(db: Session, user: User, ref_code: Optional[str], invited_by_deals: list[Transaction]) -> None:
    """Who brought this new user in: an explicit invite code wins, otherwise the first deal invitation."""
    referrer = None
    code = "".join(ch for ch in (ref_code or "").upper() if ch.isalnum())[:16]
    if code:
        referrer = db.query(User).filter(User.referral_code == code, User.is_active.is_(True)).first()
    if referrer is None and invited_by_deals:
        first = sorted(invited_by_deals, key=lambda t: t.created_at or 0)[0]
        rid = getattr(first, "initiated_by_user_id", None) or first.buyer_id
        referrer = db.get(User, rid) if rid else None
    if referrer is not None and referrer.id != user.id and (referrer.email or "").lower() != (user.email or "").lower():
        user.referred_by = referrer.id


def reward_on_completion(db: Session, tx: Transaction) -> list:
    """Called when a deal completes: pay the inviter of any party for whom this is their first completed deal."""
    from app.models.referral import ReferralReward
    from app.services import fees, ledger
    from app.services.notification_service import create_notification
    if not enabled(db) or tx.status != "completed":
        return []
    pct = percent(db)
    if pct <= 0:
        return []
    paid = []
    for uid in {tx.buyer_id, tx.seller_id}:
        u = db.get(User, uid) if uid else None
        if not u or not u.referred_by or u.referred_by == u.id:
            continue
        if db.query(ReferralReward.id).filter(ReferralReward.referred_id == u.id).first():
            continue   # already rewarded for an earlier deal
        done = db.query(Transaction.id).filter(
            Transaction.status == "completed", Transaction.id != tx.id,
            (Transaction.buyer_id == u.id) | (Transaction.seller_id == u.id)).first()
        if done:
            continue   # not their first completed deal
        if not u.is_kyc_verified:
            continue   # guards against fake accounts
        referrer = db.get(User, u.referred_by)
        if not referrer or not referrer.is_active:
            continue
        cur = (tx.currency or "USD").upper()
        amount = ledger.quantize(float(tx.amount or 0) * pct / 100, cur, db)
        if amount <= 0:
            continue
        reward = ReferralReward(referrer_id=referrer.id, referred_id=u.id, transaction_id=tx.id,
                                percent=pct, amount=float(amount), currency=cur)
        db.add(reward)
        db.flush()
        ledger.credit(db, user_id=referrer.id, currency=cur, amount=amount, reference_type="referral_reward",
                      reference_id=reward.id, description=f"Referral reward — {u.first_name}'s first deal",
                      idempotency_key=f"referral:{u.id}", external_account=fees.FEES_ACCOUNT)
        from app.models.wallet import WalletTransaction
        db.add(WalletTransaction(user_id=referrer.id, type="referral_reward", amount=float(amount), currency=cur,
                                 status="completed", transaction_id=tx.id,
                                 description=f"Referral reward ({pct:g}% of {u.first_name}'s first deal)"))
        create_notification(db, referrer.id, "You earned a referral reward",
                            f"{u.first_name}, who joined Bondrova through you, completed their first deal. "
                            f"{cur} {float(amount):,.2f} ({pct:g}%) was added to your wallet. Thank you for spreading the word!",
                            "payment")
        paid.append(reward)
    return paid


def summary(db: Session, user: User) -> dict:
    from sqlalchemy import func
    from app.models.referral import ReferralReward
    invited = db.query(User).filter(User.referred_by == user.id).all()
    rewards = db.query(ReferralReward).filter(ReferralReward.referrer_id == user.id).order_by(ReferralReward.created_at.desc()).all()
    rewarded = {r.referred_id for r in rewards}
    totals: dict = {}
    for r in rewards:
        totals[r.currency] = round(totals.get(r.currency, 0) + r.amount, 2)
    return {
        "enabled": enabled(db), "percent": percent(db),
        "code": code_for(db, user), "link": link_for(db, user),
        "invited_count": len(invited),
        "invited": [{"name": f"{i.first_name} {(i.last_name or '')[:1]}.".strip(), "joined": i.created_at.isoformat() if i.created_at else None,
                     "rewarded": i.id in rewarded, "verified": bool(i.is_kyc_verified)} for i in invited[:100]],
        "earned": totals,
        "rewards": [{"amount": r.amount, "currency": r.currency, "percent": r.percent,
                     "at": r.created_at.isoformat() if r.created_at else None} for r in rewards[:100]],
    }
