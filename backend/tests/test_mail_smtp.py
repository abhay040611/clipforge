"""Phase 12: the SMTP backend sends over VERIFIED STARTTLS (a wrong certificate is refused). Real sockets, real TLS."""
import importlib.util
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

from app.core.config import get_settings
from app.services import mail

SINK = Path(__file__).resolve().parents[2] / "infra" / "staging" / "smtp_sink.py"
pytestmark = pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl CLI needed to make a test cert")


def _cert(d: Path, name: str) -> tuple[str, str]:
    crt, key = d / f"{name}.crt", d / f"{name}.key"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=localhost",
                    "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1", "-keyout", str(key), "-out", str(crt)],
                   check=True, capture_output=True)
    return str(crt), str(key)


@pytest.fixture()
def sink(tmp_path):
    spec = importlib.util.spec_from_file_location("smtp_sink", SINK)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    crt, key = _cert(tmp_path, "sink")
    srv = mod.serve("127.0.0.1", 0, crt, key, str(tmp_path / "mail"))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], crt, tmp_path
    srv.shutdown()
    srv.server_close()


def _smtp(monkeypatch, port, ca):
    s = get_settings()
    for k, v in {"mail_backend": "smtp", "smtp_host": "localhost", "smtp_port": port, "smtp_ca_file": ca,
                 "smtp_user": None}.items():
        monkeypatch.setattr(s, k, v)


def test_smtp_sends_over_verified_starttls(sink, monkeypatch):
    port, crt, d = sink
    _smtp(monkeypatch, port, crt)
    mail.send("someone@example.com", "Verify your email", "https://app.example/verify-email?token=abc")
    msgs = list((d / "mail").glob("*.eml"))
    assert len(msgs) == 1
    body = msgs[0].read_text(encoding="utf-8")
    assert "someone@example.com" in body and "token=abc" in body and "Subject: Verify your email" in body


def test_smtp_refuses_a_certificate_it_cannot_verify(sink, monkeypatch, tmp_path):
    import ssl
    port, _, d = sink
    other, _ = _cert(tmp_path, "other")  # a different, untrusted CA
    _smtp(monkeypatch, port, other)
    with pytest.raises(ssl.SSLCertVerificationError):
        mail.send("someone@example.com", "x", "secret link")
    _smtp(monkeypatch, port, None)  # system trust store: a self-signed cert is not trusted either
    with pytest.raises(ssl.SSLCertVerificationError):
        mail.send("someone@example.com", "x", "secret link")
    assert not list((d / "mail").glob("*.eml"))  # nothing was sent
