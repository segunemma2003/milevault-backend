"""
Wallet router — balances, deposit (via payment gateway), withdrawal, conversion.
Exchange rates are admin-controlled via the ExchangeRate DB table.
Deposit flow:
  1. POST /wallet/deposit/initiate  →  get gateway redirect URL / client_secret
  2. User completes payment on gateway
  3. POST /wallet/deposit/verify    →  verify + credit wallet
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query, Request, Header
from sqlalchemy.orm import Session
from sqlalchemy import or_
from typing import Optional
from datetime import datetime, timedelta
from app.database import get_db
from app.schemas.wallet import DepositRequest, WithdrawRequest, ConvertRequest, TransferRequest
from app.models.wallet import WalletBalance, WalletTransaction
from app.models.currency import Currency, ExchangeRate
from app.models.user import User
from app.dependencies import get_current_user
from app.services.notification_service import create_notification
from app.services import ledger
from app.services.ledger import InsufficientFunds
from app.services.payment_service import (
    initiate_deposit,
    verify_deposit,
    get_gateway_for_country,
    paystack_verify_webhook,
    PaystackError,
    StripeError,
    FlutterwaveError,
)
from app.config import settings

router = APIRouter(prefix="/wallet", tags=["Wallet"])

CURRENCY_SYMBOLS = {
    "USD": "$", "EUR": "€", "GBP": "£", "CAD": "CA$", "AUD": "A$",
    "NGN": "₦", "GHS": "GH₵", "KES": "KSh", "ZAR": "R",
    "BTC": "₿", "ETH": "Ξ", "USDT": "₮", "USDC": "$",
}


def get_or_create_balance(db: Session, user_id: str, currency: str) -> WalletBalance:
    balance = db.query(WalletBalance).filter(
        WalletBalance.user_id == user_id, WalletBalance.currency == currency
    ).first()
    if not balance:
        balance = WalletBalance(user_id=user_id, currency=currency, amount=0.0)
        db.add(balance)
        db.flush()
    return balance


def _apply_verified_deposit(
    *,
    db: Session,
    user_id: str,
    gateway: str,
    reference: str,
    amount: float,
    currency: str,
    wallet_transaction_id: Optional[str] = None,
) -> tuple[WalletTransaction, WalletBalance]:
    """
    Idempotently credit wallet for a verified gateway payment.
    - Reuses pending tx by wallet_transaction_id, then by reference.
    - Prevents duplicate credit if tx is already completed.
    """
    txn = None
    if wallet_transaction_id:
        txn = db.query(WalletTransaction).filter(
            WalletTransaction.id == wallet_transaction_id,
            WalletTransaction.user_id == user_id,
            WalletTransaction.type == "deposit",
        ).first()

    if not txn:
        txn = db.query(WalletTransaction).filter(
            WalletTransaction.user_id == user_id,
            WalletTransaction.type == "deposit",
            WalletTransaction.reference == reference,
        ).order_by(WalletTransaction.created_at.desc()).first()

    if not txn:
        # Legacy recovery: older rows were created with empty reference.
        txn = db.query(WalletTransaction).filter(
            WalletTransaction.user_id == user_id,
            WalletTransaction.type == "deposit",
            WalletTransaction.status == "pending",
            WalletTransaction.method == gateway,
            WalletTransaction.reference.is_(None) | (WalletTransaction.reference == ""),
        ).order_by(WalletTransaction.created_at.desc()).first()

    if txn and txn.status == "completed":
        balance = get_or_create_balance(db, user_id, currency.upper())
        return txn, balance

    # Exactly-once credit: the (gateway, reference) claim and the balance change commit
    # together, so the webhook and the user's /deposit/verify racing each other can't
    # both credit. The loser gets False and simply returns the already-completed state.
    credited = ledger.credit(
        db,
        user_id=user_id,
        currency=currency.upper(),
        amount=amount,
        reference_type=f"deposit:{gateway}",
        reference_id=reference,
        description=f"{gateway.title()} deposit {reference}",
        idempotency_key=reference,
    )
    balance = get_or_create_balance(db, user_id, currency.upper())
    if not credited:
        db.rollback()
        done = db.query(WalletTransaction).filter(
            WalletTransaction.user_id == user_id,
            WalletTransaction.type == "deposit",
            WalletTransaction.reference == reference,
        ).order_by(WalletTransaction.created_at.desc()).first()
        return (done or txn), get_or_create_balance(db, user_id, currency.upper())

    user = db.query(User).filter(User.id == user_id).first()
    if user:
        cooldown = datetime.utcnow() + timedelta(hours=24)
        if not user.withdrawal_cooldown_until or user.withdrawal_cooldown_until < cooldown:
            user.withdrawal_cooldown_until = cooldown

    if txn:
        txn.status = "completed"
        txn.amount = amount
        txn.currency = currency.upper()
        txn.method = gateway
        txn.reference = reference
        if not txn.description:
            txn.description = f"{gateway.title()} deposit verified"
    else:
        txn = WalletTransaction(
            user_id=user_id,
            type="deposit",
            amount=amount,
            currency=currency.upper(),
            status="completed",
            description=f"{gateway.title()} deposit verified",
            method=gateway,
            reference=reference,
        )
        db.add(txn)

    db.commit()
    db.refresh(balance)
    db.refresh(txn)
    return txn, balance


def _get_exchange_rate(db: Session, from_code: str, to_code: str, allow_cross: bool = True) -> float:
    """
    Get rate from admin-controlled ExchangeRate table.
    Falls back to 1.0 (same currency) or raises if pair not found.
    """
    if from_code == to_code:
        return 1.0

    from_cur = db.query(Currency).filter(Currency.code == from_code, Currency.is_active == True).first()
    to_cur = db.query(Currency).filter(Currency.code == to_code, Currency.is_active == True).first()

    if not from_cur or not to_cur:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "CURRENCY_NOT_FOUND",
                "message": f"Currency '{from_code}' or '{to_code}' is not active on this platform.",
            },
        )

    rate_row = db.query(ExchangeRate).filter(
        ExchangeRate.from_currency_id == from_cur.id,
        ExchangeRate.to_currency_id == to_cur.id,
        ExchangeRate.is_active == True,
    ).first()

    if not rate_row:
        # Try inverse rate
        inverse = db.query(ExchangeRate).filter(
            ExchangeRate.from_currency_id == to_cur.id,
            ExchangeRate.to_currency_id == from_cur.id,
            ExchangeRate.is_active == True,
        ).first()
        if inverse:
            spread = 1 + (inverse.spread_percent / 100)
            # The spread is the platform's margin: it must make the conversion slightly worse for
            # the user in both directions (it used to be multiplied in here, paying them extra).
            return round(1 / (inverse.rate * spread), 8)

        # No pair set for these two (e.g. GBP → NGN): go through USD when both are priced against it.
        if allow_cross and "USD" not in (from_code, to_code):
            try:
                return round(_get_exchange_rate(db, from_code, "USD", False) * _get_exchange_rate(db, "USD", to_code, False), 8)
            except HTTPException:
                pass

        raise HTTPException(
            status_code=422,
            detail={
                "error": "NO_EXCHANGE_RATE",
                "message": f"No exchange rate configured for {from_code} → {to_code}. Contact support.",
            },
        )

    spread = 1 + (rate_row.spread_percent / 100)
    return round(rate_row.rate * spread, 8)


# ─── Balance & history ────────────────────────────────────────────────────────

@router.get("/balances")
def get_balances(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    balances = db.query(WalletBalance).filter(WalletBalance.user_id == current_user.id).all()
    return [
        {
            "id": str(b.id),
            "currency": b.currency,
            "amount": b.amount,
            "escrow_amount": b.escrow_amount or 0,
            "pending_amount": b.pending_amount,
            "symbol": CURRENCY_SYMBOLS.get(b.currency, b.currency),
        }
        for b in balances
    ]


@router.get("/transactions")
def get_wallet_transactions(
    type: Optional[str] = Query(None, description="Filter by type: deposit, withdrawal, conversion"),
    currency: Optional[str] = None,
    limit: int = Query(50, le=200),
    offset: int = 0,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(WalletTransaction).filter(WalletTransaction.user_id == current_user.id)
    if type:
        query = query.filter(WalletTransaction.type == type)
    if currency:
        query = query.filter(WalletTransaction.currency == currency.upper())
    txns = query.order_by(WalletTransaction.created_at.desc()).offset(offset).limit(limit).all()
    from app.services.payment_flows import withdrawal_cancel_until
    def _cancel(t):
        ok, until = withdrawal_cancel_until(t) if t.type == "withdrawal" else (False, None)
        return {"can_cancel": ok, "cancel_until": until.isoformat() if (ok and until) else None}
    return [
        {
            **_cancel(t),
            "id": str(t.id),
            "type": t.type,
            "amount": t.amount,
            "currency": t.currency,
            "status": t.status,
            "description": t.description,
            "transaction_id": str(t.transaction_id) if t.transaction_id else None,
            "method": t.method,
            "gateway_reference": getattr(t, "gateway_reference", None),
            "created_at": t.created_at,
        }
        for t in txns
    ]


@router.post("/withdrawals/{withdrawal_id}/cancel")
def cancel_my_withdrawal(withdrawal_id: str, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Take back a withdrawal that hasn't been sent yet; the money returns to your available balance."""
    from app.services.payment_flows import FlowError, cancel_withdrawal
    try:
        txn = cancel_withdrawal(db, current_user, withdrawal_id)
    except FlowError as e:
        raise HTTPException(status_code=e.status, detail={"error": e.code, "message": e.message})
    return {"message": "Withdrawal cancelled. The money is back in your wallet.", "id": str(txn.id), "status": txn.status}


# ─── Exchange rates ───────────────────────────────────────────────────────────

@router.get("/exchange-rates")
def get_exchange_rates(db: Session = Depends(get_db)):
    """Returns all active admin-controlled exchange rates."""
    rates = db.query(ExchangeRate).filter(ExchangeRate.is_active == True).all()
    return [
        {
            "from": r.from_currency.code,
            "to": r.to_currency.code,
            "rate": r.rate,
            "spread_percent": r.spread_percent,
            "effective_rate": round(r.rate * (1 + r.spread_percent / 100), 8),
            "updated_at": r.updated_at,
        }
        for r in rates
        if r.from_currency and r.to_currency
    ]


@router.get("/rate")
def get_rate(
    from_currency: str,
    to_currency: str,
    db: Session = Depends(get_db),
):
    """Get exchange rate for a specific pair (spread included)."""
    rate = _get_exchange_rate(db, from_currency.upper(), to_currency.upper())
    return {
        "from_currency": from_currency.upper(),
        "to_currency": to_currency.upper(),
        "rate": rate,
        "note": "Rate includes platform spread.",
    }


# ─── Deposit ──────────────────────────────────────────────────────────────────

@router.post("/deposit/initiate")
def initiate_deposit_endpoint(
    payload: DepositRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Step 1 of deposit: returns payment gateway redirect URL / client_secret.
    The wallet is NOT credited until /deposit/verify is called.
    """
    if payload.amount <= 0:
        raise HTTPException(
            status_code=422,
            detail={"error": "INVALID_AMOUNT", "message": "Deposit amount must be greater than zero."},
        )

    if payload.amount < 1:
        raise HTTPException(
            status_code=422,
            detail={"error": "AMOUNT_TOO_SMALL", "message": "Minimum deposit amount is 1.00."},
        )

    currency_upper = payload.currency.upper()
    active_currency = db.query(Currency).filter(
        Currency.code == currency_upper, Currency.is_active == True
    ).first()
    if not active_currency:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "CURRENCY_NOT_SUPPORTED",
                "message": f"'{currency_upper}' is not currently supported. Check /wallet/currencies for available currencies.",
            },
        )

    callback_url = f"{settings.FRONTEND_URL}/wallet/deposit/callback"

    try:
        result = initiate_deposit(
            user=current_user,
            amount=payload.amount,
            currency=currency_upper,
            callback_url=callback_url,
            db=db,
            metadata={"user_id": str(current_user.id)},
        )
    except (PaystackError, StripeError, FlutterwaveError) as e:
        raise HTTPException(
            status_code=502,
            detail={"error": "GATEWAY_ERROR", "message": str(e)},
        )

    # Record pending transaction
    txn = WalletTransaction(
        user_id=current_user.id,
        type="deposit",
        amount=payload.amount,
        currency=currency_upper,
        status="pending",
        description=f"{result['gateway'].title()} deposit",
        method=result["gateway"],
        reference=result.get("reference", ""),
    )
    db.add(txn)
    db.commit()
    db.refresh(txn)

    return {
        **result,
        "wallet_transaction_id": str(txn.id),
        "amount": payload.amount,
        "currency": currency_upper,
    }


@router.post("/deposit/verify")
def verify_deposit_endpoint(
    gateway: str,
    reference: str,
    wallet_transaction_id: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Step 2 of deposit: verify with gateway and credit wallet on success.
    Idempotent — safe to call multiple times with same reference.
    """
    # Check for existing completed transaction (idempotency)
    if wallet_transaction_id:
        existing = db.query(WalletTransaction).filter(
            WalletTransaction.id == wallet_transaction_id,
            WalletTransaction.user_id == current_user.id,
        ).first()
        if existing and existing.status == "completed":
            return {"message": "Deposit already credited.", "status": "completed", "amount": existing.amount}

    try:
        result = verify_deposit(gateway=gateway, reference=reference, db=db)
    except (PaystackError, StripeError, FlutterwaveError) as e:
        raise HTTPException(
            status_code=502,
            detail={"error": "GATEWAY_VERIFICATION_FAILED", "message": str(e)},
        )
    except ValueError as e:
        raise HTTPException(
            status_code=422,
            detail={"error": "UNKNOWN_GATEWAY", "message": str(e)},
        )

    if not result["success"]:
        raise HTTPException(
            status_code=402,
            detail={
                "error": "PAYMENT_NOT_SUCCESSFUL",
                "message": f"Payment was not completed. Gateway status: {result.get('status', 'unknown')}. Please retry or use a different payment method.",
            },
        )

    # Credit wallet idempotently (reuses pending tx by id/reference)
    txn, balance = _apply_verified_deposit(
        db=db,
        user_id=current_user.id,
        gateway=gateway,
        reference=result["reference"],
        amount=result["amount"],
        currency=result["currency"],
        wallet_transaction_id=wallet_transaction_id,
    )

    create_notification(
        db, current_user.id,
        "Deposit Successful",
        f"Your deposit of {result['currency']} {result['amount']:.2f} was successful.",
        "payment",
    )
    db.commit()

    return {
        "message": "Deposit successful. Wallet credited.",
        "amount": result["amount"],
        "currency": result["currency"],
        "new_balance": balance.amount,
        "wallet_transaction_id": str(txn.id),
    }


@router.post("/deposit/reconcile")
def reconcile_deposit_endpoint(
    gateway: str,
    reference: str,
    wallet_transaction_id: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Manual recovery endpoint: verify gateway payment and reconcile pending wallet tx.
    Useful when the frontend callback was interrupted.
    """
    if current_user.wallet_frozen:
        raise HTTPException(status_code=403, detail={"error": "WALLET_FROZEN", "message": "Your wallet has been frozen. Contact support."})

    try:
        result = verify_deposit(gateway=gateway, reference=reference, db=db)
    except (PaystackError, StripeError, FlutterwaveError) as e:
        raise HTTPException(status_code=502, detail={"error": "GATEWAY_VERIFICATION_FAILED", "message": str(e)})
    except ValueError as e:
        raise HTTPException(status_code=422, detail={"error": "UNKNOWN_GATEWAY", "message": str(e)})

    if not result["success"]:
        raise HTTPException(
            status_code=422,
            detail={"error": "PAYMENT_NOT_SUCCESSFUL", "message": f"Gateway status is not successful for reference {reference}."},
        )

    txn, balance = _apply_verified_deposit(
        db=db,
        user_id=current_user.id,
        gateway=gateway,
        reference=result["reference"],
        amount=result["amount"],
        currency=result["currency"],
        wallet_transaction_id=wallet_transaction_id,
    )
    return {
        "message": "Deposit reconciled successfully.",
        "amount": result["amount"],
        "currency": result["currency"],
        "new_balance": balance.amount,
        "wallet_transaction_id": str(txn.id),
    }


@router.post("/deposit/reconcile-pending")
def reconcile_pending_deposits(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Fallback verifier: tries to reconcile all user's pending paystack deposits
    that have a reference, for cases where webhook/callback did not complete.
    """
    pending = db.query(WalletTransaction).filter(
        WalletTransaction.user_id == current_user.id,
        WalletTransaction.type == "deposit",
        WalletTransaction.status == "pending",
        WalletTransaction.method == "paystack",
        WalletTransaction.reference.isnot(None),
        WalletTransaction.reference != "",
    ).order_by(WalletTransaction.created_at.asc()).limit(25).all()

    recovered = 0
    checked = 0
    failed = 0
    for txn in pending:
        checked += 1
        try:
            result = verify_deposit(gateway="paystack", reference=txn.reference, db=db)
            if not result["success"]:
                continue
            _apply_verified_deposit(
                db=db,
                user_id=current_user.id,
                gateway="paystack",
                reference=result["reference"],
                amount=result["amount"],
                currency=result["currency"],
                wallet_transaction_id=str(txn.id),
            )
            recovered += 1
        except Exception:
            failed += 1

    # Also try legacy pending rows with missing reference by matching latest successful
    # verify from gateway is impossible without reference, so these are intentionally skipped.
    legacy_missing_ref = db.query(WalletTransaction).filter(
        WalletTransaction.user_id == current_user.id,
        WalletTransaction.type == "deposit",
        WalletTransaction.status == "pending",
        WalletTransaction.method == "paystack",
        or_(WalletTransaction.reference.is_(None), WalletTransaction.reference == ""),
    ).count()

    return {
        "checked": checked,
        "recovered": recovered,
        "failed": failed,
        "legacy_missing_reference_pending": legacy_missing_ref,
        "message": "Pending Paystack deposits reconciled.",
    }


@router.post("/webhooks/paystack")
async def paystack_webhook(
    request: Request,
    x_paystack_signature: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """
    Paystack webhook receiver (public endpoint).
    Handles successful charge events as fallback when frontend verify isn't called.
    """
    body = await request.body()
    if not x_paystack_signature or not paystack_verify_webhook(body, x_paystack_signature):
        raise HTTPException(status_code=401, detail="Invalid Paystack signature")

    import json as _json
    import logging as _logging
    from app.services import payment_flows

    payload = _json.loads(body or b"{}")
    event = payload.get("event") or ""
    data = payload.get("data") or {}
    reference = data.get("reference")
    log = _logging.getLogger("bondrova.webhooks")

    # Every event is re-verified with Paystack's API inside the handlers (the body is only a hint),
    # and every money movement is exactly-once, so Paystack's retries are harmless.
    try:
        if event == "charge.success" and reference:
            outcome = payment_flows.handle_paystack_charge(db, reference, hint=data)
        elif event in ("transfer.success", "transfer.failed", "transfer.reversed") and reference:
            outcome = payment_flows.handle_paystack_transfer(db, reference)
        elif event == "dedicatedaccount.assign.success":
            from app.models.payments import VirtualAccount
            cust = (data.get("customer") or {}).get("customer_code")
            acct = data.get("dedicated_account") or {}
            va = db.query(VirtualAccount).filter_by(provider="paystack", provider_customer_code=cust).first() if cust else None
            if va:
                va.account_number = acct.get("account_number") or va.account_number
                va.account_name = acct.get("account_name") or va.account_name
                va.bank_name = (acct.get("bank") or {}).get("name") or va.bank_name
                va.status = "active" if va.account_number else va.status
                db.commit()
            outcome = "virtual_account_updated" if va else "virtual_account_unknown"
        else:
            outcome = "ignored"
    except Exception as exc:
        db.rollback()
        log.error("Paystack webhook %s %s failed: %s", event, reference, exc)
        # 500 → Paystack retries later; nothing was applied (single transaction).
        raise HTTPException(status_code=500, detail="Webhook processing failed")
    log.warning("Paystack webhook %s %s → %s", event, reference, outcome)
    return {"ok": True, "outcome": outcome}


# ─── Withdrawal ───────────────────────────────────────────────────────────────

def check_withdrawal_allowed(db: Session, user: User, otp_code: Optional[str], *, ignore_cooldown: bool = False) -> None:
    """Shared gate for every withdrawal path: frozen / blocked / KYC / cooldown / 2FA."""
    # Risk & fraud controls
    if user.wallet_frozen:
        raise HTTPException(status_code=403, detail={"error": "WALLET_FROZEN", "message": "Your wallet has been frozen. Contact support@bondrova.com."})
    if user.withdrawals_blocked:
        raise HTTPException(status_code=403, detail={"error": "WITHDRAWALS_BLOCKED", "message": "Withdrawals are currently blocked on your account. Contact support@bondrova.com."})
    if not user.is_kyc_verified:
        raise HTTPException(status_code=403, detail={"error": "KYC_REQUIRED", "message": "Identity verification (KYC) is required before withdrawing funds."})
    from datetime import datetime
    if not ignore_cooldown and user.withdrawal_cooldown_until and datetime.utcnow() < user.withdrawal_cooldown_until:
        wait_until = user.withdrawal_cooldown_until.strftime("%Y-%m-%d %H:%M UTC")
        raise HTTPException(status_code=429, detail={"error": "COOLDOWN_ACTIVE", "message": f"Withdrawal cooldown active. You can withdraw after {wait_until}."})

    from app.models.user import UserSettings
    import pyotp

    us = db.query(UserSettings).filter(UserSettings.user_id == user.id).first()
    if us and us.two_factor_enabled:
        if not otp_code or not str(otp_code).strip():
            raise HTTPException(
                status_code=403,
                detail={
                    "error": "TWO_FACTOR_REQUIRED",
                    "message": "Enter the 6-digit code from your authenticator app to request a withdrawal.",
                },
            )
        if not us.two_factor_secret:
            raise HTTPException(
                status_code=503,
                detail={"error": "TWO_FACTOR_MISCONFIGURED", "message": "Two-factor authentication is enabled but not set up correctly. Contact support."},
            )
        if not pyotp.TOTP(us.two_factor_secret).verify(str(otp_code).strip(), valid_window=1):
            raise HTTPException(
                status_code=401,
                detail={"error": "INVALID_OTP", "message": "Invalid or expired authentication code."},
            )




@router.post("/withdraw")
def withdraw(
    payload: WithdrawRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Request a withdrawal. Funds are moved to pending_amount immediately.
    Admin reviews and processes via the payment gateway.
    """
    check_withdrawal_allowed(db, current_user, payload.otp_code)

    if payload.amount <= 0:
        raise HTTPException(
            status_code=422,
            detail={"error": "INVALID_AMOUNT", "message": "Withdrawal amount must be greater than zero."},
        )

    currency_upper = payload.currency.upper()
    if payload.amount >= 5000:
        current_user.risk_score = min(100.0, float(current_user.risk_score or 0) + 1.0)

    bank_note = f" | {payload.bank_details}" if payload.bank_details else ""
    from app.services.reputation_limits import withdrawal_flagged_high_risk

    txn = WalletTransaction(
        user_id=current_user.id,
        type="withdrawal",
        amount=payload.amount,
        currency=currency_upper,
        status="pending",
        description=f"Withdrawal via {payload.method}{bank_note}",
        method=payload.method,
        flagged_high_risk=withdrawal_flagged_high_risk(current_user, float(payload.amount)),
    )
    from app.services import fees
    w_fee = fees.withdrawal_fee(db, payload.amount, currency_upper)
    if w_fee >= ledger.to_decimal(payload.amount):
        raise HTTPException(status_code=422, detail={"error": "AMOUNT_BELOW_FEE",
                            "message": f"The withdrawal fee is {currency_upper} {w_fee}; withdraw more than that."})
    txn.fee = float(w_fee) or None
    if w_fee > 0:
        txn.description += f" (fee {currency_upper} {w_fee}; you receive {currency_upper} {ledger.to_decimal(payload.amount) - w_fee})"
    db.add(txn)
    db.flush()
    # Locked, exact move available → pending. Two simultaneous requests serialise on the
    # balance row lock, so they can't both spend the same funds.
    try:
        ledger.move(
            db, user_id=current_user.id, currency=currency_upper, amount=payload.amount,
            from_bucket="available", to_bucket="pending",
            reference_type="withdrawal_request", reference_id=str(txn.id),
            description=f"Withdrawal requested via {payload.method}",
            idempotency_key=str(txn.id),
        )
    except InsufficientFunds as e:
        db.rollback()
        raise HTTPException(
            status_code=422,
            detail={
                "error": "INSUFFICIENT_BALANCE",
                "message": (
                    f"Your {currency_upper} balance ({float(e.have):.2f}) is insufficient for this withdrawal. "
                    f"Requested: {payload.amount:.2f}."
                ),
            },
        )
    txn.amount = float(ledger.quantize(payload.amount, currency_upper, db))
    db.commit()

    from app.services.payment_flows import alert_new_withdrawal
    alert_new_withdrawal(db, current_user, txn)
    db.commit()

    return {
        "message": "Withdrawal request submitted successfully.",
        "status": "pending",
        "amount": payload.amount,
        "currency": currency_upper,
        "wallet_transaction_id": str(txn.id),
    }


# ─── Wallet-to-wallet transfer ───────────────────────────────────────────────

@router.post("/transfer")
def transfer_funds(
    payload: TransferRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Disabled: Bondrova only moves money between people through a deal (escrow), never wallet to wallet."""
    raise HTTPException(status_code=403, detail={
        "error": "TRANSFERS_DISABLED",
        "message": "Bondrova doesn't send money between people outside a deal. Create a deal instead: "
                   "the money is held in escrow and released when the work or goods are delivered.",
    })
    if payload.amount <= 0:  # noqa — kept for reference; unreachable while transfers are disabled
        raise HTTPException(
            status_code=422,
            detail={"error": "INVALID_AMOUNT", "message": "Transfer amount must be greater than zero."},
        )

    if payload.recipient_email.lower() == current_user.email.lower():
        raise HTTPException(
            status_code=422,
            detail={"error": "SELF_TRANSFER", "message": "You cannot transfer funds to yourself."},
        )

    currency_upper = payload.currency.upper()

    recipient = db.query(User).filter(
        User.email == payload.recipient_email.lower(),
        User.is_active == True,
    ).first()
    if not recipient:
        raise HTTPException(
            status_code=404,
            detail={"error": "RECIPIENT_NOT_FOUND", "message": "No active Bondrova account found with that email address."},
        )

    if current_user.wallet_frozen:
        raise HTTPException(status_code=403, detail={"error": "WALLET_FROZEN", "message": "Your wallet has been frozen. Contact support@bondrova.com."})

    import uuid as _uuid
    transfer_ref = f"TRF-{_uuid.uuid4().hex[:16].upper()}"

    # Locked, exact sender → recipient move (both rows locked in a fixed order).
    try:
        ledger.transfer(
            db, currency=currency_upper, amount=payload.amount,
            from_user_id=current_user.id, from_bucket="available",
            to_user_id=recipient.id, to_bucket="available",
            reference_type="transfer", reference_id=transfer_ref,
            description=f"Transfer to {recipient.email}",
        )
    except InsufficientFunds as e:
        db.rollback()
        raise HTTPException(
            status_code=422,
            detail={
                "error": "INSUFFICIENT_BALANCE",
                "message": f"Your {currency_upper} balance ({float(e.have):.2f}) is insufficient for this transfer.",
            },
        )

    note_text = f" — {payload.note}" if payload.note else ""

    sender_txn = WalletTransaction(
        user_id=current_user.id,
        type="transfer_out",
        amount=payload.amount,
        currency=currency_upper,
        status="completed",
        description=f"Transfer to {recipient.email}{note_text}",
        method="internal",
        reference=transfer_ref,
    )
    recipient_txn = WalletTransaction(
        user_id=recipient.id,
        type="transfer_in",
        amount=payload.amount,
        currency=currency_upper,
        status="completed",
        description=f"Transfer from {current_user.email}{note_text}",
        method="internal",
        reference=transfer_ref,
    )
    db.add(sender_txn)
    db.add(recipient_txn)
    db.commit()

    create_notification(
        db, current_user.id,
        "Transfer Sent",
        f"You sent {currency_upper} {payload.amount:.2f} to {recipient.email}.",
        "payment",
    )
    create_notification(
        db, recipient.id,
        "Funds Received",
        f"You received {currency_upper} {payload.amount:.2f} from {current_user.email}.",
        "payment",
    )
    db.commit()

    return {
        "message": "Transfer completed successfully.",
        "amount": payload.amount,
        "currency": currency_upper,
        "recipient": recipient.email,
        "sender_new_balance": get_or_create_balance(db, current_user.id, currency_upper).amount,
    }


# ─── Currency conversion ──────────────────────────────────────────────────────

def _quote(db: Session, from_code: str, to_code: str, amount: float) -> dict:
    if from_code == to_code:
        raise HTTPException(status_code=422, detail={"error": "SAME_CURRENCY", "message": "Choose two different currencies."})
    if amount <= 0:
        raise HTTPException(status_code=422, detail={"error": "INVALID_AMOUNT", "message": "Enter an amount greater than zero."})
    rate = _get_exchange_rate(db, from_code, to_code)
    converted = float(ledger.quantize(ledger.to_decimal(amount) * ledger.to_decimal(rate), to_code, db))
    return {"from_currency": from_code, "to_currency": to_code, "amount": amount, "rate": rate,
            "converted_amount": converted, "note": "Bondrova's rate, including its spread."}


@router.get("/convert/quote", summary="How much you'd get converting between two of your balances (no money moves)")
def convert_quote(from_currency: str, to_currency: str, amount: float,
                  current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _quote(db, from_currency.upper(), to_currency.upper(), amount)


@router.post("/convert")
def convert_currency(
    payload: ConvertRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from_code = payload.from_currency.upper()
    to_code = payload.to_currency.upper()
    if getattr(current_user, "wallet_frozen", False):
        raise HTTPException(status_code=403, detail={"error": "WALLET_FROZEN", "message": "Your wallet has been frozen. Contact support."})

    if from_code == to_code:
        raise HTTPException(
            status_code=422,
            detail={"error": "SAME_CURRENCY", "message": "Source and target currencies must be different."},
        )

    if payload.amount <= 0:
        raise HTTPException(
            status_code=422,
            detail={"error": "INVALID_AMOUNT", "message": "Conversion amount must be greater than zero."},
        )

    rate = _get_exchange_rate(db, from_code, to_code)
    if payload.expected_rate and abs(rate - payload.expected_rate) > max(1e-8, abs(payload.expected_rate) * 1e-6):
        raise HTTPException(status_code=409, detail={
            "error": "RATE_CHANGED", "rate": rate,
            "message": f"The rate just changed to 1 {from_code} = {rate:,.6g} {to_code}. Check the new amount and confirm again."})
    converted = float(ledger.quantize(ledger.to_decimal(payload.amount) * ledger.to_decimal(rate), to_code, db))
    if converted <= 0:
        raise HTTPException(
            status_code=422,
            detail={"error": "INVALID_AMOUNT", "message": f"Amount is too small to convert to {to_code}."},
        )

    # Exact, locked: debit the source currency and credit the target currency in one transaction.
    try:
        ledger.debit(
            db, user_id=current_user.id, currency=from_code, amount=payload.amount, from_bucket="available",
            reference_type="fx_convert", description=f"Convert {from_code} → {to_code} @ {rate}",
        )
        ledger.credit(
            db, user_id=current_user.id, currency=to_code, amount=converted, to_bucket="available",
            reference_type="fx_convert", description=f"Convert {from_code} → {to_code} @ {rate}",
        )
    except InsufficientFunds as e:
        db.rollback()
        raise HTTPException(
            status_code=422,
            detail={
                "error": "INSUFFICIENT_BALANCE",
                "message": (
                    f"Your {from_code} balance ({float(e.have):.2f}) is insufficient. "
                    f"Requested: {payload.amount:.2f}."
                ),
            },
        )

    txn = WalletTransaction(
        user_id=current_user.id,
        type="conversion",
        amount=payload.amount,
        currency=from_code,
        status="completed",
        description=f"Converted {from_code} {payload.amount:.4f} → {to_code} {converted:.4f} @ {rate}",
    )
    db.add(txn)
    db.commit()

    return {
        "message": "Currency converted successfully.",
        "from_currency": from_code,
        "to_currency": to_code,
        "original_amount": payload.amount,
        "converted_amount": converted,
        "rate_applied": rate,
        "note": "Rate includes platform spread.",
    }


# ─── Supported currencies ─────────────────────────────────────────────────────

@router.get("/currencies")
def list_currencies(db: Session = Depends(get_db)):
    """Returns admin-configured active currencies."""
    currencies = db.query(Currency).filter(Currency.is_active == True).order_by(Currency.code).all()
    return [
        {
            "code": c.code,
            "name": c.name,
            "symbol": c.symbol,
            "type": c.type,
            "decimal_places": c.decimal_places,
        }
        for c in currencies
    ]


@router.get("/platform-info")
def platform_info(db: Session = Depends(get_db)):
    """Public endpoint returning platform fee and currency info for the fee calculator."""
    from app.models.currency import PlatformSettings
    from app.services.platform_timeline import (
        get_funding_deadline_days,
        get_auto_release_days,
        get_invite_expiry_days,
        get_stale_activity_warn_days,
    )

    settings = db.query(PlatformSettings).filter(PlatformSettings.id == "default").first()
    return {
        "escrow_fee_percent": settings.escrow_fee_percent if settings else 2.5,
        "min_fee_amount": settings.min_fee_amount if settings else 0,
        "max_fee_amount": settings.max_fee_amount if settings else None,
        "fee_currency": settings.fee_currency if settings else "USD",
        "fee_paid_by": (settings.fee_paid_by if settings else "buyer") or "buyer",
        "buyer_fee_share": settings.buyer_fee_share if settings else 100,
        "seller_fee_share": settings.seller_fee_share if settings else 0,
        "withdrawal_fee_percent": (settings.withdrawal_fee_percent if settings else 0) or 0,
        "withdrawal_fee_fixed": (settings.withdrawal_fee_fixed if settings else 0) or 0,
        "dispute_fee_fixed": (getattr(settings, "dispute_fee_fixed", 0) if settings else 0) or 0,
        "dispute_fee_percent": (getattr(settings, "dispute_fee_percent", 0) if settings else 0) or 0,
        "high_value_checklist_threshold": getattr(settings, "high_value_checklist_threshold", None) if settings else None,
        "funding_deadline_days": get_funding_deadline_days(db),
        "auto_release_days": get_auto_release_days(db),
        "invite_expiry_days": get_invite_expiry_days(db),
        "stale_activity_warn_days": get_stale_activity_warn_days(db),
        "ledger_model": "double_entry",
        "custody_notice": (
            "Customer funds for escrow are segregated in ledger accounts (buyer available / buyer escrow / seller available). "
            "Deposits and payouts are processed through configured payment gateways (e.g. Paystack where enabled). "
            "Bondrova does not lend customer balances and does not use customer wallet funds for operational expenses."
        ),
        "payment_gateway_note": (
            "Card and bank funding may be processed by third-party gateways such as Paystack depending on region and currency. "
            "See your receipt and gateway terms for settlement timing."
        ),
    }


@router.get("/gateway")
def get_my_gateway(
    currency: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Returns which payment gateway will be used for the current user's country + currency."""
    gw = get_gateway_for_country(current_user.country_code or "", currency.upper(), db)
    return {
        "gateway": gw,
        "country_code": current_user.country_code,
        "currency": currency.upper(),
    }
