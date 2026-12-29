"""Loopback-only acceptance test using the actual Windows workers and a temporary trust root."""

import ipaddress
import json
import os
import ssl
import sys
import tempfile
import threading
import uuid
from contextlib import closing
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from desktop.model import Cabinet, credential_hash, readonly, save_provider
from desktop.services import Services
from scripts.research_policy import ROOT


def check_tls(exe):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Cabinet local test")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            ),
            False,
        )
        .sign(key, hashes.SHA256())
    )
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, payload=b""):
            self.send_response(status)
            self.end_headers()
            self.wfile.write(payload)

        def do_HEAD(self):
            seen.append((self.command, self.path, self.headers.get("Authorization")))
            self.reply(405)

        def do_GET(self):
            seen.append((self.command, self.path, self.headers.get("Authorization")))
            if self.path == "/v2/models":
                self.reply(200, b'{"data":[{"id":"paper-test"}]}')
            else:
                self.reply(404)

        def do_POST(self):
            seen.append((self.command, self.path, self.headers.get("Authorization")))
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            valid = body.get("max_completion_tokens") == 2048 and body.get(
                "response_format"
            ) == {"type": "json_object"}
            self.reply(
                200 if valid else 400,
                json.dumps(
                    {
                        "choices": [
                            {
                                "message": {
                                    "content": [{"type": "text", "text": '{"ok":true}'}]
                                }
                            }
                        ],
                        "usage": {"prompt_tokens": 10, "completion_tokens": 7},
                    }
                ).encode(),
            )

        def log_message(self, *args):
            pass

    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        pem, priv = tmp / "ca.pem", tmp / "key.pem"
        pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        priv.write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(pem, priv)
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            server.socket = ctx.wrap_socket(server.socket, server_side=True)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                cabinet = Cabinet(tmp)
                cabinet.create(
                    "tls-check", "Public loopback QA", "", ROOT / "papers.db"
                )
                revision, data = cabinet.current()
                data["credential"] = save_provider(
                    tmp,
                    "local",
                    f"https://127.0.0.1:{server.server_port}/v1",
                    "fixture",
                    "max_completion_tokens",
                    "fixture-key",
                    True,
                )
                data["credential_digest"] = credential_hash(data["credential"])
                for period in ("monthly", "lifetime"):
                    data["config"][period].update(model_calls=1, output_tokens=2048)
                order = cabinet.propose(revision, data, "Loopback QA only")
                cabinet.decide(order, "准奏")
                revision, data = cabinet.current()
                service = Services(cabinet)
                with (
                    patch.object(sys, "frozen", True, create=True),
                    patch.object(sys, "executable", str(exe)),
                    patch.dict(
                        os.environ, {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}
                    ),
                ):
                    assert (
                        service.probe(revision, data, "network")["status"]
                        == "tls_certificate"
                    )
                    with patch.dict(os.environ, {"SSL_CERT_FILE": str(pem)}):
                        assert (
                            service.probe(revision, data, "network")["http_status"]
                            == 405
                        )
                        assert (
                            service.probe(revision, data, "catalog")["http_status"]
                            == 404
                        )
                        from .cloud_actions import request_action

                        names = request_action(
                            cabinet,
                            revision,
                            "models",
                            base=f"https://127.0.0.1:{server.server_port}/v2",
                            key="fixture-key",
                        )
                        assert names["models"] == ["paper-test"]
                        op = uuid.uuid4().hex
                        receipt = service.probe(revision, data, "inference", True, op)
                        assert (
                            receipt["status"] == "ok"
                            and receipt["reported_usage"]["completion_tokens"] == 7
                        )
                        assert service.probe(revision, data, "inference", True, op).get(
                            "replayed"
                        )
                        assert (
                            service.probe(
                                revision, data, "inference", True, uuid.uuid4().hex
                            )["status"]
                            == "budget"
                        )
                assert seen == [
                    ("HEAD", "/v1/chat/completions", None),
                    ("GET", "/v1/models", "Bearer fixture-key"),
                    ("GET", "/v2/models", "Bearer fixture-key"),
                    ("POST", "/v1/chat/completions", "Bearer fixture-key"),
                ]
                with closing(readonly(data["state"])) as db:
                    assert (
                        db.execute(
                            "SELECT count(*) FROM research_resource_events"
                        ).fetchone()[0]
                        == 1
                    )
            finally:
                server.shutdown()
                thread.join(4)
