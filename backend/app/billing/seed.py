"""Create/update plans and prices from app.billing.catalog (idempotent). Run: python -m app.billing.seed"""
from __future__ import annotations

import os

from sqlalchemy import select

from app.billing.catalog import PLANS, PRICES
from app.db import session as dbs
from app.db.models import Plan, Price


def seed(db) -> dict:
    created = updated = 0
    plans = {}
    for p in PLANS:
        row = db.scalar(select(Plan).where(Plan.code == p["code"]))
        if not row:
            row = Plan(code=p["code"], name=p["name"], monthly_credits=p["monthly_credits"], limits=p["limits"])
            db.add(row)
            created += 1
        else:
            row.name, row.monthly_credits, row.limits, row.active = p["name"], p["monthly_credits"], p["limits"], True
            updated += 1
        db.flush()
        plans[p["code"]] = row
    for (code, provider, interval), (currency, amount) in PRICES.items():
        env = f"{'RAZORPAY_PLAN' if provider == 'razorpay' else 'STRIPE_PRICE'}_{code.upper()}_{interval.upper()}"
        provider_id = os.environ.get(env)
        row = db.scalar(select(Price).where(Price.plan_id == plans[code].id, Price.provider == provider,
                                            Price.interval == interval, Price.currency == currency))
        if not row:
            row = Price(plan_id=plans[code].id, provider=provider, interval=interval, currency=currency)
            db.add(row)
            created += 1
        row.amount_minor, row.active = amount, True
        if provider_id:
            row.provider_price_id = provider_id
    db.commit()
    return {"created": created, "updated": updated}


if __name__ == "__main__":
    dbs.engine()
    with dbs._factory() as db:
        print(seed(db))
