"""Mail addressed to the old admin mailbox (admin@milevault.com) is delivered to the support inbox."""
from unittest.mock import patch, MagicMock

from app.config import settings
from app.services.email_template import recipient


def test_recipient_forwards_admin_mailbox():
    assert recipient("admin@milevault.com") == settings.SUPPORT_INBOX_EMAIL
    assert recipient(" Admin@MileVault.com ") == settings.SUPPORT_INBOX_EMAIL
    assert recipient("someone@example.com") == "someone@example.com"


def _capture(fn, *args):
    resp = MagicMock(is_success=True, content=b"{}")
    resp.json.return_value = {"id": "x"}
    with patch.object(settings, "RESEND_API_KEY", "k"), patch("httpx.post", return_value=resp) as post:
        fn(*args)
    return post.call_args.kwargs["json"]["to"]


def test_direct_and_support_senders_forward():
    from app.routers.auth import _send_email_direct
    from app.routers.contact import _send
    assert _capture(_send_email_direct, "admin@milevault.com", "s", "<p>b</p>") == [settings.SUPPORT_INBOX_EMAIL]
    assert _capture(_send, "admin@milevault.com", "s", "<p>b</p>") == [settings.SUPPORT_INBOX_EMAIL]
    assert _capture(_send_email_direct, "user@example.com", "s", "<p>b</p>") == ["user@example.com"]
