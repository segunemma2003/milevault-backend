"""
Optional delivery for deals, through Shipbubble (one API for many couriers: same-day bikes, GIG, DHL, …).

Flow:
  1. quote   — either party enters pickup/drop-off and the parcel; we validate both addresses with
               Shipbubble, fetch live courier prices and keep them server-side (prices never come from the client).
  2. choose  — pick a courier and who pays (buyer or seller). If the person choosing pays, they pay now and the
               courier is booked; otherwise the other party is asked to pay, and booking happens when they do.
  3. pay     — courier price + Bondrova's delivery service fee (admin setting, default 2.5%), from the payer's
               wallet (NGN, or the deal currency at Bondrova's rate). Delivery fees are separate from escrow.
  4. track   — Shipbubble webhooks (and a polling fallback) update the status on the deal page.
  5. delivered — when a delivery to the buyer completes, its milestone is marked delivered with the courier's
               proof and the buyer's review period starts (the money is still released only on approval/auto-release).
Directions: to_buyer (seller → buyer) and to_seller (buyer → seller, e.g. returns).
"""
from __future__ import annotations

import hashlib
import hmac
import logging
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional

import httpx
from sqlalchemy.orm import Session

from app.config import settings
from app.models.delivery import Shipment
from app.models.transaction import Milestone, Transaction
from app.models.user import User
from app.models.wallet import WalletBalance, WalletTransaction
from app.services import ledger
from app.services.notification_service import create_notification

logger = logging.getLogger("bondrova.delivery")

PROVIDER_ACCOUNT = "delivery_provider"
OPEN_DEAL_STATUSES = ("funding_in_progress", "partially_funded", "active", "in_progress", "approved",
                      "awaiting_funding", "delivered", "under_review", "disputed", "completed")
ACTIVE = ("booked", "pending", "confirmed", "picked_up", "in_transit")
STATUS_LABEL = {
    "quoted": "Choosing a courier", "awaiting_payment": "Waiting for payment", "booked": "Booked",
    "pending": "Booked — waiting for the courier", "confirmed": "Courier confirmed", "picked_up": "Picked up",
    "in_transit": "On the way", "completed": "Delivered", "cancelled": "Cancelled", "failed": "Booking failed",
}


class DeliveryError(Exception):
    def __init__(self, status_code: int, error: str, message: str):
        super().__init__(message)
        self.status_code, self.error, self.message = status_code, error, message


# ─── Settings ────────────────────────────────────────────────────────────────

def _ps(db: Session):
    from app.models.currency import PlatformSettings
    return db.query(PlatformSettings).filter(PlatformSettings.id == "default").first()


def fee_percent(db: Session) -> float:
    v = getattr(_ps(db), "delivery_fee_percent", None)
    return 2.5 if v is None else max(0.0, min(50.0, float(v)))


def _keys() -> dict:
    """{'live': key, 'test': key} from settings (the legacy single key fills whichever slot its prefix says)."""
    live, test = settings.SHIPBUBBLE_LIVE_KEY.strip(), settings.SHIPBUBBLE_TEST_KEY.strip()
    legacy = settings.SHIPBUBBLE_API_KEY.strip()
    if legacy:
        if legacy.startswith("sb_prod"):
            live = live or legacy
        else:
            test = test or legacy
    return {"live": live, "test": test}


def mode(db: Session) -> str:
    """Which key Admin → Settings selected: 'test' or 'live'. Falls back to whichever key exists."""
    m = (getattr(_ps(db), "delivery_mode", None) or "test").lower()
    k = _keys()
    if m == "live" and not k["live"] and k["test"]:
        return "test"
    if m == "test" and not k["test"] and k["live"]:
        return "live"
    return "live" if m == "live" else "test"


def key_for(livemode_: bool) -> str:
    return _keys()["live" if livemode_ else "test"]


def enabled(db: Session) -> bool:
    v = getattr(_ps(db), "delivery_enabled", None)
    return bool(key_for(mode(db) == "live")) and (True if v is None else bool(v))


def livemode(db: Optional[Session] = None) -> bool:
    return mode(db) == "live" if db is not None else bool(_keys()["live"]) and not _keys()["test"]


# ─── Shipbubble client ───────────────────────────────────────────────────────

class Shipbubble:
    def __init__(self, api_key: Optional[str] = None, base_url: Optional[str] = None):
        self.key = api_key or settings.SHIPBUBBLE_API_KEY
        self.base = (base_url or settings.SHIPBUBBLE_BASE_URL).rstrip("/")

    def _call(self, method: str, path: str, json: Optional[dict] = None) -> dict:
        if not self.key:
            raise DeliveryError(503, "DELIVERY_OFF", "Delivery isn't available right now.")
        try:
            r = httpx.request(method, f"{self.base}{path}", json=json, timeout=30,
                              headers={"Authorization": f"Bearer {self.key}", "Accept": "application/json"})
        except httpx.HTTPError as exc:
            logger.warning("Shipbubble %s %s failed: %s", method, path, exc)
            raise DeliveryError(502, "COURIER_UNREACHABLE", "The delivery service didn't respond. Please try again.")
        try:
            body = r.json()
        except ValueError:
            body = {}
        if r.status_code >= 400 or str(body.get("status", "")).lower() == "failed":
            msg = body.get("message") or "The delivery service rejected the request."
            errs = body.get("errors")
            if isinstance(errs, list) and errs:
                msg = f"{msg} ({'; '.join(str(e) for e in errs[:3])})"
            raise DeliveryError(422 if r.status_code < 500 else 502, "COURIER_ERROR", str(msg))
        return body.get("data") if isinstance(body, dict) and "data" in body else body

    def validate_address(self, a: dict) -> dict:
        return self._call("POST", "/shipping/address/validate",
                          {"name": a["name"], "email": a["email"], "phone": a["phone"], "address": a["address"]})

    def categories(self) -> list:
        return self._call("GET", "/shipping/labels/categories") or []

    def rates(self, payload: dict) -> dict:
        return self._call("POST", "/shipping/fetch_rates", payload)

    def create_label(self, request_token: str, service_code: str, courier_id: str) -> dict:
        return self._call("POST", "/shipping/labels",
                          {"request_token": request_token, "service_code": service_code, "courier_id": str(courier_id)})

    def cancel(self, order_id: str) -> dict:
        return self._call("POST", f"/shipping/labels/cancel/{order_id}")

    def track(self, order_ids: list[str]) -> list:
        data = self._call("GET", f"/shipping/labels/list/{','.join(order_ids[:50])}") or {}
        return data.get("results", []) if isinstance(data, dict) else []


def client(livemode_: Optional[bool] = None, db: Optional[Session] = None) -> Shipbubble:   # patched in tests
    if livemode_ is None:
        livemode_ = mode(db) == "live" if db is not None else False
    return Shipbubble(api_key=key_for(livemode_))


def verify_signature(raw: bytes, signature: Optional[str], key: Optional[str] = None) -> bool:
    """Shipbubble signs each webhook with HMAC-SHA512 of the body, keyed with the API key (x-ship-signature)."""
    import base64
    if not signature:
        return False
    sig = signature.strip()
    for k in ([key] if key else [v for v in _keys().values() if v]):   # live or test webhook
        digest = hmac.new(k.encode(), raw, hashlib.sha512)
        if hmac.compare_digest(sig.lower(), digest.hexdigest()) or \
                hmac.compare_digest(sig, base64.b64encode(digest.digest()).decode()):
            return True
    return False


# ─── Helpers ─────────────────────────────────────────────────────────────────

def _party(tx: Transaction, user: User) -> str:
    if user.id == tx.buyer_id:
        return "buyer"
    if user.id == tx.seller_id:
        return "seller"
    raise DeliveryError(403, "ACCESS_DENIED", "Only the buyer or the seller of this deal can arrange delivery.")


def _other(tx: Transaction, user_id: str) -> Optional[str]:
    return tx.seller_id if user_id == tx.buyer_id else tx.buyer_id


def _notify(db: Session, user_id: Optional[str], title: str, msg: str, tx: Transaction) -> None:
    if user_id:
        create_notification(db, user_id, title, msg, "transaction", related_item_id=tx.id, related_item_type="transaction")


def _clean_addr(a: dict, label: str) -> dict:
    a = {k: str((a or {}).get(k) or "").strip() for k in ("name", "email", "phone", "address")}
    missing = [k for k, v in a.items() if not v]
    if missing:
        raise DeliveryError(422, "ADDRESS_INCOMPLETE", f"The {label} needs a {', '.join(missing)}.")
    if len(a["address"]) < 8:
        raise DeliveryError(422, "ADDRESS_INCOMPLETE", f"Please give the full {label} street address.")
    return a


def _speed(c: dict) -> str:
    """same_day | next_day | standard — from the courier's own ETA text."""
    import re
    eta = f"{c.get('delivery_eta') or ''} {c.get('delivery_eta_time') or ''}".lower()
    if c.get("on_demand") or "same day" in eta or "same-day" in eta or "today" in eta or re.search(r"\bhours?\b", eta):
        return "same_day"
    if "next day" in eta or "next-day" in eta or "tomorrow" in eta or "24 hour" in eta or re.search(r"\b(within )?1 (working |business )?day\b", eta):
        return "next_day"
    return "standard"


def _is_same_day(c: dict) -> bool:
    return _speed(c) == "same_day"


def _option(c: dict, pct: float) -> dict:
    cost = round(float(c.get("total") or c.get("rate_card_amount") or 0), 2)
    fee = round(cost * pct / 100, 2)
    return {
        "courier_id": str(c.get("courier_id")), "service_code": str(c.get("service_code") or c.get("courier_id")),
        "courier_name": c.get("courier_name"), "courier_image": c.get("courier_image"),
        "pickup_eta": c.get("pickup_eta"), "delivery_eta": c.get("delivery_eta"),
        "service_type": c.get("service_type"), "same_day": _is_same_day(c), "speed": _speed(c),
        "tracking_level": c.get("tracking_level"), "insurance_fee": (c.get("insurance") or {}).get("fee"),
        "currency": (c.get("currency") or "NGN").upper(),
        "courier_cost": cost, "service_fee": fee, "total": round(cost + fee, 2),
    }


# ─── 1. Quote ────────────────────────────────────────────────────────────────

def quote(db: Session, tx: Transaction, user: User, *, direction: str, milestone_id: Optional[str],
          sender: dict, receiver: dict, package: dict, pickup_date: Optional[str] = None) -> Shipment:
    if not enabled(db):
        raise DeliveryError(503, "DELIVERY_OFF", "Delivery isn't available right now.")
    _party(tx, user)
    if not tx.buyer_id or not tx.seller_id:
        raise DeliveryError(409, "PARTY_MISSING", "Both parties must be on the deal before arranging delivery.")
    if tx.status not in OPEN_DEAL_STATUSES:
        raise DeliveryError(409, "DEAL_CLOSED", f"Delivery can't be arranged on a {tx.status.replace('_', ' ')} deal.")
    if direction not in ("to_buyer", "to_seller"):
        raise DeliveryError(422, "INVALID_DIRECTION", "Choose a delivery to the buyer or a return to the seller.")
    if milestone_id:
        m = db.query(Milestone).filter(Milestone.id == milestone_id, Milestone.transaction_id == tx.id).first()
        if not m:
            raise DeliveryError(404, "MILESTONE_NOT_FOUND", "That milestone isn't part of this deal.")
    # Names and emails always come from the deal's parties (who sends depends on the direction); only the
    # phone and street address are typed in.
    seller_u, buyer_u = db.get(User, tx.seller_id), db.get(User, tx.buyer_id)
    from_u, to_u = (seller_u, buyer_u) if direction == "to_buyer" else (buyer_u, seller_u)
    def _who(u: User) -> dict:
        return {"name": f"{u.first_name or ''} {u.last_name or ''}".strip() or u.email, "email": u.email}
    sender = {**(sender or {}), **_who(from_u)}
    receiver = {**(receiver or {}), **_who(to_u)}
    s, r = _clean_addr(sender, "pickup address"), _clean_addr(receiver, "delivery address")

    items = package.get("items") or []
    if not items:
        raise DeliveryError(422, "PACKAGE_REQUIRED", "Describe what's being sent.")
    # What's sent must be what the deal is about: a goods deal's own items (no more than the agreed quantity),
    # otherwise the milestone / deal title.
    deal_items = {str(i.get("name") or "").strip().lower(): i for i in (getattr(tx, "items", None) or [])}
    fixed_name = (m.title if milestone_id else tx.title)[:100] if not deal_items else None
    clean_items = []
    for it in items[:20]:
        if deal_items:
            di = deal_items.get(str(it.get("name") or "").strip().lower())
            if not di:
                raise DeliveryError(422, "ITEM_NOT_IN_DEAL", "You can only send the items listed on this deal.")
            if int(it.get("quantity") or 1) > int(di.get("quantity") or 1):
                raise DeliveryError(422, "TOO_MANY", f"The deal has {di.get('quantity')} × {di.get('name')}.")
            it = {**it, "name": di["name"], "description": di.get("description") or di["name"]}
        elif fixed_name:
            it = {**it, "name": fixed_name, "description": it.get("description") or fixed_name}
        try:
            w, v, q = float(it.get("weight_kg")), float(it.get("value")), int(it.get("quantity") or 1)
        except (TypeError, ValueError):
            raise DeliveryError(422, "PACKAGE_INVALID", "Each item needs a weight (kg), a value and a quantity.")
        if w <= 0 or v < 0 or q < 1:
            raise DeliveryError(422, "PACKAGE_INVALID", "Weight and quantity must be more than zero.")
        name = str(it.get("name") or "").strip()[:100] or "Item"
        clean_items.append({"name": name, "description": str(it.get("description") or name)[:200],
                            "unit_weight": f"{w:g}", "unit_amount": f"{v:g}", "quantity": str(q)})
    dim = package.get("dimension") or {}
    try:
        dimension = {k: max(1.0, float(dim.get(k) or d)) for k, d in (("length", 20), ("width", 20), ("height", 10))}
    except (TypeError, ValueError):
        raise DeliveryError(422, "PACKAGE_INVALID", "Box size must be numbers in centimetres.")
    try:
        category_id = int(package.get("category_id"))
    except (TypeError, ValueError):
        raise DeliveryError(422, "CATEGORY_REQUIRED", "Choose what kind of item it is.")

    pd = pickup_date or date.today().isoformat()
    try:
        pdate = date.fromisoformat(pd)
    except ValueError:
        raise DeliveryError(422, "INVALID_DATE", "Pickup date must be YYYY-MM-DD.")
    if not (date.today() <= pdate <= date.today() + timedelta(days=7)):
        raise DeliveryError(422, "INVALID_DATE", "Pickup can be today or within the next 7 days.")

    live = mode(db) == "live"
    sb = client(live)
    sv, rv = sb.validate_address(s), sb.validate_address(r)
    s.update(address_code=sv.get("address_code"), formatted_address=sv.get("formatted_address"), city=sv.get("city"))
    r.update(address_code=rv.get("address_code"), formatted_address=rv.get("formatted_address"), city=rv.get("city"))
    data = sb.rates({
        "sender_address_code": s["address_code"], "reciever_address_code": r["address_code"],   # (sic, Shipbubble spelling)
        "pickup_date": pdate.isoformat(), "category_id": category_id,
        "package_items": clean_items, "package_dimension": dimension,
        "delivery_instructions": str(package.get("instructions") or "")[:300] or None,
    })
    pct = fee_percent(db)
    options = [_option(c, pct) for c in (data.get("couriers") or []) if float(c.get("total") or c.get("rate_card_amount") or 0) > 0]
    if not options:
        raise DeliveryError(404, "NO_COURIERS", "No courier can take this parcel between these addresses. Check the addresses or the size.")
    rank = {"same_day": 0, "next_day": 1, "standard": 2}
    options.sort(key=lambda o: (rank.get(o["speed"], 2), o["total"]))
    sh = Shipment(transaction_id=tx.id, milestone_id=milestone_id, direction=direction, created_by=user.id, livemode=live,
                  status="quoted", sender=s, receiver=r,
                  package={"category_id": category_id, "items": clean_items, "dimension": dimension,
                           "instructions": package.get("instructions")},
                  pickup_date=pdate.isoformat(), request_token=data.get("request_token"), options=options, events=[])
    db.add(sh)
    db.flush()
    return sh


# ─── 2–3. Choose, pay, book ──────────────────────────────────────────────────

def _charge(db: Session, tx: Transaction, sh: Shipment, payer: User) -> None:
    """Take courier price + service fee from the payer's wallet: NGN if it covers it, else the deal currency."""
    from app.services import fees
    cost, fee = Decimal(str(sh.courier_cost)), Decimal(str(sh.service_fee))
    total = cost + fee
    ngn = db.query(WalletBalance).filter(WalletBalance.user_id == payer.id, WalletBalance.currency == "NGN").first()
    cur, rate = "NGN", Decimal(1)
    if not ngn or Decimal(str(ngn.amount or 0)) < total:
        alt = (tx.currency or "USD").upper()
        if alt == "NGN":
            raise DeliveryError(402, "INSUFFICIENT_FUNDS", f"Add NGN {float(total):,.2f} to your wallet to pay for delivery.")
        from app.routers.transactions import _mid_rate
        rate = Decimal(str(_mid_rate(db, "NGN", alt)))
        cur = alt
    c_amt = ledger.quantize(cost * rate, cur, db)
    f_amt = ledger.quantize(fee * rate, cur, db)
    try:
        ledger.debit(db, user_id=payer.id, currency=cur, amount=c_amt, from_bucket="available",
                     reference_type="delivery_fee", reference_id=sh.id, description=f"Delivery for '{tx.title}'",
                     idempotency_key=sh.id, external_account=PROVIDER_ACCOUNT)
        if f_amt > 0:
            fees.collect(db, user_id=payer.id, currency=cur, amount=f_amt, from_bucket="available",
                         reference_type="delivery_service_fee", reference_id=sh.id,
                         description=f"Bondrova delivery service fee for '{tx.title}'", idempotency_key=sh.id)
    except ledger.InsufficientFunds:
        raise DeliveryError(402, "INSUFFICIENT_FUNDS",
                            f"Your wallet doesn't cover the delivery ({cur} {float(c_amt + f_amt):,.2f}). Add funds and try again.")
    sh.charged_amount, sh.charged_currency, sh.paid_by = float(c_amt + f_amt), cur, payer.id
    db.add(WalletTransaction(user_id=payer.id, type="delivery_fee", amount=float(c_amt + f_amt), currency=cur,
                             status="completed", transaction_id=tx.id, milestone_id=sh.milestone_id,
                             description=f"Delivery ({(sh.chosen or {}).get('courier_name') or 'courier'}) incl. "
                                         f"{fee_percent(db):g}% Bondrova service fee"))


def _refund(db: Session, tx: Transaction, sh: Shipment, why: str) -> None:
    """Give the delivery payment back (booking failed, or cancelled before pickup)."""
    from app.services import fees
    if not sh.paid_by or not sh.charged_amount:
        return
    cur = sh.charged_currency
    total = Decimal(str(sh.charged_amount))
    share = Decimal(str(sh.service_fee or 0)) / (Decimal(str(sh.courier_cost or 0)) + Decimal(str(sh.service_fee or 0)) or 1)
    f_amt = ledger.quantize(total * share, cur, db)
    c_amt = total - f_amt
    ledger.credit(db, user_id=sh.paid_by, currency=cur, amount=c_amt, reference_type="delivery_refund",
                  reference_id=sh.id, description=f"Delivery refund — {why}", idempotency_key=sh.id,
                  external_account=PROVIDER_ACCOUNT)
    if f_amt > 0:
        ledger.credit(db, user_id=sh.paid_by, currency=cur, amount=f_amt, reference_type="delivery_service_fee_refund",
                      reference_id=sh.id, description="Delivery service fee refund", idempotency_key=sh.id,
                      external_account=fees.FEES_ACCOUNT)
    db.add(WalletTransaction(user_id=sh.paid_by, type="delivery_refund", amount=float(total), currency=cur, status="completed",
                             transaction_id=tx.id, milestone_id=sh.milestone_id, description=f"Delivery refunded — {why}"))


def _book(db: Session, tx: Transaction, sh: Shipment) -> None:
    c = sh.chosen or {}
    try:
        label = client(bool(sh.livemode)).create_label(sh.request_token, c["service_code"], c["courier_id"])
    except DeliveryError as e:
        _refund(db, tx, sh, "the courier couldn't be booked")
        sh.status = "failed"
        _event(sh, "failed", e.message)
        for uid in (tx.buyer_id, tx.seller_id):
            _notify(db, uid, "Delivery couldn't be booked",
                    f"The courier for '{tx.title}' couldn't be booked ({e.message}). Any delivery payment was refunded. "
                    f"Please get new prices and try again.", tx)
        return
    sh.provider_order_id = label.get("order_id")
    sh.tracking_url = label.get("tracking_url")
    sh.tracking_code = (label.get("courier") or {}).get("tracking_code")
    sh.status = _map_status(label.get("status")) or "booked"
    _event(sh, sh.status, f"Booked with {c.get('courier_name')}")
    when = f" Pickup {sh.pickup_date}." if sh.pickup_date else ""
    for uid in (tx.buyer_id, tx.seller_id):
        _notify(db, uid, "Delivery booked",
                f"{c.get('courier_name')} is booked for '{tx.title}'.{when} Track it on the deal page.", tx)


def choose(db: Session, tx: Transaction, sh: Shipment, user: User, *, service_code: str, courier_id: str,
           payer_role: str) -> Shipment:
    me = _party(tx, user)
    if sh.status != "quoted":
        raise DeliveryError(409, "ALREADY_CHOSEN", "A courier was already chosen for this delivery.")
    if (sh.created_at or datetime.utcnow()) < datetime.utcnow() - timedelta(days=6):
        raise DeliveryError(409, "QUOTE_EXPIRED", "These prices have expired. Please get new prices.")
    if payer_role not in ("buyer", "seller"):
        raise DeliveryError(422, "INVALID_PAYER", "Choose who pays for delivery: the buyer or the seller.")
    opt = next((o for o in (sh.options or []) if str(o["service_code"]) == str(service_code)
                and str(o["courier_id"]) == str(courier_id)), None)
    if not opt:
        raise DeliveryError(422, "UNKNOWN_COURIER", "Choose one of the couriers offered.")
    sh.chosen, sh.payer_role = opt, payer_role
    sh.courier_cost, sh.service_fee = opt["courier_cost"], opt["service_fee"]
    if payer_role == me:
        _charge(db, tx, sh, user)
        _book(db, tx, sh)
    else:
        sh.status = "awaiting_payment"
        _event(sh, "awaiting_payment", f"{opt['courier_name']} chosen — waiting for the {payer_role} to pay")
        _notify(db, _other(tx, user.id), "Please pay for delivery",
                f"{user.first_name} arranged delivery for '{tx.title}' with {opt['courier_name']} "
                f"(NGN {opt['total']:,.2f} incl. Bondrova's {fee_percent(db):g}% service fee) and asked you to pay. "
                f"Pay on the deal page to book the courier.", tx)
    db.flush()
    return sh


def pay(db: Session, tx: Transaction, sh: Shipment, user: User) -> Shipment:
    me = _party(tx, user)
    if sh.status != "awaiting_payment":
        raise DeliveryError(409, "NOT_AWAITING_PAYMENT", "This delivery isn't waiting for payment.")
    if sh.payer_role != me:
        raise DeliveryError(403, "NOT_PAYER", f"The {sh.payer_role} pays for this delivery.")
    if (sh.created_at or datetime.utcnow()) < datetime.utcnow() - timedelta(days=6):
        raise DeliveryError(409, "QUOTE_EXPIRED", "These prices have expired. Please ask for new prices.")
    _charge(db, tx, sh, user)
    _book(db, tx, sh)
    db.flush()
    return sh


def cancel(db: Session, tx: Transaction, sh: Shipment, user: User) -> Shipment:
    _party(tx, user)
    if sh.status in ("quoted", "awaiting_payment"):
        sh.status = "cancelled"
        _event(sh, "cancelled", "Cancelled before booking")
        db.flush()
        return sh
    if sh.status not in ("booked", "pending"):
        raise DeliveryError(409, "TOO_LATE", "The courier has already confirmed or collected this parcel, so it can't be cancelled.")
    if sh.provider_order_id:
        client(bool(sh.livemode)).cancel(sh.provider_order_id)   # raises if the courier already processed it
    sh.status = "cancelled"
    _event(sh, "cancelled", f"Cancelled by the {_party(tx, user)}")
    _refund(db, tx, sh, "cancelled before pickup")
    _notify(db, _other(tx, user.id), "Delivery cancelled",
            f"The delivery for '{tx.title}' was cancelled before pickup. The delivery payment was refunded.", tx)
    db.flush()
    return sh


# ─── 4–5. Tracking and delivery ──────────────────────────────────────────────

_STATUS_MAP = {"pending": "pending", "confirmed": "confirmed", "picked_up": "picked_up", "pickedup": "picked_up",
               "in_transit": "in_transit", "intransit": "in_transit", "completed": "completed", "delivered": "completed",
               "cancelled": "cancelled", "canceled": "cancelled"}
_ORDER = ["booked", "pending", "confirmed", "picked_up", "in_transit", "completed"]


def _map_status(v) -> Optional[str]:
    return _STATUS_MAP.get(str(v or "").strip().lower().replace(" ", "_").replace("-", "_"))


def _event(sh: Shipment, status: str, message: str, location: Optional[str] = None, at: Optional[str] = None) -> None:
    ev = list(sh.events or [])
    ev.append({"status": status, "message": message, "location": location, "at": at or datetime.utcnow().isoformat() + "Z"})
    sh.events = ev[-60:]


def apply_update(db: Session, data: dict) -> Optional[Shipment]:
    """A status update from Shipbubble (webhook or poll). Idempotent; never moves a shipment backwards."""
    order_id = data.get("order_id")
    if not order_id:
        return None
    sh = db.query(Shipment).filter(Shipment.provider_order_id == str(order_id)).with_for_update().first()
    if not sh:
        return None
    new = _map_status(data.get("status"))
    courier = data.get("courier") or {}
    sh.tracking_code = courier.get("tracking_code") or sh.tracking_code
    sh.tracking_url = data.get("tracking_url") or sh.tracking_url
    if courier.get("tracking_message"):
        msg = str(courier["tracking_message"])[:300]
        if not sh.events or sh.events[-1].get("message") != msg:
            _event(sh, new or sh.status, msg)
    if not new or new == sh.status or sh.status in ("completed", "cancelled", "failed"):
        return sh
    if new != "cancelled" and sh.status in _ORDER and new in _ORDER and _ORDER.index(new) < _ORDER.index(sh.status):
        return sh   # an out-of-order (older) update
    tx = db.get(Transaction, sh.transaction_id)
    old, sh.status = sh.status, new
    _event(sh, new, STATUS_LABEL.get(new, new))
    if new == "cancelled":
        if old in ("booked", "pending", "confirmed"):
            _refund(db, tx, sh, "the courier cancelled it before pickup")
        for uid in (tx.buyer_id, tx.seller_id):
            _notify(db, uid, "Delivery cancelled by the courier",
                    f"The courier cancelled the delivery for '{tx.title}'."
                    + (" The delivery payment was refunded." if old in ("booked", "pending", "confirmed") else
                       " Please contact support if the parcel was already collected."), tx)
    elif new == "picked_up":
        _notify(db, tx.buyer_id if sh.direction == "to_buyer" else tx.seller_id, "Parcel picked up",
                f"The courier picked up the parcel for '{tx.title}'. Track it on the deal page.", tx)
    elif new == "completed":
        sh.delivered_at = datetime.utcnow()
        _on_delivered(db, tx, sh)
    return sh


def _on_delivered(db: Session, tx: Transaction, sh: Shipment) -> None:
    receiver_id = tx.buyer_id if sh.direction == "to_buyer" else tx.seller_id
    sender_id = _other(tx, receiver_id)
    _notify(db, sender_id, "Parcel delivered", f"The courier delivered the parcel for '{tx.title}'.", tx)
    m = db.get(Milestone, sh.milestone_id) if sh.milestone_id else None
    if sh.direction != "to_buyer" or not m or not m.is_funded or m.status not in ("funded", "in_progress", "revision_requested"):
        _notify(db, receiver_id, "Parcel delivered", f"The courier says the parcel for '{tx.title}' was delivered.", tx)
        return
    # Same as the seller submitting delivery, with the courier's record as the proof.
    from app.routers.transactions import _append_milestone_log
    from app.services.platform_timeline import get_auto_release_days
    now = datetime.utcnow()
    days = get_auto_release_days(db)
    c = sh.chosen or {}
    m.status, m.delivered_at = "under_review", now
    m.delivery_title = f"Delivered by {c.get('courier_name') or 'courier'}"
    m.delivery_note = (f"Delivered by {c.get('courier_name') or 'the courier'} (Bondrova delivery)."
                       + (f" Tracking: {sh.tracking_code}." if sh.tracking_code else ""))
    m.delivery_external_links = [u for u in [sh.tracking_url] if u]
    m.auto_release_at = now + timedelta(days=days)
    if tx.status == "active":
        tx.status = "in_progress"
    _append_milestone_log(m, None, "delivered_by_courier", {"shipment_id": sh.id, "order_id": sh.provider_order_id})
    _notify(db, tx.buyer_id, "Delivered — please check and approve",
            f"The courier delivered '{m.title}' in '{tx.title}'. Check it, then approve, ask for changes or report a "
            f"problem within {days} days. If you do nothing, the payment is released automatically.", tx)
    try:
        from app.services.tasks import auto_release_milestone
        auto_release_milestone.apply_async(args=[m.id], countdown=days * 86400)
    except Exception:  # noqa: BLE001 — the hourly checks still release it
        pass


def poll_active(db: Session) -> int:
    """Fallback when webhooks are missed: refresh every active shipment."""
    rows = db.query(Shipment).filter(Shipment.status.in_(ACTIVE), Shipment.provider_order_id.isnot(None)).all()
    n = 0
    for live in (False, True):
        mine = [r for r in rows if bool(r.livemode) == live]
        if not mine or not key_for(live):
            continue
        for i in range(0, len(mine), 50):
            try:
                for data in client(live).track([r.provider_order_id for r in mine[i:i + 50]]):
                    if apply_update(db, data):
                        n += 1
                db.commit()
            except DeliveryError as e:
                db.rollback()
                logger.warning("delivery poll failed (%s): %s", "live" if live else "test", e.message)
    return n


def to_dict(sh: Shipment, viewer: Optional[User] = None, tx: Optional[Transaction] = None) -> dict:
    return {
        "id": sh.id, "test_mode": not bool(sh.livemode), "milestone_id": sh.milestone_id, "direction": sh.direction, "status": sh.status,
        "status_label": STATUS_LABEL.get(sh.status, sh.status), "payer_role": sh.payer_role,
        "created_by": sh.created_by, "pickup_date": sh.pickup_date,
        "sender": {k: (sh.sender or {}).get(k) for k in ("name", "phone", "formatted_address", "address", "city")},
        "receiver": {k: (sh.receiver or {}).get(k) for k in ("name", "phone", "formatted_address", "address", "city")},
        "package": {"items": [{"name": i.get("name"), "quantity": i.get("quantity")} for i in (sh.package or {}).get("items", [])]},
        "options": sh.options if sh.status == "quoted" else None,
        "chosen": sh.chosen, "courier_cost": sh.courier_cost, "service_fee": sh.service_fee,
        "total_ngn": round((sh.courier_cost or 0) + (sh.service_fee or 0), 2) if sh.chosen else None,
        "charged_amount": sh.charged_amount, "charged_currency": sh.charged_currency,
        "tracking_url": sh.tracking_url, "tracking_code": sh.tracking_code, "order_id": sh.provider_order_id,
        "events": sh.events or [], "delivered_at": sh.delivered_at.isoformat() + "Z" if sh.delivered_at else None,
        "created_at": sh.created_at.isoformat() + "Z" if sh.created_at else None,
    }
