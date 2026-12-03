import base64
import hashlib
import json
import os
import tempfile
import threading
import time
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock, patch

from scripts.research_checkpoint import pack, unpack
from scripts.research_experiments import ExperimentPolicy, RECIPES, canonical, design_id, kernel_id, launch, registration
from scripts.research_explore import validate_proposal, with_anchors
from scripts.research_governance import AuthorityError, Decision
from scripts.research_memory import Memory, ResearchStore
from scripts.research_policy import RESOURCES, ROOT, Program, next_plan
from scripts.research_program import conduct_trial
from scripts.research_review import review_sources
from scripts.research_runtime import LEASE_SECONDS, Journal, RecoveryError, Runtime
from scripts.research_sources import ApiBudget, CloudModel, ModelConfig, ModelError
from scripts.research_transport import post_with_deadline


def response(message):
    return json.dumps({"choices": [{"message": {"content": json.dumps(message)}}],
                       "usage": {"prompt_tokens": 11, "completion_tokens": 5}}).encode()


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "state.sqlite3"
        self.program = Program.load(ROOT / "examples/research-program.toml")
        self.config = ModelConfig("https://models.example.test/v1", "example-key", "fixture")

    def test_paid_response_is_replayed_without_contacting_model(self):
        with ResearchStore(self.db) as first:
            runtime = Runtime(first)
            ticket = runtime.reserve(self.program)["ticket"]
            runtime.start(ticket, self.program)
            runtime.bind(ticket, "same-code", lambda: {"prior": "initial"})
            original = CloudModel(self.config, ApiBudget(3, 5_400), journal=Journal(runtime, ticket),
                                  transport=Mock(return_value=response({"plan": "one"})))
            self.assertEqual(original.complete("plan", {"topic": "a"}, 1_800, reserve=1_800), {"plan": "one"})
            with ResearchStore(self.db) as second:
                resumed = Runtime(second)
                info = resumed.reserve(self.program, int(time.time()) + LEASE_SECONDS + 1)
                self.assertEqual(info["ticket"], ticket)
                self.assertTrue(info["resumed"])
                resumed.start(ticket, self.program, int(time.time()) + LEASE_SECONDS + 1)
                with self.assertRaises(RecoveryError):
                    runtime.debit(ticket, {"model_calls": 1})
                self.assertEqual(resumed.bind(ticket, "same-code", lambda: {"prior": "modified"}), ({"prior": "initial"}, 1))
                denied = Mock(side_effect=AssertionError("A paid response was sent twice"))
                recovered = CloudModel(self.config, ApiBudget(3, 5_400), journal=Journal(resumed, ticket), transport=denied)
                self.assertEqual(recovered.complete("plan", {"topic": "a"}, 1_800, reserve=1_800), {"plan": "one"})
                self.assertTrue(recovered.attempts[0]["replayed"])
                self.assertEqual(recovered.budget.snapshot()["reported_prompt_tokens"], 11)
                self.assertEqual(resumed.history(self.program.project)[0]["used"]["model_calls"], 1)
                denied.assert_not_called()

    def test_interruption_inside_request_charges_an_unknown_dispatch_and_only_retries_once(self):
        with ResearchStore(self.db) as store:
            rt = Runtime(store)
            ticket = rt.reserve(self.program)["ticket"]
            rt.start(ticket, self.program)
            rt.bind(ticket, "v", lambda: {})
            abandoned = CloudModel(self.config, ApiBudget(3, 5_400), journal=Journal(rt, ticket),
                                   transport=Mock(side_effect=KeyboardInterrupt))
            with self.assertRaises(KeyboardInterrupt):
                abandoned.complete("review", {"excerpt": "long"}, 1_800, retry_data={"excerpt": "short"})
            clock = int(time.time()) + LEASE_SECONDS + 1
            newer = Runtime(store)
            self.assertTrue(newer.reserve(self.program, clock)["resumed"])
            newer.start(ticket, self.program, clock)
            transport = Mock(return_value=response({"claim": "ok"}))
            repl = CloudModel(self.config, ApiBudget(3, 5_400), journal=Journal(newer, ticket), transport=transport)
            self.assertEqual(repl.complete("review", {"excerpt": "long"}, 1_800, retry_data={"excerpt": "short"}), {"claim": "ok"})
            self.assertEqual([a["status"] for a in repl.attempts], ["interrupted", "ok"])
            self.assertTrue(repl.attempts[-1]["compact_request"])
            self.assertEqual(newer.history(self.program.project)[0]["used"]["model_calls"], 2)
            transport.assert_called_once()

    def test_compacts_an_oversize_prompt_before_expending_the_first_call(self):
        transport = Mock(return_value=response({"ok": True}))
        model = CloudModel(self.config, ApiBudget(2, 4_900), transport=transport)
        with self.assertRaises(ModelError):
            model.complete("system", {"text": "中" * 30_000}, 1_800)
        self.assertEqual(model.budget.calls, 0)
        actual = model.complete("system", {"text": "中" * 30_000}, 1_800, retry_data={"text": "measured"})
        self.assertTrue(actual["ok"])
        self.assertTrue(model.attempts[0]["compact_request"])
        transport.assert_called_once()

    def test_transport_terminates_a_request_that_never_returns_an_envelope(self):
        release = threading.Event()
        received = threading.Event()

        class SlowHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                received.set()
                release.wait(6)

        with ThreadingHTTPServer(("127.0.0.1", 0), SlowHandler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with patch.dict(os.environ, {"NO_PROXY": "127.0.0.1"}):
                    started = time.monotonic()
                    with self.assertRaises(TimeoutError):
                        post_with_deadline(f"http://127.0.0.1:{server.server_port}", "dummy-only", b"{}", 2)
                    self.assertLess(time.monotonic() - started, 5)
                self.assertTrue(received.is_set())
            finally:
                release.set()
                server.shutdown()
                thread.join()

    def test_anchor_resolves_only_to_a_real_presented_quote(self):
        excerpts = with_anchors([{"id": "E1", "title": "A measured comparison of estimators", "source": "test",
                                  "abstract": "We compared estimators under a shared design.", "outside_category": ""}])
        fields = ("dataset", "split", "baseline", "intervention", "metric", "protocol", "confound_check")
        test = {**dict.fromkeys(fields, "bounded synthetic experiment"), "direction": "at_least", "threshold": 0}
        raw = {**dict.fromkeys(("claim", "scope", "alternative", "update_reason"), "trial"),
               "test": test, "citations": [{"anchor": "E1-A1", "relation": "background", "interpretation": "relevant"}]}
        proposal, _ = validate_proposal(raw, excerpts, "issue")
        self.assertEqual(proposal["citations"][0]["quote"], excerpts[0]["abstract"])
        raw["citations"][0]["anchor"] = "fabricated-A1"
        self.assertIsNone(validate_proposal(raw, excerpts, "issue")[0])

    def test_incremental_checkpoint_restores_and_detects_tampering(self):
        archive = self.root / "bundle"
        with ResearchStore(self.db) as store:
            store.project("existing", "public evidence", "", create=True)
        key = base64.urlsafe_b64encode(bytes(range(32))).decode()
        with patch.dict(os.environ, {"RESEARCH_STATE_KEY": key, "RESEARCH_STATE_CONTEXT": "repo/test"}):
            pack(self.db, archive)
            blocks = {p.name for p in (archive / "blocks").iterdir()}
            pack(self.db, archive)
            self.assertEqual(blocks, {p.name for p in (archive / "blocks").iterdir()})
            output = self.root / "restored.sqlite3"
            unpack(archive, output)
            with ResearchStore(output) as store:
                self.assertEqual(store.project("existing"), ("public evidence", ""))
            path = next((archive / "blocks").iterdir())
            data = path.read_bytes()
            path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
            with self.assertRaisesRegex(ValueError, "checksum"):
                unpack(archive, self.root / "corrupt.sqlite3")

    def register_trial(self, store, *, reviewed):
        names = ("channel_shift",)
        policy = ExperimentPolicy(True, names, 4)
        allowance = {**self.program.monthly, "experiment_attempts": 2, "experiment_seconds": 8}
        program = replace(self.program, experiments=policy, monthly=allowance,
                          lifetime={**self.program.lifetime, "experiment_attempts": 2, "experiment_seconds": 8})
        spec = {"recipe": names[0], "scope": "synthetic",
                "parameters": {"seed": 3, "replicates": 6, "side": 12, "shift_pct": 15}}
        text = "This fixture compares color correction under two controlled shifts."
        paper = {"id": "E1", "title": "A unit-test source", "url": "https://example.org/test",
                 "keys": ["test:1"], "abstract": text, "outside_category": ""}
        packet = {"id": "E1", "anchors": [{"id": "E1-A1", "text": text, "passage": ""}]}
        citation = {"id": "E1", "anchor": "E1-A1", "quote": text, "source_part": "abstract", "relation": "background"}
        proposal = {"id": "trial", "parent": None, "issue": "scope", "claim": "Synthetic sensitivity",
                    "scope": "Synthetic images", "alternative": "Acquisition only", "update_reason": "Test one contrast",
                    "citations": [citation], "test": {"metric": RECIPES[names[0]]["metric"], "direction": "at_least", "threshold": 0}}
        proposal["automation"] = registration(proposal, spec, policy)
        self.assertEqual(registration(proposal, {**spec, "command": "arbitrary"}, policy)["status"], "external")
        self.assertEqual(registration(proposal, spec, ExperimentPolicy())["status"], "external")
        rt = Runtime(store)
        ticket = rt.reserve(program)["ticket"]
        plan = rt.start(ticket, program)
        result = {"id": "trial", "project": program.project, "mode": "method", "issue": "scope", "cycle": ticket,
                  "issues": [], "searches": [], "evidence": [paper], "synthesis_trace": {"evidence": [packet]},
                  "proposal": proposal, "stop": "search_budget"}

        def attach():
            if reviewed:
                rt.governance.record(ticket, Decision.SCIENCE, asdict(review_sources(result)))
            rt.attach(ticket, "trial", {})

        if reviewed:
            store.save(result, attach)
        else:
            with self.assertRaisesRegex(AuthorityError, "scientific receipt"):
                store.save(result, attach)
            self.assertIsNone(store.saved_run(program.project, "trial"))
            # A migrated attachment can predate governance. Reproduce that stored
            # state without creating a V1 receipt or granting new practice authority.
            store.save(result)
            with store.conn:
                store.conn.execute("UPDATE research_ticks SET run_id=? WHERE id=?", ("trial", ticket))
        return rt, program, ticket, result, plan

    def test_experiment_artifact_and_feedback_commit_once(self):
        with ResearchStore(self.db) as store:
            rt, program, ticket, result, plan = self.register_trial(store, reviewed=True)
            proof = conduct_trial(rt, program, Journal(rt, ticket), result, plan)
            self.assertEqual(proof["status"], "verified")
            self.assertEqual(proof["artifact_sha256"], hashlib.sha256(canonical(proof["artifact"])).hexdigest())
            self.assertEqual(proof, conduct_trial(rt, program, Journal(rt, ticket), result, plan))
            self.assertEqual(len(list(store.updates(program.project, "method", include_proposals=False))), 1)
            self.assertEqual(rt.history(program.project)[0]["used"]["experiment_attempts"], 2)

    def test_attached_draft_and_direct_trial_event_cannot_replace_scientific_review(self):
        with ResearchStore(self.db) as store:
            rt, program, ticket, result, plan = self.register_trial(store, reviewed=False)
            journal = Journal(rt, ticket)
            with self.assertRaisesRegex(AuthorityError, "scientific receipt"):
                conduct_trial(rt, program, journal, result, plan)
            self.assertIsNone(rt.governance.find(ticket, Decision.TRIAL))
            spec = result["proposal"]["automation"]["spec"]
            design = design_id(spec, kernel_id())
            permit = {"hypothesis": "trial", "design": design, "wall_seconds": 4,
                      "kernel_sha256": kernel_id(), "recipe": spec["recipe"]}
            with store.conn:
                store.conn.execute("BEGIN IMMEDIATE")
                rt.governance.record(ticket, Decision.TRIAL, permit)
            with self.assertRaisesRegex(AuthorityError, "scientific receipt"):
                journal.begin("experiment", 1, ["trial", design, 4], {"experiment_attempts": 1, "experiment_seconds": 4},
                              {"recipe": spec["recipe"]})
            self.assertEqual(rt.history(program.project)[0]["used"]["experiment_attempts"], 0)
            self.assertEqual(store.conn.execute("SELECT count(*) FROM research_effects").fetchone()[0], 0)

    def test_dispatch_rechecks_acquired_material_after_authorization(self):
        with ResearchStore(self.db) as store:
            rt, program, ticket, result, _ = self.register_trial(store, reviewed=True)
            spec = result["proposal"]["automation"]["spec"]
            design = design_id(spec, kernel_id())
            rt.permit_trial(ticket, "trial", design, 4, spec["recipe"], kernel_id())
            result["evidence"][0]["abstract"] += " Additional material changed the source digest."
            store.finish_run(result, lambda: None)
            with self.assertRaisesRegex(AuthorityError, "scientific receipt"):
                Journal(rt, ticket).begin("experiment", 1, ["trial", design, 4],
                                          {"experiment_attempts": 1, "experiment_seconds": 4}, {"recipe": spec["recipe"]})
            self.assertEqual(rt.history(program.project)[0]["used"]["experiment_attempts"], 0)

    def test_all_kernels_run_with_actual_isolated_measurements(self):
        for name, entry in RECIPES.items():
            spec = {"scope": "synthetic", "recipe": name,
                    "parameters": {key: (low + high) // 2 for key, (low, high) in entry["parameters"].items()}}
            outcome = launch(spec, 4)
            self.assertEqual(outcome["status"], "measured", name)
            self.assertEqual(outcome["data"]["metric"], entry["metric"])
            self.assertGreater(len(outcome["data"]["replicates"]), 3)

    def test_unchanged_diversification_pauses_paid_work_for_one_window(self):
        budgets = dict.fromkeys(RESOURCES, 50_000)
        history = [{"progress": "same", "outcome": "proposal_ready", "plan": {"phase": "diversify"}},
                   {"progress": "same", "outcome": "proposal_ready", "plan": {"phase": "verify"}}]
        pause = next_plan(self.program, Memory(), history, budgets)
        self.assertEqual(pause["phase"], "monitor")
        self.assertFalse(any(pause["allowance"].values()))
        next_run = next_plan(self.program, Memory(), [{"outcome": "monitoring", "plan": pause}, *history], budgets)
        self.assertEqual(next_run["phase"], "diversify")


if __name__ == "__main__":
    unittest.main()
