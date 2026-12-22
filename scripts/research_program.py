"""Run and audit an autonomous research program using the existing literature collector."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import sqlite3
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, replace
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from . import collect_cv_papers as watch
from .research_checkpoint import cipher, pack, publish_checkpoint, restore, seal, unpack
from .research_documents import DocumentReview
from .research_experiments import canonical, design_id, kernel_id, launch, registration, valid_measurement
from .research_domain import Limits, Memory
from .research_governance import AuthorityError, Decision, POLICY_VERSION, implementation_digest
from .research_investigation import InvestigationOptions, investigate, reuse_identical_proposal
from .research_review import review_sources
from .research_reports import write_reports
from .research_memory import ResearchStore, dump
from .research_policy import RESOURCES, ROOT, Program, next_plan
from .research_practice import import_observation, read_bounded
from .research_runtime import Journal, Runtime
from .research_cloud import CloudModel, ModelConfig
from .research_ports import ApiBudget, RetrievalBudget
from .research_retrieval import PaperSearch
from .research_transport import post_with_deadline


def conduct_trial(runtime: Runtime, program: Program, journal: Journal, result: dict, plan: dict, *,
                  runner: Callable[[dict, int], dict] = launch) -> dict | None:
    proposal = result["proposal"]
    if not proposal:
        return None
    registered = proposal.get("automation", {"status": "external", "reason": "no_compatible_synthetic_recipe"})
    if registered["status"] != "registered":
        return registered
    wall = program.experiments.wall_seconds
    if (not program.experiments.enabled or plan["allowance"].get("experiment_attempts", 0) < 2
            or plan["allowance"].get("experiment_seconds", 0) < 2 * wall):
        return {"status": "external", "reason": "no_reserved_experiment_allowance"}
    saved = runtime.store.registration(program.project, result["id"])
    if saved != proposal or registration(saved, registered["spec"], program.experiments) != registered:
        raise AuthorityError("Experiment differs from its saved registration or approved recipes")
    spec = registered["spec"]
    kernel = kernel_id()
    design = design_id(spec, kernel)
    seen = runtime.trials.find_design(program.project, design)
    if seen:
        if seen[0] == result["id"]:
            return seen[1]
        return {"status": "external", "reason": "same_experiment_inputs_already_tested", "prior_hypothesis": seen[0]}
    runtime.permit_trial(journal.ticket, result["id"], design, wall, spec["recipe"], kernel)
    records = []
    for ordinal in (1, 2):
        receipt = journal.begin("experiment", ordinal, [result["id"], design, wall],
                                {"experiment_attempts": 1, "experiment_seconds": wall}, {"recipe": spec["recipe"]})
        if receipt is None:
            receipt = (runner if ordinal == 1 else launch)(spec, wall)
            journal.complete("experiment", ordinal, receipt)
        records.append(receipt)
        if receipt.get("status") != "measured":
            return {"status": "unverified", "reason": receipt.get("status", "interrupted"), "attempts": records, "spec": spec}
        if not valid_measurement(spec, receipt.get("data")):
            return {"status": "unverified", "reason": "invalid_measurement", "attempts": records, "spec": spec}
    if records[0]["data"] != records[1]["data"]:
        return {"status": "unverified", "reason": "independent_workers_disagreed", "attempts": records, "spec": spec}
    data = records[0]["data"]
    artifact = {"spec": spec, "kernel_sha256": kernel, "python": list(sys.version_info[:3]), "measurement": data,
                "verification": "two_isolated_processes_exact_agreement"}
    digest = hashlib.sha256(canonical(artifact)).hexdigest()
    provenance = {"metric": data["metric"], "artifact_sha256": digest, "fingerprint": digest,
                  "metric_source": "trusted_synthetic_worker", "samples": len(data["replicates"]), "scope": "synthetic",
                  "conditions": spec["parameters"]}
    proof = {"status": "verified", "artifact_sha256": digest, "artifact": artifact}

    def save_proof(feedback: dict) -> None:
        runtime.require_lease(journal.ticket, int(time.time()))
        proof["feedback"] = feedback
        runtime.trials.record(program.project, result["id"], design, proof)

    runtime.store.feedback(result["id"], "experiment", "预登记的合成实验，结果经第二个独立进程复算。",
                           value=data["value"], reference=f"sha256:{digest}", provenance=provenance, on_recorded=save_proof)
    return proof


def execute(runtime: Runtime, program: Program, ticket: str, papers: Path, reports: Path, config: ModelConfig,
            checkpoint=None) -> dict:
    plan = runtime.start(ticket, program)
    journal = Journal(runtime, ticket, checkpoint)
    store = runtime.store

    def initial() -> dict:
        memory = asdict(store.snapshot(program.project, "method", long_term=True))
        memory["seen_keys"] = sorted(memory["seen_keys"])
        keys = set(memory["issues"]) | {item["issue"] for item in memory["hypotheses"]}
        retained = {key: store.reviewed_papers(program.project, key) for key in sorted(keys)}
        return {"memory": memory, "retained": retained}

    code = implementation_digest(ROOT)
    identity = hashlib.sha256(canonical([config.endpoint, config.model, config.token_field, config.json_mode, code,
                                         list(sys.version_info[:3])])).hexdigest()
    snapshot, resumes = runtime.bind(ticket, identity, initial)
    run_id, summary = runtime.draft(ticket)
    if run_id:
        result = store.saved_run(program.project, run_id)
        if result is None:
            raise AuthorityError("Attached run is missing from knowledge storage")
    else:
        limits = Limits(**plan["limits"])

        snapshot["memory"]["seen_keys"] = set(snapshot["memory"]["seen_keys"])
        memory = Memory(**snapshot["memory"])
        searcher = PaperSearch(papers, program.providers, program.home_category)
        search_budget = RetrievalBudget(limits.queries, arxiv_blocked="arxiv" in plan["cooldown_sources"],
                                        crossref_blocked="crossref" in plan["cooldown_sources"], journal=journal)
        model_budget = ApiBudget(limits.api_calls, limits.api_tokens)
        model = CloudModel(config, model_budget, program.model_timeout, retain_responses=True, journal=journal,
                           transport=post_with_deadline)
        review = DocumentReview(plan["allowance"]["pdf_requests"], journal=journal)
        model.retries, model.retry_wait = program.model_retries, program.retry_wait
        context = {key: plan[key] for key in ("phase", "focus", "rules", "methodology_version", "history", "findings")}
        context["preferred_source"] = plan["preferred_source"]
        context["home_category"] = program.home_category
        context["alternate_issue"] = plan.get("alternate_issue", "")
        experiments = program.experiments if plan["allowance"].get("experiment_attempts") else replace(program.experiments, enabled=False)
        context["experiment_capabilities"] = {name: recipe["metric"] for name, recipe in experiments.schema().items()}
        result = investigate(program.project, program.goal, program.prior, "method", memory, searcher, model,
                             limits, InvestigationOptions(context, search_budget, review.enrich,
                                                          lambda issue: snapshot["retained"].get(issue, []), experiments,
                                                          int(ticket[:12], 16) % 1_000_001,
                                                          program.planning_tokens, program.synthesis_tokens))
        result.update(model=config.model, documents=review.attempts, cycle=ticket, program_phase=plan["phase"])
        reuse_identical_proposal(result, memory)
        result["recovery"] = {"resumes": resumes, "model_receipts_replayed": sum(bool(a.get("replayed")) for a in model.attempts),
                              "search_receipts_replayed": sum(bool(a.get("replayed")) for a in search_budget.attempts)}
        fingerprints = sorted({paper["keys"][-1] for paper in result["evidence"]})
        test = (result["proposal"] or {}).get("automation", {}).get("spec") or {}
        progress = hashlib.sha256(canonical([result["issue"], fingerprints, test.get("recipe"),
                                            {key: val for key, val in test.get("parameters", {}).items() if key != "seed"}])).hexdigest()
        summary = {
            "outcome": result["outcome"], "reason": result["stop"], "metrics": result["metrics"],
            "failures": [{"source": row["source"], "http": row.get("http_status"), "step": row["step"]}
                         for row in search_budget.attempts if row["status"] == "failed"],
            "document_attempts": len(review.attempts), "documents_read": sum(row["status"] == "ok" for row in review.attempts),
            "progress": progress if fingerprints or test else None,
        }
        review_receipt = review_sources(result)
        result["governance"] = {"policy_version": POLICY_VERSION, "implementation_sha256": code,
                                "config_sha256": program.fingerprint, "methodology_version": plan["methodology_version"],
                                "review": asdict(review_receipt)}

        def attach_reviewed_run() -> None:
            runtime.governance.record(ticket, Decision.SCIENCE, asdict(review_receipt))
            runtime.attach(ticket, result["id"], summary)

        store.save(result, attach_reviewed_run)
        journal.sync()
    trial = conduct_trial(runtime, program, journal, result, plan)
    if trial:
        result["experiment"] = trial
        summary["experiment_status"] = trial["status"]
    store.finish_run(result, lambda: runtime.finalize(ticket, summary, result["id"]))
    journal.sync()
    write_reports(reports, [result])
    return {"status": "completed", "project": program.project, "phase": plan["phase"],
            "outcome": result["outcome"], "run": result["id"], "documents_read": summary["documents_read"],
            "experiment": summary.get("experiment_status")}


def inbox(runtime: Runtime, directory: Path, project: str) -> dict[str, int]:
    total = {"imported": 0, "duplicate": 0, "invalid": 0}
    if not directory.is_dir():
        return total
    manifests = sorted(directory.glob("*.observation.json"), key=lambda p: p.name, reverse=True)
    for path in manifests[:64]:
        try:
            result = import_observation(runtime.store, path, project)
            total["duplicate" if result.get("duplicate") else "imported"] += 1
        except (OSError, ValueError, OverflowError, TypeError):
            total["invalid"] += 1
    return total


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path(".cache/research/program.toml"))
    parser.add_argument("--state", type=Path, default=Path(".cache/research/state.sqlite3"))
    parser.add_argument("--papers", type=Path, default=Path("papers.db"))
    parser.add_argument("--reports", type=Path, default=Path(".cache/research/program-reports"))
    parser.add_argument("--quiet", action="store_true", help="Expose only operational status to a shared runner log")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("init", "status", "plan", "audit"):
        commands.add_parser(command)
    doctor = commands.add_parser("doctor")
    doctor.add_argument("--check-state-key", action="store_true")
    for command in ("prepare", "tick"):
        action = commands.add_parser(command)
        action.add_argument("--inbox", type=Path)
        if command == "prepare":
            action.add_argument("--ticket-file", type=Path, required=True)
    run = commands.add_parser("execute")
    run.add_argument("--ticket-file", type=Path, required=True)
    run.add_argument("--checkpoint-dir", type=Path, help="Persist encrypted receipts to the Git checkpoint branch")
    import_cmd = commands.add_parser("ingest")
    import_cmd.add_argument("manifest", type=Path)
    dashboard_cmd = commands.add_parser("dashboard")
    dashboard_cmd.add_argument("output", type=Path)
    export_cmd = commands.add_parser("export")
    export_cmd.add_argument("--run")
    trial_cmd = commands.add_parser("export-trial")
    trial_cmd.add_argument("hypothesis")
    trial_cmd.add_argument("output", type=Path)
    for command in ("seal", "restore", "pack", "unpack"):
        action = commands.add_parser(command)
        action.add_argument("checkpoint", type=Path)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.state.resolve() == args.papers.resolve():
            raise ValueError("Campaign state and paper catalog must be different files")
        if args.command == "init":
            args.config.parent.mkdir(parents=True, exist_ok=True)
            with args.config.open("xb") as output:
                output.write((ROOT / "examples" / "research-program.toml").read_bytes())
            print(f"Created {args.config.resolve()}")
            return 0
        if args.command in {"seal", "restore", "pack", "unpack"}:
            if args.command == "seal":
                seal(args.state, args.checkpoint)
            elif args.command == "restore":
                restore(args.checkpoint, args.state)
            elif args.command == "pack":
                pack(args.state, args.checkpoint)
            else:
                unpack(args.checkpoint, args.state)
            return 0
        program = Program.load(args.config)
        if args.command == "doctor":
            ModelConfig.from_env()
            if "catalog" in program.providers:
                PaperSearch(args.papers, ("catalog",), program.home_category)
            if program.pdf_requests:
                importlib.metadata.version("pypdf")
            if args.check_state_key:
                cipher()
            if args.state.exists():
                with closing(sqlite3.connect(args.state.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
                    if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                        raise ValueError("Research database integrity check failed")
            print(dump({"status": "ready", "providers": program.providers, "cloud_configured": True,
                        "experiments": list(program.experiments.schema())}))
            return 0
        with ResearchStore(args.state) as store:
            runtime = Runtime(store)
            if args.command == "audit":
                result = {"project": program.project, "policy_version": POLICY_VERSION,
                          "events": runtime.governance.history(program.project)}
            elif args.command in {"status", "plan"}:
                month = datetime.now(timezone.utc).strftime("%Y-%m")
                usage = runtime.usage(month)
                history = runtime.history(program.project)
                if args.command == "plan":
                    remaining = {key: max(0, min(program.monthly[key] - usage["month"][key],
                                                 program.lifetime[key] - usage["lifetime"][key])) for key in RESOURCES}
                    result = next_plan(program, store.snapshot(program.project, "method", long_term=True),
                                       [row for row in history if row["state"] == "done"], remaining)
                else:
                    result = {"status": "ok", "project": program.project, "usage": usage,
                              "cycles": history, "research": store.status(program.project, "method")}
            elif args.command == "dashboard":
                from .research_dashboard import write_dashboard

                write_dashboard(runtime, program, args.output)
                return 0
            elif args.command == "export":
                saved = store.saved_run(program.project, args.run)
                if saved is None:
                    raise ValueError("No matching research run")
                if not saved["id"].replace("-", "").isalnum():
                    raise ValueError("Invalid saved research run ID")
                if "query_compilation" in saved:
                    export_path = write_reports(args.reports, [saved])
                else:
                    export_path = args.reports / f"{saved['id']}-method.json"
                    watch.atomic_json(export_path, saved)
                result = {"status": "exported", "path": str(export_path.resolve())}
            elif args.command == "export-trial":
                proof = runtime.trials.get(program.project, args.hypothesis)
                if proof is None:
                    raise ValueError("The project has no matching verified experiment")
                args.output.parent.mkdir(parents=True, exist_ok=True)
                with args.output.open("x", encoding="utf-8") as stream:
                    stream.write(dump(proof) + "\n")
                result = {"status": "exported", "path": str(args.output.resolve())}
            elif args.command == "ingest":
                result = import_observation(store, args.manifest, program.project)
            elif args.command == "execute":
                config = ModelConfig.from_env()
                pending = json.loads(read_bounded(args.ticket_file, 4096))
                if pending.get("status") != "reserved":
                    result = {"status": "skipped"}
                else:
                    checkpoint = (lambda: publish_checkpoint(args.state, args.checkpoint_dir)) if args.checkpoint_dir else None
                    result = execute(runtime, program, pending["ticket"], args.papers, args.reports, config, checkpoint)
            else:
                config = ModelConfig.from_env() if args.command == "tick" else None
                imported = inbox(runtime, args.inbox, program.project) if args.inbox else None
                result = runtime.reserve(program)
                if args.command == "prepare":
                    watch.atomic_json(args.ticket_file, result)
                elif result["status"] == "reserved":
                    result = execute(runtime, program, result["ticket"], args.papers, args.reports, config)
                if imported is not None:
                    result["inbox"] = imported
        if args.quiet:
            result = {k: result[k] for k in ("status", "phase", "outcome", "documents_read", "experiment") if k in result}
        print(dump(result))
        return 0
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, OverflowError, sqlite3.Error) as exc:
        message = type(exc).__name__ if args.quiet else f"{type(exc).__name__}: {exc}"
        print(f"Research program: {message}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
