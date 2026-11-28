"""Payment provider adapters. Razorpay (primary, INR) and Stripe (international, USD).

Inbound: `verify_webhook` checks the provider's signature over the RAW request body and returns
(event_id, event_type, event). Nothing unsigned is ever processed.
Outbound: create checkout, cancel, change plan, refund, fetch payment - via the official SDKs.
No card data ever touches this server: checkout runs on the provider's page/widget.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time

from app.core.config import get_settings


class InvalidSignature(Exception):
    pass


class NotConfigured(Exception):
    pass


class RazorpayProvider:
    name = "razorpay"

    def configured(self) -> bool:
        s = get_settings()
        return bool(s.razorpay_key_id and s.razorpay_key_secret.get_secret_value())

    def client(self):
        import razorpay
        s = get_settings()
        if not self.configured():
            raise NotConfigured("Razorpay keys are not set")
        return razorpay.Client(auth=(s.razorpay_key_id, s.razorpay_key_secret.get_secret_value()))

    def verify_webhook(self, raw: bytes, headers) -> tuple[str, str, dict]:
        secret = get_settings().razorpay_webhook_secret.get_secret_value()
        sig = headers.get("x-razorpay-signature", "")
        if not secret or not sig:
            raise InvalidSignature("missing signature or secret")
        want = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(want, sig):
            raise InvalidSignature("bad signature")
        event = json.loads(raw)
        event_id = headers.get("x-razorpay-event-id") or "body:" + hashlib.sha256(raw).hexdigest()
        return event_id, event.get("event", ""), event

    def create_checkout(self, user, price, plan, success_url: str, cancel_url: str) -> dict:
        sub = self.client().subscription.create({
            "plan_id": price.provider_price_id, "total_count": 120 if price.interval == "month" else 10,
            "customer_notify": 1, "notes": {"user_id": str(user.id), "plan": plan.code, "interval": price.interval}})
        return {"provider_subscription_id": sub["id"],
                "client": {"provider": "razorpay", "key_id": get_settings().razorpay_key_id, "subscription_id": sub["id"],
                           "name": "ClipForge AI", "description": f"{plan.name} ({price.interval}ly)",
                           "prefill": {"email": user.email}}}

    def fetch_payment(self, payment_id: str) -> dict:
        p = self.client().payment.fetch(payment_id)
        return {"status": p.get("status"), "amount": int(p.get("amount", 0)), "currency": p.get("currency")}

    def cancel(self, sub) -> None:
        self.client().subscription.cancel(sub.provider_subscription_id, {"cancel_at_cycle_end": 1})

    def change_plan(self, sub, new_price, immediate: bool) -> None:
        self.client().subscription.edit(sub.provider_subscription_id, {
            "plan_id": new_price.provider_price_id, "schedule_change_at": "now" if immediate else "cycle_end"})

    def refund(self, payment, amount_minor: int) -> str:
        r = self.client().payment.refund(payment.provider_payment_id, {"amount": amount_minor})
        return r["id"]


class StripeProvider:
    name = "stripe"

    def configured(self) -> bool:
        return bool(get_settings().stripe_secret_key.get_secret_value())

    def client(self):
        import stripe
        if not self.configured():
            raise NotConfigured("Stripe keys are not set")
        return stripe.StripeClient(get_settings().stripe_secret_key.get_secret_value())

    def verify_webhook(self, raw: bytes, headers) -> tuple[str, str, dict]:
        import stripe
        secret = get_settings().stripe_webhook_secret.get_secret_value()
        sig = headers.get("stripe-signature", "")
        if not secret or not sig:
            raise InvalidSignature("missing signature or secret")
        try:
            event = stripe.Webhook.construct_event(raw, sig, secret)  # also rejects old timestamps (replay window)
        except (stripe.SignatureVerificationError, ValueError) as e:
            raise InvalidSignature(str(e)) from e
        data = event.to_dict() if hasattr(event, "to_dict") else dict(event)
        return data["id"], data["type"], data

    def create_checkout(self, user, price, plan, success_url: str, cancel_url: str) -> dict:
        meta = {"user_id": str(user.id), "plan": plan.code, "interval": price.interval}
        s = self.client().v1.checkout.sessions.create(params={
            "mode": "subscription", "line_items": [{"price": price.provider_price_id, "quantity": 1}],
            "client_reference_id": str(user.id), "customer_email": user.email, "metadata": meta,
            "subscription_data": {"metadata": meta}, "success_url": success_url, "cancel_url": cancel_url})
        return {"provider_subscription_id": f"cs:{s.id}", "client": {"provider": "stripe", "url": s.url}}

    def fetch_payment(self, payment_id: str) -> dict:
        pi = self.client().v1.payment_intents.retrieve(payment_id)
        return {"status": "captured" if pi.status == "succeeded" else pi.status, "amount": int(pi.amount_received),
                "currency": str(pi.currency).upper()}

    def cancel(self, sub) -> None:
        self.client().v1.subscriptions.update(sub.provider_subscription_id, params={"cancel_at_period_end": True})

    def change_plan(self, sub, new_price, immediate: bool) -> None:
        c = self.client()
        remote = c.v1.subscriptions.retrieve(sub.provider_subscription_id)
        item = remote["items"]["data"][0]["id"]
        c.v1.subscriptions.update(sub.provider_subscription_id, params={
            "items": [{"id": item, "price": new_price.provider_price_id}],
            "proration_behavior": "always_invoice" if immediate else "none"})

    def refund(self, payment, amount_minor: int) -> str:
        r = self.client().v1.refunds.create(params={"payment_intent": payment.provider_payment_id, "amount": amount_minor})
        return r.id


PROVIDERS = {"razorpay": RazorpayProvider(), "stripe": StripeProvider()}


def get(name: str):
    if name not in PROVIDERS:
        raise KeyError(name)
    return PROVIDERS[name]


def stripe_test_signature(payload: bytes, secret: str, timestamp: int | None = None) -> str:
    """Stripe-format signature header for a payload (used to replay test-mode events in tests)."""
    t = timestamp or int(time.time())
    sig = hmac.new(secret.encode(), f"{t}.".encode() + payload, hashlib.sha256).hexdigest()
    return f"t={t},v1={sig}"
