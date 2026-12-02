import contextlib
import io
import json
import os
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from scripts import collect_cv_papers as watch
from scripts import research_explore as explore
from scripts.research_query import compile_query
from scripts import research_sources as sources


PRIMARY = "Underwater Image Enhancement with Color Calibration"
RIVAL = "Benchmarking Cross-Water Failure in Color Calibration"
TRANSFER = "Wavelength-Dependent Light Transport in Turbid Media"
PRIMARY_QUOTE = "The method reduces color cast on the training water type"
RIVAL_QUOTE = "Performance decreases under a new water type"
RIVAL_CONDITION = "We hold out a water type during training"
TRANSFER_QUOTE = "Attenuation varies independently by wavelength and turbidity"
ENV = {"RESEARCH_LLM_BASE_URL": "https://models.example.test/v1",
       "RESEARCH_LLM_MODEL": "synthetic-cloud-response", "RESEARCH_LLM_API_KEY": "fake-key"}


def paper(title, abstract, external_id):
    return watch.Paper(title=title, abstract=abstract, source="arXiv cs.CV", external_id=external_id,
                       paper_url=f"https://arxiv.org/abs/{external_id}", published_date="2026-12-01")


def proposal(evidence):
    quotes = {PRIMARY: (PRIMARY_QUOTE, "supports"), RIVAL: (RIVAL_QUOTE, "challenges"),
              TRANSFER: (TRANSFER_QUOTE, "transfer")}
    return {
        "claim": "估计水体类型后进行分波段校准，可能降低跨水体颜色误差。",
        "scope": "具有配对参考图像且有独立水体标签的数据。",
        "alternative": "改进可能来自数据增强而非水体校准。",
        "update_reason": "跨水体失效记录提示需要控制水体类型。",
        "citations": [{"id": row["id"], "quote": quotes[row["title"]][0],
                       "relation": quotes[row["title"]][1], "interpretation": "Compare changes across water types.",
                       "condition_quote": RIVAL_CONDITION, "comparison": "Cross-water calibration assumes robustness.",
                       "mapping": "Apply attenuation by wavelength in the image formation model.",
                       "assumption": "The medium is homogeneous within a patch."}
                      for row in evidence if row["title"] in quotes],
        "test": {
            "dataset": "水槽配对水下图像及水体类型标签", "split": "按水体类型留一组作为未见测试集",
            "baseline": "同网络与同增强，无水体条件校准", "intervention": "只启用水体条件校准",
            "metric": "对照组减干预组的平均 CIEDE2000，单位 ΔE00", "direction": "at_least", "threshold": 1.0,
            "protocol": "固定训练集和随机种子，训练两个版本，在各留出水体上配对计算误差差值。",
            "confound_check": "两组用同一组水体标签、图像、曝光和训练预算。",
        },
    }


def issue(issue_id, impact, uncertainty):
    return {"id": issue_id, "question": f"Which factor is limiting {issue_id}?",
            "claim_a": "A physics-informed constraint reduces the error",
            "claim_b": "Data coverage, not the constraint, explains the difference",
            "impact": impact, "uncertainty": uncertainty, "testability": 4,
            "reason": "The explanations imply different behavior on a held-out domain."}


class FixtureModel:
    """Serve scripted cloud responses through the production HTTP client."""

    def __init__(self):
        self.requests = []

    def open(self, request, *, timeout):
        payload = json.loads(request.data)
        self.requests.append(payload)
        system = payload["messages"][0]["content"]
        data = json.loads(payload["messages"][1]["content"])
        if "feasible, human-run test" in system:
            result = proposal(data["evidence"])
            if any(item["state"] == "refuted" for item in data["feedback"]):
                result["claim"] = "跨水体改善可能仅在标定了浑浊度的样本中出现。"
                result["test"]["intervention"] = "仅启用带浑浊度标定的水体条件校准"
                result["update_reason"] = "原方案未达到阈值，本次限定适用范围并显式控制浑浊度。"
        elif "bottleneck questions" in system:
            refuted = any(item["state"] == "refuted" for item in data["feedback"])
            result = {
                "issues": [issue("distractor", 4, 4), issue("colour", 3 if refuted else 5, 4)],
                "queries": [
                    {"issue": "distractor", "provider": "catalog", "terms": ["deep neural networks"], "lane": "direct"},
                    {"issue": "colour", "provider": "catalog", "terms": ["underwater image enhancement"],
                     "lane": "direct"},
                    {"issue": "colour", "provider": "catalog", "terms": ["cross water failure"], "lane": "counter"},
                    {"issue": "colour", "provider": "arxiv", "terms": ["light transport"], "lane": "transfer",
                     "category": "physics.optics"},
                ],
            }
        else:
            result = {
                "queries": [{"provider": "catalog", "terms": ["color cast"], "lane": "direct"}],
                "stop": bool(data["excerpts"]),
            }
        response = {"choices": [{"message": {"content": json.dumps(result)}}],
                    "usage": {"prompt_tokens": 80, "completion_tokens": 40}}
        return io.BytesIO(json.dumps(response).encode())


class ExplorationCliTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.catalog = self.root / "papers.db"
        self.db = self.root / "exploration.db"
        self.reports = self.root / "reports"
        conn = watch.connect_db(self.catalog)
        try:
            with conn:
                run_id = watch.start_run(conn, "2026-12-01", ["arxiv"], "2026-12-01T08:00:00+08:00")
                for item in [
                    paper(PRIMARY, PRIMARY_QUOTE, "2612.00001"),
                    paper(RIVAL, RIVAL_QUOTE + ". " + RIVAL_CONDITION + ".", "2612.00002"),
                ]:
                    watch.upsert_paper(conn, item, run_id, "2026-12-01T08:00:00+08:00")
        finally:
            conn.close()
        self.actual_catalog = self.catalog.read_bytes()
        self.cloud = FixtureModel()
        for patcher in (
            patch.dict(os.environ, ENV),
            patch.object(sources.urllib.request, "build_opener", return_value=self.cloud),
            patch.object(watch, "search_arxiv", side_effect=self.search),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    @staticmethod
    def search(query, _limit, **_):
        if "physics.optics" in query:
            item = paper(TRANSFER, TRANSFER_QUOTE, "2612.00003")
            item.raw["categories"] = ["physics.optics"]
            return [item]
        return []

    def cli(self, *arguments):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            result = explore.main(["--memory-db", str(self.db), *arguments])
        self.assertEqual(result, 0, out.getvalue() + err.getvalue())
        return out.getvalue()

    def execute(self, command, *arguments):
        return self.cli(command, "--papers-db", str(self.catalog), "--reports-dir", str(self.reports),
                        "--api-calls", "4", "--queries", "6", *arguments)

    def results(self, mode):
        return [json.loads(path.read_text(encoding="utf-8"))
                for path in sorted(self.reports.glob(f"*-{mode}.json"))]

    def test_compares_same_inputs_without_committing_research_state(self):
        self.execute("compare")
        fixed, dynamic, method = (self.results(mode)[0] for mode in explore.MODES)
        self.assertEqual(fixed["api"]["calls"], 1)  # Shared synthesis, no model planning.
        self.assertEqual(fixed["metrics"]["retrieval_attempts"], 6)
        self.assertEqual(dynamic["stop"], "model_stop")
        self.assertEqual(method["stop"], "balanced_search")
        self.assertEqual(method["issue"], "colour")  # The model listed another question first.
        self.assertEqual([row["lane"] for row in method["searches"]], ["direct", "counter", "transfer"])
        self.assertTrue(method["searches"][0]["cache_hit"])
        self.assertEqual(method["metrics"]["cross_domain_categories"], ["physics.optics"])
        self.assertEqual(method["metrics"]["challenging_papers_cited"], 1)
        self.assertEqual(method["metrics"]["transfer_papers_cited"], 1)
        self.assertEqual(method["metrics"]["unique_papers"], 3)
        self.assertTrue(method["proposal"]["test"])
        self.assertEqual(fixed["limits"], dynamic["limits"])
        self.assertEqual(dynamic["limits"], method["limits"])
        self.assertFalse(self.db.exists())
        self.assertEqual(self.catalog.read_bytes(), self.actual_catalog)
        self.assertEqual(len(list(self.reports.glob("*-comparison.md"))), 1)

    def test_feedback_reorders_search_and_registers_a_new_hypothesis_version(self):
        self.execute("run")
        first = self.results("method")[0]
        key = first["proposal"]["id"]
        self.cli("review", "--hypothesis", key, "--judgment", "revise", "--note", "Use a held-out water type.")
        recorded = json.loads(self.cli("experiment", "--hypothesis", key, "--value", "0.4",
                                       "--note", "Same split and baseline. The effect was below 1 ΔE00."))
        self.assertEqual(recorded["after"], "refuted")
        self.execute("run")
        second = self.results("method")[-1]
        self.assertEqual(second["searches"][0]["lane"], "counter")
        self.assertEqual(second["issue"], "colour")
        self.assertEqual(second["decisions"][0]["ranking"][0]["adjustments"]["experiment"], 6)
        self.assertEqual(second["metrics"]["new_to_memory"], 0)
        self.assertEqual(second["proposal"]["parent"], key)
        self.assertNotEqual(second["proposal"]["test"]["intervention"], first["proposal"]["test"]["intervention"])
        self.cli("experiment", "--hypothesis", key, "--value", "1.3", "--note", "An independent replication.")
        status = json.loads(self.cli("status"))
        self.assertEqual(status["hypotheses"][0]["status"], "proposed")
        self.assertEqual(status["hypotheses"][1]["status"], "mixed")
        self.assertEqual([item["kind"] for item in status["updates"]],
                         ["experiment", "proposal", "experiment", "review", "proposal"])
        before = self.db.read_bytes()
        self.execute("compare")
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(self.catalog.read_bytes(), self.actual_catalog)

    def test_identical_proposal_keeps_the_existing_experiment_record(self):
        self.execute("run")
        self.execute("run")
        first, second = self.results("method")
        self.assertIsNone(second["proposal"])
        self.assertIn(first["proposal"]["id"], " ".join(second["warnings"]))
        status = json.loads(self.cli("status"))
        self.assertEqual(len(status["hypotheses"]), 1)


class GuardTests(unittest.TestCase):
    def test_compiles_inline_and_and_records_repair_without_changing_intent(self):
        raw = {"provider": "catalog", "category": "social science", "lane": "counter", "issue": "measurement",
               "terms": ["thermal transport AND calibration protocol AND independent validation conditions"]}
        query, trace = compile_query(raw, ("catalog", "arxiv"))
        self.assertEqual(query.terms, ("thermal transport", "calibration protocol", "independent validation conditions"))
        self.assertEqual((query.lane, query.issue), ("counter", "measurement"))
        self.assertEqual(trace["raw"], raw)
        self.assertEqual(trace["repairs"], ["split_inline_and", "removed_catalog_category"])
        self.assertIsNone(trace["rejection"])
        self.assertEqual(compile_query(dict(raw, terms=["heat OR mass"]), ("catalog",))[1]["rejection"],
                         "unsupported_or_not_operator")

    def test_recovery_keeps_the_anchor_and_charges_cached_attempts(self):
        searcher = sources.PaperSearch(Path("unused.db"), ("arxiv",))
        target = paper("Heat transport in materials", "We evaluate heat transport on two materials.", "2612.00006")
        distractor = paper("Signal calibration", "We study robotic positioning.", "2612.00007")
        query = sources.Query("arxiv", ("heat transport", "specific missing protocol"), "physics.optics")
        with patch.object(watch, "search_arxiv", side_effect=[[], [target, distractor]]) as provider:
            for _ in range(2):
                budget = sources.RetrievalBudget(2)
                result = searcher.search(query, 5, budget=budget)
                self.assertEqual(result.papers, [target])
                self.assertEqual([row["step"] for row in budget.attempts], ["exact", "relax_and_expand"])
                self.assertEqual(result.attempts[-1]["rejected"][0]["reason"], "missing_original_concept")
                self.assertEqual(budget.remaining, 0)
            self.assertEqual(provider.call_count, 2)
            self.assertTrue(all(row["cached"] for row in budget.attempts))

    def test_general_paper_does_not_become_challenge_or_transfer(self):
        excerpt = {"id": "E1", "title": PRIMARY, "abstract": PRIMARY_QUOTE}
        for role in ("challenges", "transfer"):
            draft = proposal([excerpt])
            draft["citations"][0]["relation"] = role
            result, error = explore.validate_proposal(draft, [excerpt], "colour")
            self.assertFalse(error)
            self.assertEqual(result["citations"][0]["relation"], "background")
            self.assertEqual(result["citations"][0]["proposed_relation"], role)

    @patch.object(sources.time, "sleep")
    def test_retries_consume_attempts_without_spending_the_synthesis_reserve(self, sleep):
        config = sources.ModelConfig("https://models.example.test/v1", "fake-key", "test")
        budget = sources.ApiBudget(3, 600)
        model = sources.CloudModel(config, budget)
        headers = Message()
        headers["Retry-After"] = "4"
        valid = json.dumps({"choices": [{"message": {"content": '{"ok":true}'}}]}).encode()
        model.opener = Mock()
        model.opener.open.side_effect = [
            HTTPError(config.endpoint, 429, "test", headers, None),
            io.BytesIO(valid), io.BytesIO(valid),
        ]
        self.assertTrue(model.complete("plan", {}, 150, reserve=200)["ok"])
        sleep.assert_called_once_with(4.0)
        with self.assertRaises(sources.BudgetExhausted):
            model.complete("more planning", {}, 150, reserve=200)
        self.assertTrue(model.complete("synthesis", {}, 200)["ok"])
        self.assertEqual(model.opener.open.call_count, 3)
        self.assertEqual(budget.reserved_output_tokens, 500)

    def test_fabricated_quote_or_unknown_id_cannot_register_a_hypothesis(self):
        excerpts = [{"id": "E1", "title": PRIMARY, "abstract": PRIMARY_QUOTE}]
        model_result = proposal(excerpts)
        citation = model_result["citations"][0]
        for invalid in [dict(citation, id="E99"), dict(citation, quote="A fabricated experimental result")]:
            model_result["citations"] = [invalid]
            saved, reason = explore.validate_proposal(model_result, excerpts, "colour")
            self.assertIsNone(saved)
            self.assertIn("引文", reason)
        model_result["citations"] = [citation]
        model_result["test"]["threshold"] = float("nan")
        self.assertIsNone(explore.validate_proposal(model_result, excerpts, "colour")[0])

    def test_category_feed_is_filtered_and_keeps_provenance_when_api_is_blocked(self):
        transfer = paper(TRANSFER, TRANSFER_QUOTE, "2612.00003")
        unrelated = paper("Other Optics", "An unrelated paper.", "2612.00004")
        searcher = sources.PaperSearch(Path("unused.db"), ("arxiv",))
        status = watch.FetchError("HTTP 403", status=403)
        query = sources.Query("arxiv", ("light transport",), "physics.optics", lane="transfer")
        budget = sources.RetrievalBudget(4)
        with patch.object(watch, "search_arxiv", side_effect=status) as api, \
                patch.object(watch, "fetch_url", return_value="feed") as feed, \
                patch.object(watch, "parse_arxiv_feed", return_value=[transfer, unrelated]):
            outcome = searcher.search(query, 5, budget=budget)
            self.assertEqual(outcome.papers, [transfer])
            self.assertIn("daily Atom", outcome.detail)
            self.assertTrue(searcher.search(query, 5).cached)
            self.assertEqual(searcher.search(sources.Query("arxiv", ("turbidity",), "physics.optics"), 5, budget=budget).papers,
                             [transfer])
        self.assertEqual(len(budget.attempts), 3)
        self.assertEqual(api.call_count, 1)
        self.assertEqual(feed.call_count, 1)
        self.assertIn("/physics.optics", feed.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
