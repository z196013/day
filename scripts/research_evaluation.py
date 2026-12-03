"""Read-only, paired evaluation of a frozen research archive. Never contacts a model."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import asdict
from pathlib import Path


PROTOCOL = "paired-archive-1"


def digest(value: object) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def implementation_digest(root: Path) -> str:
    sources = [*root.glob("scripts/*.py"), root / "resources/research-methodology.toml",
               *root.glob("resources/migrations/*.sql")]
    return digest([(p.relative_to(root).as_posix(), digest(p.read_text(encoding="utf-8"))) for p in sorted(sources)])


def scientific_judgment(proposal: dict | None) -> dict | None:
    """Compare the claim, test, and evidence actually credited, across archive formats."""
    if proposal is None:
        return None
    fields = ("id", "quote", "relation", "interpretation", "condition_quote", "comparison",
              "outside_category", "mapping", "assumption", "origin_run", "document_sha256", "page")
    citations = [{key: citation[key] for key in fields if key in citation} for citation in proposal["citations"]]
    return {**{key: proposal[key] for key in ("claim", "scope", "alternative", "update_reason", "issue", "test")},
            "citations": citations}


def strategy_case(plan, program, memory, previous: list, ceiling: dict) -> dict:
    initial = {**asdict(memory), "seen_keys": sorted(memory.seen_keys)}
    identity = digest([program.fingerprint, initial, previous, ceiling])
    decision = plan(program, memory, previous, ceiling)
    # The focus may include unpublished research. Only its digest goes into a report.
    choices = {key: decision[key] for key in ("focus", "feedback_event", "limits", "preferred_source",
                                                "alternate_issue", "cooldown_sources")}
    return {"input": identity, **{key: decision[key] for key in ("phase", "allowance", "reason", "rules")},
            "direction_digest": digest(choices)}


def review_case(record: dict, validate, with_anchors) -> dict | None:
    """Use the same retained response and source archive in both arms."""
    attempt = next((a for a in reversed(record.get("model_attempts", []))
                    if a["phase"] == "synthesis" and a["status"] == "ok" and a.get("response_body")), None)
    if not attempt:
        return None
    try:
        envelope = json.loads(attempt["response_body"])
        response = json.loads(envelope["choices"][0]["message"]["content"])
        if not isinstance(response, dict):
            raise ValueError("Malformed retained response")
    except (ValueError, KeyError, IndexError, TypeError):
        return {"input": digest(record), "availability": "unreadable_response"}
    try:
        sources = {p["id"]: p for p in record["evidence"]}
        if len(sources) != len(record["evidence"]):
            raise ValueError("Ambiguous archived paper identity")
        if "synthesis_trace" in record:
            # Authorization to cite comes from the original presentation. Text must
            # still occur in the archived source, which validate() checks.
            packet = record["synthesis_trace"]["evidence"]
            evidence = [{**sources[p["id"]], "anchors": p["anchors"]} for p in packet]
            basis = "retained_packet"
        else:
            # Older archives did not record the presented subset. Use an explicit
            # retrospective corpus. Do not count this as replay of the original prompt.
            evidence = list(sources.values())
            rows = response.get("citations")
            if isinstance(rows, list) and any(isinstance(c, dict) and c.get("anchor") for c in rows):
                evidence = with_anchors(evidence)
            basis = "reconstructed_archive"
    except (ValueError, KeyError, TypeError):
        return {"input": digest(record), "availability": "invalid_source_archive"}
    identity = digest([response, evidence, record["issue"], basis])
    proposal, _ = validate(response, evidence, record["issue"])
    citations = (proposal or {}).get("citations", [])
    return {"input": identity, "availability": basis,
            "admitted": bool(proposal), "decision_digest": digest(scientific_judgment(proposal)),
            "trace_digest": digest(proposal),
            "citations": len(citations), "counter": sum(c["relation"] == "challenges" for c in citations),
            "transfer": sum(c["relation"] == "transfer" for c in citations)}


def evaluate(state: Path, config: Path) -> dict:
    # The compatibility facade makes the exact same evaluator usable with PR 4.
    from scripts.research_explore import validate_proposal, with_anchors
    from scripts.research_memory import Memory, ResearchStore
    from scripts.research_policy import Program, RESOURCES, ROOT, next_plan

    program = Program.load(config)
    cases, history = {}, []
    totals = Counter()
    with closing(sqlite3.connect(state.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("Archive integrity check failed")
        for row in db.execute("SELECT id,result FROM research_runs WHERE project=? ORDER BY id", (program.project,)):
            record = json.loads(row["result"])
            totals["runs"] += 1
            totals["run_report_model_attempts"] += record.get("api", {}).get("calls", 0)
            totals["registered_hypotheses"] += int(bool(record.get("proposal")))
            totals["verified_synthetic_trials"] += int((record.get("experiment") or {}).get("status") == "verified")
            totals["search_failures"] += record.get("metrics", {}).get("retrieval_failures", 0)
            case = review_case(record, validate_proposal, with_anchors)
            if case:
                cases["review-" + digest(row["id"])[:24]] = case
        for row in db.execute("""SELECT t.*,s.snapshot FROM research_ticks t LEFT JOIN research_sessions s
                                 ON s.tick=t.id WHERE project=? ORDER BY slot,attempt,id""", (program.project,)):
            plan, summary = json.loads(row["plan"]), json.loads(row["summary"])
            initial = json.loads(row["snapshot"] or "{}").get("memory")
            if initial is not None and row["config_digest"] == program.fingerprint:
                memory = Memory(**{**initial, "seen_keys": set(initial["seen_keys"])})
                # Normalize both strategies to this ticket's actual admission ceiling.
                ceiling = plan["allowance"]
                previous = [h for h in reversed(history[-12:]) if h["state"] == "done"]
                cases["plan-" + digest(row["id"])[:24]] = strategy_case(next_plan, program, memory, previous, ceiling)
            history.append({**summary, "state": row["state"], "plan": plan})
        # Completed tickets can discard the temporary replay snapshot. Assess one
        # prospective decision from the actual current memory and archived ledger.
        # Anchor the accounting month to the archive, independent of wall time.
        with ResearchStore(None) as copy:
            db.backup(copy.conn)
            copy.conn.execute("PRAGMA query_only=ON")
            memory = copy.snapshot(program.project, "method", long_term=True)
        lifetime, monthly, project_spend = Counter(), Counter(), Counter()
        last_month = None
        for row in db.execute("SELECT project,state,month,plan,used FROM research_ticks ORDER BY month,slot,attempt,id"):
            charge = json.loads(row["used"]) if row["state"] == "done" else json.loads(row["plan"])["allowance"]
            if row["month"] != last_month:
                monthly.clear()
                last_month = row["month"]
            monthly.update(charge)
            lifetime.update(charge)
            if row["project"] == program.project:
                project_spend.update(charge)
        totals["project_ledger_model_calls"] = project_spend["model_calls"]
        totals["project_ledger_output_tokens"] = project_spend["output_tokens"]
        if last_month:
            ceiling = {k: max(0, min(program.monthly[k] - monthly[k], program.lifetime[k] - lifetime[k])) for k in RESOURCES}
            previous = [h for h in reversed(history[-12:]) if h["state"] == "done"]
            cases["plan-current"] = strategy_case(next_plan, program, memory, previous, ceiling)
        totals["practice_updates"] = db.execute("""SELECT count(*) FROM research_updates u JOIN
            research_hypotheses h ON h.id=u.hypothesis WHERE h.project=? AND u.kind='experiment'""",
                                                (program.project,)).fetchone()[0]
    if not totals["runs"]:
        raise ValueError("Project has no archived investigations")
    bottlenecks = []
    if totals["registered_hypotheses"] < totals["runs"]:
        bottlenecks.append("compare_rejected_synthesis_against_archived_sources")
    if totals["practice_updates"] < totals["registered_hypotheses"]:
        bottlenecks.append("measure_registered_hypotheses_with_existing_permissions")
    if totals["search_failures"]:
        bottlenecks.append("pair_retrieval_strategies_on_fixed_failures")
    inputs = {key: entry["input"] for key, entry in cases.items()}
    return {"protocol": PROTOCOL, "evaluator_sha256": digest(Path(__file__).read_text(encoding="utf-8")),
            "implementation_sha256": implementation_digest(ROOT),
            "corpus_sha256": digest([program.fingerprint, totals, inputs]), "observed": dict(totals),
            "cases": cases, "review_topics": bottlenecks}


def compare(baseline: dict, candidate: dict) -> dict:
    for key in ("protocol", "evaluator_sha256", "corpus_sha256"):
        if baseline[key] != candidate[key]:
            raise ValueError("Evaluator or research inputs differ")
    before, after = baseline["cases"], candidate["cases"]
    if not before or set(before) != set(after):
        raise ValueError("Paired cases are missing")
    for key in before:
        if before[key]["input"] != after[key]["input"]:
            raise ValueError("Paired case inputs differ")
    paired = [key for key in before if key.startswith("plan-") or "admitted" in before[key] and "admitted" in after[key]]
    if not paired:
        raise ValueError("Archive contains no evaluable paired decisions")
    def judgment(case):
        return {name: value for name, value in case.items() if name != "trace_digest"}

    changed = [key for key in paired if judgment(before[key]) != judgment(after[key])]
    provenance = [key for key in paired if before[key] != after[key] and key not in changed]
    return {"protocol": PROTOCOL, "corpus_sha256": baseline["corpus_sha256"], "pairs": len(paired),
            "unavailable_pairs": len(before) - len(paired),
            "strategy_pairs": sum(key.startswith("plan-") for key in paired),
            "review_pairs": sum("admitted" in before[key] for key in paired),
            "changed": changed, "provenance_only": provenance,
            "implementation_sha256": [baseline["implementation_sha256"], candidate["implementation_sha256"]],
            "new_model_calls": 0, "scope": "retrospective_engineering_comparison"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True, dest="action")
    audit = sub.add_parser("assess")
    audit.add_argument("state", type=Path)
    audit.add_argument("config", type=Path)
    diff = sub.add_parser("compare")
    diff.add_argument("baseline", type=Path)
    diff.add_argument("candidate", type=Path)
    args = parser.parse_args()
    if args.action == "assess":
        report = evaluate(args.state, args.config)
    else:
        report = compare(*(json.loads(path.read_text(encoding="utf-8-sig"))
                           for path in (args.baseline, args.candidate)))
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
