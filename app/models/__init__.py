from app.models.user import User, UserSettings
from app.models.transaction import Transaction, Milestone, CancellationRequest, DealContract, IssuedDocument
from app.models.wallet import WalletBalance, WalletTransaction
from app.models.dispute import Dispute, DisputeDocument
from app.models.message import ChatMessage, DirectMessage
from app.models.kyc import KycDocument
from app.models.notification import Notification

__all__ = [
    "User", "UserSettings",
    "Transaction", "Milestone", "CancellationRequest",
    "WalletBalance", "WalletTransaction",
    "Dispute", "DisputeDocument",
    "ChatMessage", "DirectMessage",
    "KycDocument",
    "Notification",
]
from app.models import trust  # noqa: F401,E402 — Trust Score tables
from app.models.delivery import Shipment  # noqa: F401
from app.models.referral import ReferralReward  # noqa: F401
# Every model module must be loaded before SQLAlchemy configures relationships (User → Agent, etc.).
# The API imports them via its routers; the Celery worker only imports tasks, so load them here too —
# otherwise every background job touching a User fails with "name 'Agent' is not defined".
from app.models import agent, content, crypto, currency, payments, support  # noqa: F401,E402
