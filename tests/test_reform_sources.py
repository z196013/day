"""Compatibility and trust-boundary tests. No service or model calls."""

import io
import json
import unittest
from pathlib import Path
from unittest.mock import Mock

from scripts import research_sources as original
from scripts.research_documents import public_pdf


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
