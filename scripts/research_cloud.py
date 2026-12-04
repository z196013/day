"""Cloud inference adapter. It accepts structured research data and returns an untrusted JSON object."""

from __future__ import annotations

import hashlib
import http.client
import json
import math
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field

from .http_policy import retry_after_seconds
from .research_ports import ApiBudget, BudgetExhausted, ModelError, ReceiptJournal
from .research_transport import NoRedirect, TransportError

TRANSIENT = {408, 429, 500, 502, 503, 504}
MAX_PROMPT_BYTES = 24_000


@dataclass(frozen=True)
class ModelConfig:
    base_url: str
    api_key: str = field(repr=False)
    model: str
    token_field: str = "max_tokens"

    json_mode: bool = False

    def __post_init__(self) -> None:
        if not (self.base_url and self.api_key and self.model):
            raise ValueError("Set RESEARCH_LLM_BASE_URL, RESEARCH_LLM_API_KEY and RESEARCH_LLM_MODEL")
        if any(ord(char) < 32 or ord(char) == 127 for char in self.api_key + self.base_url):
            raise ValueError("Invalid control character in cloud configuration")
        url = urllib.parse.urlsplit(self.base_url)
        if (url.scheme != "https" or not url.hostname or url.username is not None or url.password is not None
                or url.query or url.fragment or url.port == 0):
            raise ValueError("RESEARCH_LLM_BASE_URL must be an HTTPS API prefix without credentials, query or fragment")
        if type(self.json_mode) is not bool:
            raise ValueError("Invalid JSON response mode")
        if url.path.rstrip("/").endswith("/responses"):
            raise ValueError("Use a Chat Completions API prefix or endpoint")
        if self.token_field not in {"max_tokens", "max_completion_tokens"}:
            raise ValueError("RESEARCH_LLM_TOKEN_FIELD must be max_tokens or max_completion_tokens")

    @classmethod
    def from_env(cls) -> ModelConfig:
        base = os.getenv("RESEARCH_LLM_BASE_URL", "").strip().rstrip("/")
        key = os.getenv("RESEARCH_LLM_API_KEY", "").strip()
        model = os.getenv("RESEARCH_LLM_MODEL", "").strip()
        token_field = os.getenv("RESEARCH_LLM_TOKEN_FIELD", "").strip() or "max_tokens"
        return cls(base, key, model, token_field)

    @property
    def endpoint(self) -> str:
        base = self.base_url.rstrip("/").removesuffix("/chat/completions").removesuffix("/models")
        return base + "/chat/completions"

    @property
    def models_endpoint(self) -> str:
        return self.endpoint.removesuffix("/chat/completions") + "/models"


def checked_json(value: str) -> object:
    """Reject ambiguous duplicate fields in model-controlled instructions."""
    def object_pairs(pairs: list[tuple]) -> dict:
        result = {}
        for key, item in pairs:
            if key in result:
                raise ModelError("Duplicate JSON field")
            result[key] = item
        return result

    return json.loads(value, object_pairs_hook=object_pairs)


def private_value(value: object, credential: str, depth: int = 0):
    """Check decoded JSON, including quotes/escapes that hid a credential on the wire."""
    if depth > 64:
        raise ModelError("Model response nested too deeply")
    if isinstance(value, str):
        value.encode("utf-8")  # SQLite text rejects unpaired UTF-16 surrogates.
        return value.replace(credential, "[REDACTED]")
    if isinstance(value, dict):
        return {private_value(key, credential, depth + 1): private_value(item, credential, depth + 1)
                for key, item in value.items()}
    if isinstance(value, list):
        return [private_value(item, credential, depth + 1) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        raise ModelError("Nonfinite number in model response")
    return value


class ResponseProblem(ModelError):
    """A fixed safe category describing an invalid response."""


class CloudModel:
    def __init__(self, config: ModelConfig, budget: ApiBudget, timeout: int = 120, *, retain_responses: bool = False,
                 journal: ReceiptJournal | None = None, transport: Callable[[str, str, bytes, int], bytes] | None = None) -> None:
        self.config = config
        self.budget = budget
        self.timeout = timeout
        self.opener = urllib.request.build_opener(NoRedirect())
        self.attempts: list[dict] = []
        self.retain_responses = retain_responses
        self.journal = journal
        self.transport = transport
        self.retries, self.retry_wait = 1, 2

    def complete(self, system: str, data: dict, tokens: int, reserve: int = 0,
                 *, retry_data: dict | None = None) -> dict:
        error = "Model request failed"
        for attempt in range(self.retries + 1):
            if not self.budget.can_call(tokens, reserve):
                raise BudgetExhausted(f"{error}; API budget reserved for synthesis" if reserve else
                                      f"{error}; API budget exhausted")
            compact = bool(attempt and retry_data is not None)
            user_data = retry_data if compact else data
            messages = [{"role": "system", "content": system},
                        {"role": "user", "content": json.dumps(user_data, ensure_ascii=False, separators=(",", ":"))}]
            if sum(len(message["content"].encode("utf-8")) for message in messages) > MAX_PROMPT_BYTES:
                if compact or retry_data is None:
                    raise ModelError("Model prompt exceeds the per-request size limit")
                compact = True
                messages[1]["content"] = json.dumps(retry_data, ensure_ascii=False, separators=(",", ":"))
                if sum(len(message["content"].encode("utf-8")) for message in messages) > MAX_PROMPT_BYTES:
                    raise ModelError("Compact model prompt exceeds the per-request size limit")
            body = json.dumps({"model": self.config.model, "messages": messages,
                               self.config.token_field: tokens, **({"response_format": {"type": "json_object"}} if self.config.json_mode else {})}, ensure_ascii=False).encode("utf-8")
            ordinal = self.budget.calls + 1
            phase = "planning" if reserve else "synthesis"
            saved = None
            if self.journal:
                saved = self.journal.begin("model", ordinal, [self.config.endpoint, hashlib.sha256(body).hexdigest()],
                                           {"model_calls": 1, "output_tokens": tokens}, {"phase": phase})
            elif self.budget.before_attempt is not None:
                self.budget.before_attempt(tokens)
            self.budget.calls += 1
            self.budget.reserved_output_tokens += tokens
            self.budget.request_bytes += len(body)
            record = {"id": ordinal, "phase": phase,
                      "timeout_seconds": self.timeout, "reserved_output_tokens": tokens,
                      "retry": bool(attempt), "compact_request": compact,
                      "request_bytes": len(body), "backoff_seconds": 0}
            if saved and not saved.get("interrupted"):
                record.update(saved["record"], replayed=True)
                result = saved["result"]
            else:
                if saved:
                    record.update(status="interrupted", error="Model dispatch did not leave a response receipt",
                                  retry_delay=0, duration_seconds=0)
                    result = None
                else:
                    result = self.request(body, record)
                if self.journal:
                    self.journal.complete("model", ordinal, {"record": record, "result": result})
            self.attempts.append(record)
            self.add_usage(record.get("reported_usage"))
            if result is not None:
                return result
            error = record["error"]
            delay = record.get("retry_delay")
            if attempt == self.retries or delay is None or delay > 30 or not self.budget.can_call(tokens, reserve):
                break
            record["backoff_seconds"] = delay
            if not saved and delay:
                time.sleep(delay)
        raise ModelError(error)

    def request(self, body: bytes, record: dict) -> dict | None:
        started = time.monotonic()
        delay = float(self.retry_wait)
        retryable = True
        try:
            if self.transport is not None:
                payload = self.transport(self.config.endpoint, self.config.api_key, body, self.timeout)
                record["http_status"] = getattr(payload, "status", 200)
            else:
                request = urllib.request.Request(self.config.endpoint, data=body, method="POST", headers={
                    "Content-Type": "application/json", "Authorization": f"Bearer {self.config.api_key}",
                })
                with self.opener.open(request, timeout=self.timeout) as response:
                    payload = response.read(1_000_001)
                    record["http_status"] = response.status if type(getattr(response, "status", None)) is int else 200
            if len(payload) > 1_000_000:
                raise ModelError("Model response exceeds response size limit")
            record["response_sha256"] = hashlib.sha256(payload).hexdigest()
            wire_text = payload.decode("utf-8-sig")
            original = checked_json(wire_text)
            envelope = private_value(original, self.config.api_key)
            if isinstance(envelope, dict) and isinstance(envelope.get("usage"), dict):
                record["reported_usage"] = {key: value for key, value in envelope["usage"].items()
                                            if key in {"prompt_tokens", "completion_tokens", "total_tokens"}
                                            and type(value) is int and value >= 0}
                details = envelope["usage"].get("completion_tokens_details")
                if isinstance(details, dict) and type(details.get("reasoning_tokens")) is int and details["reasoning_tokens"] >= 0:
                    record["reported_usage"]["reasoning_tokens"] = details["reasoning_tokens"]
            decoded = self.read_response(envelope)
            result = private_value(decoded, self.config.api_key)
            if self.retain_responses:
                if envelope == original and result == decoded:
                    record["response_body"] = wire_text
                else:
                    # Scrub embedded JSON too before committing the receipt.
                    envelope["choices"][0]["message"]["content"] = json.dumps(result, ensure_ascii=False)
                    record["response_body"] = json.dumps(envelope, ensure_ascii=False)
            record["status"] = "ok"
            return result
        except urllib.error.HTTPError as exc:
            record.update(status="http_error", http_status=exc.code, error=f"Model HTTP {exc.code}")
            retryable = exc.code in TRANSIENT
            if exc.headers:
                hint = exc.headers.get("X-Cabinet-Hint")
                if hint:
                    record["detail"] = hint
                delay = max(delay, retry_after_seconds(exc.headers.get("Retry-After", "")))
            exc.close()
        except (OSError, http.client.HTTPException) as exc:
            cause = exc.reason if isinstance(exc, urllib.error.URLError) else exc
            if isinstance(cause, TimeoutError):
                record.update(status="timeout", error=f"Model request timed out ({self.timeout}s)")
            else:
                record.update(status="transport_error", error="Model transport failed",
                              detail=cause.category if isinstance(cause, TransportError) else "connection")
        except ResponseProblem as exc:
            record.update(status="invalid_response", detail=str(exc), error="Model returned invalid or incomplete JSON")
        except (ModelError, UnicodeError, ValueError, TypeError, KeyError, IndexError, RecursionError):
            record.update(status="invalid_response", detail="invalid_json", error="Model returned invalid or incomplete JSON")
        finally:
            record["duration_seconds"] = round(time.monotonic() - started, 3)
        record["retry_delay"] = delay if retryable else None
        return None

    def add_usage(self, usage: object) -> None:
        if isinstance(usage, dict):
            self.budget.responses_with_usage += 1
            for field, attr in (("prompt_tokens", "reported_prompt_tokens"),
                                ("completion_tokens", "reported_completion_tokens")):
                value = usage.get(field)
                if type(value) is int and value >= 0:
                    setattr(self.budget, attr, getattr(self.budget, attr) + value)

    @staticmethod
    def read_response(envelope: dict) -> dict:
        if not isinstance(envelope, dict):
            raise ResponseProblem("envelope")
        choices = envelope.get("choices")
        if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
            raise ResponseProblem("choices")
        if choices[0].get("finish_reason") in ("length", "content_filter", "tool_calls", "function_call"):
            raise ResponseProblem(choices[0]["finish_reason"])
        message = choices[0].get("message")
        if not isinstance(message, dict) or message.get("refusal"):
            raise ResponseProblem("missing_content")
        content = message.get("content")
        if isinstance(content, list):
            if not all(isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str) for part in content):
                raise ResponseProblem("content_parts")
            content = "".join(part["text"] for part in content)
        if not content and (message.get("reasoning_content") or message.get("reasoning")):
            raise ResponseProblem("reasoning_only")
        if not isinstance(content, str):
            raise ModelError("Expected a JSON object in assistant content")
        content = re.sub(r"^\x60{3}(?:json)?\s*|\s*\x60{3}$", "", content.strip(), flags=re.I)
        result = checked_json(content)
        if not isinstance(result, dict):
            raise ModelError("Expected a JSON object in assistant content")
        return result
