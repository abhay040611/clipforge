"""Staging mail sink: a tiny SMTP server with STARTTLS that stores every message as a file. Standard library only.

    python smtp_sink.py --host 0.0.0.0 --port 2525 --cert sink.crt --key sink.key --out /mail

Lets a staging deploy run the REAL SMTP code path (verified STARTTLS, then send) without sending anything to the
internet. Never use it in production. Each message is written to <out>/<ns>.eml (To + raw message).
"""
from __future__ import annotations

import argparse
import socketserver
import ssl
import time
from pathlib import Path


class Handler(socketserver.StreamRequestHandler):
    ctx: ssl.SSLContext
    out: Path

    def reply(self, line: str) -> None:
        self.wfile.write((line + "\r\n").encode())
        self.wfile.flush()

    def handle(self) -> None:
        self.reply("220 sink ESMTP ready")
        tls, rcpt, mail_from = False, [], None
        while True:
            raw = self.rfile.readline(65536)
            if not raw:
                return
            cmd = raw.decode("utf-8", "replace").strip()
            verb = cmd.split(" ", 1)[0].upper()
            if verb in ("EHLO", "HELO"):
                self.wfile.write(b"250-sink\r\n" + (b"" if tls else b"250-STARTTLS\r\n") + b"250 8BITMIME\r\n")
                self.wfile.flush()
            elif verb == "STARTTLS" and not tls:
                self.reply("220 go ahead")
                self.connection = self.request = self.ctx.wrap_socket(self.request, server_side=True)
                self.rfile = self.connection.makefile("rb")
                self.wfile = self.connection.makefile("wb")
                tls = True
            elif verb == "MAIL":
                if not tls:
                    self.reply("530 STARTTLS first")
                    continue
                mail_from, rcpt = cmd[10:], []
                self.reply("250 ok")
            elif verb == "RCPT":
                rcpt.append(cmd.split(":", 1)[1].strip().strip("<>"))
                self.reply("250 ok")
            elif verb == "DATA":
                self.reply("354 end with .")
                lines = []
                while True:
                    ln = self.rfile.readline(1 << 20)
                    if not ln or ln in (b".\r\n", b".\n"):
                        break
                    lines.append(ln[1:] if ln.startswith(b"..") else ln)
                self.out.mkdir(parents=True, exist_ok=True)
                (self.out / f"{time.time_ns()}.eml").write_bytes(
                    f"X-Sink-From: {mail_from}\r\nX-Sink-To: {', '.join(rcpt)}\r\n".encode() + b"".join(lines))
                self.reply("250 stored")
            elif verb == "RSET":
                rcpt, mail_from = [], None
                self.reply("250 ok")
            elif verb == "NOOP":
                self.reply("250 ok")
            elif verb == "QUIT":
                self.reply("221 bye")
                return
            else:
                self.reply("502 not implemented")


def serve(host: str, port: int, cert: str, key: str, out: str) -> socketserver.ThreadingTCPServer:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    Handler.ctx, Handler.out = ctx, Path(out)
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    return socketserver.ThreadingTCPServer((host, port), Handler)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=2525)
    ap.add_argument("--cert", required=True)
    ap.add_argument("--key", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    print(f"smtp sink on {a.host}:{a.port} -> {a.out}", flush=True)
    serve(a.host, a.port, a.cert, a.key, a.out).serve_forever()
