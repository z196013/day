"""Release gates independent of a model provider or external GitHub account."""

import base64
import copy
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.research_checkpoint import pack, publish_checkpoint, unpack
from scripts.research_evaluation import compare, review_case, scientific_judgment, strategy_case
from scripts.research_domain import Memory
from scripts.research_policy import Program, next_plan
from scripts.research_memory import ResearchStore

ROOT = Path(__file__).resolve().parents[1]


class ReleaseGates(unittest.TestCase):
    def test_missing_paper_in_a_saved_packet_cannot_be_graded_as_rejected_science(self):
        envelope = {"choices": [{"message": {"content": "{}"}}]}
        record = {"model_attempts": [{"phase": "synthesis", "status": "ok", "response_body": json.dumps(envelope)}],
                  "evidence": [], "synthesis_trace": {"evidence": [{"id": "E1", "anchors": []}]}}
        case = review_case(record, None, None)
        self.assertEqual(case["availability"], "invalid_source_archive")
        self.assertNotIn("admitted", case)

    def test_trace_additions_are_separate_from_scientific_reclassification(self):
        common = {key: key for key in ("claim", "scope", "alternative", "update_reason", "issue", "test")}
        citation = {"id": "E1", "quote": "The observed effect", "relation": "challenges"}
        old = {**common, "citations": [citation]}
        new = {**common, "citations": [{**citation, "source_part": "abstract"}]}
        self.assertEqual(scientific_judgment(old), scientific_judgment(new))
        new["citations"][0]["relation"] = "background"
        self.assertNotEqual(scientific_judgment(old), scientific_judgment(new))

    def test_strategy_direction_is_an_outcome_even_under_the_same_phase_and_allowance(self):
        program = Program.load(ROOT / "examples/research-program.toml")
        def alternate(*args):
            return {**next_plan(*args), "alternate_issue": "different_public_test_question"}
        inputs = (program, Memory(), [], dict(program.monthly))
        baseline, candidate = (strategy_case(policy, *inputs) for policy in (next_plan, alternate))
        self.assertEqual(baseline["input"], candidate["input"])
        self.assertEqual(baseline["phase"], candidate["phase"])
        self.assertNotEqual(baseline["direction_digest"], candidate["direction_digest"])
        self.assertNotIn("different_public_test_question", str(candidate))

    def test_evaluation_requires_the_same_cases_and_frozen_inputs(self):
        result = {"protocol": "test", "corpus_sha256": "study", "evaluator_sha256": "rubric", "implementation_sha256": "base",
                  "cases": {"review-a": {"input": "one", "admitted": True}}}
        other = copy.deepcopy(result)
        other["cases"]["review-a"]["admitted"] = False
        self.assertEqual(compare(result, other)["changed"], ["review-a"])
        for key in ("corpus_sha256", "protocol", "evaluator_sha256"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                compare(result, {**other, key: "different"})
        other["cases"]["review-a"]["input"] = "different"
        with self.assertRaises(ValueError):
            compare(result, other)
        with self.assertRaises(ValueError):
            compare(result, {**other, "cases": {}})

    def test_paid_job_requires_switch_and_successful_restore(self):
        workflow = (ROOT / ".github/workflows/research-program.yml").read_text()
        self.assertIn("github.ref_name == github.event.repository.default_branch && vars.RESEARCH_AUTORUN == '1'", workflow)
        restore_step = workflow.split("name: Restore encrypted state")[1].split("- name: Reserve this cycle")[0]
        self.assertIn('unpack "$dir/bundle"', restore_step)
        self.assertNotIn('if [[ -f', restore_step)
        collector = (ROOT / ".github/workflows/collect-cv-papers.yml").read_text()
        self.assertIn("inputs.operation != 'collect' && github.event.repository.private", collector)
        self.assertIn("test_collect*.py", collector)
        self.assertIn("if: inputs.persist_memory && inputs.operation != 'compare'", collector)

    def test_git_remote_encrypted_restore_and_stale_writer(self):
        shell = shutil.which("bash")
        if os.name == "nt":
            shell = str(Path(shutil.which("git")).resolve().parents[1] / "bin/bash.exe")
        self.assertTrue(shell and Path(shell).exists(), "Git Bash is required for the deployment acceptance test")
        script = (ROOT / "scripts/research-state.sh").as_posix()
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {
                "RESEARCH_STATE_KEY": base64.urlsafe_b64encode(os.urandom(32)).decode(),
                "RESEARCH_STATE_CONTEXT": "local-integration"}):
            root = Path(temp)
            git_env = {k: v for k, v in os.environ.items()
                       if not k.upper().startswith(("GIT_", "RESEARCH_"))}
            git_env["GIT_CONFIG_NOSYSTEM"] = "1"
            git_env["GIT_CONFIG_GLOBAL"] = os.devnull

            def run(*args, success=True):
                p = subprocess.run(args, cwd=root, env=git_env, capture_output=True, timeout=25)
                self.assertEqual(p.returncode == 0, success, p.stderr.decode(errors="replace"))
                return p.stdout

            run("git", "init", "--bare", "remote.git")
            run("git", "init")
            run("git", "remote", "add", "origin", (root / "remote.git").as_posix())
            run(shell, script, "fetch", "sender")
            run(shell, script, "fetch", "stale")
            db = root / "memory.sqlite3"
            with ResearchStore(db) as store:
                store.project("verification", "A public test question", "", create=True)
            for directory in ("sender", "stale"):
                pack(db, root / directory)
            (root / "scripts").mkdir()
            shutil.copyfile(script, root / "scripts/research-state.sh")
            checkpoint_env = {**git_env, **{k: os.environ[k] for k in ("RESEARCH_STATE_KEY", "RESEARCH_STATE_CONTEXT")}}
            with patch.dict(os.environ, checkpoint_env, clear=True), patch(
                    "scripts.research_checkpoint.__file__", str(root / "scripts/research_checkpoint.py")):
                publish_checkpoint(db, root / "sender")
            ref = "refs/heads/research-state"
            head = run("git", "ls-remote", "origin", ref)
            run(shell, script, "publish", "stale", success=False)
            self.assertEqual(head, run("git", "ls-remote", "origin", ref))
            run(shell, script, "fetch", "receiver")
            run(shell, script, "fetch", "receiver", success=False)
            recovered = root / "restored.sqlite3"
            unpack(root / "receiver", recovered)
            with self.assertRaises(FileExistsError):
                unpack(root / "receiver", recovered)
            with sqlite3.connect(recovered) as conn:
                self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                self.assertEqual(conn.execute("SELECT id FROM research_projects").fetchone()[0], "verification")
            conn.close()
