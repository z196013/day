"""Compatibility and trust-boundary tests. No service or model calls."""

import ast
import io
import json
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from pypdf import PdfWriter

from scripts import research_sources as original
from scripts.research_documents import download_pdf, extract_pages, public_pdf


class SourceCompatibilityTests(unittest.TestCase):
    def test_public_catalog_api_and_model_budget_contract(self):
        query = original.Query("arxiv", ("optical calibration",))
        budget = original.RetrievalBudget(0)
        result = original.PaperSearch(Path("unused"), ("arxiv",)).search(query, 3, budget=budget)
        self.assertEqual((result.papers, result.attempts, result.can_continue), ([], (), False))
        usage = original.ApiBudget(2, 300)
        self.assertTrue(usage.can_call(100, reserve=200))
        self.assertFalse(usage.can_call(101, reserve=200))

    def test_model_boundary_retains_attempt_and_decodes_only_content_object(self):
        model = original.CloudModel(original.ModelConfig("https://provider.invalid/v1", "example", "test"),
                                    original.ApiBudget(1, 200), retain_responses=True)
        body = json.dumps({"choices": [{"message": {"content": json.dumps({"item": "example"})}}]}).encode()
        model.opener = Mock()
        model.opener.open.return_value = io.BytesIO(body)
        self.assertEqual(model.complete("system", {"material": "document"}, 200), {"item": "[REDACTED]"})
        self.assertEqual(model.budget.reserved_output_tokens, 200)
        self.assertEqual(model.attempts[0]["status"], "ok")
        self.assertNotIn("example", model.attempts[0]["response_body"])

    def test_fulltext_routes_preserve_public_paper_identifier(self):
        self.assertEqual(public_pdf({"url": "https://arxiv.org/abs/2612.12345v2"}),
                         "https://arxiv.org/pdf/2612.12345v2")
        self.assertEqual(public_pdf({"url": "https://example.org/paper.pdf"}), "")


class SourceBoundaryTests(unittest.TestCase):
    def test_compatibility_imports_and_structural_ports(self):
        from scripts.research_cloud import CloudModel, ModelConfig
        from scripts.research_ports import BudgetExhausted, PaperSource, ResearchModel
        from scripts.research_retrieval import PaperSearch

        self.assertIs(original.CloudModel, CloudModel)
        self.assertIs(original.BudgetExhausted, BudgetExhausted)
        self.assertIs(original.PaperSearch, PaperSearch)
        self.assertIsInstance(PaperSearch(Path("unused"), ("arxiv",)), PaperSource)
        self.assertIsInstance(CloudModel(ModelConfig("https://provider.invalid", "a-key", "test"),
                                         original.ApiBudget(3, 600)), ResearchModel)

    def test_source_and_model_adapters_do_not_depend_on_each_other_or_orchestration(self):
        root = Path(__file__).resolve().parents[1] / "scripts"
        for adapter, forbidden in {
            "research_cloud": {"research_retrieval", "collect_cv_papers", "research_runtime", "research_program"},
            "research_retrieval": {"research_cloud", "research_transport", "research_runtime", "research_program"},
        }.items():
            tree = ast.parse((root / f"{adapter}.py").read_text(encoding="utf-8"))
            imports = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module:
                    imports.add(node.module.rsplit(".", 1)[-1])
                elif isinstance(node, (ast.ImportFrom, ast.Import)):
                    imports.update(alias.name.rsplit(".", 1)[-1] for alias in node.names)
            self.assertFalse(imports & forbidden, f"{adapter} imported {imports & forbidden}")

    def test_source_permissions_checked_before_budget_or_provider_dispatch(self):
        search = original.PaperSearch(Path("unused"), ("crossref",))
        budget = original.RetrievalBudget(1)
        with patch.object(search, "lookup") as provider:
            with self.assertRaisesRegex(ValueError, "unknown_or_disabled_provider"):
                search.search(original.Query("arxiv", ("temperature",)), 1, budget=budget)
            with self.assertRaisesRegex(ValueError, "unsafe_or_empty_phrase"):
                search.search(original.Query("crossref", ("https://example.org",)), 1, budget=budget)
        self.assertEqual(budget.attempts, [])
        provider.assert_not_called()

    def test_model_response_decoding_checks_nested_credential_and_keeps_only_usage_counts(self):
        credential = "private-marker"
        encoded = '{"receipt":"private-' + r'\u006darker"}'
        envelope = {"choices": [{"message": {"content": encoded}}],
                    "usage": {"prompt_tokens": 100, "debug": credential}}
        model = original.CloudModel(original.ModelConfig("https://provider.invalid", credential, "name"),
                                    original.ApiBudget(1, 100), retain_responses=True,
                                    transport=Mock(return_value=json.dumps(envelope).encode()))
        self.assertNotIn(credential, repr(model.config))
        self.assertEqual(model.complete("system", {}, 100), {"receipt": "[REDACTED]"})
        self.assertNotIn(credential, repr(model.attempts))
        actual = json.loads(json.loads(model.attempts[0]["response_body"])["choices"][0]["message"]["content"])
        self.assertEqual(actual["receipt"], "[REDACTED]")
        self.assertEqual(model.attempts[0]["reported_usage"], {"prompt_tokens": 100})

    def test_ambiguous_or_incomplete_model_output_never_executes_an_action(self):
        for message, reason in [('{"stop":true,"stop":false}', "stop"), ('{"stop":true}', "length"),
                                ('{"rating":1e999}', "stop")]:
            with self.subTest(message=message, reason=reason):
                choice = {"message": {"content": message}, "finish_reason": reason}
                data = json.dumps({"choices": [choice]}).encode()
                model = original.CloudModel(original.ModelConfig("https://provider.invalid", "key", "name"),
                                            original.ApiBudget(1, 100), transport=Mock(return_value=data))
                with self.assertRaises(original.ModelError):
                    model.complete("system", {}, 100)
                self.assertEqual(model.attempts[0]["status"], "invalid_response")
                self.assertEqual(len(model.attempts[0]["response_sha256"]), 64)
                self.assertEqual(model.budget.calls, 1)

    def test_input_limits_and_direct_config_validation(self):
        for args in [("http://example.org", "key", "name"), ("https://example.org", "line\nbreak", "name"),
                     ("https://example.org", "key", "name", "messages")]:
            with self.assertRaises(ValueError):
                original.ModelConfig(*args)
        for amount, reserve in [(-1, 0), (True, 0), (1, -1), (1, False)]:
            self.assertFalse(original.ApiBudget(1, 100).can_call(amount, reserve))

    def test_pdf_worker_reads_real_pdf_in_child_and_rejects_unapproved_download(self):
        with patch("urllib.request.build_opener") as opener:
            with self.assertRaisesRegex(ValueError, "unapproved_pdf_route"):
                download_pdf("https://example.org/paper.pdf")
            opener.assert_not_called()
        output = io.BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(100, 100)
        writer.write(output)
        self.assertEqual(extract_pages(output.getvalue()), [""])
        with self.assertRaisesRegex(ValueError, "pdf_parse_failed"):
            extract_pages(b"not a PDF")

    def test_invalid_crossref_metadata_does_not_abort_a_valid_batch(self):
        valid = {"type": "posted-content", "title": ["A result"], "DOI": "10.0000/test", "container-title": {}}
        payload = json.dumps({"message": {"items": [{"type": []}, valid]}})
        found = original.crossref_papers(payload)
        self.assertEqual([(paper.title, paper.venue) for paper in found], [("A result", "")])
