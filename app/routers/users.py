import os
import uuid
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from typing import Optional
from sqlalchemy import func
from sqlalchemy.orm import Session
from app.database import get_db
from app.schemas.user import UserOut, UpdateProfileRequest, UserSettingsOut, UpdateSettingsRequest
from app.models.user import User, UserSettings
from app.dependencies import get_current_user
from app.config import settings

router = APIRouter(prefix="/users", tags=["users"])


def _public_api_base(request: Request) -> str:
    base = str(request.base_url).rstrip("/")
    host = request.url.hostname or ""
    if base.startswith("http://") and host not in ("localhost", "127.0.0.1"):
        base = "https://" + base[len("http://"):]  # Railway terminates TLS at the proxy
    return base


async def _read_upload_request(request: Request):
    """Accept either JSON {"s3_key": ...} (file already PUT to the bucket) or a multipart file."""
    ctype = request.headers.get("content-type", "")
    if ctype.startswith("application/json"):
        body = await request.json()
        return "key", body
    form = await request.form()
    return "file", form


@router.get("/me", response_model=UserOut)
def get_profile(current_user: User = Depends(get_current_user)):
    return current_user


@router.get("/me/deal-limits")
def get_my_deal_limits(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Max deal size when you are a party, from reputation + platform cap (no internal fraud-rule detail)."""
    from app.services.reputation_limits import public_deal_limits_for_user

    return public_deal_limits_for_user(db, current_user)


@router.put("/me", response_model=UserOut)
def update_profile(
    payload: UpdateProfileRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    changes = payload.model_dump(exclude_none=True)
    # Your verified name must match your ID and bank accounts, so it's locked once KYC is approved
    # (otherwise anyone could rename themselves to match someone else's account). Support can
    # correct it from the KYC review, checked against the ID.
    if current_user.is_kyc_verified:
        for f in ("first_name", "last_name"):
            if f in changes and (changes[f] or "").strip() != (getattr(current_user, f) or "").strip():
                raise HTTPException(status_code=422, detail={
                    "error": "NAME_LOCKED",
                    "message": "Your name is locked to your verified ID. Contact support@bondrova.com to correct it."})
    for field, value in changes.items():
        setattr(current_user, field, value)
    db.commit()
    db.refresh(current_user)
    return current_user


@router.post("/me/avatar", response_model=UserOut)
async def upload_avatar(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Set the avatar from an s3_key (browser already uploaded it) or from a multipart `file`."""
    from app.services.s3_service import owns_key, put_bytes, _build_s3_key

    allowed_types = {"image/jpeg", "image/png", "image/gif", "image/webp"}
    kind, data = await _read_upload_request(request)
    if kind == "key":
        s3_key = str(data.get("s3_key") or "")
        if not owns_key(s3_key, "avatars", str(current_user.id)):
            raise HTTPException(status_code=400, detail="Invalid avatar upload key")
    else:
        file = data.get("file")
        if file is None or not hasattr(file, "read"):
            raise HTTPException(status_code=400, detail="No file provided")
        if file.content_type not in allowed_types:
            raise HTTPException(status_code=400, detail="Only image files are allowed")
        content = await file.read()
        if len(content) > 10 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="Image too large (max 10MB)")
        s3_key = _build_s3_key("avatars", file.filename or "avatar.jpg", str(current_user.id))
        put_bytes(s3_key, content, file.content_type)

    if settings.s3_enabled:
        current_user.avatar_url = f"{_public_api_base(request)}/api/v1/uploads/avatar/{s3_key}"
    else:
        current_user.avatar_url = f"{_public_api_base(request)}/api/v1/uploads/local/{s3_key}"
    db.commit()
    db.refresh(current_user)
    return current_user


@router.get("/me/settings", response_model=UserSettingsOut)
def get_settings(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not current_user.settings:
        s = UserSettings(user_id=current_user.id)
        db.add(s)
        db.commit()
        db.refresh(current_user)
    return current_user.settings


@router.put("/me/settings", response_model=UserSettingsOut)
def update_settings(
    payload: UpdateSettingsRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not current_user.settings:
        s = UserSettings(user_id=current_user.id)
        db.add(s)
        db.flush()
        db.refresh(current_user)

    for field, value in payload.model_dump(exclude_none=True).items():
        setattr(current_user.settings, field, value)
    db.commit()
    db.refresh(current_user.settings)
    return current_user.settings



@router.get("/lookup", summary="Who is this email? (for starting a deal)")
def lookup_counterparty(email: str, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Lets you see who you'd be dealing with before creating a deal: their Trust Score, rating, completed
    deals and verification — or that they're not on Bondrova yet (they'll get an invite)."""
    from app.services import trust_score
    em = (email or "").strip().lower()
    if "@" not in em or "." not in em.split("@")[-1]:
        raise HTTPException(status_code=422, detail="Enter a valid email address.")
    if em == (current_user.email or "").lower():
        raise HTTPException(status_code=422, detail="That's your own email.")
    u = db.query(User).filter(func.lower(User.email) == em, User.is_active.is_(True)).first()
    if not u:
        return {"registered": False}
    out = trust_score.public_profile(db, u)
    db.commit()
    return out


@router.get("/me/trust-score", summary="My Trust Score report")
def my_trust_score(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.models.trust import DealReview, TrustScoreEvent
    from app.services import trust_score
    if current_user.trust_score is None:
        trust_score.recompute(db, current_user, "First calculation")
        db.commit()
    history = (db.query(TrustScoreEvent).filter_by(user_id=current_user.id)
               .order_by(TrustScoreEvent.created_at.desc()).limit(30).all())
    reviews = (db.query(DealReview).filter_by(reviewee_id=current_user.id)
               .order_by(DealReview.created_at.desc()).limit(20).all())
    return {
        "score": current_user.trust_score, "band": trust_score.band(current_user.trust_score),
        "band_meaning": trust_score.meaning(current_user.trust_score),
        "levels": [{"name": n, "from": f, "meaning": trust_score.BAND_MEANING[n]} for f, n in reversed(trust_score.BANDS)],
        "min": trust_score.MIN_SCORE, "max": trust_score.MAX_SCORE, "breakdown": current_user.trust_breakdown,
        "deal_limit_share": trust_score.deal_cap_multiplier(current_user.trust_score),
        "history": [{"score": e.score, "change": e.change, "reason": e.reason, "at": e.created_at} for e in history],
        "reviews": [{"rating": r.rating, "comment": r.comment, "as": r.reviewee_role, "at": r.created_at} for r in reviews],
    }


class BrandingBody(BaseModel):
    business_name: Optional[str] = None
    receipt_template: Optional[str] = None


@router.put("/me/branding", response_model=UserOut, summary="Business name and receipt template for deal receipts")
def update_branding(body: BrandingBody, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services.deal_documents import RECEIPT_TEMPLATES
    if body.receipt_template is not None:
        if body.receipt_template not in RECEIPT_TEMPLATES:
            raise HTTPException(status_code=422, detail={"error": "INVALID_TEMPLATE",
                                "message": f"Template must be one of: {', '.join(RECEIPT_TEMPLATES)}."})
        current_user.receipt_template = body.receipt_template
    if body.business_name is not None:
        current_user.business_name = body.business_name.strip()[:200] or None
    db.commit()
    db.refresh(current_user)
    return current_user


@router.post("/me/logo", response_model=UserOut, summary="Upload the business logo shown on deal receipts")
async def upload_logo(request: Request, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services.s3_service import owns_key, put_bytes, _build_s3_key
    allowed_types = {"image/jpeg", "image/png", "image/webp"}
    kind, data = await _read_upload_request(request)
    if kind == "key":
        s3_key = str(data.get("s3_key") or "")
        if not owns_key(s3_key, "avatars", str(current_user.id)):
            raise HTTPException(status_code=400, detail="Invalid logo upload key")
    else:
        file = data.get("file")
        if file is None or not hasattr(file, "read"):
            raise HTTPException(status_code=400, detail="No file provided")
        if file.content_type not in allowed_types:
            raise HTTPException(status_code=400, detail="The logo must be a PNG, JPG or WEBP image")
        content = await file.read()
        if len(content) > 2 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="Logo too large (max 2MB)")
        s3_key = _build_s3_key("avatars", file.filename or "logo.png", str(current_user.id))
        put_bytes(s3_key, content, file.content_type)
    base = _public_api_base(request)
    current_user.business_logo_url = (f"{base}/api/v1/uploads/avatar/{s3_key}" if settings.s3_enabled
                                      else f"{base}/api/v1/uploads/local/{s3_key}")
    db.commit()
    db.refresh(current_user)
    return current_user


@router.delete("/me/logo", response_model=UserOut, summary="Remove the receipt logo")
def delete_logo(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    current_user.business_logo_url = None
    db.commit()
    db.refresh(current_user)
    return current_user


@router.get("/me/referrals", summary="My invite link, people I invited and referral rewards")
def my_referrals(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services.referrals import summary
    out = summary(db, current_user)
    db.commit()   # keeps a newly created invite code
    return out


@router.get("/{user_id}/profile", summary="Public transaction reputation (shareable, no sign-in needed)")
def public_profile(user_id: str, db: Session = Depends(get_db)):
    from app.services.reputation import public_profile as build
    u = db.get(User, user_id)
    if not u or not u.is_active or getattr(u, "is_admin", False):
        raise HTTPException(status_code=404, detail="Profile not found")
    return build(db, u)


@router.get("/{user_id}/trust", summary="Another user's Trust Score summary")
def user_trust(user_id: str, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import trust_score
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(status_code=404, detail="User not found")
    b = u.trust_breakdown or {}
    return {"score": u.trust_score, "band": trust_score.band(u.trust_score), "band_meaning": trust_score.meaning(u.trust_score),
            "completed_deals": b.get("completed_deals", 0),
            "rating": u.rating, "rating_count": u.rating_count, "is_kyc_verified": u.is_kyc_verified}
