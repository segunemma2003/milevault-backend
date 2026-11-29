"""Deliveries booked through Bondrova (Shipbubble couriers) — optional, attached to a deal/milestone."""
import uuid
from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, JSON, String

from app.database import Base


class Shipment(Base):
    __tablename__ = "shipments"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    transaction_id = Column(String, ForeignKey("transactions.id", ondelete="CASCADE"), nullable=False, index=True)
    milestone_id = Column(String, ForeignKey("milestones.id", ondelete="SET NULL"), nullable=True)
    direction = Column(String(12), nullable=False, default="to_buyer")   # to_buyer (delivery) | to_seller (return)
    livemode = Column(Boolean, nullable=False, default=False)             # booked with the live or the test key
    created_by = Column(String, ForeignKey("users.id"), nullable=False)
    payer_role = Column(String(10), nullable=True)                        # buyer | seller
    # quoted → awaiting_payment → booked/pending → confirmed → picked_up → in_transit → completed | cancelled | failed
    status = Column(String(20), nullable=False, default="quoted", index=True)
    sender = Column(JSON, nullable=False)          # {name, email, phone, address, address_code, formatted_address}
    receiver = Column(JSON, nullable=False)
    package = Column(JSON, nullable=False)         # {category_id, items:[...], dimension:{...}, description}
    pickup_date = Column(String(10), nullable=True)
    request_token = Column(String, nullable=True)
    options = Column(JSON, default=list)           # couriers offered (server-side copy; prices come from here only)
    chosen = Column(JSON, nullable=True)           # the courier option picked
    courier_cost = Column(Float, nullable=True)    # NGN, what the courier charges Bondrova
    service_fee = Column(Float, nullable=True)     # NGN, Bondrova's delivery service fee
    charged_amount = Column(Float, nullable=True)  # what the payer was charged, in charged_currency
    charged_currency = Column(String(10), nullable=True)
    paid_by = Column(String, ForeignKey("users.id"), nullable=True)
    provider_order_id = Column(String(64), nullable=True, index=True)
    tracking_url = Column(String, nullable=True)
    tracking_code = Column(String(120), nullable=True)
    events = Column(JSON, default=list)            # [{status, message, location, at}]
    delivered_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
