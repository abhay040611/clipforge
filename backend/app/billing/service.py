"""Subscriptions, payments, credits and invoices.

Rules:
- Credits are granted ONLY from a verified provider webhook - never from the browser's "payment succeeded".
- Razorpay payments are re-fetched from the Razorpay API and must be captured with the expected amount.
- One payment grants credits once (ledger idempotency key payment:<provider>:<id>), whichever events announce it.
- Webhook idempotency is in app.api.billing (unique provider event id, same transaction as the processing).
- Refunds remove the refunded share of that payment's credits, never more than the user still has.
"""
from __future__ import annotations

import math
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.billing import catalog, providers
from app.db.models import CreditAccount, Invoice, Payment, Plan, Price, Refund, Subscription, User
from app.services import credits

LIVE = ("pending", "active", "past_due")


class BillingError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _ts(epoch) -> datetime | None:
    return datetime.fromtimestamp(int(epoch), tz=timezone.utc) if epoch else None


# ------------------------------------------------------------------ plans
def current(db: Session, user_id) -> tuple[Plan, Subscription | None]:
    sub = db.scalar(select(Subscription).where(Subscription.user_id == user_id, Subscription.status.in_(("active", "past_due")))
                    .order_by(Subscription.created_at.desc()))
    plan = db.get(Plan, sub.plan_id) if sub else db.scalar(select(Plan).where(Plan.code == "free"))
    if plan is None:  # catalog not seeded yet: behave like the free plan
        p = next(x for x in catalog.PLANS if x["code"] == "free")
        plan = Plan(code="free", name="Free", monthly_credits=0, limits=p["limits"])
    return plan, sub


def limits(db: Session, user_id) -> dict:
    return current(db, user_id)[0].limits


def catalog_view(db: Session) -> list[dict]:
    out = []
    for plan in db.scalars(select(Plan).where(Plan.active.is_(True))):
        prices = db.scalars(select(Price).where(Price.plan_id == plan.id, Price.active.is_(True))).all()
        out.append({"code": plan.code, "name": plan.name, "monthly_credits": plan.monthly_credits, "limits": plan.limits,
                    "prices": [{"provider": p.provider, "interval": p.interval, "currency": p.currency,
                                "amount_minor": p.amount_minor,
                                "available": bool(p.provider_price_id) and providers.get(p.provider).configured()}
                               for p in prices]})
    order = {p["code"]: p["sort"] for p in catalog.PLANS}
    return sorted(out, key=lambda x: order.get(x["code"], 99))


def _price(db: Session, plan_code: str, interval: str, provider: str) -> tuple[Plan, Price]:
    plan = db.scalar(select(Plan).where(Plan.code == plan_code, Plan.active.is_(True)))
    if not plan or plan.code == "free":
        raise BillingError(404, "Unknown paid plan.")
    price = db.scalar(select(Price).where(Price.plan_id == plan.id, Price.provider == provider,
                                          Price.interval == interval, Price.active.is_(True)))
    if not price or not price.provider_price_id or not providers.get(provider).configured():
        raise BillingError(503, "Payments with this provider aren't set up yet.")
    return plan, price


# ------------------------------------------------------------------ user actions
def checkout(db: Session, user: User, plan_code: str, interval: str, provider: str, success_url: str,
             cancel_url: str) -> dict:
    if db.scalar(select(Subscription).where(Subscription.user_id == user.id, Subscription.status.in_(("active", "past_due")))):
        raise BillingError(409, "You already have a subscription. Change plan instead.")
    plan, price = _price(db, plan_code, interval, provider)
    try:
        r = providers.get(provider).create_checkout(user, price, plan, success_url, cancel_url)
    except providers.NotConfigured as e:
        raise BillingError(503, str(e))
    # replace any earlier abandoned checkout so a user never holds two pending subscriptions
    for old in db.scalars(select(Subscription).where(Subscription.user_id == user.id, Subscription.status == "pending")):
        old.status = "expired"
    db.flush()
    db.add(Subscription(user_id=user.id, plan_id=plan.id, price_id=price.id, provider=provider,
                        provider_subscription_id=r["provider_subscription_id"], status="pending"))
    db.commit()
    return r["client"]  # what the browser needs to open the provider's checkout; grants nothing by itself


def cancel(db: Session, user_id) -> Subscription:
    _, sub = current(db, user_id)
    if not sub:
        raise BillingError(404, "No active subscription.")
    providers.get(sub.provider).cancel(sub)
    sub.cancel_at_period_end = True  # confirmed by the provider's webhook when the period ends
    db.commit()
    return sub


def change_plan(db: Session, user_id, plan_code: str, interval: str) -> dict:
    plan_now, sub = current(db, user_id)
    if not sub:
        raise BillingError(404, "No active subscription.")
    plan, price = _price(db, plan_code, interval, sub.provider)
    if price.id == sub.price_id:
        raise BillingError(409, "You're already on this plan.")
    upgrade = plan.monthly_credits > plan_now.monthly_credits
    providers.get(sub.provider).change_plan(sub, price, immediate=upgrade)
    # The plan switch itself is applied when the provider confirms it (webhook); upgrades charge the prorated
    # difference now, downgrades take effect at the next renewal.
    return {"upgrade": upgrade, "effective": "now" if upgrade else "next renewal", "plan": plan.code}


# ------------------------------------------------------------------ payments, credits, invoices
def _invoice(db: Session, pay: Payment) -> Invoice:
    from app.core.config import get_settings
    n = db.execute(text("SELECT nextval('invoice_number_seq')")).scalar_one()
    user = db.get(User, pay.user_id)
    inv = Invoice(user_id=pay.user_id, payment_id=pay.id, number=f"CF-{datetime.now(timezone.utc):%Y}-{n:06d}",
                  amount_minor=pay.amount_minor, tax_minor=0, currency=pay.currency,
                  billing_details={"email": user.email if user else None, "seller": get_settings().invoice_seller})
    db.add(inv)
    return inv


def record_paid(db: Session, *, provider: str, provider_payment_id: str, user_id, sub: Subscription | None,
                price: Price | None, amount: int, currency: str, credits_to_grant: int, order_id: str | None = None,
                note: str = "subscription payment") -> Payment:
    """Store a verified payment and grant its credits exactly once."""
    pay = db.scalar(select(Payment).where(Payment.provider == provider, Payment.provider_payment_id == provider_payment_id))
    new = pay is None or pay.verified_at is None
    if not pay:
        pay = Payment(user_id=user_id, subscription_id=sub.id if sub else None, provider=provider,
                      provider_payment_id=provider_payment_id, provider_order_id=order_id, amount_minor=amount,
                      currency=currency, status="captured")
        db.add(pay)
        db.flush()
    pay.status, pay.verified_at = "captured", pay.verified_at or datetime.now(timezone.utc)
    if credits_to_grant > 0 and credits.grant(db, user_id, credits_to_grant, key=f"payment:{provider}:{provider_payment_id}",
                                              payment_id=pay.id, note=note):
        pay.credits_granted = credits_to_grant
    if new:  # every verified payment gets exactly one invoice, even a zero-credit proration
        _invoice(db, pay)
    return pay


def refund_processed(db: Session, *, provider: str, provider_payment_id: str, provider_refund_id: str,
                     amount: int) -> dict:
    pay = db.scalar(select(Payment).where(Payment.provider == provider, Payment.provider_payment_id == provider_payment_id))
    if not pay:
        return {"skipped": "unknown payment"}
    ref = db.scalar(select(Refund).where(Refund.provider_refund_id == provider_refund_id))
    if not ref:
        ref = Refund(payment_id=pay.id, provider_refund_id=provider_refund_id, amount_minor=amount, status="processed")
        db.add(ref)
    ref.status = "processed"
    refunded = db.scalar(select(func.coalesce(func.sum(Refund.amount_minor), 0)).where(Refund.payment_id == pay.id,
                                                                                      Refund.status == "processed")) or amount
    pay.status = "refunded" if refunded >= pay.amount_minor else "partially_refunded"
    share = math.ceil(pay.credits_granted * min(amount, pay.amount_minor) / max(1, pay.amount_minor))
    acct = db.scalar(select(CreditAccount).where(CreditAccount.user_id == pay.user_id).with_for_update())
    available = (acct.balance - acct.held) if acct else 0
    take = min(share, max(0, available))
    if take > 0:
        credits.grant(db, pay.user_id, -take, key=f"refund:{provider}:{provider_refund_id}", kind="refund",
                      payment_id=pay.id, note=f"refund of {amount} {pay.currency}")
    return {"credits_removed": take, "credits_already_used": share - take}


def _sub_status(db: Session, provider: str, provider_sub_id: str, status: str, **fields) -> Subscription | None:
    sub = db.scalar(select(Subscription).where(Subscription.provider == provider,
                                               Subscription.provider_subscription_id == provider_sub_id))
    if not sub:
        return None
    if status:
        sub.status = status
    for k, v in fields.items():
        if v is not None:
            setattr(sub, k, v)
    sub.updated_at = datetime.now(timezone.utc)
    return sub


# ------------------------------------------------------------------ Razorpay events
RZP_STATUS = {"subscription.activated": "active", "subscription.authenticated": "pending",
              "subscription.pending": "past_due", "subscription.halted": "halted",
              "subscription.cancelled": "cancelled", "subscription.completed": "expired", "subscription.resumed": "active"}


def handle_razorpay(db: Session, etype: str, event: dict) -> dict:
    p = event.get("payload", {})
    sent = (p.get("subscription") or {}).get("entity") or {}
    pent = (p.get("payment") or {}).get("entity") or {}
    if etype in RZP_STATUS and sent:
        sub = _sub_status(db, "razorpay", sent["id"], RZP_STATUS[etype], current_period_start=_ts(sent.get("current_start")),
                          current_period_end=_ts(sent.get("current_end")))
        if sub and sent.get("plan_id"):
            price = db.scalar(select(Price).where(Price.provider == "razorpay", Price.provider_price_id == sent["plan_id"]))
            if price and price.id != sub.price_id:  # plan change confirmed
                sub.price_id, sub.plan_id = price.id, price.plan_id
        if etype != "subscription.charged":
            return {"subscription": sent["id"], "status": RZP_STATUS[etype], "found": bool(sub)}
    if etype == "subscription.charged":
        sub = db.scalar(select(Subscription).where(Subscription.provider == "razorpay",
                                                   Subscription.provider_subscription_id == sent.get("id")))
        if not sub:
            raise BillingError(422, f"unknown subscription {sent.get('id')}")
        price = db.scalar(select(Price).where(Price.provider == "razorpay", Price.provider_price_id == sent.get("plan_id"))) \
            or db.get(Price, sub.price_id)
        # never trust the event body alone for money: ask Razorpay what was actually captured
        real = providers.get("razorpay").fetch_payment(pent["id"])
        if real["status"] != "captured" or real["amount"] != price.amount_minor or real["currency"] != price.currency:
            raise BillingError(422, f"payment {pent['id']} not captured for the expected amount")
        plan = db.get(Plan, price.plan_id)
        sub.status, sub.price_id, sub.plan_id = "active", price.id, plan.id
        sub.current_period_start, sub.current_period_end = _ts(sent.get("current_start")), _ts(sent.get("current_end"))
        pay = record_paid(db, provider="razorpay", provider_payment_id=pent["id"], user_id=sub.user_id, sub=sub, price=price,
                          amount=real["amount"], currency=real["currency"], order_id=pent.get("order_id"),
                          credits_to_grant=catalog.credits_for({"monthly_credits": plan.monthly_credits}, price.interval))
        return {"payment": pent["id"], "credits_granted": pay.credits_granted}
    if etype == "payment.failed":
        sub = db.scalar(select(Subscription).where(Subscription.provider == "razorpay",
                                                   Subscription.provider_subscription_id == (pent.get("subscription_id") or "")))
        uid = sub.user_id if sub else (pent.get("notes") or {}).get("user_id")
        if uid and not db.scalar(select(Payment).where(Payment.provider == "razorpay", Payment.provider_payment_id == pent["id"])):
            db.add(Payment(user_id=uuid.UUID(str(uid)), subscription_id=sub.id if sub else None, provider="razorpay",
                           provider_payment_id=pent["id"], amount_minor=int(pent.get("amount", 0)),
                           currency=pent.get("currency", "INR"), status="failed"))
        if sub and sub.status == "active":
            sub.status = "past_due"
        return {"payment_failed": pent.get("id")}
    if etype == "refund.processed":
        rent = p["refund"]["entity"]
        return refund_processed(db, provider="razorpay", provider_payment_id=rent["payment_id"],
                                provider_refund_id=rent["id"], amount=int(rent["amount"]))
    return {"ignored": etype}


# ------------------------------------------------------------------ Stripe events
STRIPE_STATUS = {"active": "active", "trialing": "active", "past_due": "past_due", "unpaid": "halted",
                 "canceled": "cancelled", "incomplete": "pending", "incomplete_expired": "expired", "paused": "halted"}


def handle_stripe(db: Session, etype: str, event: dict) -> dict:
    o = event["data"]["object"]
    if etype == "checkout.session.completed":
        sub = _sub_status(db, "stripe", f"cs:{o['id']}", "",
                          provider_subscription_id=o.get("subscription"), provider_customer_id=o.get("customer"))
        return {"linked": bool(sub), "subscription": o.get("subscription")}
    if etype == "invoice.paid":
        sub_id = o.get("subscription") or ((o.get("parent") or {}).get("subscription_details") or {}).get("subscription")
        sub = db.scalar(select(Subscription).where(Subscription.provider == "stripe", Subscription.provider_subscription_id == sub_id))
        if not sub:
            raise BillingError(422, f"unknown subscription {sub_id}")  # 500 -> Stripe retries after checkout links it
        line = (o.get("lines", {}).get("data") or [{}])[0]
        price_id = (line.get("price") or {}).get("id") or ((line.get("pricing") or {}).get("price_details") or {}).get("price")
        price = db.scalar(select(Price).where(Price.provider == "stripe", Price.provider_price_id == price_id)) or db.get(Price, sub.price_id)
        plan = db.get(Plan, price.plan_id)
        reason = o.get("billing_reason")
        full = catalog.credits_for({"monthly_credits": plan.monthly_credits}, price.interval)
        if reason == "subscription_update":  # upgrade proration: grant the difference in credits
            old_plan = db.get(Plan, sub.plan_id)
            grant = max(0, full - catalog.credits_for({"monthly_credits": old_plan.monthly_credits}, price.interval))
        else:
            if int(o.get("amount_paid", 0)) != price.amount_minor or str(o.get("currency", "")).upper() != price.currency:
                raise BillingError(422, f"invoice {o['id']} paid {o.get('amount_paid')} {o.get('currency')}, expected {price.amount_minor}")
            grant = full
        sub.status, sub.price_id, sub.plan_id = "active", price.id, plan.id
        sub.current_period_end = _ts(line.get("period", {}).get("end")) or sub.current_period_end
        pid = o.get("payment_intent") or o["id"]
        pay = record_paid(db, provider="stripe", provider_payment_id=pid, user_id=sub.user_id, sub=sub, price=price,
                          amount=int(o.get("amount_paid", 0)), currency=str(o.get("currency", "")).upper(),
                          credits_to_grant=grant, order_id=o["id"], note=f"invoice {reason}")
        return {"payment": pid, "credits_granted": pay.credits_granted}
    if etype == "invoice.payment_failed":
        sub = _sub_status(db, "stripe", o.get("subscription") or "", "past_due")
        return {"past_due": bool(sub)}
    if etype in ("customer.subscription.updated", "customer.subscription.deleted"):
        status = "cancelled" if etype.endswith("deleted") else STRIPE_STATUS.get(o.get("status"), "pending")
        items = (o.get("items") or {}).get("data") or [{}]
        sub = _sub_status(db, "stripe", o["id"], status, cancel_at_period_end=o.get("cancel_at_period_end"),
                          current_period_end=_ts(items[0].get("current_period_end") or o.get("current_period_end")))
        return {"subscription": o["id"], "status": status, "found": bool(sub)}
    if etype == "charge.refunded":
        out = {}
        for r in (o.get("refunds") or {}).get("data") or []:
            out[r["id"]] = refund_processed(db, provider="stripe", provider_payment_id=o.get("payment_intent"),
                                            provider_refund_id=r["id"], amount=int(r["amount"]))
        return out
    return {"ignored": etype}


def handle(db: Session, provider: str, etype: str, event: dict) -> dict:
    return handle_razorpay(db, etype, event) if provider == "razorpay" else handle_stripe(db, etype, event)


def admin_refund(db: Session, payment_id, amount_minor: int | None) -> Refund:
    pay = db.get(Payment, payment_id)
    if not pay or pay.status not in ("captured", "partially_refunded"):
        raise BillingError(409, "This payment can't be refunded.")
    already = db.scalar(select(func.coalesce(func.sum(Refund.amount_minor), 0)).where(Refund.payment_id == pay.id)) or 0
    amount = amount_minor or (pay.amount_minor - already)
    if amount <= 0 or already + amount > pay.amount_minor:
        raise BillingError(422, "Refund amount is more than what's left on this payment.")
    rid = providers.get(pay.provider).refund(pay, amount)
    ref = Refund(payment_id=pay.id, provider_refund_id=rid, amount_minor=amount, status="pending")
    db.add(ref)  # credits come off when the provider confirms the refund (webhook)
    db.commit()
    return ref
