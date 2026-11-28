"""ResendMailer against a mocked Resend API (httpx.MockTransport): never the network."""

import json

import httpx
import pytest

from app.agents.mailer import MailError, MailRejected, ResendMailer


# A mailer whose every request is answered by `handler`; returns it and the requests it saw.
def mailer_with(handler) -> tuple[ResendMailer, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    # Record the request, then answer it.
    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    return ResendMailer("re_test_key", sender="Blindspot <r@example.com>", transport=httpx.MockTransport(record)), seen


# Send one standard email.
def send(mailer: ResendMailer) -> str:
    return mailer(to="sam@trucks.example", subject="Reminder", body="Hello", idempotency_key="blindspot-task-1-reminder-1")


# The request carries the key, the idempotency key and the plain-text email; Resend's id comes back.
def test_sends_email_with_idempotency_key():
    mailer, seen = mailer_with(lambda r: httpx.Response(200, json={"id": "49a3999c"}))
    assert send(mailer) == "49a3999c"
    [request] = seen
    assert (request.method, request.url) == ("POST", "https://api.resend.com/emails")
    assert request.headers["Authorization"] == "Bearer re_test_key"
    assert request.headers["Idempotency-Key"] == "blindspot-task-1-reminder-1"
    assert json.loads(request.content) == {
        "from": "Blindspot <r@example.com>",
        "to": ["sam@trucks.example"],
        "subject": "Reminder",
        "text": "Hello",
    }


# Resend refusing the email outright (unverified sender, bad key, invalid address) will not change
# on a retry: it is a rejection, carrying Resend's own message for the user.
@pytest.mark.parametrize("status", [400, 401, 403, 422])
def test_refusals_raise_mail_rejected_with_resends_message(status):
    message = "You can only send testing emails to your own email address."
    mailer, _ = mailer_with(lambda r: httpx.Response(status, json={"name": "validation_error", "message": message}))
    with pytest.raises(MailRejected) as raised:
        send(mailer)
    assert raised.value.reason == f"Resend refused it: {message}"


# A refusal without a readable message still says who refused and how.
def test_refusal_without_a_message():
    mailer, _ = mailer_with(lambda r: httpx.Response(403, text="<html>Forbidden</html>"))
    with pytest.raises(MailRejected) as raised:
        send(mailer)
    assert raised.value.reason == "Resend refused it (HTTP 403)"


# The same key with a different body: an earlier attempt may have sent it, or may have failed.
# Neither can be told apart here, so it is a rejection for a person to check, never a silent "sent".
def test_reused_key_with_different_body_is_rejected_for_a_person_to_check():
    mailer, _ = mailer_with(lambda r: httpx.Response(409, json={"name": "invalid_idempotent_request", "message": "..."}))
    with pytest.raises(MailRejected) as raised:
        send(mailer)
    assert raised.value.reason == "Resend says this reminder may already have been sent; check before sending another"


# Another attempt in flight, rate limiting, an outage or a garbled answer: retry later.
@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(409, json={"name": "concurrent_idempotent_requests"}),
        httpx.Response(429, json={"name": "rate_limit_exceeded"}),
        httpx.Response(500, text="oops"),
        httpx.Response(200, json={}),
    ],
)
def test_temporary_errors_raise_mail_error(response):
    mailer, _ = mailer_with(lambda r: response)
    with pytest.raises(MailError):
        send(mailer)


# A timeout or connection failure is a MailError too.
def test_timeout_raises_mail_error():
    # Simulate Resend not answering in time.
    def slow(request):
        raise httpx.ReadTimeout("slow", request=request)

    mailer, _ = mailer_with(slow)
    with pytest.raises(MailError):
        send(mailer)
