"""One bounded, credential-private HTTP transport for research and desktop diagnostics."""

from __future__ import annotations

import base64
import http.client
import json
import os
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

MAX_REPLY = 1_000_001


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class TransportError(OSError):
    def __init__(self, category):
        self.category = category
        super().__init__(category)


def worker_command():
    if getattr(sys, "frozen", False):
        return [str(Path(sys.executable).with_name("CabinetWorker.exe"))]
    return [sys.executable, "-m", "desktop.worker"]


def request_with_deadline(method, url, credential, body, timeout):
    options = json.dumps(
        [
            method,
            url,
            credential,
            body.decode("utf-8") if body is not None else None,
            timeout,
        ]
    ).encode()
    allowed = {
        "PATH",
        "SYSTEMROOT",
        "WINDIR",
        "TEMP",
        "TMP",
        "HTTPS_PROXY",
        "HTTP_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
    }
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    command = (
        worker_command() + ["transport"]
        if getattr(sys, "frozen", False)
        else [sys.executable, "-I", "-S", str(Path(__file__).resolve())]
    )
    try:
        child = subprocess.run(
            command,
            check=False,
            input=options,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            capture_output=True,
            timeout=timeout,
            env=env,
        )
    except subprocess.TimeoutExpired:
        raise TimeoutError("wall_timeout") from None
    if child.returncode or len(child.stdout) > 1_400_000:
        raise TransportError("worker_failure")
    try:
        answer = json.loads(child.stdout)
    except (UnicodeError, ValueError):
        raise TransportError("worker_failure") from None
    if answer.get("error"):
        if answer["error"] == "timeout":
            raise TimeoutError("socket_timeout")
        raise TransportError(answer["error"])
    if "http" in answer:
        raise urllib.error.HTTPError(
            url,
            answer["http"],
            "HTTP failure",
            {
                "Retry-After": answer.get("retry_after", ""),
                "X-Cabinet-Hint": answer.get("hint", ""),
            },
            None,
        )
    return answer["status"], base64.b64decode(answer["body"], validate=True)


class HttpPayload(bytes):
    status: int


def post_with_deadline(url: str, credential: str, body: bytes, timeout: int) -> bytes:
    status, data = request_with_deadline("POST", url, credential, body, timeout)
    payload = HttpPayload(data)
    payload.status = status
    return payload


def http_hint(payload):
    try:
        message = json.loads(payload)["error"]
    except (ValueError, UnicodeError, KeyError, TypeError):
        return ""
    if not isinstance(message, dict):
        return ""
    # Never return provider prose. It may quote the credential or a private prompt.
    detail = " ".join(
        str(message.get(k, "")) for k in ("param", "code", "message")
    ).lower()
    for field in (
        "max_completion_tokens",
        "max_tokens",
        "response_format",
        "context_length",
        "model_not_found",
    ):
        if field in detail:
            return field
    return ""


def worker():
    options = json.loads(sys.stdin.buffer.read(180_000))
    # Accept the original private POST protocol for existing packaged callers.
    method, url, credential, body, timeout = (
        options if len(options) == 5 else ["POST", *options]
    )
    if method not in {"HEAD", "GET", "POST"}:
        raise ValueError("unsupported method")
    headers = {"Content-Type": "application/json"} if body is not None else {}
    if credential:
        headers["Authorization"] = "Bearer " + credential
    request = urllib.request.Request(
        url,
        data=body.encode() if body is not None else None,
        method=method,
        headers=headers,
    )
    try:
        import ssl
    except ImportError:
        print(json.dumps({"error": "tls_runtime"}))
        return
    try:
        with urllib.request.build_opener(NoRedirect()).open(
            request, timeout=timeout
        ) as response:
            answer = {
                "status": response.status,
                "body": base64.b64encode(response.read(MAX_REPLY)).decode("ascii"),
            }
    except urllib.error.HTTPError as exc:
        try:
            answer = {
                "http": exc.code,
                "retry_after": exc.headers.get("Retry-After", "")
                if exc.headers
                else "",
            }
            if method == "POST":
                try:
                    answer["hint"] = http_hint(exc.read(8192))
                except (OSError, http.client.HTTPException):
                    pass
        finally:
            exc.close()
    except (OSError, http.client.HTTPException) as exc:
        cause = exc.reason if isinstance(exc, urllib.error.URLError) else exc
        if isinstance(cause, ssl.SSLCertVerificationError):
            reason = "tls_certificate"
        elif isinstance(cause, ssl.SSLError):
            reason = "tls_handshake"
        elif isinstance(cause, socket.gaierror):
            reason = "dns"
        elif isinstance(cause, TimeoutError):
            reason = "timeout"
        elif "tunnel connection failed" in str(cause).lower():
            reason = "proxy"
        elif isinstance(cause, ConnectionRefusedError):
            reason = "connection_refused"
        else:
            reason = "connection"
        answer = {"error": reason}
    print(json.dumps(answer))


if __name__ == "__main__":
    worker()
