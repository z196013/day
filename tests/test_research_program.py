import base64
import hashlib
import io
import json
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from scripts.research_checkpoint import restore, seal
from scripts.research_documents import public_pdf, select_passages
from scripts.research_explore import Evidence, validate_proposal
from scripts.research_memory import Memory, ResearchStore
from scripts.research_policy import RESOURCES, ROOT, Program, next_plan
from scripts.research_practice import import_observation
from scripts.research_runtime import LEASE_SECONDS, Runtime
from scripts.research_sources import ApiBudget, BudgetExhausted, CloudModel, ModelConfig, crossref_papers


NOW = 1_800_000_000


def hypothesis(citations=None):
    return {"issue": "scope", "claim": "A calibration reduces the paired error", "scope": "Acquisition domains",
            "alternative": "The gain may be due to data coverage", "update_reason": "Held-out results are pending",
            "parent": None, "citations": citations or [],
            "test": {"metric": "mean paired points", "direction": "at_least", "threshold": 3,
                     "dataset": "Public test corpus", "split": "Held-out sites", "baseline": "Uncalibrated measurements",
                     "intervention": "Apply the documented calibration", "protocol": "Judge the paired results",
                     "confound_check": "Keep the sites and split identical"}}


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.state = self.root / "state.sqlite3"
        self.program = Program.load(ROOT / "examples/research-program.toml")

    def test_expired_cycle_remains_charged_and_retry_is_bounded(self):
        with ResearchStore(self.state) as store:
            runtime = Runtime(store)
            first = runtime.reserve(self.program, NOW)
            self.assertEqual(runtime.reserve(self.program, NOW + 1)["status"], "busy")
            runtime.start(first["ticket"], self.program, NOW + 1)
            runtime.debit(first["ticket"], {"model_calls": 1, "output_tokens": 2500}, now=NOW + 2)
            with self.assertRaises(BudgetExhausted):
                runtime.debit(first["ticket"], {"model_calls": 10}, now=NOW + 3)
            second = runtime.reserve(self.program, NOW + LEASE_SECONDS + 3)
            self.assertEqual(second["status"], "reserved")
            with self.assertRaises(ValueError):
                runtime.start(first["ticket"], self.program, NOW + LEASE_SECONDS + 3)
            runtime.start(second["ticket"], self.program, NOW + LEASE_SECONDS + 4)
            runtime.debit(second["ticket"], {"model_calls": 1, "output_tokens": 2500}, now=NOW + LEASE_SECONDS + 5)
            with store.conn:
                runtime.finalize(second["ticket"], {"outcome": "zero_hits"})
            spent = runtime.usage(runtime.history(self.program.project)[0]["month"])
            self.assertEqual(spent["month"]["model_calls"], first["allowance"]["model_calls"] + 1)
            self.assertEqual(spent["lifetime"]["output_tokens"], first["allowance"]["output_tokens"] + 2500)
            self.assertEqual(runtime.reserve(self.program, NOW + LEASE_SECONDS + 6)["status"], "already_completed")

    def test_reservations_are_shared_across_projects(self):
        capped = replace(self.program, monthly={**self.program.monthly, "model_calls": 5})
        with ResearchStore(self.state) as store, ResearchStore(self.state) as another_process:
            first = Runtime(store).reserve(capped, NOW)
            self.assertEqual(first["allowance"]["model_calls"], 5)
            other = replace(capped, project="other-public-project")
            self.assertEqual(Runtime(another_process).reserve(other, NOW)["status"], "budget_exhausted")

    def test_plan_changes_resources_after_actual_state_and_uses_feedback(self):
        remaining = dict.fromkeys(RESOURCES, 40_000)
        gap = {"outcome": "zero_hits", "plan": {"phase": "survey"}}
        repair = next_plan(self.program, Memory(), [gap, gap], remaining)
        self.assertEqual(repair["phase"], "repair")
        self.assertGreater(repair["allowance"]["search_attempts"], self.program.limits.queries)
        self.assertLess(repair["allowance"]["pdf_requests"], self.program.pdf_requests)
        recent = {"id": 1, "kind": "experiment", "detail": {"outcome": "refuted", "after": "refuted"}}
        challenge = next_plan(self.program, Memory(recent_updates=[recent]), [gap, gap], remaining)
        self.assertEqual(challenge["phase"], "challenge")
        self.assertEqual(challenge["feedback_event"], 1)
        self.assertGreater(challenge["allowance"]["pdf_requests"], repair["allowance"]["pdf_requests"])

    def test_checkpoint_recovers_reservation_and_rejects_tampering(self):
        with ResearchStore(self.state) as store:
            reservation = Runtime(store).reserve(self.program, NOW)
        encrypted = self.root / "state.enc"
        neighbor = self.root / "restored.sqlite3"
        with patch.dict(os.environ, {"RESEARCH_STATE_KEY": base64.urlsafe_b64encode(bytes(range(32))).decode(),
                                     "RESEARCH_STATE_CONTEXT": "tests/program"}):
            seal(self.state, encrypted)
            self.assertNotIn(self.program.goal.encode(), encrypted.read_bytes())
            restore(encrypted, neighbor)
            with ResearchStore(neighbor) as store:
                self.assertEqual(Runtime(store).history(self.program.project)[0]["id"], reservation["ticket"])
            with self.assertRaises(FileExistsError):
                restore(encrypted, neighbor)
            payload = encrypted.read_bytes()
            encrypted.write_bytes(payload[:-1] + bytes([payload[-1] ^ 1]))
            with self.assertRaisesRegex(ValueError, "authentication"):
                restore(encrypted, self.root / "rejected.sqlite3")

    def test_observations_use_registered_metric_and_are_idempotent(self):
        with ResearchStore(self.state) as store:
            store.project(self.program.project, self.program.goal, self.program.prior, create=True)
            store.save({"id": "registered-test", "project": self.program.project, "mode": "method", "issue": "scope",
                        "issues": [], "searches": [], "evidence": [], "proposal": hypothesis(), "stop": "search_budget"})
            manifest = self.root / "sample.observation.json"
            artifact = self.root / "pairs.csv"
            artifact.write_bytes(b"site,old,new\na,30,28\nb,30,30\n")
            record = {"version": 1, "hypothesis": "registered-test", "metric": "mean paired points",
                      "note": "Held-out sites using the registered acquisition protocol.", "artifact": artifact.name,
                      "sha256": hashlib.sha256(artifact.read_bytes()).hexdigest(), "source": {
                          "type": "paired_mean", "unit": "site", "control": "old", "intervention": "new",
                          "difference": "control_minus_intervention",
                      }}
            manifest.write_text(json.dumps(record), encoding="utf-8")
            first = import_observation(store, manifest, self.program.project)
            self.assertEqual((first["value"], first["after"]), (1.0, "refuted"))
            self.assertTrue(import_observation(store, manifest)["duplicate"])
            self.assertEqual(len(list(store.updates(self.program.project, "method", include_proposals=False))), 1)
            artifact.write_text("integrity check", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "hash"):
                import_observation(store, manifest)


class SourceTests(unittest.TestCase):
    def test_previous_evidence_keeps_origin_and_does_not_count_as_new(self):
        evidence = Evidence(set())
        excerpts = []
        paper = {"keys": ["doi:10.1234/example"], "title": "Paired calibration", "source": "Journal",
                 "abstract": "We measured results on held-out sites.", "origin_run": "earlier",
                 "prior_hypothesis_status": "refuted"}
        self.assertEqual(evidence.add_reviewed([paper, paper], excerpts, limit=3), 1)
        self.assertEqual(excerpts[0]["origin_run"], "earlier")
        self.assertFalse(evidence.items["E1"]["new_to_memory"])
        cite = {"id": "E1", "relation": "background", "quote": "measured results on held-out sites",
                "interpretation": "Independent research gives a comparable design."}
        accepted, _ = validate_proposal(hypothesis([cite]), excerpts, "scope")
        self.assertEqual(accepted["citations"][0]["origin_run"], "earlier")

    def test_compact_retry_is_charged_and_provider_echo_is_redacted(self):
        name = "example-dummy-credential"
        config = ModelConfig("https://models.example.test/v1", name, "fixture")
        model = CloudModel(config, ApiBudget(2, 4_800), retain_responses=True)
        result_envelope = {"choices": [{"message": {"content": json.dumps({"metadata": name})}}]}
        response = io.BytesIO(json.dumps(result_envelope).encode())
        with patch.object(model.opener, "open", side_effect=[TimeoutError(), response]) as request, \
                patch("scripts.research_sources.time.sleep"):
            result = model.complete("test", {"material": "x" * 100}, 2_400, retry_data={"material": "x"})
        self.assertEqual(result["metadata"], "[REDACTED]")
        self.assertGreater(len(request.call_args_list[0].args[0].data), len(request.call_args_list[1].args[0].data))
        self.assertEqual(model.budget.reserved_output_tokens, 4_800)
        self.assertNotIn(name, model.attempts[-1]["response_body"])

    def test_pdf_policy_and_fulltext_clause_grounding(self):
        self.assertFalse(public_pdf({"url": "https://arxiv.org.example.net/abs/2101.00001"}))
        self.assertFalse(public_pdf({"pdf_url": "https://openaccess.thecvf.com/content/CVPR/papers/../p.pdf"}))
        self.assertEqual(public_pdf({"url": "http://export.arxiv.org/abs/2101.00001v2"}),
                         "https://arxiv.org/pdf/2101.00001v2")
        passage_text = ("Accuracy decreased for the calibrated detector. Sites were chosen before fitting, and none of "
                        "the held-out sites informed the calibration protocol or the uncertainty estimates.")
        passage = select_passages(["Results\n" + passage_text], {"accuracy", "calibration"}, limit=1)[0]
        self.assertEqual((passage["page"], passage["section"]), (1, "results"))
        doc = {"url": "https://arxiv.org/pdf/2101.00001v2", "sha256": "a" * 64, "passages": [passage]}
        excerpts = [{"id": "E1", "title": "Calibration across sites", "abstract": "", "document": doc}]
        cite = {"id": "E1", "passage": "P1", "relation": "challenges", "quote": "Accuracy decreased for the calibrated detector",
                "condition_quote": "Sites were chosen before fitting", "comparison": "The registered claim predicts a gain at held-out sites",
                "interpretation": "This outcome warrants a held-out replication"}
        result, reason = validate_proposal(hypothesis([cite]), excerpts, "scope")
        self.assertEqual(reason, "")
        self.assertEqual((result["citations"][0]["relation"], result["citations"][0]["page"]), ("challenges", 1))
        self.assertIsNone(validate_proposal(hypothesis([dict(cite, passage="P9")]), excerpts, "scope")[0])

    def test_crossref_normalizes_doi_and_abstract_without_faking_discipline(self):
        found = crossref_papers(json.dumps({"message": {"items": [
            {"DOI": "10.1234/EXAMPLE", "title": ["Calibration"], "type": "journal-article",
             "abstract": "<jats:p>Evidence under a held-out condition.</jats:p>"},
            {"DOI": "10.1234/no-title", "type": "journal-article"},
        ]}}))
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].doi, "10.1234/example")
        self.assertEqual(found[0].abstract, "Evidence under a held-out condition.")
        self.assertNotIn("primary_category", found[0].raw)


if __name__ == "__main__":
    unittest.main()
