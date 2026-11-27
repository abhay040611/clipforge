import re

from fastapi.testclient import TestClient

from app.main import app
from app.services import mail

PW = "Correct-Horse-Battery-9"


def client() -> TestClient:
    return TestClient(app, base_url="http://testserver", client=("127.0.0.1", 50000))


def csrf(c: TestClient) -> dict:
    return {"X-CSRF-Token": c.cookies.get("cf_csrf") or ""}


def last_token(to: str) -> str:
    m = next(m for m in reversed(mail.OUTBOX) if m.to.lower() == to.lower() and "token=" in m.body)
    return re.search(r"token=([A-Za-z0-9_\-]+)", m.body).group(1)


def signup(c: TestClient, email: str, password: str = PW, verify: bool = True) -> None:
    r = c.post("/api/v1/auth/signup", json={"email": email, "password": password})
    assert r.status_code == 202, r.text
    if verify:
        r = c.post("/api/v1/auth/verify-email", json={"token": last_token(email)})
        assert r.status_code == 200, r.text


def login(c: TestClient, email: str, password: str = PW):
    return c.post("/api/v1/auth/login", json={"email": email, "password": password})


def user_client(email: str, verify: bool = True) -> TestClient:
    c = client()
    signup(c, email, verify=verify)
    r = login(c, email)
    assert r.status_code == 200, r.text
    return c
