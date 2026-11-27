from fastapi.testclient import TestClient
from sqlalchemy import create_engine

import app.main as main


def test_health_ok_against_migrated_db(migrated, monkeypatch):
    monkeypatch.setattr(main, "_engine", create_engine(migrated))
    r = TestClient(main.app).get("/api/v1/health")
    assert r.status_code == 200
    body = r.json()
    assert body["database"] == "ok" and body["schema_revision"]


def test_health_degraded_hides_details(monkeypatch):
    monkeypatch.setattr(main, "_engine", create_engine("postgresql+psycopg://nobody:secret@127.0.0.1:1/none", connect_args={"connect_timeout": 1}))
    r = TestClient(main.app).get("/api/v1/health")
    assert r.status_code == 503
    assert "secret" not in r.text and "127.0.0.1" not in r.text
