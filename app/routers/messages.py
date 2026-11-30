"""
Transaction chat and DMs.

Transaction messages are append-only (POST only): no edit endpoint — preserves dispute audit integrity.
"""
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List
from app.database import get_db
from app.schemas.message import ChatMessageCreate, DirectMessageCreate
from app.models.message import ChatMessage, DirectMessage
from app.models.transaction import Transaction
from app.models.user import User
from app.dependencies import get_current_user

router = APIRouter(tags=["messages"])

IMAGE_EXTS = {"jpg", "jpeg", "png", "gif", "webp"}


def attachment_view(item) -> dict:
    """A stored attachment (the storage key) as something the chat can show: a short-lived link,
    a display name and whether it is an image (rendered inline) or a document (opened)."""
    from app.services.s3_service import get_presigned_view_url
    if isinstance(item, dict):  # already expanded (or a legacy object)
        key = item.get("key") or item.get("s3_key") or ""
        name = item.get("name")
    else:
        key, name = str(item or ""), None
    ext = key.rsplit(".", 1)[-1].lower() if "." in key else ""
    try:
        url = get_presigned_view_url(key) if key else ""
    except Exception:  # noqa: BLE001 — a broken link must not break the whole chat
        url = ""
    return {"key": key, "name": name or f"Attachment.{ext or 'file'}", "url": url,
            "type": "image" if ext in IMAGE_EXTS else "document"}


def attachments_view(items) -> list:
    return [attachment_view(i) for i in (items or [])]


def msg_to_dict(m: ChatMessage) -> dict:
    return {
        "id": m.id,
        "transaction_id": m.transaction_id,
        "sender_id": m.sender_id,
        "sender": {
            "id": m.sender.id,
            "first_name": m.sender.first_name,
            "last_name": m.sender.last_name,
            "name": m.sender.first_name + ' ' + m.sender.last_name,
            "email": m.sender.email,
            "role": m.sender.role,
            "avatar_url": m.sender.avatar_url,
            "is_kyc_verified": m.sender.is_kyc_verified,
            "created_at": m.sender.created_at,
        } if m.sender else None,
        "message": m.message,
        "attachments": attachments_view(m.attachments),
        "created_at": m.created_at,
        "read_at": m.read_at,
        "status": "seen" if m.read_at else "sent",
    }


def direct_msg_to_dict(m: DirectMessage) -> dict:
    return {
        "id": m.id,
        "sender_id": m.sender_id,
        "recipient_id": m.recipient_id,
        "sender": {
            "id": m.sender.id,
            "name": m.sender.first_name + ' ' + m.sender.last_name,
            "email": m.sender.email,
            "avatar_url": m.sender.avatar_url,
            "created_at": m.sender.created_at,
        } if m.sender else None,
        "recipient": {
            "id": m.recipient.id,
            "name": m.recipient.first_name + ' ' + m.recipient.last_name,
            "email": m.recipient.email,
            "avatar_url": m.recipient.avatar_url,
            "created_at": m.recipient.created_at,
        } if m.recipient else None,
        "message": m.message,
        "is_read": m.is_read,
        "read_at": m.read_at,
        "status": "seen" if m.is_read else "sent",
        "created_at": m.created_at,
    }


@router.get("/transactions/{transaction_id}/messages")
def get_chat_messages(
    transaction_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tx = db.query(Transaction).filter(Transaction.id == transaction_id).first()
    if not tx:
        raise HTTPException(status_code=404, detail="Deal not found")
    if tx.buyer_id != current_user.id and tx.seller_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied")

    messages = db.query(ChatMessage).filter(
        ChatMessage.transaction_id == transaction_id
    ).order_by(ChatMessage.created_at.asc()).all()
    return [msg_to_dict(m) for m in messages]


@router.post("/transactions/{transaction_id}/messages", status_code=201)
def send_chat_message(
    transaction_id: str,
    payload: ChatMessageCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tx = db.query(Transaction).filter(Transaction.id == transaction_id).first()
    if not tx:
        raise HTTPException(status_code=404, detail="Deal not found")
    if tx.buyer_id != current_user.id and tx.seller_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied")

    # Attachments are storage keys the sender uploaded for a deal ("transaction" folder). Anything
    # else is refused: the chat hands out view links for these keys, so accepting a foreign key
    # would let someone read another user's file.
    from app.services.s3_service import owns_key
    attachments = []
    for item in payload.attachments or []:
        key = item.get("key") if isinstance(item, dict) else item
        if not isinstance(key, str) or not owns_key(key, "transaction_docs", str(current_user.id)):
            raise HTTPException(status_code=400, detail="Invalid attachment.")
        attachments.append(key)

    msg = ChatMessage(
        transaction_id=transaction_id,
        sender_id=current_user.id,
        message=payload.message,
        attachments=attachments,
    )
    db.add(msg)
    db.commit()
    db.refresh(msg)
    # Live delivery to everyone viewing this deal's chat (the API is the single write path).
    from app.websocket.manager import build_chat_message_event, publish_channel_event
    publish_channel_event(f"transaction:{transaction_id}", build_chat_message_event(msg))
    return msg_to_dict(msg)


@router.post("/transactions/{transaction_id}/messages/read")
def mark_chat_read(
    transaction_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """The viewer has seen the deal chat: the other party's messages turn to "seen" (✓✓) for their sender."""
    tx = db.query(Transaction).filter(Transaction.id == transaction_id).first()
    if not tx:
        raise HTTPException(status_code=404, detail="Deal not found")
    if tx.buyer_id != current_user.id and tx.seller_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied")
    now = datetime.utcnow()
    n = (db.query(ChatMessage)
         .filter(ChatMessage.transaction_id == transaction_id, ChatMessage.sender_id != current_user.id,
                 ChatMessage.read_at.is_(None))
         .update({ChatMessage.read_at: now}, synchronize_session=False))
    db.commit()
    if n:
        from app.websocket.manager import publish_channel_event
        publish_channel_event(f"transaction:{transaction_id}",
                              {"event": "messages_read", "data": {"reader_id": str(current_user.id), "read_at": now.isoformat()}})
    return {"marked": n}


@router.post("/messages/read-thread/{other_user_id}")
def mark_thread_read(
    other_user_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Mark every direct message from `other_user_id` to me as seen, and tell them (✓✓)."""
    now = datetime.utcnow()
    n = (db.query(DirectMessage)
         .filter(DirectMessage.sender_id == other_user_id, DirectMessage.recipient_id == current_user.id,
                 DirectMessage.is_read.is_(False) | DirectMessage.is_read.is_(None))
         .update({DirectMessage.is_read: True, DirectMessage.read_at: now}, synchronize_session=False))
    db.commit()
    if n:
        from app.websocket.manager import publish_user_event
        publish_user_event(str(other_user_id), {"type": "direct_read", "reader_id": str(current_user.id), "read_at": now.isoformat()})
    return {"marked": n}


@router.get("/messages")
def get_direct_messages(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    messages = db.query(DirectMessage).filter(
        (DirectMessage.sender_id == current_user.id) | (DirectMessage.recipient_id == current_user.id)
    ).order_by(DirectMessage.created_at.desc()).all()
    return [direct_msg_to_dict(m) for m in messages]


@router.post("/messages", status_code=201)
def send_direct_message(
    payload: DirectMessageCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    recipient = db.query(User).filter(User.id == payload.recipient_id).first()
    if not recipient:
        raise HTTPException(status_code=404, detail="Recipient not found")

    msg = DirectMessage(
        sender_id=current_user.id,
        recipient_id=payload.recipient_id,
        message=payload.message,
    )
    db.add(msg)
    db.commit()
    db.refresh(msg)
    out = direct_msg_to_dict(msg)
    # Real-time delivery to the recipient (and the sender's other tabs).
    from app.websocket.manager import publish_user_event
    for uid in {str(payload.recipient_id), str(current_user.id)}:
        publish_user_event(uid, {"type": "direct_message", "message": out})
    return out


@router.put("/messages/{message_id}/read")
def mark_message_read(
    message_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    msg = db.query(DirectMessage).filter(
        DirectMessage.id == message_id, DirectMessage.recipient_id == current_user.id
    ).first()
    if not msg:
        raise HTTPException(status_code=404, detail="Message not found")
    msg.is_read = True
    msg.read_at = msg.read_at or datetime.utcnow()
    db.commit()
    return {"message": "Marked as read"}
