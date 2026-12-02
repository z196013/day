"""Run and audit an autonomous research program using the existing literature collector."""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import collect_cv_papers as watch
from .research_checkpoint import restore, seal
from .research_documents import DocumentReview
from .research_explore import (InvestigationOptions, Limits, investigate, reuse_identical_proposal, write_reports)
from .research_memory import ResearchStore, dump
from .research_policy import ROOT, Program
from .research_practice import import_observation, read_bounded
from .research_runtime import Runtime
from .research_sources import ApiBudget, CloudModel, ModelConfig, PaperSearch, RetrievalBudget


def execute(runtime: Runtime, program: Program, ticket: str, papers: Path, reports: Path, config: ModelConfig) -> dict:
    plan = runtime.start(ticket, program)
    limits = Limits(**plan["limits"])
    try:
        store = runtime.store
        memory = store.snapshot(program.project, "method", long_term=True)
        searcher = PaperSearch(papers, program.providers, program.home_category)
        search_budget = RetrievalBudget(limits.queries, arxiv_blocked="arxiv" in plan["cooldown_sources"],
                                        crossref_blocked="crossref" in plan["cooldown_sources"], before_attempt=lambda row: runtime.debit(
            ticket, {"search_attempts": 1}, {key: row[key] for key in ("id", "source", "step", "root_key")}
        ))
        model_budget = ApiBudget(limits.api_calls, limits.api_tokens, before_attempt=lambda count: runtime.debit(
            ticket, {"model_calls": 1, "output_tokens": count}, {"kind": "model"}
        ))
        model = CloudModel(config, model_budget, program.model_timeout, retain_responses=True)
        review = DocumentReview(plan["allowance"]["pdf_requests"], lambda: runtime.debit(
            ticket, {"pdf_requests": 1}, {"kind": "public_pdf"}
        ))
        context = {key: plan[key] for key in ("phase", "focus", "rules", "methodology_version", "history", "findings")}
        context["preferred_source"] = plan["preferred_source"]
        context["home_category"] = program.home_category
        result = investigate(program.project, program.goal, program.prior, "method", memory, searcher, model,
                             limits, InvestigationOptions(context, search_budget, review.enrich,
                                                          lambda issue: store.reviewed_papers(program.project, issue)))
        result.update(model=config.model, documents=review.attempts, cycle=ticket, program_phase=plan["phase"])
        reuse_identical_proposal(result, memory)
        summary = {
            "outcome": result["outcome"], "reason": result["stop"], "metrics": result["metrics"],
            "failures": [{"source": row["source"], "http": row.get("http_status"), "step": row["step"]}
                         for row in search_budget.attempts if row["status"] == "failed"],
            "document_attempts": len(review.attempts), "documents_read": sum(row["status"] == "ok" for row in review.attempts),
        }
        store.save(result, lambda: runtime.finalize(ticket, summary, result["id"]))
    except Exception as exc:
        with runtime.conn:
            runtime.finalize(ticket, {"outcome": "execution_error", "reason": type(exc).__name__})
        raise
    write_reports(reports, [result])
    return {"status": "completed", "project": program.project, "phase": plan["phase"],
            "outcome": result["outcome"], "run": result["id"], "documents_read": summary["documents_read"]}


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
    for command in ("init", "doctor", "status"):
        commands.add_parser(command)
    for command in ("prepare", "tick"):
        action = commands.add_parser(command)
        action.add_argument("--inbox", type=Path)
        if command == "prepare":
            action.add_argument("--ticket-file", type=Path, required=True)
    run = commands.add_parser("execute")
    run.add_argument("--ticket-file", type=Path, required=True)
    import_cmd = commands.add_parser("ingest")
    import_cmd.add_argument("manifest", type=Path)
    dashboard_cmd = commands.add_parser("dashboard")
    dashboard_cmd.add_argument("output", type=Path)
    export_cmd = commands.add_parser("export")
    export_cmd.add_argument("--run")
    for command in ("seal", "restore"):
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
        if args.command in {"seal", "restore"}:
            if args.command == "seal":
                seal(args.state, args.checkpoint)
            else:
                restore(args.checkpoint, args.state)
            return 0
        program = Program.load(args.config)
        if args.command == "doctor":
            ModelConfig.from_env()
            if "catalog" in program.providers:
                PaperSearch(args.papers, ("catalog",), program.home_category)
            if program.pdf_requests:
                importlib.metadata.version("pypdf")
            print(dump({"status": "ready", "providers": program.providers, "cloud_configured": True}))
            return 0
        with ResearchStore(args.state) as store:
            runtime = Runtime(store)
            if args.command == "status":
                month = datetime.now(timezone.utc).strftime("%Y-%m")
                result = {"status": "ok", "project": program.project, "usage": runtime.usage(month),
                          "cycles": runtime.history(program.project), "research": store.status(program.project, "method")}
            elif args.command == "dashboard":
                from .research_dashboard import write_dashboard

                write_dashboard(runtime, program, args.output)
                return 0
            elif args.command == "export":
                row = store.conn.execute("""SELECT result FROM research_runs WHERE project=? AND mode='method'
                                          AND (? IS NULL OR id=?) ORDER BY id DESC LIMIT 1""",
                                         (program.project, args.run, args.run)).fetchone()
                if row is None:
                    raise ValueError("No matching research run")
                saved = json.loads(row["result"])
                if not saved["id"].replace("-", "").isalnum():
                    raise ValueError("Invalid saved research run ID")
                if "query_compilation" in saved:
                    export_path = write_reports(args.reports, [saved])
                else:
                    export_path = args.reports / f"{saved['id']}-method.json"
                    watch.atomic_json(export_path, saved)
                result = {"status": "exported", "path": str(export_path.resolve())}
            elif args.command == "ingest":
                result = import_observation(store, args.manifest, program.project)
            elif args.command == "execute":
                config = ModelConfig.from_env()
                pending = json.loads(read_bounded(args.ticket_file, 4096))
                if pending.get("status") != "reserved":
                    result = {"status": "skipped"}
                else:
                    result = execute(runtime, program, pending["ticket"], args.papers, args.reports, config)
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
            result = {k: result[k] for k in ("status", "phase", "outcome", "documents_read") if k in result}
        print(dump(result))
        return 0
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, OverflowError, sqlite3.Error) as exc:
        message = type(exc).__name__ if args.quiet else f"{type(exc).__name__}: {exc}"
        print(f"Research program: {message}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
