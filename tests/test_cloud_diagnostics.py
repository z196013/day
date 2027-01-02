"""Offline regressions for cloud interoperability, strict output and one-shot spending."""

import concurrent.futures
import json
import tempfile
import unittest
import urllib.error
import uuid
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from desktop.probes import describe, display_endpoint, listed, run_probe
from scripts.research_cloud import CloudModel, ModelConfig
from scripts.research_memory import ResearchStore
from scripts.research_policy import ROOT, Program
from scripts.research_ports import ApiBudget, BudgetExhausted, ModelError
from scripts.research_runtime import PROBE_TOKENS, Runtime
from scripts.research_transport import TransportError, http_hint


class CloudDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.cfg = ModelConfig(
            "https://provider.example/gateway/v1/chat/completions/",
            "test-secret",
            "reasoner",
        )
        self.program = Program.load(ROOT / "examples/research-program.toml")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name) / "state.db"
        with ResearchStore(self.state) as store:
            store.project(
                self.program.project, self.program.goal, self.program.prior, create=True
            )
        self.data = {"state": str(self.state), "prefs": {"directory_timeout": 49}}
        self.operation = uuid.uuid4().hex

    def test_endpoints_and_private_error_redaction(self):
        self.assertEqual(
            self.cfg.models_endpoint, "https://provider.example/gateway/v1/models"
        )
        from_catalog = replace(self.cfg, base_url=self.cfg.models_endpoint)
        self.assertEqual(self.cfg.endpoint, from_catalog.endpoint)
        self.assertNotIn(
            "gateway", display_endpoint(self.cfg.endpoint, self.cfg.api_key)
        )
        with self.assertRaises(ValueError):
            replace(self.cfg, base_url="https://provider.example/v1/responses")
        hint = http_hint(
            b'{"error":{"message":"private prompt test-secret, unsupported max_tokens"}}'
        )
        self.assertEqual("max_tokens", hint)
        self.assertNotIn(
            self.cfg.api_key,
            describe({"detail": hint, "http_status": 400, "status": "http_error"}),
        )

    def test_catalog_conventions_and_invalid_lists(self):
        for rows in (
            ["reasoner"],
            {"data": [{"id": "reasoner"}]},
            {"models": ["reasoner"]},
        ):
            self.assertTrue(listed(json.dumps(rows).encode(), self.cfg.model))
        self.assertFalse(listed(b'{"data":[]}', self.cfg.model))
        for payload in (b"{}", b'{"data":"oops"}', b'{"data":[{}]}', b"<html>"):
            with self.assertRaises((TypeError, ModelError, ValueError)):
                listed(payload, self.cfg.model)

    def test_free_checks_distinguish_dns_tls_and_directory(self):
        with (
            patch("desktop.probes.selected_provider", return_value=self.cfg),
            patch("desktop.probes.request_with_deadline") as call,
        ):
            call.side_effect = urllib.error.HTTPError(
                self.cfg.endpoint, 405, "", {}, None
            )
            self.assertEqual("reachable", run_probe(self.data, "network")["status"])
            call.assert_called_once_with("HEAD", self.cfg.endpoint, "", None, 49)
            call.side_effect = urllib.error.HTTPError(
                self.cfg.models_endpoint, 403, "", {}, None
            )
            self.assertEqual(403, run_probe(self.data, "catalog")["http_status"])
            call.assert_called_with(
                "GET", self.cfg.models_endpoint, self.cfg.api_key, None, 49
            )
            for issue in (
                "dns",
                "tls_certificate",
                "tls_runtime",
                "proxy",
                "worker_failure",
            ):
                call.side_effect = TransportError(issue)
                self.assertEqual(issue, run_probe(self.data, "catalog")["status"])
            call.side_effect = None
            call.return_value = (200, b"<html>")
            self.assertEqual(
                "catalog_format", run_probe(self.data, "catalog")["status"]
            )

    def test_fields_and_structured_text(self):
        answer = {
            "choices": [
                {
                    "message": {
                        "content": [
                            {"type": "text", "text": '{"ok":'},
                            {"type": "text", "text": "true}"},
                        ]
                    }
                }
            ],
            "usage": {
                "completion_tokens": 90,
                "completion_tokens_details": {"reasoning_tokens": 82},
            },
        }
        for field, json_mode in (
            ("max_tokens", False),
            ("max_completion_tokens", True),
        ):
            send = Mock(return_value=json.dumps(answer).encode())
            model = CloudModel(
                replace(self.cfg, token_field=field, json_mode=json_mode),
                ApiBudget(1, 9000),
                transport=send,
            )
            self.assertEqual({"ok": True}, model.complete("JSON", {}, 8000))
            body = json.loads(send.call_args.args[2])
            self.assertEqual(8000, body[field])
            self.assertEqual(json_mode, "response_format" in body)
            self.assertEqual(
                1, sum(k in body for k in ("max_tokens", "max_completion_tokens"))
            )
            self.assertEqual(
                82, model.attempts[0]["reported_usage"]["reasoning_tokens"]
            )

    def test_partial_reasoning_and_invalid_json_fail_closed(self):
        for choice, kind in (
            ({"finish_reason": "length", "message": {"content": "{}"}}, "length"),
            (
                {"message": {"reasoning_content": "fixture", "content": ""}},
                "reasoning_only",
            ),
            ({"message": {"refusal": "fixture"}}, "missing_content"),
            ({"message": {"content": '{"x":1,"x":2}'}}, "invalid_json"),
        ):
            model = CloudModel(
                self.cfg,
                ApiBudget(1, 100),
                transport=Mock(return_value=json.dumps({"choices": [choice]}).encode()),
            )
            with self.assertRaises(ModelError):
                model.complete("JSON", {}, 100)
            self.assertEqual(kind, model.attempts[0]["detail"])
            self.assertEqual(1, model.budget.calls)

    def test_confirmation_and_failed_call_only_charged_once(self):
        with (
            patch("desktop.probes.selected_provider", return_value=self.cfg),
            patch("desktop.probes.active_program", return_value=self.program),
            patch(
                "desktop.probes.post_with_deadline", side_effect=TimeoutError
            ) as send,
        ):
            with self.assertRaises(ValueError):
                run_probe(self.data, "inference", self.operation)
            send.assert_not_called()
            result = run_probe(self.data, "inference", self.operation, True)
            self.assertEqual(result["status"], "timeout")
            self.assertTrue(
                run_probe(self.data, "inference", self.operation, True)["replayed"]
            )
            send.assert_called_once()
        with ResearchStore(self.state) as store:
            runtime = Runtime(store)
            self.assertEqual(1, runtime.usage("")["lifetime"]["model_calls"])
            self.assertEqual(
                PROBE_TOKENS, runtime.usage("")["lifetime"]["output_tokens"]
            )
            self.assertEqual([], runtime.history(self.program.project))

    def test_concurrent_probe_and_replay_with_reserved_budget(self):
        program = replace(
            self.program, monthly={**self.program.monthly, "model_calls": 1}
        )

        def try_charge(op):
            with ResearchStore(self.state) as store:
                try:
                    return Runtime(store).charge_probe(program, op)
                except BudgetExhausted:
                    return "blocked"

        ids = [uuid.uuid4().hex for _ in range(2)]
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            results = list(pool.map(try_charge, ids))
        self.assertCountEqual([None, "blocked"], results)
        saved = try_charge(ids[results.index(None)])
        self.assertEqual("indeterminate", saved["status"])

    def test_pending_research_reservations_count_towards_probe_budget(self):
        with ResearchStore(self.state) as store:
            runtime = Runtime(store)
            self.assertEqual("reserved", runtime.reserve(self.program)["status"])
            used = runtime.usage("")["lifetime"]
            program = replace(
                self.program,
                lifetime={
                    **self.program.lifetime,
                    "output_tokens": used["output_tokens"],
                },
            )
            with self.assertRaises(BudgetExhausted):
                runtime.charge_probe(program, self.operation)

    def test_program_accepts_high_cap_and_bounds_it(self):
        path = self.state.with_suffix(".toml")
        source = (ROOT / "examples/research-program.toml").read_text()
        for cap in (8200, 32768, 32769):
            path.write_text(
                source.replace("[cycle]", f"[cycle]\nplanning_tokens={cap}"),
                encoding="utf-8",
            )
            if cap == 32769:
                with self.assertRaises(ValueError):
                    Program.load(path)
            else:
                self.assertEqual(cap, Program.load(path).planning_tokens)
