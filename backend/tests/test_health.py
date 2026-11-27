from fastapi.testclient import TestClient

from app.db import session as dbs
from app.main import app


def test_health_ok_against_migrated_db(migrated):
    dbs.configure(migrated)
    r = TestClient(app).get("/api/v1/health")
    assert r.status_code == 200
    body = r.json()
    assert body["database"] == "ok" and body["schema_revision"]


def test_health_degraded_hides_details(migrated):
    dbs.configure("postgresql+psycopg://nobody:secret@127.0.0.1:1/none")
    try:
        r = TestClient(app).get("/api/v1/health")
        assert r.status_code == 503
        assert "secret" not in r.text and "127.0.0.1" not in r.text
    finally:
        dbs.configure(migrated)
