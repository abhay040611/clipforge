"""Billing API: plans, checkout, subscription management, invoices, provider webhooks, admin billing."""
from __future__ import annotations

import html
import logging
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session as DB

from app.api.deps import client_ip, current_user, require_role, verified_user
from app.billing import providers, service
from app.core import ratelimit
from app.core.config import get_settings
from app.db.models import Invoice, Payment, PaymentEvent, Plan, Refund, Subscription, User
from app.db.session import get_db
from app.services import credits
from app.services.audit import audit

router = APIRouter(prefix="/api/v1", tags=["billing"])
log = logging.getLogger("clipforge.billing")
Interval = Literal["month", "year"]
Provider = Literal["razorpay", "stripe"]


class CheckoutIn(BaseModel):
    plan: str
    interval: Interval = "month"
    provider: Provider = "razorpay"


class ChangeIn(BaseModel):
    plan: str
    interval: Interval = "month"


class RefundIn(BaseModel):
    amount_minor: int | None = None
    reason: str


def _err(e: service.BillingError):
    raise HTTPException(e.status, str(e))


# ------------------------------------------------------------------ user
@router.get("/billing/plans")
def plans(db: DB = Depends(get_db)):
    return {"plans": service.catalog_view(db),
            "providers": {name: p.configured() for name, p in providers.PROVIDERS.items()}}


@router.get("/billing/subscription")
def my_subscription(user: User = Depends(current_user), db: DB = Depends(get_db)):
    plan, sub = service.current(db, user.id)
    pending = db.scalar(select(Subscription).where(Subscription.user_id == user.id, Subscription.status == "pending"))
    return {"plan": {"code": plan.code, "name": plan.name, "monthly_credits": plan.monthly_credits, "limits": plan.limits},
            "subscription": None if not sub else {
                "provider": sub.provider, "status": sub.status, "cancel_at_period_end": sub.cancel_at_period_end,
                "current_period_end": sub.current_period_end.isoformat() if sub.current_period_end else None},
            "pending_checkout": bool(pending), "credits": credits.balance(db, user.id)}


@router.post("/billing/checkout")
def checkout(body: CheckoutIn, request: Request, user: User = Depends(verified_user), db: DB = Depends(get_db)):
    """Opens the provider's checkout. Paying there grants nothing by itself: credits arrive with the verified webhook."""
    ratelimit.hit("checkout-user", str(user.id), limit=20, window_s=3600)
    s = get_settings()
    try:
        out = service.checkout(db, user, body.plan, body.interval, body.provider,
                               success_url=f"{s.app_base_url}/billing?checkout=done",
                               cancel_url=f"{s.app_base_url}/billing?checkout=cancelled")
    except service.BillingError as e:
        _err(e)
    audit(db, "billing.checkout", user.id, "plan", body.plan, client_ip(request), provider=body.provider, interval=body.interval)
    db.commit()
    return out


@router.post("/billing/cancel")
def cancel(request: Request, user: User = Depends(verified_user), db: DB = Depends(get_db)):
    try:
        sub = service.cancel(db, user.id)
    except service.BillingError as e:
        _err(e)
    audit(db, "billing.cancel", user.id, "subscription", sub.id, client_ip(request))
    db.commit()
    return {"status": "cancels at period end",
            "current_period_end": sub.current_period_end.isoformat() if sub.current_period_end else None}


@router.post("/billing/change-plan")
def change_plan(body: ChangeIn, request: Request, user: User = Depends(verified_user), db: DB = Depends(get_db)):
    try:
        out = service.change_plan(db, user.id, body.plan, body.interval)
    except service.BillingError as e:
        _err(e)
    audit(db, "billing.change_plan", user.id, "plan", body.plan, client_ip(request), **out)
    db.commit()
    return out


@router.get("/billing/invoices")
def invoices(user: User = Depends(current_user), db: DB = Depends(get_db)):
    rows = db.scalars(select(Invoice).where(Invoice.user_id == user.id).order_by(Invoice.issued_at.desc()))
    return [{"id": str(i.id), "number": i.number, "amount_minor": i.amount_minor, "currency": i.currency,
             "issued_at": i.issued_at.isoformat()} for i in rows]


@router.get("/billing/invoices/{invoice_id}", response_class=HTMLResponse)
def invoice_html(invoice_id: uuid.UUID, user: User = Depends(current_user), db: DB = Depends(get_db)):
    """Printable invoice (browser 'Save as PDF'). Seller details come from INVOICE_SELLER."""
    inv = db.scalar(select(Invoice).where(Invoice.id == invoice_id, Invoice.user_id == user.id))
    if not inv:
        raise HTTPException(404, "Not found.")
    pay = db.get(Payment, inv.payment_id) if inv.payment_id else None
    seller = inv.billing_details.get("seller") or {}
    amt = f"{inv.currency} {inv.amount_minor / 100:,.2f}"
    e = html.escape
    page = f"""<!doctype html><meta charset="utf-8"><title>Invoice {e(inv.number)}</title>
<style>body{{font:14px system-ui;margin:40px;color:#111}}table{{border-collapse:collapse;width:100%;margin-top:24px}}
td,th{{border-bottom:1px solid #ddd;padding:8px;text-align:left}}.r{{text-align:right}}</style>
<h1>Invoice {e(inv.number)}</h1>
<p><b>{e(seller.get('name', 'ClipForge AI'))}</b><br>{e(seller.get('address', ''))}<br>{e(seller.get('tax_id', ''))}</p>
<p>Billed to: {e(inv.billing_details.get('email') or '')}<br>Date: {inv.issued_at:%Y-%m-%d}<br>
Payment: {e(pay.provider if pay else '')} {e(pay.provider_payment_id if pay else '')}</p>
<table><tr><th>Description</th><th class="r">Amount</th></tr>
<tr><td>ClipForge AI subscription</td><td class="r">{e(amt)}</td></tr>
<tr><th>Total</th><th class="r">{e(amt)}</th></tr></table>"""
    return HTMLResponse(page, headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})


# ------------------------------------------------------------------ webhooks
@router.post("/webhooks/{provider}", include_in_schema=False)
async def webhook(provider: str, request: Request, db: DB = Depends(get_db)):
    if provider not in providers.PROVIDERS:
        raise HTTPException(404, "Not found.")
    raw = await request.body()
    try:
        event_id, etype, event = providers.get(provider).verify_webhook(raw, request.headers)
    except providers.InvalidSignature as e:
        audit(db, "billing.webhook_rejected", None, "provider", provider, client_ip(request), reason=str(e)[:120])
        db.commit()
        raise HTTPException(400, "Invalid signature.")
    # Store + process in ONE transaction. The unique (provider, event id) makes duplicates no-ops; a failure rolls
    # everything back so the provider's retry gets a clean second attempt.
    inserted = db.execute(insert(PaymentEvent).values(provider=provider, provider_event_id=event_id, event_type=etype,
                                                      signature_ok=True, payload=event)
                          .on_conflict_do_nothing(constraint="uq_payment_events_provider_event")
                          .returning(PaymentEvent.id)).scalar_one_or_none()
    if inserted is None:
        db.rollback()
        return {"status": "duplicate"}
    try:
        result = service.handle(db, provider, etype, event)
        db.execute(PaymentEvent.__table__.update().where(PaymentEvent.id == inserted).values(processed_at=func.now()))
        db.commit()
    except Exception as e:  # noqa: BLE001
        db.rollback()
        log.error("webhook %s %s %s failed: %s", provider, etype, event_id, e)
        audit(db, "billing.webhook_failed", None, "provider", provider, client_ip(request), event=etype,
              error=str(e)[:200])
        db.commit()
        raise HTTPException(500, "Processing failed; the provider will retry.")
    return {"status": "processed", "result": result}


# ------------------------------------------------------------------ admin billing
admin_only = require_role("admin")


@router.get("/admin/billing/summary")
def billing_summary(_: User = Depends(require_role("admin", "support")), db: DB = Depends(get_db)):
    active = db.execute(select(Plan.code, func.count()).join(Subscription, Subscription.plan_id == Plan.id)
                        .where(Subscription.status.in_(("active", "past_due"))).group_by(Plan.code)).all()
    revenue = db.execute(select(Payment.currency, func.sum(Payment.amount_minor))
                         .where(Payment.status.in_(("captured", "partially_refunded")),
                                Payment.created_at >= func.now() - func.make_interval(0, 0, 0, 30))
                         .group_by(Payment.currency)).all()
    refunded = db.execute(select(Payment.currency, func.sum(Refund.amount_minor)).join(Payment, Payment.id == Refund.payment_id)
                          .where(Refund.status == "processed").group_by(Payment.currency)).all()
    return {"active_subscriptions": dict(active),
            "past_due": db.scalar(select(func.count()).select_from(Subscription).where(Subscription.status == "past_due")),
            "revenue_30d_minor": dict(revenue), "refunded_minor": dict(refunded),
            "failed_payments_30d": db.scalar(select(func.count()).select_from(Payment).where(
                Payment.status == "failed", Payment.created_at >= func.now() - func.make_interval(0, 0, 0, 30))),
            "webhooks_failed_unprocessed": db.scalar(select(func.count()).select_from(PaymentEvent).where(
                PaymentEvent.processed_at.is_(None)))}


@router.get("/admin/payments")
def admin_payments(limit: int = 100, _: User = Depends(require_role("admin", "support")), db: DB = Depends(get_db)):
    rows = db.execute(select(Payment, User.email).join(User, User.id == Payment.user_id)
                      .order_by(Payment.created_at.desc()).limit(max(1, min(limit, 500)))).all()
    return [{"id": str(p.id), "email": email, "provider": p.provider, "provider_payment_id": p.provider_payment_id,
             "amount_minor": p.amount_minor, "currency": p.currency, "status": p.status,
             "credits_granted": p.credits_granted, "verified": p.verified_at is not None,
             "created_at": p.created_at.isoformat()} for p, email in rows]


@router.post("/admin/payments/{payment_id}/refund")
def admin_refund(payment_id: uuid.UUID, body: RefundIn, request: Request, actor: User = Depends(admin_only),
                 db: DB = Depends(get_db)):
    if not body.reason.strip():
        raise HTTPException(422, "A reason is required.")
    try:
        ref = service.admin_refund(db, payment_id, body.amount_minor)
    except service.BillingError as e:
        _err(e)
    audit(db, "admin.refund", actor.id, "payment", payment_id, client_ip(request), amount=ref.amount_minor,
          reason=body.reason[:200])
    db.commit()
    return {"refund_id": ref.provider_refund_id, "amount_minor": ref.amount_minor, "status": ref.status}
