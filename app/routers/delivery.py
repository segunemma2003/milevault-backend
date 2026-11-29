"""Optional delivery on deals (Shipbubble couriers): quotes, booking, payment, tracking, webhook."""
from __future__ import annotations

import json
import logging
from typing import Any, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_current_user
from app.models.delivery import Shipment
from app.models.transaction import Transaction
from app.models.user import User
from app.services import delivery as dl

logger = logging.getLogger("bondrova.delivery")
router = APIRouter(tags=["delivery"])


def _err(e: dl.DeliveryError) -> HTTPException:
    return HTTPException(status_code=e.status_code, detail={"error": e.error, "message": e.message})


def _deal(db: Session, transaction_id: str, user: User, lock: bool = False) -> Transaction:
    q = db.query(Transaction).filter(Transaction.id == transaction_id)
    tx = (q.with_for_update() if lock else q).first()
    if not tx or (user.id not in (tx.buyer_id, tx.seller_id) and not getattr(user, "is_admin", False)):
        raise HTTPException(status_code=404, detail="Deal not found")
    return tx


def _shipment(db: Session, shipment_id: str, user: User) -> tuple[Transaction, Shipment]:
    sh = db.query(Shipment).filter(Shipment.id == shipment_id).with_for_update().first()
    if not sh:
        raise HTTPException(status_code=404, detail="Delivery not found")
    return _deal(db, sh.transaction_id, user, lock=True), sh


class Address(BaseModel):
    name: str
    email: str
    phone: str
    address: str


class Item(BaseModel):
    name: str
    description: Optional[str] = None
    weight_kg: float
    value: float
    quantity: int = 1


class QuoteBody(BaseModel):
    direction: str = "to_buyer"
    milestone_id: Optional[str] = None
    sender: Address
    receiver: Address
    category_id: int
    items: List[Item]
    dimension: Optional[dict] = None
    instructions: Optional[str] = None
    pickup_date: Optional[str] = None


class ChooseBody(BaseModel):
    service_code: str
    courier_id: Any
    payer: str


@router.get("/delivery/config")
def delivery_config(db: Session = Depends(get_db)):
    """Public: is delivery offered, the service fee, and whether it's in test mode (no secrets)."""
    return {"enabled": dl.enabled(db), "service_fee_percent": dl.fee_percent(db), "test_mode": dl.mode(db) != "live"}


@router.get("/delivery/categories")
def delivery_categories(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not dl.enabled(db):
        return []
    try:
        return dl.client(dl.mode(db) == "live").categories()
    except dl.DeliveryError as e:
        raise _err(e)


@router.get("/transactions/{transaction_id}/deliveries")
def list_deliveries(transaction_id: str, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    tx = _deal(db, transaction_id, current_user)
    rows = (db.query(Shipment).filter(Shipment.transaction_id == tx.id, Shipment.status != "quoted")
            .order_by(Shipment.created_at.desc()).all())
    return [dl.to_dict(s) for s in rows]


@router.post("/transactions/{transaction_id}/deliveries/quote")
def quote_delivery(transaction_id: str, body: QuoteBody, current_user: User = Depends(get_current_user),
                   db: Session = Depends(get_db)):
    tx = _deal(db, transaction_id, current_user)
    try:
        sh = dl.quote(db, tx, current_user, direction=body.direction, milestone_id=body.milestone_id,
                      sender=body.sender.dict(), receiver=body.receiver.dict(),
                      package={"category_id": body.category_id, "items": [i.dict() for i in body.items],
                               "dimension": body.dimension, "instructions": body.instructions},
                      pickup_date=body.pickup_date)
    except dl.DeliveryError as e:
        raise _err(e)
    db.commit()
    return dl.to_dict(sh)


@router.post("/deliveries/{shipment_id}/choose")
def choose_courier(shipment_id: str, body: ChooseBody, current_user: User = Depends(get_current_user),
                   db: Session = Depends(get_db)):
    tx, sh = _shipment(db, shipment_id, current_user)
    try:
        dl.choose(db, tx, sh, current_user, service_code=body.service_code, courier_id=str(body.courier_id),
                  payer_role=body.payer)
    except dl.DeliveryError as e:
        db.rollback()
        raise _err(e)
    db.commit()
    return dl.to_dict(sh)


@router.post("/deliveries/{shipment_id}/pay")
def pay_delivery(shipment_id: str, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    tx, sh = _shipment(db, shipment_id, current_user)
    try:
        dl.pay(db, tx, sh, current_user)
    except dl.DeliveryError as e:
        db.rollback()
        raise _err(e)
    db.commit()
    return dl.to_dict(sh)


@router.post("/deliveries/{shipment_id}/cancel")
def cancel_delivery(shipment_id: str, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    tx, sh = _shipment(db, shipment_id, current_user)
    try:
        dl.cancel(db, tx, sh, current_user)
    except dl.DeliveryError as e:
        db.rollback()
        raise _err(e)
    db.commit()
    return dl.to_dict(sh)


@router.post("/delivery/webhooks/shipbubble", include_in_schema=False)
async def shipbubble_webhook(request: Request, x_ship_signature: Optional[str] = Header(default=None),
                             db: Session = Depends(get_db)):
    raw = await request.body()
    if not dl.verify_signature(raw, x_ship_signature):
        raise HTTPException(status_code=401, detail="Invalid signature")
    try:
        payload = json.loads(raw or b"{}")
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid JSON")
    event = str(payload.get("event") or "")
    if event.startswith("wallet."):
        logger.warning("Shipbubble wallet event %s: %s", event, {k: payload.get(k) for k in ("amount", "reason", "currency")})
        return {"ok": True}
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    try:
        dl.apply_update(db, data)
        db.commit()
    except Exception as exc:  # noqa: BLE001 — Shipbubble retries on non-200
        db.rollback()
        logger.error("Shipbubble webhook %s failed: %s", event, exc)
        raise HTTPException(status_code=500, detail="Webhook processing failed")
    return {"ok": True}
