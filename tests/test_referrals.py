"""Referrals: the inviter earns a share of the invited user's first completed deal, paid by Bondrova."""
from decimal import Decimal
from types import SimpleNamespace

from app.models.currency import PlatformSettings
from app.models.referral import ReferralReward
from app.models.user import User
from app.routers import transactions as T
from app.routers import users as U
from app.schemas.transaction import FundMilestoneBody
from app.services import referrals as RF
from tests.test_deal_rules import avail, db, deal, deposit, mk, notes  # noqa: F401


def _complete(db, b, s, amount=200):
    tx, ms = deal(db, b, s, amount)
    deposit(db, b, "USD", amount)
    T.fund_deal(tx.id, FundMilestoneBody(), b, db)
    for m in ms:
        T._release_milestone_escrow(db, tx, m)
    db.commit()
    return tx


def test_invite_link_earns_one_percent_of_the_first_deal_only(db):
    inviter = mk(db, "inviter@x.com")
    code = U.my_referrals(inviter, db)["code"]
    newbie, seller = mk(db, "new@x.com"), mk(db, "seller@x.com")
    RF.attach_on_signup(db, newbie, code.lower(), []); db.commit()
    assert newbie.referred_by == inviter.id

    _complete(db, newbie, seller, 200)
    assert avail(db, inviter, "USD")[0] == Decimal("2")                     # 1% of 200, paid by Bondrova
    assert avail(db, seller, "USD")[0] == Decimal("200")                    # the deal itself is untouched
    assert "You earned a referral reward" in notes(db, inviter)
    _complete(db, newbie, seller, 500)                                     # second deal: no more reward
    assert avail(db, inviter, "USD")[0] == Decimal("2")
    out = U.my_referrals(inviter, db)
    assert out["invited_count"] == 1 and out["earned"] == {"USD": 2.0} and out["invited"][0]["rewarded"]


def test_deal_invitation_counts_as_the_referral(db):
    buyer = mk(db, "buyer@x.com")
    newbie = mk(db, "seller@x.com")
    tx = SimpleNamespace(created_at=None, initiated_by_user_id=buyer.id, buyer_id=buyer.id)
    RF.attach_on_signup(db, newbie, None, [tx]); db.commit()
    assert newbie.referred_by == buyer.id
    _complete(db, buyer, newbie, 100)
    assert avail(db, buyer, "USD")[0] == Decimal("1")


def test_no_reward_without_identity_verification_self_referral_or_when_switched_off(db):
    inviter = mk(db, "inviter@x.com")
    code = RF.code_for(db, inviter)
    RF.attach_on_signup(db, inviter, code, []); db.commit()
    assert inviter.referred_by is None                                      # can't refer yourself

    a, s = mk(db, "a@x.com"), mk(db, "s@x.com")
    a.is_kyc_verified = False; RF.attach_on_signup(db, a, code, []); db.commit()
    _complete(db, a, s, 100)
    assert avail(db, inviter, "USD")[0] == Decimal("0")

    b = mk(db, "b@x.com"); RF.attach_on_signup(db, b, code, [])
    ps = db.get(PlatformSettings, "default") or PlatformSettings(id="default")
    ps.referral_enabled = False; db.add(ps); db.commit()
    _complete(db, b, s, 100)
    assert avail(db, inviter, "USD")[0] == Decimal("0") and db.query(ReferralReward).count() == 0


def test_admin_percentage_is_used(db):
    ps = db.get(PlatformSettings, "default") or PlatformSettings(id="default")
    ps.referral_percent = 2.5; db.add(ps); db.commit()
    inviter, newbie, s = mk(db, "inviter@x.com"), mk(db, "new@x.com"), mk(db, "s@x.com")
    RF.attach_on_signup(db, newbie, RF.code_for(db, inviter), []); db.commit()
    _complete(db, newbie, s, 200)
    assert avail(db, inviter, "USD")[0] == Decimal("5")
