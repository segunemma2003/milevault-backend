"""Funding deadline: reminders before it, a grace period after it, cancellation only when the grace period ends."""
from datetime import datetime, timedelta
from decimal import Decimal

from app.models.currency import PlatformSettings
from app.models.transaction import Milestone, Transaction
from app.routers import transactions as T
from app.schemas.transaction import FundMilestoneBody
from app.services import funding_deadline_enforcement as F
from tests.test_deal_rules import avail, db, deal, deposit, mk, notes  # noqa: F401 — db is a fixture


def _settings(db, grace):
    s = db.get(PlatformSettings, "default") or PlatformSettings(id="default")
    s.funding_grace_days = grace
    db.add(s); db.commit()


def _at(db, tx, days_from_deadline):
    """Pretend 'now' is N days after the deadline (negative = before)."""
    return tx.funding_deadline + timedelta(days=days_from_deadline)


def test_reminders_before_the_deadline_go_to_both_parties_once_each(db):
    b, s = mk(db, "buyer@x.com"), mk(db, "seller@x.com")
    tx, _ = deal(db, b, s, 50)
    tx = db.get(Transaction, tx.id)
    assert F.send_funding_reminders(db, tx, _at(db, tx, -5)) is False            # too early
    assert F.send_funding_reminders(db, tx, _at(db, tx, -2.5)) is True           # 3-day reminder
    assert F.send_funding_reminders(db, tx, _at(db, tx, -2)) is False            # not twice
    assert F.send_funding_reminders(db, tx, _at(db, tx, -0.5)) is True           # 1-day reminder
    assert F.send_funding_reminders(db, tx, _at(db, tx, -0.2)) is False
    db.commit()
    assert notes(db, b).count("Reminder: fund your deal") == 2
    assert notes(db, s).count("Waiting for the buyer to fund") == 2


def test_late_first_check_sends_only_the_most_urgent_reminder(db):
    b, s = mk(db, "buyer@x.com"), mk(db, "seller@x.com")
    tx, _ = deal(db, b, s, 50)
    tx = db.get(Transaction, tx.id)
    assert F.send_funding_reminders(db, tx, _at(db, tx, -0.5)) is True
    assert F.send_funding_reminders(db, tx, _at(db, tx, -0.4)) is False
    db.commit()
    assert notes(db, b).count("Reminder: fund your deal") == 1


def test_missed_deadline_starts_a_grace_period_instead_of_cancelling(db, monkeypatch):
    _settings(db, 3)
    b, s = mk(db, "buyer@x.com"), mk(db, "seller@x.com")
    tx, ms = deal(db, b, s, 50)
    deposit(db, b, "USD", 20)
    T.fund_milestone(tx.id, ms[0].id, FundMilestoneBody(amount=20), b, db)       # part-payment only
    tx = db.get(Transaction, tx.id)
    tx.funding_deadline = datetime.utcnow() - timedelta(minutes=5); db.commit()

    out = F.enforce_funding_deadline_if_due(db, tx.id); db.commit()
    assert out["status"] == "grace_started"
    tx = db.get(Transaction, tx.id)
    assert tx.status != "cancelled" and tx.funding_grace_until > datetime.utcnow() + timedelta(days=2, hours=23)
    assert "Funding deadline passed — grace period" in notes(db, b)
    assert "Buyer missed the funding deadline — grace period" in notes(db, s)
    assert avail(db, b, "USD") == (Decimal("0"), Decimal("20"))                   # part-payment still in escrow
    assert F.enforce_funding_deadline_if_due(db, tx.id)["status"] == "in_grace"   # no second notice

    # last-day reminder, then cancellation once the grace period is over
    assert F.send_funding_reminders(db, tx, tx.funding_grace_until - timedelta(hours=12)) is True
    db.commit()
    assert "Last day to fund your deal" in notes(db, b)
    tx.funding_grace_until = datetime.utcnow() - timedelta(minutes=1); db.commit()
    assert F.enforce_funding_deadline_if_due(db, tx.id)["status"] == "cancelled"
    db.commit()
    assert db.get(Transaction, tx.id).status == "cancelled"
    assert avail(db, b, "USD") == (Decimal("20"), Decimal("0"))                   # part-payment returned


def test_paying_during_the_grace_period_saves_the_deal(db):
    _settings(db, 3)
    b, s = mk(db, "buyer@x.com"), mk(db, "seller@x.com")
    tx, ms = deal(db, b, s, 50)
    tx = db.get(Transaction, tx.id)
    tx.funding_deadline = datetime.utcnow() - timedelta(minutes=5); db.commit()
    F.enforce_funding_deadline_if_due(db, tx.id); db.commit()
    deposit(db, b, "USD", 50)
    T.fund_deal(tx.id, FundMilestoneBody(), b, db)
    tx = db.get(Transaction, tx.id)
    tx.funding_grace_until = datetime.utcnow() - timedelta(minutes=1); db.commit()
    F.enforce_funding_deadline_if_due(db, tx.id); db.commit()
    assert db.get(Transaction, tx.id).status == "active"
    assert F.send_funding_reminders(db, db.get(Transaction, tx.id)) is False      # no reminders once funded


def test_zero_grace_days_cancels_at_the_deadline(db):
    _settings(db, 0)
    b, s = mk(db, "buyer@x.com"), mk(db, "seller@x.com")
    tx, _ = deal(db, b, s, 50)
    tx = db.get(Transaction, tx.id)
    tx.funding_deadline = datetime.utcnow() - timedelta(minutes=5); db.commit()
    assert F.enforce_funding_deadline_if_due(db, tx.id)["status"] == "cancelled"


def test_hourly_sweep_reminds_and_enforces(db):
    _settings(db, 2)
    b, s = mk(db, "buyer@x.com"), mk(db, "seller@x.com")
    tx1, _ = deal(db, b, s, 50)
    tx2, _ = deal(db, b, s, 60)
    db.get(Transaction, tx1.id).funding_deadline = datetime.utcnow() + timedelta(hours=10)   # 1-day reminder due
    db.get(Transaction, tx2.id).funding_deadline = datetime.utcnow() - timedelta(hours=1)    # grace starts
    db.commit()
    out = F.sweep(db)
    assert out["reminded"] == 1 and out["enforced"] == 1
    assert db.get(Transaction, tx2.id).funding_grace_until is not None
