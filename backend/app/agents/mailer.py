"""Outgoing reminder email through Resend (one plain HTTP call, no SDK).

Every send carries an Idempotency-Key naming the task and reminder number. Resend remembers a key for
24 hours: the same key with the same body returns the original email id without sending again, and
the same key with a different body (Claude's greeting can differ between attempts) is refused with
409 invalid_idempotent_request. So a send retried after a crash between sending and committing is
never delivered twice.

Two kinds of failure:
    MailError     temporary (timeout, outage, rate limit, another attempt in flight): retry next run
    MailRejected  Resend refused it and will again (unverified sender, bad key, invalid address), or
                  the key was reused with a different body, which cannot say whether the earlier
                  attempt sent: a person must look, so the task is escalated rather than retried
"""

import logging
from typing import Optional, Protocol

import httpx

logger = logging.getLogger(__name__)

BASE_URL = "https://api.resend.com"
TIMEOUT_SECONDS = 10


class MailError(Exception):
    """Resend did not take the email this time (timeout, outage, rate limit); safe to retry later."""


class MailRejected(Exception):
    """Resend refused the email in a way a retry will not fix; `reason` says why, for the user."""

    # Keep the reason shown in the escalation alert.
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


# Statuses that mean "try again later": rate limited, or Resend itself failing.
_TEMPORARY = {429} | set(range(500, 600))
MAX_REASON_CHARS = 200


class Mailer(Protocol):
    # Send a plain-text email; returns the provider's email id. Raises MailError or MailRejected.
    def __call__(self, *, to: str, subject: str, body: str, idempotency_key: str) -> str: ...


class ResendMailer:
    """Mailer backed by Resend's send-email endpoint."""

    # The transport is injectable so tests can answer without the network.
    def __init__(self, api_key: str, *, sender: str, transport: Optional[httpx.BaseTransport] = None):
        self._sender = sender
        self._client = httpx.Client(
            base_url=BASE_URL, headers={"Authorization": f"Bearer {api_key}"}, timeout=TIMEOUT_SECONDS, transport=transport
        )

    # POST the email and return Resend's id for it.
    def __call__(self, *, to: str, subject: str, body: str, idempotency_key: str) -> str:
        try:
            response = self._client.post(
                "/emails",
                headers={"Idempotency-Key": idempotency_key},
                json={"from": self._sender, "to": [to], "subject": subject, "text": body},
            )
        except httpx.TimeoutException as e:
            logger.warning("resend_timeout key=%s", idempotency_key)
            raise MailError("Resend took too long to answer") from e
        except httpx.HTTPError as e:
            logger.warning("resend_transport_error key=%s error=%s", idempotency_key, e)
            raise MailError("Could not reach Resend") from e
        status = response.status_code
        if status != 200:
            logger.warning("resend_api_error status=%s key=%s body=%s", status, idempotency_key, response.text[:200])
        if status == 409 and "invalid_idempotent_request" in response.text:
            raise MailRejected("Resend says this reminder may already have been sent; check before sending another")
        if status == 409 or status in _TEMPORARY:
            # 409 concurrent_idempotent_requests: another attempt is in flight.
            raise MailError(f"Resend returned {status}")
        if status != 200:
            raise MailRejected(_refusal(response))
        try:
            return str(response.json()["id"])
        except (ValueError, KeyError, TypeError) as e:
            raise MailError("Resend answered without an email id") from e


# Resend's own explanation of a refusal, for the escalation alert.
def _refusal(response: httpx.Response) -> str:
    try:
        message = response.json().get("message")
    except (ValueError, AttributeError):
        message = None
    if isinstance(message, str) and message.strip():
        return f"Resend refused it: {message.strip()[:MAX_REASON_CHARS]}"
    return f"Resend refused it (HTTP {response.status_code})"
