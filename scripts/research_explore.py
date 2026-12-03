"""Run bounded literature investigations and register their experiments."""
from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

from .research_cloud import CloudModel, ModelConfig
from .research_domain import (
    DATA_BOUNDARY, ISSUE_ID, MODES, PLAN_TOKENS, PROGRAM_PLAN_TOKENS, PROGRAM_SYNTHESIS_TOKENS,
    SYNTHESIS_TOKENS, Limits, Memory, clip, identifier,
)
from .research_evidence import RELATIONS, Evidence, anchor_packet, validate_proposal, with_anchors
from .research_investigation import InvestigationOptions, investigate, reuse_identical_proposal
from .research_memory import ResearchStore, dump
from .research_outcomes import outcome_metrics
from .research_planning import DYNAMIC_PROMPT, METHOD_PROMPT, QUERY_SCHEMA
from .research_ports import ApiBudget, BudgetExhausted, ModelError, RetrievalBudget
from .research_query import COUNTER_RESULT, HOME_CATEGORY, LANES, PROVIDERS, Query, compile_query, outside_category, paper_keys
from .research_reports import MODE_LABELS, OUTCOME_LABELS, STOP_LABELS, md, report_text, source_link, write_reports
from .research_retrieval import PaperSearch
from .research_strategy import coverage, method_query, rank_issues, read_issue, ready_for_synthesis
from .research_synthesis import PROGRAM_SYNTHESIS, SYNTHESIS_PROMPT


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--memory-db", type=Path, default=Path("exploration.db"))
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("run", "compare"):
        command = commands.add_parser(name)
        command.add_argument("--project", default="underwater")
        command.add_argument("--goal")
        command.add_argument("--prior")
        command.add_argument("--papers-db", type=Path, default=Path("papers.db"))
        command.add_argument("--reports-dir", type=Path, default=Path(".cache/research/reports"))
        command.add_argument("--providers", default="catalog,arxiv")
        command.add_argument("--queries", type=int, default=6)
        command.add_argument("--hits", type=int, default=5)
        command.add_argument("--rounds", type=int, default=3)
        command.add_argument("--api-calls", type=int, default=5)
        command.add_argument("--api-output-tokens", type=int, default=12_400)
        command.add_argument("--model-timeout", type=int, default=120,
                             help="Cloud API socket timeout in seconds per attempt (default: 120)")
        if name == "run":
            command.add_argument("--mode", choices=MODES, default="method")
    status = commands.add_parser("status")
    status.add_argument("--project", default="underwater")
    status.add_argument("--mode", choices=MODES, default="method")
    for name in ("review", "experiment"):
        command = commands.add_parser(name)
        command.add_argument("--hypothesis", required=True)
        command.add_argument("--note", required=True)
        command.add_argument("--reference", default="")
        if name == "review":
            command.add_argument("--judgment", choices=("prioritize", "deprioritize", "revise"), required=True)
        else:
            result = command.add_mutually_exclusive_group(required=True)
            result.add_argument("--value", type=float)
            result.add_argument("--inconclusive", action="store_true")
    args = parser.parse_args(argv)
    if hasattr(args, "project") and not ISSUE_ID.fullmatch(args.project):
        parser.error("--project expected 1–40 lowercase ASCII letters, digits, underscores or hyphens")
    if args.command in {"run", "compare"}:
        args.providers = tuple(dict.fromkeys(value.strip() for value in args.providers.split(",")))
        if not args.providers or any(value not in PROVIDERS for value in args.providers):
            parser.error("--providers must be a comma-separated subset of catalog, arxiv, crossref")
        for key, maximum in [("queries", 18), ("hits", 10), ("rounds", 6)]:
            if not 1 <= getattr(args, key) <= maximum:
                parser.error(f"--{key} must be between 1 and {maximum}")
        planning = args.command == "compare" or args.mode != "fixed"
        minimum = SYNTHESIS_TOKENS + (PLAN_TOKENS if planning else 0)
        if not (2 if planning else 1) <= args.api_calls <= 12:
            parser.error(f"--api-calls must allow {'planning and synthesis' if planning else 'synthesis'} and be at most 12")
        if not minimum <= args.api_output_tokens <= 60_000:
            parser.error(f"--api-output-tokens must be between {minimum} and 60000 for this mode")
        if not 1 <= args.model_timeout <= 300:
            parser.error("--model-timeout must be between 1 and 300 seconds")
        if args.goal is not None and (not args.goal.strip() or len(args.goal) > 800):
            parser.error("--goal must contain 1–800 characters")
        if args.prior is not None and len(args.prior) > 800:
            parser.error("--prior must contain at most 800 characters")
        if args.papers_db.resolve() == args.memory_db.resolve():
            parser.error("--papers-db and --memory-db must name different files")
    if hasattr(args, "note") and (not args.note.strip() or len(args.note) > 2_000 or len(args.reference) > 600):
        parser.error("Supply a nonempty --note of at most 2000 characters and --reference of at most 600")
    return args


def run_command(args: argparse.Namespace, store: ResearchStore) -> int:
    config = ModelConfig.from_env()
    comparing = args.command == "compare"
    goal, prior = store.project(args.project, args.goal, args.prior, create=not comparing)
    memory = store.snapshot(args.project, "method" if comparing else args.mode)
    limits = Limits(args.queries, args.hits, args.rounds, args.api_calls, args.api_output_tokens)
    searcher = PaperSearch(args.papers_db, args.providers)
    results = []
    for mode in MODES if comparing else (args.mode,):
        print(f"Investigating {args.project} ({mode})", flush=True)
        model = CloudModel(config, ApiBudget(limits.api_calls, limits.api_tokens), args.model_timeout)
        result = investigate(args.project, goal, prior, mode, memory, searcher, model, limits)
        result["model"] = config.model
        results.append(result)
        if not comparing:
            reuse_identical_proposal(result, memory)
            store.save(result)
    report = write_reports(args.reports_dir, results, comparing)
    print(f"Report: {report.resolve()}")
    for result in results:
        print(f"{result['mode']}: {result['stop']}; "
              f"{result['metrics']['unique_papers']} papers; {result['metrics']['api_calls']} model requests")
        if not result["ok"]:
            print(f"{result['mode']}: {'; '.join(result['warnings'])}", file=sys.stderr)
    return 0 if all(result["ok"] for result in results) else 1


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        memory_db = args.memory_db
        if args.command == "compare" and not memory_db.exists():
            memory_db = None
        with ResearchStore(memory_db) as store:
            if args.command in {"run", "compare"}:
                return run_command(args, store)
            if args.command == "status":
                result = store.status(args.project, args.mode)
            elif args.command == "review":
                result = store.feedback(args.hypothesis, "review", args.note,
                                        judgment=args.judgment, reference=args.reference)
            else:
                result = store.feedback(args.hypothesis, "experiment", args.note,
                                        value=args.value, reference=args.reference)
            print(dump(result))
            return 0
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(f"Research exploration: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
