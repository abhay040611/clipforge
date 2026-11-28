"""Plans and prices. PLACEHOLDER NUMBERS: the owner sets real prices, credits and limits here before launch.

Money is in minor units (paise / cents). 1 credit = 1 started minute of source analysed (see API docs).
Provider ids (Razorpay plan_..., Stripe price_...) come from the environment, never from code:
    RAZORPAY_PLAN_<CODE>_<INTERVAL>   e.g. RAZORPAY_PLAN_PRO_MONTH=plan_Nxxxx
    STRIPE_PRICE_<CODE>_<INTERVAL>    e.g. STRIPE_PRICE_PRO_YEAR=price_1Pxxxx
Run `python -m app.billing.seed` after changing this file (idempotent).
"""
from __future__ import annotations

PLANS = [
    {"code": "free", "name": "Free", "monthly_credits": 0, "sort": 0,
     "limits": {"max_source_minutes": 30, "max_clips_per_job": 6, "max_resolution": 1080, "concurrent_jobs": 1}},
    {"code": "starter", "name": "Starter", "monthly_credits": 150, "sort": 1,
     "limits": {"max_source_minutes": 90, "max_clips_per_job": 10, "max_resolution": 1080, "concurrent_jobs": 2}},
    {"code": "pro", "name": "Pro", "monthly_credits": 600, "sort": 2,
     "limits": {"max_source_minutes": 180, "max_clips_per_job": 20, "max_resolution": 1080, "concurrent_jobs": 3}},
    {"code": "business", "name": "Business", "monthly_credits": 2500, "sort": 3,
     "limits": {"max_source_minutes": 240, "max_clips_per_job": 20, "max_resolution": 1080, "concurrent_jobs": 5}},
]

# (plan, provider, interval) -> (currency, amount_minor). Yearly = 10 x monthly (2 months free).
PRICES = {
    ("starter", "razorpay", "month"): ("INR", 49900), ("starter", "razorpay", "year"): ("INR", 499000),
    ("pro", "razorpay", "month"): ("INR", 149900), ("pro", "razorpay", "year"): ("INR", 1499000),
    ("business", "razorpay", "month"): ("INR", 499900), ("business", "razorpay", "year"): ("INR", 4999000),
    ("starter", "stripe", "month"): ("USD", 900), ("starter", "stripe", "year"): ("USD", 9000),
    ("pro", "stripe", "month"): ("USD", 2400), ("pro", "stripe", "year"): ("USD", 24000),
    ("business", "stripe", "month"): ("USD", 7900), ("business", "stripe", "year"): ("USD", 79000),
}


def credits_for(plan: dict, interval: str) -> int:
    """Credits granted per paid invoice: a yearly payment grants 12 months up front."""
    return plan["monthly_credits"] * (12 if interval == "year" else 1)
