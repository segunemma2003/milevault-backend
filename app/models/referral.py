"""A referral reward: the inviter's share of the invited user's first completed deal (paid by Bondrova)."""
import uuid
from datetime import datetime

from sqlalchemy import Column, DateTime, Float, ForeignKey, String

from app.database import Base


class ReferralReward(Base):
    __tablename__ = "referral_rewards"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    referrer_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    referred_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True)   # once per user
    transaction_id = Column(String, ForeignKey("transactions.id", ondelete="SET NULL"), nullable=True)
    percent = Column(Float, nullable=False)
    amount = Column(Float, nullable=False)
    currency = Column(String(10), nullable=False)
    status = Column(String(20), nullable=False, default="paid")    # paid
    created_at = Column(DateTime, default=datetime.utcnow)
