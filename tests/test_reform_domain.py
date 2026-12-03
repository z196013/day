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
