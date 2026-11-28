"""Phase 12: metrics and error reporting. Real HTTP for the Sentry-protocol server."""
import gzip
import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.core.config import get_settings
from tests.helpers import client, csrf, user_client
from tests.test_jobs import sql

pytestmark = pytest.mark.usefixtures("api")


def _metrics(c, **kw):
    return c.get("/metrics", **kw)


def test_metrics_labels_are_route_templates_and_job_states_are_counted(migrated):
    c = user_client("metrics@example.com")
    pid = c.post("/api/v1/projects", json={"name": "m"}, headers=csrf(c)).json()["id"]
    c.get(f"/api/v1/projects/{pid}")
    c.get(f"/api/v1/projects/{uuid.uuid4()}")  # 404
    text = _metrics(client()).text
    assert 'route="/api/v1/projects/{project_id}",status="200"' in text
    assert 'route="/api/v1/projects/{project_id}",status="404"' in text
    assert pid not in text  # ids never become labels (unbounded series, and they identify users' data)
    assert "metrics@example.com" not in text
    assert 'clipforge_dependency_up{name="database"} 1.0' in text and 'clipforge_dependency_up{name="redis"} 1.0' in text
    assert "clipforge_jobs_stuck 0.0" in text and "clipforge_webhooks_unprocessed 0.0" in text


def test_metrics_token(monkeypatch):
    from pydantic import SecretStr
    monkeypatch.setattr(get_settings(), "metrics_token", SecretStr("scrape-me"))
    assert _metrics(client()).status_code == 401
    assert _metrics(client(), headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert _metrics(client(), headers={"Authorization": "Bearer scrape-me"}).status_code == 200


class _Ingest(BaseHTTPRequestHandler):
    got: list = []

    def do_POST(self):  # noqa: N802
        body = self.rfile.read(int(self.headers.get("content-length", 0)))
        if self.headers.get("content-encoding") == "gzip":
            body = gzip.decompress(body)
        _Ingest.got.append((self.path, body.decode("utf-8", "replace")))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *a):
        pass


@pytest.fixture()
def ingest():
    _Ingest.got = []
    srv = HTTPServer(("127.0.0.1", 0), _Ingest)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()


def test_unhandled_errors_reach_a_sentry_protocol_server_without_personal_data(ingest, monkeypatch):
    import sentry_sdk
    from pydantic import SecretStr

    from app.api import projects
    from app.core.observability import init_errors
    monkeypatch.setattr(get_settings(), "sentry_dsn", SecretStr(f"http://publickey@127.0.0.1:{ingest}/42"))
    assert init_errors("api-test")
    # made at runtime: Sentry sends source-code context lines, so literals in this file would show up in the report
    email, token = f"p{uuid.uuid4().hex[:10]}@example.com", uuid.uuid4().hex
    c = user_client(email)

    def boom(*a, **k):
        raise RuntimeError("synthetic failure for the error-reporting test")
    monkeypatch.setattr(projects, "project_out", boom)
    c._transport.raise_server_exceptions = False  # get the 500 the user would get, not the exception
    try:
        r = c.post(f"/api/v1/projects?token={token}", json={"name": "x"}, headers=csrf(c))
        assert r.status_code == 500 and r.json() == {"detail": "Internal error."}  # the user sees nothing internal
        sentry_sdk.flush(5)
    finally:
        sentry_sdk.get_client().close()
    sent = "\n".join(b for p, b in _Ingest.got if p.startswith("/api/42/"))
    assert "synthetic failure for the error-reporting test" in sent
    for secret in (email, c.cookies.get("cf_session"), c.cookies.get("cf_csrf"), token):
        assert secret and secret not in sent, secret


def test_errors_off_without_dsn():
    from app.core.observability import init_errors
    assert get_settings().sentry_dsn.get_secret_value() == "" and init_errors("api") is False
