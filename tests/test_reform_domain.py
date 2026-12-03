"""Release invariants exercised through the public PR #4 exploration entry points."""
import tempfile
import unittest
from pathlib import Path

from scripts import collect_cv_papers as collector
from scripts import research_explore as exploration
from scripts.research_memory import Memory
from scripts.research_query import Query
from scripts.research_sources import ApiBudget, PaperSearch


class UncalledModel:
    """Empty retrieval cannot spend the reserved synthesis allowance."""
    def __init__(self):
        self.attempts = []
        self.budget = ApiBudget(1, 2400)

    def complete(self, *args, **kwargs):
        raise AssertionError("An empty fixed investigation must not dispatch a model request")


class ExplorationCompatibilityTests(unittest.TestCase):
    def test_zero_hits_remain_distinct_from_saturation_through_cli_core(self):
        with tempfile.TemporaryDirectory() as temporary:
            catalog = Path(temporary, "papers.db")
            collector.connect_db(catalog).close()
            data_before = catalog.read_bytes()
            result = exploration.investigate(
                "test", "Study the signal", "", "fixed", Memory(),
                PaperSearch(catalog, ("catalog",)), UncalledModel(),
                exploration.Limits(1, 2, 1, 1, 2400),
            )
            self.assertEqual(catalog.read_bytes(), data_before)
        self.assertEqual((result["stop"], result["outcome"], result["ok"]), ("search_budget", "zero_hits", False))
        self.assertIsNone(result["proposal"])
        self.assertEqual(result["metrics"]["initial_zero_hits"], 1)
        self.assertEqual(result["api"]["calls"], 0)
        self.assertIn("检索零命中", exploration.report_text(result))

    def test_failed_requests_cannot_supply_independent_coverage(self):
        def row(lane, ids, status="ok"):
            return {"issue": "contrast", "lane": lane, "qualified_evidence": ids, "status": status}

        rows = [row("direct", ["E1"]), row("counter", ["E1"]), row("transfer", ["E3"])]
        self.assertFalse(exploration.ready_for_synthesis(rows, "contrast", ("arxiv",)))
        rows.append(row("counter", ["E2"], status="failed"))
        self.assertFalse(exploration.ready_for_synthesis(rows, "contrast", ("arxiv",)))
        rows.append(row("counter", ["E2"]))
        self.assertTrue(exploration.ready_for_synthesis(rows, "contrast", ("arxiv",)))

    def test_refutation_moves_counter_investigation_ahead_of_direct_search(self):
        candidates = [Query("catalog", ("signal",), lane=lane, issue="contrast") for lane in ("direct", "counter")]
        for memory, lane in [(Memory(), "direct"), (Memory(feedback={"contrast": {
                "experiment": {"after": "refuted"}}}), "counter")]:
            query, _ = exploration.method_query(candidates, [], memory, "contrast", 2, ("catalog",))
            self.assertEqual(query.lane, lane)


class InvestigationDomainContracts(unittest.TestCase):
    def test_legacy_symbols_have_one_definition(self):
        from scripts import research_domain, research_evidence, research_investigation, research_reports, research_strategy
        self.assertIs(exploration.Limits, research_domain.Limits)
        self.assertIs(exploration.validate_proposal, research_evidence.validate_proposal)
        self.assertIs(exploration.rank_issues, research_strategy.rank_issues)
        self.assertIs(exploration.investigate, research_investigation.investigate)
        self.assertIs(exploration.write_reports, research_reports.write_reports)

    def test_optional_scientific_assessor_cannot_alter_evidence_or_lower_the_acceptance_floor(self):
        from scripts.research_evidence import review_proposal

        excerpts = [{"id": "E1", "title": "Paired measurements", "abstract": "Variance increased under condition B."}]
        raw = {
            "claim": "The condition increases variance", "scope": "Paired observations", "alternative": "Batch effects",
            "update_reason": "Variance changed between conditions",
            "citations": [{"id": "E1", "relation": "supports", "quote": excerpts[0]["abstract"],
                           "interpretation": "The earlier variance prediction was too small."}],
            "test": {"dataset": "Paired observations", "split": "Separate batches", "baseline": "A",
                     "intervention": "B", "metric": "variance ratio", "direction": "at_least", "threshold": 1.1,
                     "protocol": "Compare within each batch", "confound_check": "Block by batch"},
        }
        def edit(draft):
            draft["citations"].clear()

        accepted, error = review_proposal(raw, excerpts, "variance", edit)
        self.assertEqual(error, "")
        self.assertEqual(accepted["citations"][0]["quote"], excerpts[0]["abstract"])
        self.assertEqual(review_proposal(raw, excerpts, "variance", lambda _: "Need a second study"),
                         (None, "Need a second study"))
        raw["citations"][0]["id"] = "not-retrieved"
        rejected, error = review_proposal(raw, excerpts, "variance", self.fail)
        self.assertIsNone(rejected)
        self.assertTrue(error)

    def test_strategy_decision_does_not_modify_known_issues_and_diversification_has_limits(self):
        from scripts.research_strategy import MethodStrategy

        def issue(key, impact):
            return {"id": key, "question": "Which measurement explains variance?", "claim_a": "An acquisition factor",
                    "claim_b": "A scene factor", "reason": "The predictions differ",
                    "impact": impact, "uncertainty": 3, "testability": 4}

        known = {"acquisition": issue("acquisition", 5)}
        strategy = MethodStrategy()
        alternative = "context"
        query = Query("catalog", ("context",), issue=alternative)
        for impact, expected in [(5, alternative), (2, "acquisition")]:
            decision = strategy.select_focus({"issues": [issue(alternative, impact)]}, known, "acquisition",
                                             [query], Memory(), [], alternative)
            self.assertEqual(decision.issue, expected)
            self.assertEqual(decision.chose_alternate, expected == alternative)
            self.assertEqual(list(known), ["acquisition"])
            self.assertIn(alternative, decision.newly_proposed)

    def test_planning_reservation_is_recorded_as_budget_exhaustion_without_dispatch(self):
        from scripts.research_cloud import CloudModel, ModelConfig
        from scripts.research_ports import ApiBudget

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "catalog.sqlite3")
            collector.connect_db(path).close()
            model = CloudModel(ModelConfig("https://unused.invalid/v1", "offline", "unused"), ApiBudget(0, 0))
            result = exploration.investigate("case", "Measure a variable", "", "method", Memory(),
                                            PaperSearch(path, ("catalog",)), model, exploration.Limits(1, 1, 1, 0, 0))
        self.assertEqual((result["stop"], result["outcome"]), ("api_budget", "budget_exhausted"))
        self.assertEqual(model.attempts, [])
        self.assertFalse(result["ok"])

    def test_saturation_requires_scientific_review_after_repetition(self):
        from scripts.research_outcomes import ResearchOutcome, StopReason, conclude, stop_after_round

        repeated = {"E1", "E2"}
        stop = stop_after_round("method", "q", True, ("q", repeated), repeated, [{"outcome": "hits", "novel": 0}])
        self.assertEqual(stop, StopReason.SATURATION_CANDIDATE)
        for roles, expected in [(("background",), StopReason.EVIDENCE_REVIEW),
                                (("challenges",), StopReason.EVIDENCE_REVIEW),
                                (("challenges", "transfer"), StopReason.SATURATED)]:
            proposal = {"citations": [{"relation": role} for role in roles]}
            resolved, outcome = conclude(stop, proposal, False, True, [], [], ("arxiv",))
            self.assertEqual(resolved, expected)
            self.assertEqual(outcome == ResearchOutcome.SATURATED, expected == StopReason.SATURATED)

    def test_public_report_links_reject_credentials_and_non_document_schemes(self):
        from scripts.research_reports import md, source_link

        self.assertEqual(source_link("https://researcher:private@example.org/paper"), "无")
        self.assertEqual(source_link("file:///private/path"), "无")
        self.assertNotIn("<", md("<paper> [field] | signal"))
        self.assertNotIn("[", md("<paper> [field] | signal"))

    def test_document_reader_can_only_attach_documents_and_cannot_rewrite_source_or_search(self):
        from scripts.research_evidence import Evidence

        index = Evidence(set())
        source = collector.Paper(title="Spectral measurement", abstract="Repeated observations reduced noise.",
                                 raw={}, source="catalog", external_id="sample-1")
        identifiers, _ = index.add([source])
        self.assertEqual(source.raw, {})
        item = identifiers[0]
        searches = [{"issue": "signal", "lane": "direct", "evidence": [item], "qualified_evidence": [item]}]
        excerpts = index.excerpts(searches, "signal")

        def reader(excerpts_copy, records_copy, search_copy):
            excerpts_copy[0]["abstract"] = "Different text"
            search_copy[0]["evidence"].clear()
            records_copy[item].update(title="Different title", document={"sha256": "a" * 64, "passages": []})

        index.review_documents(excerpts, searches, reader)
        self.assertEqual(index.items[item]["title"], "Spectral measurement")
        self.assertEqual(excerpts[0]["abstract"], source.abstract)
        self.assertEqual(searches[0]["evidence"], [item])
        self.assertEqual(excerpts[0]["document"]["sha256"], "a" * 64)


class ScientificAdmissionTests(unittest.TestCase):
    @staticmethod
    def draft(citations):
        fields = ("dataset", "split", "baseline", "intervention", "metric", "protocol", "confound_check")
        return {"claim": "A preregistered contrast may change variance", "scope": "Two balanced groups",
                "alternative": "A batch effect", "update_reason": "Test a distinct comparison",
                "citations": citations, "test": {**dict.fromkeys(fields, "paired observations"),
                                                "threshold": 1.0, "direction": "at_least"}}

    def test_title_only_claims_cannot_create_a_hypothesis_or_count_as_scientific_support(self):
        entries = exploration.with_anchors([{"id": "E1", "source": "catalog", "title": "Performance decreases under noise",
                                             "abstract": "This paper compares two acquisition schemes.", "outside_category": ""}])
        title = {"anchor": "E1-T", "interpretation": "A comparison was reported."}
        context = {"anchor": "E1-A1", "relation": "background", "interpretation": "Supplies design context."}
        for role in ("supports", "challenges", "boundary", "alternative", "transfer", "background"):
            with self.subTest(role=role):
                draft = self.draft([dict(title, relation=role)])
                self.assertIsNone(exploration.validate_proposal(draft, entries, "contrast")[0])
                draft["citations"].append(context)
                approved, _ = exploration.validate_proposal(draft, entries, "contrast")
                self.assertEqual(approved["citations"][0]["relation"], "background")
                self.assertEqual(approved["citations"][0]["source_part"], "title")
                self.assertEqual(approved["evidence_basis"], "context_only")

    def test_source_objective_or_hypothetical_failure_is_not_a_result(self):
        from scripts.research_evidence import observed_adverse_result
        for quote in ("We study failure modes of both approaches.", "Whether performance decreases is unknown.",
                      "If accuracy decreased, the design would require adaptation.", "Error decreased in the trial.",
                      "There was no lower accuracy on the held-out set.", "We did not observe worse performance."):
            self.assertFalse(observed_adverse_result(quote), quote)
        for quote in ("Performance decreases under a held-out condition.", "The measurements showed no benefit.",
                      "Accuracy decreased in a randomized test.", "测量显示准确率下降。"):
            self.assertTrue(observed_adverse_result(quote), quote)
        text = "We aim to test a comparison between two conditions."
        rows = [{"id": "E1", "title": "A comparative design", "abstract": text}]
        draft = self.draft([{"id": "E1", "quote": text, "relation": "supports", "interpretation": "Possible support."}])
        approved, _ = exploration.validate_proposal(draft, rows, "contrast")
        self.assertEqual(approved["citations"][0]["role_rejection"], "intent_or_hypothesis_only")
        self.assertEqual(approved["evidence_basis"], "context_only")

    def test_counter_role_needs_distinct_source_bound_condition(self):
        records = exploration.with_anchors([{"id": "E1", "title": "Testing a sensor", "source": "catalog",
                        "abstract": "Performance decreases under noise. We held exposure constant during acquisition.",
                        "outside_category": ""}])
        common = {"relation": "challenges", "anchor": "E1-A1", "interpretation": "An adverse result was measured.",
                  "comparison": "The predicted gain assumes the same exposure."}
        for condition, role in [("E1-A1", "background"), ("E1-T", "background"), ("E2-A2", "background"),
                                ("E1-A2", "challenges")]:
            result, _ = exploration.validate_proposal(self.draft([dict(common, condition_anchor=condition)]),
                                                     records, "contrast")
            self.assertEqual(result["citations"][0]["relation"], role)
            if role == "challenges":
                self.assertEqual(result["citations"][0]["condition_anchor"], condition)

    def test_untrusted_instructions_cannot_override_experiment_design_or_retrieval_budget(self):
        from scripts.research_experiments import ExperimentPolicy
        from scripts.research_investigation import register_offered_experiment
        from scripts.research_planning import compile_candidates
        from scripts.research_cloud import CloudModel, ModelConfig
        import json

        policy = ExperimentPolicy(True, ("paired_estimators",), 3)
        offers = policy.offers(7)
        spec = offers["X1"]["spec"]
        model_fields = {"resources": {"wall_seconds": 999, "api_calls": 999}, "parameters": {"seed": 99},
                        "command": "arbitrary text", "state": "supported"}
        proposal = {"test": {"metric": offers["X1"]["metric"], "threshold": 0, **model_fields}, **model_fields}
        for selection in (model_fields, "not-offered", ["X1"]):
            self.assertEqual(register_offered_experiment(proposal, selection, offers, policy)["status"], "external")
        chosen = register_offered_experiment(proposal, "X1", offers, policy)
        self.assertEqual(chosen["spec"], spec)
        self.assertEqual(chosen["spec"]["parameters"]["seed"], 7)
        self.assertEqual(policy.wall_seconds, 3)
        self.assertEqual(register_offered_experiment(proposal, "X1", offers, ExperimentPolicy())["status"], "external")
        raw = {"queries": [{"provider": "unapproved", "terms": ["signal"], **model_fields}], **model_fields}
        candidates, trace = compile_candidates(raw, "dynamic", ("catalog",), "cs.CV", 1)
        self.assertEqual(candidates, [])
        self.assertTrue(trace[0]["rejection"])
        raw["queries"] += [{"provider": "catalog", "terms": [word], **model_fields} for word in ("signal", "variance")]
        payload = json.dumps({"choices": [{"message": {"content": json.dumps(raw)}}]}).encode()
        with tempfile.TemporaryDirectory() as temporary:
            # This is an injected protocol fixture; only the SQLite source is live.
            path = Path(temporary, "catalog.db")
            collector.connect_db(path).close()
            model = CloudModel(ModelConfig("https://unused.invalid/v1", "offline", "unit"),
                               ApiBudget(2, 5000), transport=lambda *_: payload)
            result = exploration.investigate("study", "Observe a signal", "", "dynamic", Memory(),
                                            PaperSearch(path, ("catalog",)), model, exploration.Limits(1, 1, 1, 2, 5000))
        self.assertEqual(result["retrieval"]["maximum"], 1)
        self.assertEqual(len(result["retrieval"]["attempts"]), 1)
        self.assertEqual(result["api"]["calls"], 1)
        self.assertEqual(result["api"]["max_calls"], 2)
        self.assertEqual(result["limits"]["rounds"], 1)
