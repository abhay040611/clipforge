"""Phase 9: subscriptions, payments, credits, webhooks.

Webhooks are replayed exactly as the providers send them, signed with test secrets using each provider's real
algorithm (Razorpay HMAC-SHA256 of the raw body; Stripe timestamped v1 signature). Only OUTBOUND provider API calls
(create checkout, fetch payment, cancel, change plan, refund) are replaced by a recording fake - there are no
provider keys on this machine.
"""
import hashlib
import hmac
import json
import threading
import time
import uuid

import pytest
from sqlalchemy import create_engine, text

from app.billing import providers, seed
from app.billing.providers import stripe_test_signature
from app.db import session as dbs
from tests.helpers import client, csrf, user_client

pytestmark = pytest.mark.usefixtures("api")
RZP_SECRET, STRIPE_SECRET = "whsec_rzp_test", "whsec_stripe_test"


class FakeCalls:
    def __init__(self):
        self.calls, self.payments = [], {}


@pytest.fixture()
def billing(monkeypatch, migrated):
    from app.core.config import get_settings
    s = get_settings()
    for k, v in {"razorpay_key_id": "rzp_test_key", "razorpay_key_secret": "x", "razorpay_webhook_secret": RZP_SECRET,
                 "stripe_secret_key": "sk_test_x", "stripe_webhook_secret": STRIPE_SECRET}.items():
        monkeypatch.setattr(s, k, v if k == "razorpay_key_id" else __import__("pydantic").SecretStr(v))
    for code in ("starter", "pro", "business"):
        for iv in ("month", "year"):
            monkeypatch.setenv(f"RAZORPAY_PLAN_{code.upper()}_{iv.upper()}", f"plan_{code}_{iv}")
            monkeypatch.setenv(f"STRIPE_PRICE_{code.upper()}_{iv.upper()}", f"price_{code}_{iv}")
    with dbs._factory() as db:
        seed.seed(db)
    fake = FakeCalls()
    rzp, st = providers.PROVIDERS["razorpay"], providers.PROVIDERS["stripe"]

    def rzp_checkout(user, price, plan, ok, cancel):
        sid = f"sub_rzp_{uuid.uuid4().hex[:8]}"
        fake.calls.append(("rzp_checkout", plan.code, price.interval))
        return {"provider_subscription_id": sid, "client": {"provider": "razorpay", "key_id": "rzp_test_key", "subscription_id": sid}}

    def st_checkout(user, price, plan, ok, cancel):
        cs = f"cs_test_{uuid.uuid4().hex[:8]}"
        fake.calls.append(("stripe_checkout", plan.code, price.interval))
        return {"provider_subscription_id": f"cs:{cs}", "client": {"provider": "stripe", "url": f"https://checkout.stripe.test/{cs}"}}

    monkeypatch.setattr(rzp, "create_checkout", rzp_checkout)
    monkeypatch.setattr(st, "create_checkout", st_checkout)
    monkeypatch.setattr(rzp, "fetch_payment", lambda pid: fake.payments[pid])
    for p in (rzp, st):
        monkeypatch.setattr(p, "cancel", lambda sub, _n=p.name: fake.calls.append((f"{_n}_cancel", sub.provider_subscription_id)))
        monkeypatch.setattr(p, "change_plan", lambda sub, price, immediate, _n=p.name: fake.calls.append((f"{_n}_change", price.provider_price_id, immediate)))
        monkeypatch.setattr(p, "refund", lambda pay, amount, _n=p.name: (fake.calls.append((f"{_n}_refund", amount)), f"rfnd_{uuid.uuid4().hex[:6]}")[1])
    return fake


def sql(migrated, q, **kw):
    eng = create_engine(migrated)
    with eng.begin() as c:
        r = c.execute(text(q), kw)
        rows = r.fetchall() if r.returns_rows else None
    eng.dispose()
    return rows


def rzp_post(event: dict, event_id: str | None = None, secret: str = RZP_SECRET, raw: bytes | None = None):
    body = raw or json.dumps(event).encode()
    sig = hmac.new(secret.encode(), json.dumps(event).encode() if raw else body, hashlib.sha256).hexdigest()
    return client().post("/api/v1/webhooks/razorpay", content=body, headers={
        "Content-Type": "application/json", "X-Razorpay-Signature": sig, "X-Razorpay-Event-Id": event_id or uuid.uuid4().hex})


def stripe_post(event: dict, secret: str = STRIPE_SECRET, ts: int | None = None):
    body = json.dumps(event).encode()
    return client().post("/api/v1/webhooks/stripe", content=body, headers={
        "Content-Type": "application/json", "Stripe-Signature": stripe_test_signature(body, secret, ts)})


def rzp_event(etype, sub_id, plan_id="plan_pro_month", payment=None, status="active", **extra):
    payload = {"subscription": {"entity": {"id": sub_id, "plan_id": plan_id, "status": status,
                                           "current_start": int(time.time()), "current_end": int(time.time()) + 30 * 86400}}}
    if payment:
        payload["payment"] = {"entity": payment}
    payload.update(extra)
    return {"entity": "event", "event": etype, "contains": list(payload), "payload": payload, "created_at": int(time.time())}


def subscribe_rzp(c, fake, plan="pro", interval="month"):
    r = c.post("/api/v1/billing/checkout", headers=csrf(c), json={"plan": plan, "interval": interval, "provider": "razorpay"})
    assert r.status_code == 200, r.text
    return r.json()["subscription_id"]


def balance(c):
    return c.get("/api/v1/credits").json()


# ------------------------------------------------------------------ exit criteria
def test_frontend_success_without_webhook_grants_nothing(billing):
    c = user_client("fe@example.com")
    sid = subscribe_rzp(c, billing)
    assert billing.calls == [("rzp_checkout", "pro", "month")]
    # the browser would now show "payment successful" - but nothing it can send grants credits:
    handler = {"razorpay_payment_id": "pay_fake", "razorpay_subscription_id": sid, "razorpay_signature": "deadbeef"}
    assert c.post("/api/v1/webhooks/razorpay", json=handler).status_code == 400  # unsigned
    for path in ("/billing/confirm", "/billing/success", "/billing/activate"):
        assert c.post(f"/api/v1{path}", headers=csrf(c), json=handler).status_code in (404, 405)
    s = c.get("/api/v1/billing/subscription").json()
    assert s["plan"]["code"] == "free" and s["pending_checkout"] and s["subscription"] is None
    assert balance(c)["balance"] == 30


def test_verified_charge_grants_once_replays_are_noops(billing, migrated):
    c = user_client("pay@example.com")
    sid = subscribe_rzp(c, billing)
    billing.payments["pay_1"] = {"status": "captured", "amount": 149900, "currency": "INR"}
    ev = rzp_event("subscription.charged", sid, payment={"id": "pay_1", "amount": 149900, "currency": "INR", "status": "captured"})
    r = rzp_post(ev, "evt_1")
    assert r.status_code == 200 and r.json()["result"]["credits_granted"] == 600, r.text
    assert balance(c)["balance"] == 630
    s = c.get("/api/v1/billing/subscription").json()
    assert s["plan"]["code"] == "pro" and s["subscription"]["status"] == "active"
    # 1) the same delivery again (provider retry) -> duplicate, nothing happens
    assert rzp_post(ev, "evt_1").json() == {"status": "duplicate"}
    # 2) the same payment announced by a different event id -> processed, but credits are not granted twice
    assert rzp_post(ev, "evt_2").status_code == 200
    assert balance(c)["balance"] == 630
    inv = c.get("/api/v1/billing/invoices").json()
    assert len(inv) == 1 and inv[0]["number"].startswith("CF-") and inv[0]["amount_minor"] == 149900
    assert sql(migrated, "SELECT count(*) FROM payment_events")[0][0] == 2


def test_concurrent_duplicate_deliveries_credit_once(billing):
    c = user_client("race@example.com")
    sid = subscribe_rzp(c, billing)
    billing.payments["pay_r"] = {"status": "captured", "amount": 149900, "currency": "INR"}
    ev = rzp_event("subscription.charged", sid, payment={"id": "pay_r", "amount": 149900, "currency": "INR"})
    out, barrier = [], threading.Barrier(6)

    def go():
        barrier.wait()
        out.append(rzp_post(ev, "evt_race").json().get("status"))
    ts = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(out) == ["duplicate"] * 5 + ["processed"]
    assert balance(c)["balance"] == 630


def test_forged_or_tampered_webhooks_rejected(billing, migrated):
    c = user_client("forge@example.com")
    sid = subscribe_rzp(c, billing)
    billing.payments["pay_f"] = {"status": "captured", "amount": 149900, "currency": "INR"}
    ev = rzp_event("subscription.charged", sid, payment={"id": "pay_f", "amount": 149900, "currency": "INR"})
    assert rzp_post(ev, secret="attacker-guess").status_code == 400
    tampered = json.dumps({**ev, "event": "subscription.charged", "extra": "x"}).encode()
    assert rzp_post(ev, raw=tampered).status_code == 400  # signature of a different body
    assert stripe_post({"id": "evt_s", "type": "invoice.paid", "data": {"object": {}}}, secret="nope").status_code == 400
    assert stripe_post({"id": "evt_old", "type": "invoice.paid", "data": {"object": {}}}, ts=int(time.time()) - 3600).status_code == 400
    assert balance(c)["balance"] == 30
    assert sql(migrated, "SELECT count(*) FROM payment_events")[0][0] == 0
    assert sql(migrated, "SELECT count(*) FROM audit_logs WHERE action = 'billing.webhook_rejected'")[0][0] == 4


def test_amount_mismatch_never_grants_and_retry_works(billing):
    c = user_client("mis@example.com")
    sid = subscribe_rzp(c, billing)
    billing.payments["pay_m"] = {"status": "captured", "amount": 49900, "currency": "INR"}  # starter amount, pro plan
    ev = rzp_event("subscription.charged", sid, payment={"id": "pay_m", "amount": 149900, "currency": "INR"})
    assert rzp_post(ev, "evt_m").status_code == 500  # provider will retry
    assert balance(c)["balance"] == 30
    billing.payments["pay_m"] = {"status": "captured", "amount": 149900, "currency": "INR"}  # e.g. after investigation
    assert rzp_post(ev, "evt_m").json()["status"] == "processed"  # the failed attempt left nothing behind
    assert balance(c)["balance"] == 630


# ------------------------------------------------------------------ lifecycle
def _active_pro(c, billing, pid="pay_a"):
    sid = subscribe_rzp(c, billing)
    billing.payments[pid] = {"status": "captured", "amount": 149900, "currency": "INR"}
    assert rzp_post(rzp_event("subscription.charged", sid, payment={"id": pid, "amount": 149900, "currency": "INR"})).status_code == 200
    return sid


def test_failed_payment_cancel_and_renewal(billing):
    c = user_client("life@example.com")
    sid = _active_pro(c, billing)
    assert c.post("/api/v1/billing/checkout", headers=csrf(c), json={"plan": "pro", "provider": "razorpay"}).status_code == 409
    # renewal fails -> past due (still on Pro while the provider retries)
    rzp_post({"entity": "event", "event": "payment.failed", "payload": {"payment": {"entity": {
        "id": "pay_fail", "amount": 149900, "currency": "INR", "status": "failed", "subscription_id": sid}}}})
    s = c.get("/api/v1/billing/subscription").json()
    assert s["subscription"]["status"] == "past_due" and s["plan"]["code"] == "pro"
    # retry succeeds next month -> active again, another 600 credits
    billing.payments["pay_renew"] = {"status": "captured", "amount": 149900, "currency": "INR"}
    rzp_post(rzp_event("subscription.charged", sid, payment={"id": "pay_renew", "amount": 149900, "currency": "INR"}))
    assert balance(c)["balance"] == 1230 and c.get("/api/v1/billing/subscription").json()["subscription"]["status"] == "active"
    # cancel at period end, then the provider confirms
    r = c.post("/api/v1/billing/cancel", headers=csrf(c))
    assert r.status_code == 200 and ("razorpay_cancel", sid) in billing.calls
    assert c.get("/api/v1/billing/subscription").json()["subscription"]["cancel_at_period_end"]
    rzp_post(rzp_event("subscription.cancelled", sid, status="cancelled"))
    s = c.get("/api/v1/billing/subscription").json()
    assert s["plan"]["code"] == "free" and s["subscription"] is None
    assert balance(c)["balance"] == 1230  # paid credits stay


def test_change_plan_upgrade_now_downgrade_later(billing):
    c = user_client("chg@example.com")
    sid = _active_pro(c, billing)
    up = c.post("/api/v1/billing/change-plan", headers=csrf(c), json={"plan": "business"}).json()
    assert up == {"upgrade": True, "effective": "now", "plan": "business"}
    assert ("razorpay_change", "plan_business_month", True) in billing.calls
    down = c.post("/api/v1/billing/change-plan", headers=csrf(c), json={"plan": "starter"}).json()
    assert down["upgrade"] is False and ("razorpay_change", "plan_starter_month", False) in billing.calls
    # the switch applies when Razorpay confirms it
    rzp_post(rzp_event("subscription.activated", sid, plan_id="plan_business_month"))
    assert c.get("/api/v1/billing/subscription").json()["plan"]["code"] == "business"


def test_refund_removes_unused_credits_only(billing, migrated):
    c, adm = user_client("ref@example.com"), user_client("adm@example.com")
    sql(migrated, "UPDATE users SET role='admin' WHERE email='adm@example.com'")
    _active_pro(c, billing, "pay_ref")
    (pid,), = sql(migrated, "SELECT id FROM payments WHERE provider_payment_id='pay_ref'")
    assert c.post(f"/api/v1/admin/payments/{pid}/refund", headers=csrf(c), json={"reason": "x"}).status_code == 403
    # the user spends 500 of their 630 credits first
    (uid,), = sql(migrated, "SELECT id FROM users WHERE email='ref@example.com'")
    from app.services import credits as cr
    with dbs._factory() as db:
        cr.grant(db, uid, -500, key="spent", kind="admin_adjust", note="simulate usage")
        db.commit()
    r = adm.post(f"/api/v1/admin/payments/{pid}/refund", headers=csrf(adm), json={"reason": "customer request"})
    assert r.status_code == 200 and r.json()["status"] == "pending" and r.json()["amount_minor"] == 149900
    assert balance(c)["balance"] == 130  # nothing removed until the provider confirms
    rid = r.json()["refund_id"]
    out = rzp_post({"entity": "event", "event": "refund.processed", "payload": {"refund": {"entity": {
        "id": rid, "payment_id": "pay_ref", "amount": 149900, "status": "processed"}}}}).json()
    assert out["result"] == {"credits_removed": 130, "credits_already_used": 470}
    assert balance(c)["balance"] == 0
    assert sql(migrated, "SELECT status FROM payments WHERE provider_payment_id='pay_ref'")[0][0] == "refunded"
    assert adm.post(f"/api/v1/admin/payments/{pid}/refund", headers=csrf(adm), json={"reason": "again"}).status_code == 409


def test_stripe_flow(billing):
    c = user_client("stripe@example.com")
    r = c.post("/api/v1/billing/checkout", headers=csrf(c), json={"plan": "starter", "interval": "year", "provider": "stripe"})
    url = r.json()["url"]
    cs = url.rsplit("/", 1)[1]
    assert stripe_post({"id": "evt_c", "type": "checkout.session.completed", "data": {"object": {
        "id": cs, "subscription": "sub_st_1", "customer": "cus_1"}}}).json()["result"]["linked"]
    inv = {"id": "evt_i", "type": "invoice.paid", "data": {"object": {
        "id": "in_1", "subscription": "sub_st_1", "payment_intent": "pi_1", "amount_paid": 9000, "currency": "usd",
        "billing_reason": "subscription_create", "lines": {"data": [{"price": {"id": "price_starter_year"},
                                                                     "period": {"end": int(time.time()) + 365 * 86400}}]}}}}
    assert stripe_post(inv).json()["result"]["credits_granted"] == 1800  # 150/month x 12, granted for the year
    assert stripe_post(inv).json() == {"status": "duplicate"}
    assert balance(c)["balance"] == 1830
    stripe_post({"id": "evt_f", "type": "invoice.payment_failed", "data": {"object": {"id": "in_2", "subscription": "sub_st_1"}}})
    assert c.get("/api/v1/billing/subscription").json()["subscription"]["status"] == "past_due"
    stripe_post({"id": "evt_d", "type": "customer.subscription.deleted", "data": {"object": {"id": "sub_st_1", "status": "canceled"}}})
    assert c.get("/api/v1/billing/subscription").json()["plan"]["code"] == "free"
    bad = {**inv, "id": "evt_i2", "data": {"object": {**inv["data"]["object"], "id": "in_3", "payment_intent": "pi_3", "amount_paid": 100}}}
    assert stripe_post(bad).status_code == 500 and balance(c)["balance"] == 1830  # wrong amount never grants


def test_plan_limits_and_catalog(billing, migrated):
    c = user_client("lim@example.com")
    pl = client().get("/api/v1/billing/plans").json()
    assert [p["code"] for p in pl["plans"]] == ["free", "starter", "pro", "business"]
    assert all(pr["available"] for p in pl["plans"] for pr in p["prices"])
    sql(migrated, "UPDATE plans SET limits = jsonb_set(limits, '{max_source_minutes}', '0') WHERE code='free'")
    from tests.test_jobs import speech_video as _  # noqa: F401
    import subprocess
    import tempfile
    from pathlib import Path
    vid = Path(tempfile.mkdtemp()) / "v.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=30:duration=3", "-f", "lavfi",
                    "-i", "sine=duration=3", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(vid)], check=True)
    from tests.test_jobs import uploaded
    aid = uploaded(c, vid)
    r = c.post("/api/v1/jobs", headers=csrf(c), json={"kind": "analyze", "asset_id": aid})
    assert r.status_code == 403 and "plan allows" in r.text
    r = c.post("/api/v1/jobs", headers=csrf(c), json={"kind": "moments", "asset_id": aid, "count": 20})
    assert r.status_code == 202  # capped to the plan's clips-per-run limit rather than refused
    (cnt,), = sql(migrated, "SELECT (params->>'count')::int FROM jobs WHERE id = :j", j=r.json()["id"])
    assert cnt == 6


def test_not_configured_and_admin_rbac(monkeypatch, billing, migrated):
    from app.core.config import get_settings
    monkeypatch.setattr(get_settings(), "razorpay_key_id", None)
    c, adm = user_client("nc@example.com"), user_client("boss@example.com")
    r = c.post("/api/v1/billing/checkout", headers=csrf(c), json={"plan": "pro", "provider": "razorpay"})
    assert r.status_code == 503 and "aren't set up" in r.text
    assert client().get("/api/v1/billing/plans").json()["providers"]["razorpay"] is False
    assert c.get("/api/v1/admin/billing/summary").status_code == 403
    sql(migrated, "UPDATE users SET role='admin' WHERE email='boss@example.com'")
    s = adm.get("/api/v1/admin/billing/summary").json()
    assert set(s) >= {"active_subscriptions", "revenue_30d_minor", "failed_payments_30d", "past_due"}


def test_invoice_page_is_owner_only_and_escaped(billing, migrated):
    c, other = user_client("inv@example.com"), user_client("nosy@example.com")
    _active_pro(c, billing, "pay_inv")
    inv = c.get("/api/v1/billing/invoices").json()[0]
    page = c.get(f"/api/v1/billing/invoices/{inv['id']}")
    assert page.status_code == 200 and inv["number"] in page.text and "INR 1,499.00" in page.text
    assert "default-src 'none'" in page.headers["content-security-policy"]
    assert other.get(f"/api/v1/billing/invoices/{inv['id']}").status_code == 404
