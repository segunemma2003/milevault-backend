"""The sweep releases delivered milestones whose review period ended, even if the timer task was lost."""
from datetime import datetime, timedelta

from app.models.transaction import Milestone
from app.routers import transactions as T
from app.schemas.transaction import DeliverySubmit, FundMilestoneBody
from app.services import tasks
from tests.test_deal_rules import avail, db, deal, deposit, mk  # noqa: F401 — db is a fixture


def _delivered(db, b, s, amount=40):
    tx, (m,) = deal(db, b, s, amount)
    deposit(db, b, "USD", amount)
    T.fund_deal(tx.id, FundMilestoneBody(), b, db)
    T.start_milestone(tx.id, m.id, s, db)
    T.submit_delivery(tx.id, m.id, DeliverySubmit(delivery_title="Logo files", delivery_note="Final logo in all formats",
                                                  delivery_external_links=["https://example.com/logo.zip"]), s, db)
    return tx, db.get(Milestone, m.id)


def test_sweep_releases_only_overdue(db, monkeypatch):
    class _S:  # the sweep opens its own session; hand it the test one
        def __call__(self): return db
    monkeypatch.setattr("app.database.SessionLocal", _S())
    monkeypatch.setattr(db, "close", lambda: None)
    b, s = mk(db, "b@x.com"), mk(db, "s@x.com")
    tx, m = _delivered(db, b, s)
    assert tasks.auto_release_overdue()["released"] == 0          # review period still running
    m.auto_release_at = datetime.utcnow() - timedelta(minutes=1); db.commit()
    out = tasks.auto_release_overdue()
    assert out["released"] == 1
    db.refresh(m)
    assert m.status == "completed" and avail(db, s, "USD")[0] > 0
    assert tasks.release_if_due(db, m.id)["status"] == "skipped"  # never twice
