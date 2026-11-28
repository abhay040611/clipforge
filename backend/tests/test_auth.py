"""Authentication flows against the real API + Postgres + Redis."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, text

from app.services import mail
from tests.helpers import PW, client, csrf, last_token, login, signup, user_client

pytestmark = pytest.mark.usefixtures("api")


def sql(migrated, q, **kw):
    eng = create_engine(migrated)
    with eng.begin() as c:
        r = c.execute(text(q), kw)
        out = r.fetchall() if r.returns_rows else None
    eng.dispose()
    return out


def test_signup_verify_login_me_logout(migrated):
    c = client()
    signup(c, "Alice@Example.com")
    r = login(c, "alice@example.com")  # case-insensitive
    assert r.status_code == 200 and r.json()["email_verified"] is True
    assert "cf_session" in c.cookies and "cf_csrf" in c.cookies
    set_cookie = r.headers.get_list("set-cookie") if hasattr(r.headers, "get_list") else r.headers.get("set-cookie")
    assert any("cf_session" in h and "HttpOnly" in h and "SameSite=lax" in h for h in set_cookie)
    assert c.get("/api/v1/me").json()["email"] == "Alice@example.com"  # domain normalised, local part kept
    assert c.post("/api/v1/auth/logout", headers=csrf(c)).status_code == 200
    assert c.get("/api/v1/me").status_code == 401


def test_password_stored_as_argon2id_never_plaintext(migrated):
    signup(client(), "bob@example.com")
    (h,), = sql(migrated, "SELECT password_hash FROM users WHERE email = 'bob@example.com'")
    assert h.startswith("$argon2id$") and PW not in h
    (n,), = sql(migrated, "SELECT count(*) FROM auth_tokens WHERE token_hash LIKE '%-%'")
    assert n == 0  # tokens stored only as sha256 hex


def test_signup_does_not_reveal_existing_accounts():
    c = client()
    signup(c, "carol@example.com")
    r1 = c.post("/api/v1/auth/signup", json={"email": "carol@example.com", "password": PW})
    r2 = c.post("/api/v1/auth/signup", json={"email": "new-person@example.com", "password": PW})
    assert r1.status_code == r2.status_code == 202 and r1.json() == r2.json()
    assert any(m.to == "carol@example.com" and "already exists" in m.body for m in mail.OUTBOX)


@pytest.mark.parametrize("pw", ["short", "password123", "aaaaaaaaaaaa", "x" * 129])
def test_weak_passwords_rejected(pw):
    r = client().post("/api/v1/auth/signup", json={"email": "dave@example.com", "password": pw})
    assert r.status_code == 422


def test_wrong_password_and_unknown_email_look_the_same():
    c = client()
    signup(c, "erin@example.com")
    a = login(c, "erin@example.com", "Wrong-Password-123")
    b = login(c, "nobody@example.com", "Wrong-Password-123")
    assert a.status_code == b.status_code == 401 and a.json() == b.json()


def test_lockout_after_repeated_failures(migrated):
    c = client()
    signup(c, "frank@example.com")
    for _ in range(5):
        assert login(c, "frank@example.com", "Wrong-Password-123").status_code == 401
    assert login(c, "frank@example.com").status_code == 423  # even the right password is refused while locked
    # lock expires
    sql(migrated, "UPDATE users SET locked_until = now() - interval '1 minute' WHERE email = 'frank@example.com'")
    assert login(c, "frank@example.com").status_code == 200


def test_login_rate_limited_per_email():
    c = client()
    codes = [login(c, "spray@example.com", f"Guess-number-{i}").status_code for i in range(12)]
    assert codes[:10] == [401] * 10 and 429 in codes[10:]


def test_verification_token_single_use_and_expiry(migrated):
    c = client()
    signup(c, "gina@example.com", verify=False)
    tok = last_token("gina@example.com")
    assert c.post("/api/v1/auth/verify-email", json={"token": tok}).status_code == 200
    assert c.post("/api/v1/auth/verify-email", json={"token": tok}).status_code == 400
    signup(c, "hank@example.com", verify=False)
    sql(migrated, "UPDATE auth_tokens SET expires_at = now() - interval '1 second' WHERE used_at IS NULL")
    assert c.post("/api/v1/auth/verify-email", json={"token": last_token("hank@example.com")}).status_code == 400


def test_password_reset_flow_revokes_sessions():
    a = user_client("ivy@example.com")
    assert a.get("/api/v1/me").status_code == 200
    anon = client()
    r = anon.post("/api/v1/auth/forgot-password", json={"email": "ivy@example.com"})
    r2 = anon.post("/api/v1/auth/forgot-password", json={"email": "ghost@example.com"})
    assert r.status_code == r2.status_code == 202 and r.json() == r2.json()
    new_pw = "Another-Strong-Pass-42"
    tok = last_token("ivy@example.com")
    assert anon.post("/api/v1/auth/reset-password", json={"token": tok, "password": "weak"}).status_code == 422
    assert anon.post("/api/v1/auth/reset-password", json={"token": tok, "password": new_pw}).status_code == 200
    assert anon.post("/api/v1/auth/reset-password", json={"token": tok, "password": new_pw}).status_code == 400
    assert a.get("/api/v1/me").status_code == 401  # old session revoked
    assert login(client(), "ivy@example.com").status_code == 401
    assert login(client(), "ivy@example.com", new_pw).status_code == 200


def test_csrf_required_on_mutations():
    c = user_client("jack@example.com")
    assert c.post("/api/v1/projects", json={"name": "p"}).status_code == 403
    assert c.post("/api/v1/projects", json={"name": "p"}, headers={"X-CSRF-Token": "forged"}).status_code == 403
    assert c.post("/api/v1/projects", json={"name": "p"}, headers=csrf(c)).status_code == 201


def test_forged_and_expired_session_cookies_rejected(migrated):
    c = client()
    c.cookies.set("cf_session", "not-a-real-token")
    assert c.get("/api/v1/me").status_code == 401
    u = user_client("kate@example.com")
    sql(migrated, "UPDATE sessions SET expires_at = now() - interval '1 second'")
    assert u.get("/api/v1/me").status_code == 401


def test_change_password_signs_out_other_sessions():
    a = user_client("leo@example.com")
    b = client()
    assert login(b, "leo@example.com").status_code == 200
    r = a.post("/api/v1/me/password", headers=csrf(a),
               json={"current_password": PW, "new_password": "Brand-New-Secret-77"})
    assert r.status_code == 200
    assert a.get("/api/v1/me").status_code == 200 and b.get("/api/v1/me").status_code == 401


def test_delete_account_hard(migrated):
    # unverified account: no signup credits, so no credit history -> real hard delete
    c = user_client("mia@example.com", verify=False)
    c.post("/api/v1/projects", json={"name": "p"}, headers=csrf(c))
    assert c.request("DELETE", "/api/v1/me", headers=csrf(c), json={"password": "wrong", "confirm": "DELETE"}).status_code == 401
    assert c.request("DELETE", "/api/v1/me", headers=csrf(c), json={"password": PW, "confirm": "DELETE"}).status_code == 200
    assert sql(migrated, "SELECT count(*) FROM users WHERE email = 'mia@example.com'")[0][0] == 0
    assert sql(migrated, "SELECT count(*) FROM projects")[0][0] == 0
    assert sql(migrated, "SELECT count(*) FROM audit_logs WHERE action = 'account.deleted'")[0][0] == 1
    assert login(client(), "mia@example.com").status_code == 401


def test_delete_account_with_credit_history_is_anonymised(migrated):
    c = user_client("ned@example.com")
    (uid,), = sql(migrated, "SELECT id FROM users WHERE email = 'ned@example.com'")
    sql(migrated, "INSERT INTO credit_ledger (user_id, kind, delta, balance_after, held_after) "
                  "VALUES (:u, 'grant', 10, 10, 0)", u=uid)
    assert c.request("DELETE", "/api/v1/me", headers=csrf(c), json={"password": PW, "confirm": "DELETE"}).status_code == 200
    (email, status, pw), = sql(migrated, "SELECT email, status, password_hash FROM users WHERE id = :u", u=uid)
    assert email.endswith("@deleted.invalid") and status == "deleted" and pw is None
    assert login(client(), "ned@example.com").status_code == 401
    # the address can be used again for a new account
    signup(client(), "ned@example.com")


def test_google_disabled_without_config(monkeypatch):
    from app.core.config import get_settings
    monkeypatch.setattr(get_settings(), "google_client_id", None)
    assert client().get("/api/v1/auth/google/start", follow_redirects=False).status_code == 404


def _google_flow(monkeypatch, claims_patch=None, tamper_state=False):
    import base64
    import json
    import urllib.parse

    from app.api import google
    from app.core.config import get_settings
    c = client()
    r = c.get("/api/v1/auth/google/start", follow_redirects=False)
    assert r.status_code == 302
    q = urllib.parse.parse_qs(urllib.parse.urlparse(r.headers["location"]).query)
    assert q["code_challenge_method"] == ["S256"] and q["client_id"] == [get_settings().google_client_id]
    claims = {"iss": "https://accounts.google.com", "aud": get_settings().google_client_id,
              "exp": (datetime.now(timezone.utc) + timedelta(minutes=5)).timestamp(), "nonce": q["nonce"][0],
              "sub": "google-sub-1", "email": "olga@example.com", "email_verified": True, "name": "Olga"}
    claims.update(claims_patch or {})
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    monkeypatch.setattr(google, "exchange_code", lambda code, verifier: {"id_token": f"h.{body}.s"})
    state = "tampered" if tamper_state else q["state"][0]
    return c, c.get(f"/api/v1/auth/google/callback?code=abc&state={state}", follow_redirects=False)


def test_google_login_creates_verified_account(monkeypatch):
    c, r = _google_flow(monkeypatch)
    assert r.status_code == 302 and r.headers["location"].endswith("/dashboard")
    me = c.get("/api/v1/me").json()
    assert me["email"] == "olga@example.com" and me["email_verified"] and not me["has_password"]


@pytest.mark.parametrize("patch", [{"aud": "someone-else"}, {"iss": "https://evil.example.com"},
                                   {"email_verified": False}, {"nonce": "replayed"},
                                   {"exp": 1000}])
def test_google_rejects_bad_id_tokens(monkeypatch, patch):
    _, r = _google_flow(monkeypatch, patch)
    assert r.status_code == 400


def test_google_rejects_state_mismatch(monkeypatch):
    _, r = _google_flow(monkeypatch, tamper_state=True)
    assert r.status_code == 400


def test_signup_credits_granted_once_on_verification(migrated):
    c = user_client("pia@example.com")
    assert c.get("/api/v1/credits").json()["available"] == 30
    (uid,), = sql(migrated, "SELECT id FROM users WHERE email = 'pia@example.com'")
    from app.api.auth import grant_signup_credits
    from app.db import session as dbs
    from app.db.models import User
    with dbs._factory() as db:  # a second verification path (e.g. Google link) must not grant again
        grant_signup_credits(db, db.get(User, uid))
        db.commit()
    assert c.get("/api/v1/credits").json()["available"] == 30


def test_google_cannot_inherit_an_attackers_unverified_account(monkeypatch, migrated):
    """Security review finding (pre-account hijacking): an attacker signs up with the victim's email and a known
    password and never verifies it; when the victim signs in with Google, the attacker's password must stop working."""
    attacker = client()
    signup(attacker, "olga@example.com", password="Attacker-Chosen-Pass-1", verify=False)
    assert login(attacker, "olga@example.com", "Attacker-Chosen-Pass-1").status_code == 200  # unverified login works
    assert attacker.get("/api/v1/me").status_code == 200
    victim, r = _google_flow(monkeypatch)  # Google account for olga@example.com
    assert r.status_code == 302
    me = victim.get("/api/v1/me").json()
    assert me["email_verified"] and not me["has_password"]
    assert attacker.get("/api/v1/me").status_code == 401                              # attacker's session revoked
    assert login(client(), "olga@example.com", "Attacker-Chosen-Pass-1").status_code == 401  # password gone
    assert victim.get("/api/v1/credits").json()["available"] == 30
    assert sql(migrated, "SELECT count(*) FROM audit_logs WHERE action='auth.unverified_credentials_cleared'")[0][0] == 1


def test_google_links_to_a_verified_account_and_keeps_its_password(monkeypatch):
    owner = client()
    signup(owner, "olga@example.com")  # verified
    victim, r = _google_flow(monkeypatch)
    assert r.status_code == 302 and victim.get("/api/v1/me").json()["has_password"]
    assert login(client(), "olga@example.com").status_code == 200
