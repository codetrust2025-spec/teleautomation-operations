"""Razorpay client for career-service payment links, payments, refunds and settlements.

Every money fact the funnel records comes back from this API. Webhooks only
tell us *when* to look; the payment, refund or settlement is then fetched with
the account's own API keys, so a forged or replayed webhook can never create
revenue on its own.
"""
from __future__ import annotations

import hashlib
import hmac
import os
from datetime import datetime
from typing import Any

import httpx

API_BASE = "https://api.razorpay.com/v1"
_transport: httpx.BaseTransport | None = None  # tests install a MockTransport here


class GatewayUnavailable(RuntimeError):
    """The gateway is not configured or did not answer."""


def configured() -> bool:
    return bool(_keys()) and bool(webhook_secret())


def _keys() -> tuple[str, str] | None:
    key_id = os.getenv("RAZORPAY_KEY_ID", "").strip()
    secret = os.getenv("RAZORPAY_KEY_SECRET", "").strip()
    return (key_id, secret) if key_id and secret else None


def webhook_secret() -> str:
    return os.getenv("RAZORPAY_WEBHOOK_SECRET", "").strip()


def valid_signature(raw_body: bytes, signature: str) -> bool:
    secret = webhook_secret()
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.strip())


def _request(method: str, path: str, **kwargs: Any) -> dict:
    keys = _keys()
    if not keys:
        raise GatewayUnavailable("Payment gateway is not configured")
    try:
        with httpx.Client(base_url=API_BASE, auth=keys, timeout=15, transport=_transport) as client:
            response = client.request(method, path, **kwargs)
    except httpx.HTTPError as error:
        raise GatewayUnavailable(f"Payment gateway did not answer: {type(error).__name__}") from error
    if response.status_code >= 500:
        raise GatewayUnavailable(f"Payment gateway error {response.status_code}")
    try:
        body = response.json()
    except ValueError as error:
        raise GatewayUnavailable("Payment gateway returned an unreadable answer") from error
    if response.status_code >= 400:
        detail = (body.get("error") or {}).get("description") if isinstance(body, dict) else ""
        raise GatewayUnavailable(f"Payment gateway refused the request: {detail or response.status_code}")
    return body


def create_payment_link(
    *, quote_id: str, amount_minor: int, description: str, expire_by: datetime,
    accept_partial: bool, first_min_partial_minor: int | None,
) -> dict:
    body: dict[str, Any] = {
        "amount": amount_minor,
        "currency": "INR",
        "reference_id": quote_id,
        "description": description[:2048],
        "expire_by": int(expire_by.timestamp()),
        "accept_partial": accept_partial,
        # Messaging delivers the link on the candidate's consent channel.
        "notify": {"sms": False, "email": False},
        "reminder_enable": False,
        "notes": {"career_quote_id": quote_id},
    }
    if accept_partial and first_min_partial_minor:
        body["first_min_partial_amount"] = first_min_partial_minor
    link = _request("POST", "/payment_links", json=body)
    if not link.get("id") or not link.get("short_url") or link.get("reference_id") != quote_id:
        raise GatewayUnavailable("Payment gateway returned an incomplete payment link")
    return link


def fetch_payment_link(link_id: str) -> dict:
    return _request("GET", f"/payment_links/{link_id}")


def cancel_payment_link(link_id: str) -> dict:
    return _request("POST", f"/payment_links/{link_id}/cancel")


def fetch_payment(payment_id: str) -> dict:
    return _request("GET", f"/payments/{payment_id}")


def fetch_refund(refund_id: str) -> dict:
    return _request("GET", f"/refunds/{refund_id}")


def list_refunds(since: datetime) -> list[dict]:
    """Every refund the account created since then, whichever payment it belongs to."""
    items: list[dict] = []
    while True:
        page = _request("GET", "/refunds",
                        params={"from": int(since.timestamp()), "count": 100, "skip": len(items)})
        batch = page.get("items") or []
        items.extend(batch)
        if len(batch) < 100:
            return items


def settlement_recon(year: int, month: int, day: int) -> list[dict]:
    items: list[dict] = []
    skip = 0
    while True:
        page = _request(
            "GET", "/settlements/recon/combined",
            params={"year": year, "month": month, "day": day, "count": 1000, "skip": skip},
        )
        batch = page.get("items") or []
        items.extend(batch)
        if len(batch) < 1000:
            return items
        skip += len(batch)
