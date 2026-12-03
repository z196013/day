"""Bound a cloud request by wall time without passing credentials on the command line."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path


MAX_REPLY = 1_000_001


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def post_with_deadline(url: str, credential: str, body: bytes, timeout: int) -> bytes:
    options = json.dumps([url, credential, body.decode("utf-8"), timeout]).encode()
    allowed = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY",
               "NO_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR"}
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    try:
        command = ([str(Path(sys.executable).with_name("CabinetWorker.exe")), "transport"] if getattr(sys, "frozen", False)
                   else [sys.executable, "-I", "-S", str(Path(__file__).resolve())])
        child = subprocess.run(command, input=options, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                               capture_output=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        raise TimeoutError("Cloud request reached its wall-clock deadline") from None
    if child.returncode or len(child.stdout) > 1_400_000:
        raise OSError("Cloud transport worker failed")
    answer = json.loads(child.stdout)
    if "http" in answer:
        raise urllib.error.HTTPError(url, answer["http"], "Cloud HTTP failure",
                                     {"Retry-After": answer.get("retry_after", "")}, None)
    if answer.get("timeout"):
        raise TimeoutError("Cloud transport timed out")
    if "body" not in answer:
        raise OSError("Cloud transport could not reach the provider")
    return base64.b64decode(answer["body"], validate=True)


def worker() -> None:
    url, credential, body, timeout = json.loads(sys.stdin.buffer.read(180_000))
    request = urllib.request.Request(url, data=body.encode(), method="POST",
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {credential}"})
    try:
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=timeout) as response:
            answer = {"body": base64.b64encode(response.read(MAX_REPLY)).decode("ascii")}
    except urllib.error.HTTPError as exc:
        answer = {"http": exc.code, "retry_after": exc.headers.get("Retry-After", "")} if exc.headers else {"http": exc.code}
        exc.close()
    except OSError as exc:
        cause = exc.reason if isinstance(exc, urllib.error.URLError) else exc
        answer = {"timeout": isinstance(cause, TimeoutError)}
    print(json.dumps(answer))


if __name__ == "__main__":
    worker()
