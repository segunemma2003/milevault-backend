"""
Deal documents: the contract (generated from the deal's terms, signed by both parties) and the
payment receipt (branded with the buyer's logo, three templates). Both are rendered as printable
HTML pages — "Download PDF" uses the browser's print-to-PDF, so the server needs no PDF engine.
"""
from __future__ import annotations

import hashlib
import html
import json
import secrets
from datetime import datetime
from typing import Optional

from sqlalchemy.orm import Session

from app.config import settings
from app.models.transaction import DealContract, IssuedDocument, Milestone, Transaction
from app.models.user import User
from app.models.wallet import WalletTransaction

RECEIPT_TEMPLATES = ("classic", "modern", "minimal")
SIGNABLE_EXCLUDED = ("cancelled", "declined", "expired", "refunded")


class DocumentError(Exception):
    def __init__(self, status_code: int, error: str, message: str):
        super().__init__(message)
        self.status_code, self.error, self.message = status_code, error, message


def _e(v) -> str:
    return html.escape("" if v is None else str(v))


def _money(currency: str, amount) -> str:
    try:
        return f"{currency} {float(amount or 0):,.2f}"
    except (TypeError, ValueError):
        return f"{currency} {amount}"


def _date(d: Optional[datetime]) -> str:
    return d.strftime("%d %b %Y") if d else "—"


def _datetime(d: Optional[datetime]) -> str:
    return d.strftime("%d %b %Y, %H:%M UTC") if d else "—"


def _name(u: Optional[User]) -> str:
    return f"{u.first_name} {u.last_name}".strip() if u else "—"


def _milestones(db: Session, tx: Transaction) -> list[Milestone]:
    return db.query(Milestone).filter(Milestone.transaction_id == tx.id).order_by(
        Milestone.created_at.asc(), Milestone.id.asc()).all()


# ─── Contract ────────────────────────────────────────────────────────────────

def build_terms(db: Session, tx: Transaction) -> dict:
    """Everything both parties agree to. Changing any of it creates a new contract version."""
    from app.services.fees import platform_settings
    from app.services.platform_timeline import get_auto_release_days, get_funding_deadline_days, get_funding_grace_days

    s = platform_settings(db)
    agent = None
    req = getattr(tx, "agent_request", None)
    if req is not None and req.agent is not None and str(getattr(req.status, "value", req.status)) not in ("cancelled", "declined"):
        agent = {"name": _name(req.agent.user), "fee": float(req.fee_charged or 0),
                 "currency": (req.fee_currency or tx.currency or "USD").upper()}
    return {
        "deal_id": tx.id,
        "title": tx.title,
        "description": tx.description or "",
        "currency": tx.currency,
        "amount": round(float(tx.amount or 0), 2),
        "buyer": {"id": tx.buyer_id, "name": _name(tx.buyer), "email": tx.buyer.email if tx.buyer else None},
        "seller": {"id": tx.seller_id, "name": _name(tx.seller), "email": tx.seller.email if tx.seller else None},
        "agent": agent,
        "expected_completion_date": tx.expected_completion_date.date().isoformat() if tx.expected_completion_date else None,
        "milestones": [
            {
                "title": m.title,
                "description": m.description or "",
                "expectations": m.expectations or "",
                "amount": round(float(m.amount or 0), 2),
                "buyer_fee": round(float(m.buyer_fee or 0), 2),
                "seller_fee": round(float(m.seller_fee or 0), 2),
                "due_date": m.due_date.date().isoformat() if m.due_date else None,
            }
            for m in _milestones(db, tx)
        ],
        "fee_paid_by": tx.service_fee_payment or "buyer",
        # Only on deals that recorded what they are for, so contracts made before keep the same terms hash.
        **({"kind": tx.deal_kind} if getattr(tx, "deal_kind", None) else {}),
        **({"items": tx.items} if getattr(tx, "items", None) else {}),
        # Only on split deals, so contracts already signed on buyer/seller deals keep the same terms hash.
        **({"fee_buyer_share": round(float(tx.buyer_fee_ratio or 0), 2)} if tx.service_fee_payment == "split" else {}),
        "review_days": get_auto_release_days(db),
        "funding_deadline_days": get_funding_deadline_days(db),
        "funding_grace_days": get_funding_grace_days(db),
        "dispute_fee": {"fixed": float(s.dispute_fee_fixed or 0), "percent": float(s.dispute_fee_percent or 0)},
    }


# Platform-wide rules quoted in the contract. They're fixed when a version is created, so an admin
# changing a setting later doesn't silently reset every deal's signatures.
PLATFORM_KEYS = ("review_days", "funding_deadline_days", "funding_grace_days", "dispute_fee")


def terms_hash(terms: dict) -> str:
    deal_terms = {k: v for k, v in terms.items() if k not in PLATFORM_KEYS}
    return hashlib.sha256(json.dumps(deal_terms, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _require_party(tx: Transaction, user: User) -> str:
    if user.id == tx.buyer_id:
        return "buyer"
    if user.id == tx.seller_id:
        return "seller"
    raise DocumentError(403, "ACCESS_DENIED", "Only the buyer or the seller of this deal can do this.")


def current_contract(db: Session, tx: Transaction) -> Optional[DealContract]:
    """The contract for the deal's CURRENT terms — a new version is made if the terms changed."""
    if not tx.buyer_id or not tx.seller_id:
        return None
    latest = (db.query(DealContract).filter(DealContract.transaction_id == tx.id)
              .order_by(DealContract.version.desc()).first())
    if latest and (tx.status == "completed" or tx.status in SIGNABLE_EXCLUDED):
        return latest  # a finished deal keeps the contract it had
    terms = build_terms(db, tx)
    h = terms_hash(terms)
    if latest and latest.terms_hash == h:
        return latest
    if latest:
        latest.status = "superseded"
    c = DealContract(transaction_id=tx.id, version=(latest.version + 1) if latest else 1,
                     terms=terms, terms_hash=h, status="awaiting_signatures")
    db.add(c)
    tx.contract_signed = False
    db.flush()
    return c


def sign(db: Session, tx: Transaction, user: User, full_name: str, ip: Optional[str]) -> DealContract:
    side = _require_party(tx, user)
    if tx.status in SIGNABLE_EXCLUDED:
        raise DocumentError(409, "DEAL_CLOSED", f"This deal is {tx.status}; its contract can't be signed.")
    c = current_contract(db, tx)
    if c is None:
        raise DocumentError(409, "PARTY_MISSING", "Both parties must be on the deal before the contract can be signed.")
    typed = " ".join((full_name or "").split())
    expected = " ".join(_name(user).split())
    if typed.lower() != expected.lower():
        raise DocumentError(422, "NAME_MISMATCH", f"Type your full name exactly as on your account ({expected}) to sign.")
    if getattr(c, f"{side}_signed_at"):
        raise DocumentError(409, "ALREADY_SIGNED", "You have already signed this version of the contract.")
    setattr(c, f"{side}_signed_name", typed)
    setattr(c, f"{side}_signed_at", datetime.utcnow())
    setattr(c, f"{side}_signed_ip", (ip or "")[:64] or None)
    if c.buyer_signed_at and c.seller_signed_at:
        c.status = "signed"
        tx.contract_signed = True
    db.flush()
    return c


def contract_to_dict(c: Optional[DealContract], viewer: Optional[User] = None) -> Optional[dict]:
    if not c:
        return None
    return {
        "id": c.id, "version": c.version, "status": c.status, "terms_hash": c.terms_hash,
        "terms": c.terms,
        "buyer_signed_at": c.buyer_signed_at.isoformat() if c.buyer_signed_at else None,
        "buyer_signed_name": c.buyer_signed_name,
        "seller_signed_at": c.seller_signed_at.isoformat() if c.seller_signed_at else None,
        "seller_signed_name": c.seller_signed_name,
        "created_at": c.created_at.isoformat() if c.created_at else None,
    }


_PAGE_CSS = """
*{box-sizing:border-box} body{margin:0;background:#f3f4f6;color:#111827;font:15px/1.6 -apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif}
.sheet{max-width:820px;margin:24px auto;background:#fff;padding:48px 56px;box-shadow:0 1px 4px rgba(0,0,0,.08)}
h1{font-size:24px;margin:0 0 4px} h2{font-size:16px;margin:28px 0 8px;text-transform:uppercase;letter-spacing:.04em;color:#374151}
table{width:100%;border-collapse:collapse;margin:8px 0} th,td{text-align:left;padding:8px 10px;border-bottom:1px solid #e5e7eb;vertical-align:top}
th{font-size:12px;text-transform:uppercase;color:#6b7280;letter-spacing:.04em} .num{text-align:right;white-space:nowrap}
.muted{color:#6b7280;font-size:13px} .toolbar{max-width:820px;margin:16px auto 0;display:flex;gap:8px;justify-content:flex-end;padding:0 16px}
.toolbar button{font:inherit;padding:8px 16px;border-radius:6px;border:1px solid #d1d5db;background:#fff;cursor:pointer}
.toolbar button.primary{background:#111827;color:#fff;border-color:#111827}
.sig{display:flex;gap:24px;flex-wrap:wrap;margin-top:12px} .sig>div{flex:1;min-width:220px;border:1px solid #e5e7eb;border-radius:8px;padding:12px 16px}
.sig .name{font-family:"Brush Script MT",cursive;font-size:26px;min-height:36px}
.badge{display:inline-block;padding:2px 10px;border-radius:999px;font-size:12px;font-weight:600}
.ok{background:#dcfce7;color:#166534} .wait{background:#fef3c7;color:#92400e} .old{background:#e5e7eb;color:#374151}
ol li{margin-bottom:6px}
.verify{display:flex;gap:16px;align-items:center;margin-top:28px;padding:14px 16px;border:1px dashed #9ca3af;border-radius:8px;font-size:13px} .verify svg{width:96px;height:96px;flex-shrink:0} .code{font-family:ui-monospace,Menlo,monospace;font-weight:700;letter-spacing:.04em}
.notice{background:#fef3c7;color:#92400e;padding:10px 14px;border-radius:8px;margin:12px 0;font-size:14px}
@media (max-width:640px){.sheet{margin:0;padding:24px 16px;box-shadow:none}}
@media print{body{background:#fff}.toolbar{display:none}.sheet{margin:0;box-shadow:none;padding:0}}
"""

_TOOLBAR = ('<div class="toolbar"><button onclick="window.close()">Close</button>'
            '<button class="primary" onclick="window.print()">Download PDF / Print</button></div>')


def _page(title: str, body: str, extra_css: str = "") -> str:
    return (f"<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width,initial-scale=1'><title>{_e(title)}</title>"
            f"<style>{_PAGE_CSS}{extra_css}</style></head><body>{_TOOLBAR}<div class='sheet'>{body}</div></body></html>")


def _grace_clause(t: dict) -> str:
    g = t.get("funding_grace_days")
    if g is None:   # contracts made before the grace period existed
        return ""
    return f" and, once it passes, given a grace period of {g} day{'s' if g != 1 else ''} with a final notice" if g else ""


_CONTRACT_CSS = """
.contract{font-family:Georgia,'Times New Roman',serif;font-size:15.5px;line-height:1.65;color:#111}
.contract .doc-head{text-align:center;border-bottom:3px double #111;padding-bottom:18px;margin-bottom:22px}
.contract .brand{font:600 12px/1 -apple-system,Segoe UI,Roboto,Arial,sans-serif;letter-spacing:.32em;text-transform:uppercase;color:#6b7280}
.contract h1{font-size:30px;letter-spacing:.14em;text-transform:uppercase;margin:12px 0 6px;font-weight:700}
.contract .ref{font:13px/1.5 -apple-system,Segoe UI,Roboto,Arial,sans-serif;color:#4b5563}
.contract .status{margin-top:10px}
.contract h2{font:700 14px/1.3 -apple-system,Segoe UI,Roboto,Arial,sans-serif;letter-spacing:.08em;text-transform:uppercase;color:#111;
  margin:30px 0 10px;padding-bottom:6px;border-bottom:1px solid #d1d5db}
.contract p{margin:0 0 10px;text-align:justify}
.contract .parties{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin:14px 0}
.contract .party{border:1px solid #d1d5db;border-radius:4px;padding:12px 14px}
.contract .party .role{font:700 11px/1 -apple-system,Segoe UI,Roboto,Arial,sans-serif;letter-spacing:.12em;text-transform:uppercase;color:#6b7280;margin-bottom:6px}
.contract .party .pname{font-size:17px;font-weight:700}
.contract .recitals{list-style:none;padding:0;margin:0}
.contract .recitals li{position:relative;padding-left:30px;margin-bottom:8px}
.contract .recitals li b{position:absolute;left:0}
.contract .clause{margin:0 0 12px}
.contract .clause > .ct{font-weight:700}
.contract .sub{margin:6px 0 6px 34px;position:relative;text-align:justify}
.contract .sub > span.n{position:absolute;left:-34px;font-weight:600}
.contract .defs dt{font-weight:700;display:inline} .contract .defs dd{display:inline;margin:0}
.contract .defs div{margin-bottom:6px}
.contract table{font:14px/1.5 -apple-system,Segoe UI,Roboto,Arial,sans-serif}
.contract table th{background:#f9fafb}
.contract .exec{display:grid;grid-template-columns:1fr 1fr;gap:28px;margin-top:18px}
.contract .exec .line{border-bottom:1px solid #111;min-height:44px;font-family:"Brush Script MT","Segoe Script",cursive;font-size:28px;line-height:44px}
.contract .exec .meta{font:12.5px/1.6 -apple-system,Segoe UI,Roboto,Arial,sans-serif;color:#374151;margin-top:6px}
.contract .fine{font:12px/1.6 -apple-system,Segoe UI,Roboto,Arial,sans-serif;color:#6b7280;margin-top:26px;border-top:1px solid #e5e7eb;padding-top:12px;word-break:break-all}
@media (max-width:640px){.contract .parties,.contract .exec{grid-template-columns:1fr}.contract h1{font-size:23px}}
"""


def render_contract(db: Session, c: DealContract) -> str:
    t = c.terms
    doc = issue_contract(db, c)
    cur = t["currency"]
    status = {"signed": ("Signed by both parties", "ok"), "superseded": ("Superseded by a newer version", "old")}.get(
        c.status, ("Awaiting signatures", "wait"))
    ref_no = f"BDR-EA-{t['deal_id'][:8].upper()}-V{c.version}"
    made_on = _date(c.created_at)
    rows = "".join(
        f"<tr><td>{i}</td><td><strong>{_e(m['title'])}</strong>"
        + (f"<div class='muted'>{_e(m['description'])}</div>" if m["description"] else "")
        + (f"<div class='muted'><em>Acceptance criteria:</em> {_e(m['expectations'])}</div>" if m["expectations"] else "")
        + f"</td><td>{_e(m['due_date'] or '—')}</td><td class='num'>{_money(cur, m['amount'])}</td></tr>"
        for i, m in enumerate(t["milestones"], 1))
    split = (f"both Parties, the Buyer paying {t['fee_buyer_share']:g}% and the Seller {100 - t['fee_buyer_share']:g}%"
             if "fee_buyer_share" in t else "both Parties in the agreed split")
    _per = "each Milestone payment" if (t.get("kind") != "goods" and len(t["milestones"]) > 1) else "the payment"
    payer = {"buyer": f"the Buyer, and is added to {_per}",
             "seller": "the Seller, and is deducted from the money released to the Seller",
             "split": split}.get(t["fee_paid_by"], f"the Buyer, and is added to {_per}")
    df = t.get("dispute_fee") or {}
    dispute_fee = " plus ".join(x for x in (
        _money("USD", df["fixed"]) if df.get("fixed") else "", f"{df['percent']:g}% of the disputed amount" if df.get("percent") else "") if x) or "no fee"
    agent = t.get("agent")

    def clause(title: str, subs: list) -> tuple:
        return (title, subs)   # numbered when the clauses are put together, in reading order

    def number(cls: list) -> str:
        out = []
        for k, (title, subs) in enumerate([c for c in cls if c], 1):
            items = "".join(f"<div class='sub'><span class='n'>{k}.{j}</span>{x}</div>" for j, x in enumerate(subs, 1))
            out.append(f"<div class='clause'><div class='ct'>{k}. {title}</div>{items}</div>")
        return "".join(out)

    def party(side: str, role: str) -> str:
        return (f"<div class='party'><div class='role'>{role}</div>"
                f"<div class='pname'>{_e(t[side]['name'])}</div><div class='muted'>{_e(t[side]['email'] or '')}</div></div>")

    def execute(side: str, role: str) -> str:
        at = getattr(c, f"{side}_signed_at")
        name = getattr(c, f"{side}_signed_name")
        return (f"<div><div class='role muted' style='font:700 11px/1 sans-serif;letter-spacing:.12em;text-transform:uppercase'>"
                f"Signed for and on behalf of the {role}</div>"
                f"<div class='line'>{_e(name) if at else ''}</div>"
                f"<div class='meta'>Name: {_e(t[side]['name'])}<br>"
                f"Date: {(_datetime(at)) if at else '<em>Not signed yet</em>'}<br>Method: electronic signature (typed name)</div></div>")

    # Tailor the agreement to what the deal is for: goods (items), a one-payment project, or a staged project.
    goods = t.get("kind") == "goods"
    staged = not goods and len(t["milestones"]) > 1
    items = t.get("items") or []
    unit = "the Goods" if goods else ("each Milestone" if staged else "the Work")
    agreement_name = "Escrow Agreement — Sale of Goods" if goods else (
        "Escrow Agreement — Project (Milestones)" if staged else "Escrow Agreement — Project")

    if goods:
        payment = [
            "The Buyer shall pay the Total Price into escrow with Bondrova. Bondrova holds the money on behalf of the "
            "Parties and shall not release it except as provided in this Agreement.",
            "The Seller is not required to hand over or ship the Goods until the Total Price has been paid into escrow in full.",
        ]
        delivery = clause("Delivery and Inspection of the Goods", [
            "The Seller shall deliver the Goods in the quantity, description and condition stated in the Schedule, and "
            "submit proof of delivery through Bondrova (for example a video of the Goods and their condition, photos, "
            "serial or IMEI numbers, or a courier record).",
            "The Buyer shall inspect the Goods on receipt and, within the Review period, either accept them or raise a "
            "dispute if they are missing, damaged, not as described or not in the stated condition.",
            "The money is released to the Seller when (a) the Buyer accepts the Goods; (b) the Seller enters the "
            f"Buyer's one-time handover code at an in-person handover; or (c) {t['review_days']} days after delivery "
            "if the Buyer has neither accepted the Goods nor raised a dispute.",
        ])
        title_risk = clause("Ownership and Risk", [
            "The Goods remain at the Seller's risk until they are delivered to the Buyer or handed over in person.",
            "Ownership of the Goods passes to the Buyer when the money for them is released to the Seller.",
            "Goods returned to the Seller under a dispute decision must be returned in the condition in which they "
            "were received.",
        ])
        changes = clause("Changes to this Agreement", [
            "Any change to the Goods, quantities, prices or other terms of the Deal produces a new version of this "
            "Agreement, which takes effect only when both Parties have signed it. Earlier versions are superseded.",
        ])
    else:
        payment = [
            ("The Buyer shall pay the price of each Milestone into escrow with Bondrova before work on it begins. "
             if staged else "The Buyer shall pay the Total Price into escrow with Bondrova before work begins. ")
            + "Bondrova holds the money on behalf of the Parties and shall not release it except as provided in this Agreement.",
            f"The Seller is not required to begin {unit} until it has been paid into escrow in full.",
        ]
        delivery = clause("Delivery, Review and Release", [
            f"The Seller shall deliver {unit} and submit proof of delivery (such as files, links, photos, video or "
            "notes) through Bondrova.",
            f"The Buyer shall review {unit} against the description and acceptance criteria in the Schedule and, within "
            "the Review period, either approve it, request changes or raise a dispute.",
            f"The money held for {unit} is released to the Seller when (a) the Buyer approves it; (b) the Seller enters "
            f"the Buyer's one-time handover code; or (c) {t['review_days']} days after delivery if the Buyer has neither "
            "approved it, requested changes nor raised a dispute.",
        ])
        title_risk = None
        changes = clause("Changes to this Agreement", [
            f"The Buyer may request revisions to delivered work in line with its acceptance criteria.",
            "Any change to the terms of the Deal produces a new version of this Agreement, which takes effect only when "
            "both Parties have signed it. Earlier versions are superseded.",
        ])
    payment.append(
        f"If {'no Milestone has' if staged else 'the Total Price has not'} been paid in full within "
        f"{t['funding_deadline_days']} days of this Agreement being accepted, both Parties will be reminded before the "
        f"deadline{_grace_clause(t)}. If it is still not paid in full by then, the Deal is cancelled; any part-payment "
        "is returned to the Buyer, and if nothing was paid the Deal simply ends.")

    clauses = number([
        clause("Escrow and Payment", payment),
        clause("Fees", [
            f"Bondrova's escrow fee is payable by {payer}, as shown when the Deal was created.",
            (f"A dispute fee of {dispute_fee} is payable by the Party who raises a dispute and is not refundable."
             if dispute_fee != "no fee" else "No fee is charged for raising a dispute."),
        ]),
        delivery,
        title_risk,
        changes,
        clause("Disputes", [
            f"Either Party may raise a dispute about {unit} before the money for it is released, with supporting evidence.",
            "Bondrova will review the evidence from both Parties and decide how the money held in escrow is paid out. "
            "That decision is final as to the escrowed money for this Deal.",
        ]),
        clause("Withdrawal and Cancellation", [
            "Before any money is paid into escrow, either Party may withdraw from the Deal by notice through Bondrova.",
            "Once money is in escrow, the Deal may be cancelled only with the agreement of both Parties. On cancellation, "
            "money still in escrow is returned to the Buyer, save for any part the Buyer agrees to pay the Seller (to "
            "which Bondrova's usual fee applies)." + (" Milestones already released remain the property of the Seller." if staged else ""),
        ]),
        *([clause("Verification Agent", [
            f"{_e(agent['name'])} is appointed as verification agent for a fee of {_money(agent['currency'], agent['fee'])}, "
            "paid by the Buyer and held by Bondrova.",
            "The fee is paid to the agent once their verification report is complete; otherwise it is returned to the Buyer.",
        ])] if agent else []),
        clause("Role of Bondrova", [
            "Bondrova acts only as escrow holder and is not a party to the "
            + ("sale of the Goods" if goods else "contract for the Work")
            + " between the Buyer and the Seller. Bondrova does not guarantee the quality, safety or legality of the "
            + ("Goods." if goods else "Work."),
            "Bondrova's Terms of Service, available at bondrova.com/terms, apply to both Parties and to this Agreement.",
        ]),
        clause("Electronic Signature and Records", [
            "Each Party signs this Agreement electronically by typing their full name. The signature, the time and the "
            "network address it was made from are recorded and bound to these exact terms by the reference below.",
            "This Agreement may be verified at any time using the verification code at the end of this document.",
        ]),
    ])

    if goods:
        cond = {"new": "New", "used": "Used", "refurbished": "Refurbished"}
        item_rows = "".join(
            f"<tr><td>{k}</td><td><strong>{_e(it['name'])}</strong>"
            + (f"<div class='muted'>{_e(it['description'])}</div>" if it.get("description") else "")
            + f"</td><td>{_e(cond.get(it.get('condition') or '', '—'))}</td><td class='num'>{int(it['quantity'])}</td>"
            f"<td class='num'>{_money(cur, it['unit_price'])}</td><td class='num'>{_money(cur, it['quantity'] * it['unit_price'])}</td></tr>"
            for k, it in enumerate(items, 1))
        schedule = (f"<table><tr><th>#</th><th>Item</th><th>Condition</th><th class='num'>Qty</th><th class='num'>Unit price</th>"
                    f"<th class='num'>Amount</th></tr>{item_rows}<tr><td></td><td colspan='4'><strong>Total Price</strong></td>"
                    f"<td class='num'><strong>{_money(cur, t['amount'])}</strong></td></tr></table>")
        recital_a = (f"The Seller has agreed to sell, and the Buyer has agreed to buy, the goods listed in the Schedule "
                     f"(the “<strong>Goods</strong>”) under the deal <strong>{_e(t['title'])}</strong> (the “<strong>Deal</strong>”).")
        recital_b = "The Parties wish the Total Price to be held in escrow by Bondrova and released when the Buyer has received and accepted the Goods."
        defs = (f"<div><dt>“Goods”</dt> <dd>means the items listed in the Schedule, in the stated quantity and condition.</dd></div>")
        schedule_title = "Schedule — Goods"
    else:
        schedule = (f"<table><tr><th>#</th><th>{'Milestone' if staged else 'Work'}</th><th>Due</th><th class='num'>Price ({_e(cur)})</th></tr>{rows}"
                    f"<tr><td></td><td><strong>Total Price</strong></td><td></td><td class='num'><strong>{_money(cur, t['amount'])}</strong></td></tr></table>")
        recital_a = (f"The Seller has agreed to carry out, and the Buyer has agreed to pay for, the work described in the Schedule "
                     f"(the “<strong>Work</strong>”) under the deal <strong>{_e(t['title'])}</strong> (the “<strong>Deal</strong>”).")
        recital_b = ("The Parties wish the price to be held in escrow by Bondrova and released Milestone by Milestone as the Work is delivered."
                     if staged else "The Parties wish the price to be held in escrow by Bondrova and released when the Work is delivered and approved.")
        defs = ("<div><dt>“Milestone”</dt> <dd>means each stage of the Work listed in the Schedule, with its own price and acceptance criteria.</dd></div>"
                if staged else "<div><dt>“Work”</dt> <dd>means the work or service described in the Schedule.</dd></div>")
        schedule_title = "Schedule — Work and Milestones" if staged else "Schedule — Work"

    body = f"""
<div class="contract">
<div class="doc-head">
  <div class="brand">Bondrova · Escrow Services</div>
  <h1>Escrow Agreement</h1>
  <div class="ref" style="font-weight:600;margin-bottom:4px">{_e(agreement_name.split(' — ')[1])}</div>
  <div class="ref">Agreement No. <strong>{_e(ref_no)}</strong> &nbsp;·&nbsp; Version {c.version} &nbsp;·&nbsp; Dated {made_on}</div>
  <div class="status"><span class="badge {status[1]}">{status[0]}</span></div>
</div>

<p>This Escrow Agreement (the “<strong>Agreement</strong>”) is made on <strong>{made_on}</strong> between:</p>
<div class="parties">{party('buyer', 'Buyer')}{party('seller', 'Seller')}</div>
<p>(each a “<strong>Party</strong>” and together the “<strong>Parties</strong>”), with Bondrova acting as escrow holder.</p>

<h2>Background</h2>
<ol class="recitals">
<li><b>(A)</b> {recital_a}</li>
<li><b>(B)</b> {recital_b}</li>
<li><b>(C)</b> The Parties therefore agree as follows.</li>
</ol>

<h2>Definitions</h2>
<div class="defs">
{defs}
<div><dt>“Escrow”</dt> <dd>means money paid by the Buyer and held by Bondrova until it is released or returned under this Agreement.</dd></div>
<div><dt>“Review period”</dt> <dd>means {t['review_days']} days from delivery.</dd></div>
<div><dt>“Total Price”</dt> <dd>means {_money(cur, t['amount'])}.</dd></div>
</div>

<h2>Terms</h2>
{clauses}

<h2>{schedule_title}</h2>
{f"<p>{_e(t['description'])}</p>" if t['description'] else ''}
{f"<p class='muted'>Expected completion: {_e(t['expected_completion_date'])}</p>" if t.get('expected_completion_date') else ''}
{schedule}

<h2>Execution</h2>
<p>By signing below, each Party confirms that they have read and agree to this Agreement.</p>
<div class="exec">{execute('buyer', 'Buyer')}{execute('seller', 'Seller')}</div>

<div class="fine">Agreement reference (SHA-256 of the agreed terms): {_e(c.terms_hash)}<br>
Generated by Bondrova on {_datetime(c.created_at)}. Any change to the terms creates a new version that must be signed again.</div>
{verify_block(doc)}
</div>
"""
    return _page(f"Escrow Agreement {ref_no} — {t['title']}", body, _CONTRACT_CSS)


# ─── Verification (public codes + QR) ────────────────────────────────────────

_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"   # no 0/O/1/I/L — easy to read out loud


def _short(u: Optional[User]) -> str:
    """Public form of a name: first name + last initial."""
    if not u:
        return "—"
    last = (u.last_name or "").strip()
    return f"{(u.first_name or '').strip()} {last[:1] + '.' if last else ''}".strip()


def _hash(snapshot: dict) -> str:
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def normalize_code(code: str) -> str:
    return "".join(ch for ch in (code or "").upper() if ch.isalnum() or ch == "-").strip("-")


def verify_url(code: str) -> str:
    return f"{settings.FRONTEND_URL.rstrip('/')}/verify/{code}"


def _issue(db: Session, tx: Transaction, kind: str, snapshot: dict) -> IssuedDocument:
    """The code for exactly these figures — reused if already issued, otherwise a new one."""
    h = _hash(snapshot)
    doc = (db.query(IssuedDocument)
           .filter(IssuedDocument.transaction_id == tx.id, IssuedDocument.kind == kind, IssuedDocument.content_hash == h)
           .order_by(IssuedDocument.issued_at.asc()).first())
    if doc:
        return doc
    year = datetime.utcnow().year
    for _ in range(8):
        code = f"BDR-{year}-" + "".join(secrets.choice(_CODE_ALPHABET) for _ in range(8))
        if not db.query(IssuedDocument.id).filter(IssuedDocument.code == code).first():
            break
    doc = IssuedDocument(code=code, kind=kind, transaction_id=tx.id, snapshot=snapshot, content_hash=h)
    db.add(doc)
    db.flush()
    return doc


def qr_svg(url: str) -> str:
    try:
        import qrcode
        import qrcode.image.svg
        img = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, border=1)
        out = img.to_string()
        return out.decode() if isinstance(out, bytes) else out
    except Exception:  # noqa: BLE001 — the code and link below still let anyone verify
        return ""


def verify_block(doc: IssuedDocument, with_qr: bool = True) -> str:
    url = verify_url(doc.code)
    qr = qr_svg(url) if with_qr else ""
    return (f"<div class='verify'>{qr}<div><strong>Verify this document</strong><br>"
            f"Code <span class='code'>{_e(doc.code)}</span> · issued {_datetime(doc.issued_at)}<br>"
            f"Scan the code or visit <a href='{_e(url)}'>{_e(url)}</a><br>"
            f"<span class='muted'>Bondrova keeps a copy of the figures on this document. If what you see here doesn't match "
            f"the verification page, the document has been altered.</span></div></div>")


def contract_snapshot(c: DealContract) -> dict:
    t = c.terms
    return {
        "deal_id": t["deal_id"], "title": t["title"], "currency": t["currency"], "amount": t["amount"],
        "version": c.version, "terms_hash": c.terms_hash, "status": c.status,
        "buyer": _short_name(t["buyer"]["name"]), "seller": _short_name(t["seller"]["name"]),
        "buyer_signed_at": c.buyer_signed_at.isoformat() if c.buyer_signed_at else None,
        "seller_signed_at": c.seller_signed_at.isoformat() if c.seller_signed_at else None,
        "milestones": [{"title": m["title"], "amount": m["amount"]} for m in t["milestones"]],
    }


def _short_name(full: str) -> str:
    parts = (full or "").split()
    return f"{parts[0]} {parts[-1][:1]}." if len(parts) > 1 else (parts[0] if parts else "—")


def issue_contract(db: Session, c: DealContract) -> IssuedDocument:
    tx = db.get(Transaction, c.transaction_id)
    return _issue(db, tx, "contract", contract_snapshot(c))


# ─── Receipt ─────────────────────────────────────────────────────────────────

_TEMPLATE_CSS = {
    "classic": ".rc-head{border-bottom:3px double #111827;padding-bottom:16px} .sheet{font-family:Georgia,'Times New Roman',serif}",
    "modern": (".rc-head{background:#0f766e;color:#fff;margin:-48px -56px 24px;padding:32px 56px} .rc-head .muted{color:#ccfbf1}"
               " th{color:#0f766e} .total td{background:#f0fdfa}"
               " @media (max-width:640px){.rc-head{margin:-24px -16px 16px;padding:24px 16px}}"),
    "minimal": ".rc-head{padding-bottom:8px} th,td{border-bottom:none;padding:6px 0} h2{color:#9ca3af;font-weight:500}",
}

_KIND = {"escrow_lock": "Paid into escrow", "escrow_release": "Released to seller",
         "escrow_refund": "Refunded to buyer", "refund": "Dispute refund"}


def receipt_rows(db: Session, tx: Transaction) -> list[WalletTransaction]:
    return (db.query(WalletTransaction)
            .filter(WalletTransaction.transaction_id == tx.id, WalletTransaction.type.in_(tuple(_KIND)),
                    WalletTransaction.status == "completed")
            .order_by(WalletTransaction.created_at.asc()).all())


def receipt_summary(db: Session, tx: Transaction) -> dict:
    """
    Where the buyer's money is, from Bondrova's records:
        paid into escrow = released to seller + Bondrova fees + refunded + still held
    "Still held" comes from the milestones themselves (funded but not released), so fees taken on
    release are never shown as money still in escrow.
    """
    from app.models.currency import Refund

    ms = _milestones(db, tx)
    rows = receipt_rows(db, tx)
    paid = sum(float(r.amount or 0) for r in rows if r.type == "escrow_lock")
    released = sum(float(r.amount or 0) for r in rows if r.type == "escrow_release")
    cancel_refunds = sum(float(r.amount or 0) for r in rows if r.type == "escrow_refund")
    dispute_refunds = sum(float(r.amount or 0) for r in db.query(Refund).filter(
        Refund.transaction_id == tx.id, Refund.status == "completed").all())
    fees = 0.0
    unreleased = 0.0
    for m in ms:
        funded = float(m.funded_amount or 0)
        if m.status == "completed":
            fees += min(float(m.buyer_fee or 0) + float(m.seller_fee or 0), funded or float(m.amount or 0))
        else:
            unreleased += funded
    # Bondrova's fee on any part of the escrow paid to the seller when the deal was cancelled by agreement
    from app.models.transaction import CancellationRequest
    fees += sum(float(r.settlement_fee or 0) for r in db.query(CancellationRequest).filter(
        CancellationRequest.transaction_id == tx.id, CancellationRequest.status == "accepted").all())
    held = max(0.0, unreleased - dispute_refunds)
    r2 = lambda v: round(v + 0.0, 2)  # noqa: E731
    return {
        "deal_id": tx.id, "title": tx.title, "status": tx.status, "currency": tx.currency,
        "deal_total": r2(float(tx.amount or 0)),
        "paid_into_escrow": r2(paid), "released_to_seller": r2(released), "bondrova_fees": r2(fees),
        "refunded_to_buyer": r2(cancel_refunds + dispute_refunds), "held_in_escrow": r2(held),
        "buyer": _short(tx.buyer), "seller": _short(tx.seller),
        "milestones": [{"title": m.title, "status": m.status, "amount": r2(float(m.amount or 0)),
                        "released": m.status == "completed"} for m in ms],
    }


def issue_receipt(db: Session, tx: Transaction) -> tuple[IssuedDocument, dict]:
    summary = receipt_summary(db, tx)
    return _issue(db, tx, "receipt", summary), summary


def display_currency_for(db: Session, user: Optional[User]) -> Optional[str]:
    """The currency this user chose to see amounts in (Settings → currency)."""
    if user is None:
        return None
    from app.models.user import UserSettings
    s = db.query(UserSettings).filter(UserSettings.user_id == user.id).first()
    if s is None or not s.default_currency:
        return None
    return s.default_currency.upper()


def _rate(db: Session, from_cur: str, to_cur: str) -> Optional[float]:
    from_cur, to_cur = from_cur.upper(), to_cur.upper()
    if from_cur == to_cur:
        return 1.0
    try:
        from app.routers.transactions import _mid_rate
        r = float(_mid_rate(db, from_cur, to_cur))
        return r if r > 0 else None
    except Exception:  # noqa: BLE001 — no rate: fall back to the deal's own currency
        return None


def render_receipt(db: Session, tx: Transaction, template: Optional[str], display_currency: Optional[str] = None) -> str:
    body, css, title = _receipt_parts(db, tx, template, display_currency=display_currency)
    return _page(title, body, css)


def receipt_email_html(db: Session, tx: Transaction, template: Optional[str], display_currency: Optional[str] = None) -> str:
    """Same receipt for an email body (no toolbar; styles travel with it; no QR — mail apps drop SVG)."""
    body, css, _ = _receipt_parts(db, tx, template, email=True, display_currency=display_currency)
    return f"<style>{_PAGE_CSS}{css}</style><div class='sheet'>{body}</div>"


def _receipt_parts(db: Session, tx: Transaction, template: Optional[str], email: bool = False,
                   display_currency: Optional[str] = None) -> tuple[str, str, str]:
    buyer = tx.buyer
    template = template if template in RECEIPT_TEMPLATES else (getattr(buyer, "receipt_template", None) or "classic")
    if template not in RECEIPT_TEMPLATES:
        template = "classic"
    doc, sm = issue_receipt(db, tx)
    cur = tx.currency
    # Amounts are shown in the reader's chosen currency, with the deal's own figure (the one the
    # verification page shows) beside it. No rate available → the deal's currency only.
    disp = (display_currency or cur).upper()
    rate = _rate(db, cur, disp)
    if rate is None:
        disp, rate = cur.upper(), 1.0

    def money(amount, from_cur: Optional[str] = None) -> str:
        fc = (from_cur or cur).upper()
        if disp == fc:
            return _money(fc, amount)
        r = rate if fc == cur.upper() else _rate(db, fc, disp)
        if r is None:
            return _money(fc, amount)
        return f"{_money(disp, float(amount or 0) * r)}<div class='muted'>{_money(fc, amount)}</div>"

    rate_note = (f"<p class='muted'>Amounts are shown in {_e(disp)} at today's Bondrova rate "
                 f"(1 {_e(cur)} = {rate:,.2f} {_e(disp)}). The deal is priced and settled in {_e(cur)}; "
                 f"the {_e(cur)} figure under each amount is the official one.</p>") if disp != cur.upper() else ""
    lines = "".join(
        f"<tr><td>{_datetime(r.created_at)}</td><td>{_KIND[r.type]}</td><td>{_e(r.description or '')}</td>"
        f"<td class='num'>{money(r.amount, r.currency)}</td></tr>" for r in receipt_rows(db, tx))
    if not lines:
        lines = "<tr><td colspan='4' class='muted'>No payments on this deal yet.</td></tr>"
    logo = getattr(buyer, "business_logo_url", None)
    issuer = getattr(buyer, "business_name", None) or _name(buyer)
    logo_html = (f"<img src='{_e(logo)}' alt='' style='max-height:64px;max-width:200px;object-fit:contain'>" if logo else
                 f"<div style='font-size:20px;font-weight:700'>{_e(issuer)}</div>")
    ms_rows = "".join(
        f"<tr><td>{_e(m['title'])}</td><td>{'Released' if m['released'] else _e((m['status'] or '').replace('_', ' ').capitalize())}</td>"
        f"<td class='num'>{money(m['amount'])}</td></tr>" for m in sm["milestones"])
    held = sm["held_in_escrow"]
    if held > 0:
        notice = (f"<div class='notice'>{money(held)} is still held in Bondrova escrow. It has <strong>not</strong> been "
                  f"paid to the seller yet — it is released only when the buyer approves the work.</div>")
    elif sm["paid_into_escrow"] == 0:
        notice = "<div class='notice'>Nothing has been paid into escrow for this deal yet.</div>"
    else:
        notice = ""
    title = "Payment receipt" if sm["released_to_seller"] > 0 or sm["refunded_to_buyer"] > 0 else "Escrow statement"
    body = f"""
<div class="rc-head" style="display:flex;justify-content:space-between;gap:16px;flex-wrap:wrap;align-items:center">
  <div>{logo_html}<div class="muted">{_e(issuer)}{(' · ' + _e(buyer.email)) if buyer and buyer.email else ''}</div></div>
  <div style="text-align:right"><h1>{title}</h1><div class="muted">No. {_e(doc.code)} · {_date(doc.issued_at)}</div></div>
</div>
{notice}
<h2>Deal</h2>
<table><tr><th>Deal</th><th>Buyer</th><th>Seller</th><th>Status</th></tr>
<tr><td>{_e(tx.title)}</td><td>{_e(_name(tx.buyer))}</td><td>{_e(_name(tx.seller))}</td><td>{_e((tx.status or '').replace('_', ' ').capitalize())}</td></tr></table>
<h2>Milestones</h2>
<table><tr><th>Milestone</th><th>Status</th><th class="num">Price</th></tr>{ms_rows}
<tr class="total"><td><strong>Deal total</strong></td><td></td><td class="num"><strong>{money(sm['deal_total'])}</strong></td></tr></table>
<h2>Payments</h2>
<table><tr><th>Date</th><th>Type</th><th>Details</th><th class="num">Amount</th></tr>{lines}</table>
<table style="max-width:380px;margin-left:auto">
<tr><td>Paid into escrow</td><td class="num">{money(sm['paid_into_escrow'])}</td></tr>
<tr><td>Released to seller</td><td class="num">{money(sm['released_to_seller'])}</td></tr>
<tr><td>Bondrova fees</td><td class="num">{money(sm['bondrova_fees'])}</td></tr>
<tr><td>Refunded to buyer</td><td class="num">{money(sm['refunded_to_buyer'])}</td></tr>
<tr class="total"><td><strong>Still held in escrow</strong></td><td class="num"><strong>{money(held)}</strong></td></tr></table>
<p class="muted" style="margin-top:24px">Payments are held and released by Bondrova escrow. Amounts paid into escrow include the buyer's share of the escrow fee; amounts released to the seller are after the escrow fee.</p>
{rate_note}
{verify_block(doc, with_qr=not email)}
"""
    return body, _TEMPLATE_CSS[template], f"{title} — {tx.title}"


# ─── Invoice (seller → buyer: what is due into escrow) ─────────────────────────

INVOICE_CLOSED = ("cancelled", "declined", "expired", "refunded")


def invoice_summary(db: Session, tx: Transaction) -> dict:
    """What the buyer still has to pay INTO ESCROW, milestone by milestone (price + buyer's fee share)."""
    from app.services.fees import fund_target
    items = []
    for m in _milestones(db, tx):
        target = round(fund_target(m), 2)
        funded = round(float(m.funded_amount or 0), 2)
        open_ = m.status not in ("completed", "cancelled")
        due = round(max(0.0, target - funded), 2) if open_ else 0.0
        items.append({"title": m.title, "due_date": m.due_date.date().isoformat() if m.due_date else None,
                      "price": round(float(m.amount or 0), 2), "buyer_fee": round(float(m.buyer_fee or 0), 2),
                      "paid": funded if open_ or m.status == "completed" else 0.0, "due": due,
                      "status": "released" if m.status == "completed" else ("paid" if open_ and due == 0 else
                                                                          ("cancelled" if not open_ else "due"))})
    return {
        "deal_id": tx.id, "title": tx.title, "currency": tx.currency, "status": tx.status,
        "seller": _short(tx.seller), "buyer": _short(tx.buyer),
        "deal_total": round(float(tx.amount or 0), 2),
        "total_due": round(sum(i["due"] for i in items), 2),
        "items": items,
    }


def issue_invoice(db: Session, tx: Transaction) -> tuple[IssuedDocument, dict]:
    if not tx.seller_id or not tx.buyer_id:
        raise DocumentError(409, "PARTY_MISSING", "An invoice is available once both parties are on the deal.")
    if tx.status in INVOICE_CLOSED:
        raise DocumentError(409, "DEAL_CLOSED", f"This deal is {tx.status}; there is nothing to invoice.")
    summary = invoice_summary(db, tx)
    return _issue(db, tx, "invoice", summary), summary


def _invoice_parts(db: Session, tx: Transaction, template: Optional[str], email: bool = False,
                   display_currency: Optional[str] = None) -> tuple[str, str, str]:
    seller = tx.seller
    template = template if template in RECEIPT_TEMPLATES else (getattr(seller, "receipt_template", None) or "classic")
    if template not in RECEIPT_TEMPLATES:
        template = "classic"
    doc, sm = issue_invoice(db, tx)
    cur = tx.currency
    disp = (display_currency or cur).upper()
    rate = _rate(db, cur, disp)
    if rate is None:
        disp, rate = cur.upper(), 1.0

    def money(amount) -> str:
        if disp == cur.upper():
            return _money(cur, amount)
        return f"{_money(disp, float(amount or 0) * rate)}<div class='muted'>{_money(cur, amount)}</div>"

    logo = getattr(seller, "business_logo_url", None)
    issuer = getattr(seller, "business_name", None) or _name(seller)
    logo_html = (f"<img src='{_e(logo)}' alt='' style='max-height:64px;max-width:200px;object-fit:contain'>" if logo else
                 f"<div style='font-size:20px;font-weight:700'>{_e(issuer)}</div>")
    label = {"due": "Due", "paid": "Paid into escrow", "released": "Paid (released)", "cancelled": "Cancelled"}
    rows = "".join(
        f"<tr><td><strong>{_e(i['title'])}</strong>" + (f"<div class='muted'>Due {_e(i['due_date'])}</div>" if i["due_date"] else "")
        + f"</td><td>{label[i['status']]}</td><td class='num'>{money(i['price'])}</td>"
        f"<td class='num'>{money(i['buyer_fee'])}</td><td class='num'>{money(i['due'])}</td></tr>" for i in sm["items"])
    pay_url = f"{settings.FRONTEND_URL.rstrip('/')}/dashboard/transactions/{tx.id}"
    due = sm["total_due"]
    status_html = (f"<div class='notice'>Amount due into escrow: <strong>{money(due)}</strong>. Pay it in the Bondrova app on "
                   f"this deal — <a href='{_e(pay_url)}'>{_e(pay_url)}</a>. Never pay the seller directly: money paid outside "
                   f"Bondrova is not protected by escrow.</div>") if due > 0 else \
                  "<div class='notice' style='background:#dcfce7;color:#166534'>Nothing is due — every open milestone is paid into escrow.</div>"
    rate_note = (f"<p class='muted'>Amounts are shown in {_e(disp)} at today's Bondrova rate (1 {_e(cur)} = {rate:,.2f} {_e(disp)}). "
                 f"The deal is priced in {_e(cur)}; the {_e(cur)} figure is the official one.</p>") if disp != cur.upper() else ""
    body = f"""
<div class="rc-head" style="display:flex;justify-content:space-between;gap:16px;flex-wrap:wrap;align-items:center">
  <div>{logo_html}<div class="muted">{_e(issuer)}{(' · ' + _e(seller.email)) if seller and seller.email else ''}</div></div>
  <div style="text-align:right"><h1>Invoice</h1><div class="muted">No. {_e(doc.code)} · {_date(doc.issued_at)}</div></div>
</div>
{status_html}
<h2>Bill to</h2>
<p>{_e(_name(tx.buyer))}{('<br><span class="muted">' + _e(tx.buyer.email) + '</span>') if tx.buyer and tx.buyer.email else ''}</p>
<h2>{_e(tx.title)}</h2>
<table><tr><th>Milestone</th><th>Status</th><th class="num">Price</th><th class="num">Escrow fee</th><th class="num">Due now</th></tr>{rows}
<tr class="total"><td><strong>Total due into escrow</strong></td><td></td><td class="num">{money(sm['deal_total'])}</td><td></td><td class="num"><strong>{money(due)}</strong></td></tr></table>
<p class="muted" style="margin-top:16px">Payment goes into Bondrova escrow, not to the seller. Each milestone is released to the seller only when the buyer approves the delivery; if the deal is cancelled by agreement, money still in escrow is returned to the buyer. Bondrova is an escrow service, not a payment gateway.</p>
{rate_note}
{verify_block(doc, with_qr=not email)}
"""
    return body, _TEMPLATE_CSS[template], f"Invoice — {tx.title}"


def render_invoice(db: Session, tx: Transaction, template: Optional[str], display_currency: Optional[str] = None) -> str:
    body, css, title = _invoice_parts(db, tx, template, display_currency=display_currency)
    return _page(title, body, css)


def invoice_email_html(db: Session, tx: Transaction, template: Optional[str], display_currency: Optional[str] = None) -> str:
    body, css, _ = _invoice_parts(db, tx, template, email=True, display_currency=display_currency)
    return f"<style>{_PAGE_CSS}{css}</style><div class='sheet'>{body}</div>"


# ─── Public verification ─────────────────────────────────────────────────────

def verify(db: Session, code: str) -> Optional[dict]:
    """What a verification page shows. Only public-safe fields: names as 'First L.', no emails."""
    doc = db.query(IssuedDocument).filter(IssuedDocument.code == normalize_code(code)).first()
    if not doc:
        return None
    tx = db.get(Transaction, doc.transaction_id)
    current, latest_code = False, None
    if tx is not None:
        if doc.kind == "receipt":
            current = _hash(receipt_summary(db, tx)) == doc.content_hash
        elif doc.kind == "invoice":
            current = _hash(invoice_summary(db, tx)) == doc.content_hash
        else:
            latest = (db.query(DealContract).filter(DealContract.transaction_id == tx.id)
                      .order_by(DealContract.version.desc()).first())
            current = bool(latest) and _hash(contract_snapshot(latest)) == doc.content_hash
        if not current:
            newer = (db.query(IssuedDocument).filter(IssuedDocument.transaction_id == doc.transaction_id,
                                                     IssuedDocument.kind == doc.kind,
                                                     IssuedDocument.issued_at > doc.issued_at)
                     .order_by(IssuedDocument.issued_at.desc()).first())
            latest_code = newer.code if newer else None
    return {
        "valid": True, "code": doc.code, "kind": doc.kind,
        "issued_at": doc.issued_at.isoformat() + "Z" if doc.issued_at else None,
        "current": current,
        "status_message": ("These are the current figures for this deal." if current else
                           "This document is genuine, but the deal has changed since it was issued "
                           "(for example, a new payment or release). The figures below are as they were on the issue date."),
        "newer_code": latest_code,
        "deal_status_now": tx.status if tx else None,
        "snapshot": doc.snapshot,
    }


# ─── Automatic emails (deal completed / cancelled with a refund) ─────────────

_EMAIL_KEY = "bondrova_pending_receipts"


def queue_receipt_email(db: Session, tx: Transaction, reason: str) -> None:
    """Render the final receipt now (inside this transaction, so its figures are the final ones) and
    email it to both parties after the commit. A rollback sends nothing."""
    try:
        with db.begin_nested():
            pages = {u.id: receipt_email_html(db, tx, None, display_currency_for(db, u))
                     for u in (tx.buyer, tx.seller) if u is not None}
            code = issue_receipt(db, tx)[0].code
    except Exception:  # noqa: BLE001 — never let a receipt break a payment
        import logging
        logging.getLogger("bondrova.documents").exception("receipt render failed for %s", tx.id)
        return
    pending = db.info.setdefault(_EMAIL_KEY, [])
    for u in (tx.buyer, tx.seller):
        if u is not None and u.email:
            intro = (f"<p>Hi {_e(u.first_name or 'there')},</p><p>{_e(reason)} Your receipt for <strong>{_e(tx.title)}</strong> "
                     f"is below. You can check it any time at <a href='{_e(verify_url(code))}'>{_e(verify_url(code))}</a>.</p>")
            pending.append((u.email, f"Receipt — {tx.title} ({code})", intro + pages[u.id]))


def _register_email_hooks() -> None:
    from sqlalchemy import event

    @event.listens_for(Session, "after_commit")
    def _send(session: Session) -> None:
        items = session.info.pop(_EMAIL_KEY, None)
        if not items:
            return
        from app.routers.auth import _send_email_direct
        from app.services.notification_dispatch import _pool
        for to, subject, body in items:
            _pool.submit(_send_email_direct, to, subject, body)

    @event.listens_for(Session, "after_rollback")
    def _discard(session: Session) -> None:
        session.info.pop(_EMAIL_KEY, None)


_register_email_hooks()
