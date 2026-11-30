"""Sent/seen ticks: the reader marks the other party's messages seen; their own stay as they are."""
from app.models.message import ChatMessage, DirectMessage
from app.routers import messages as M
from tests.test_deal_rules import db, deal, mk  # noqa: F401 — db is a fixture


def test_deal_chat_seen_only_for_other_partys_messages(db):
    b, s = mk(db, "buyer@x.com"), mk(db, "seller@x.com")
    tx, _ = deal(db, b, s, 10)
    db.add_all([ChatMessage(transaction_id=tx.id, sender_id=b.id, message="hi"),
                ChatMessage(transaction_id=tx.id, sender_id=s.id, message="hello")]); db.commit()
    assert all(m["status"] == "sent" for m in M.get_chat_messages(tx.id, b, db))
    assert M.mark_chat_read(tx.id, s, db)["marked"] == 1          # seller saw the buyer's message
    out = {m["message"]: m["status"] for m in M.get_chat_messages(tx.id, b, db)}
    assert out == {"hi": "seen", "hello": "sent"}
    assert M.mark_chat_read(tx.id, s, db)["marked"] == 0          # idempotent


def test_direct_thread_read(db):
    a, c = mk(db, "a@x.com"), mk(db, "c@x.com")
    db.add(DirectMessage(sender_id=a.id, recipient_id=c.id, message="yo")); db.commit()
    assert M.mark_thread_read(a.id, a, db)["marked"] == 0         # can't mark your own as seen
    assert M.mark_thread_read(a.id, c, db)["marked"] == 1
    assert M.get_direct_messages(a, db)[0]["status"] == "seen"
