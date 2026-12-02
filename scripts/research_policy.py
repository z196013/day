"""Project settings and state-based decisions for scheduled research cycles."""

from __future__ import annotations

import hashlib
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path

from .research_explore import ISSUE_ID, Limits, clip
from .research_memory import Memory
from .research_query import CATEGORY, PROVIDERS


ROOT = Path(__file__).resolve().parent.parent
RESOURCES = ("model_calls", "output_tokens", "search_attempts", "pdf_requests")
OUTCOME_FAILURES = {"query_format_error", "retrieval_failed", "zero_hits", "no_executable_query", "insufficient_evidence"}


def bounded(table: dict, key: str, low: int, high: int, default: int | None = None) -> int:
    value = table.get(key, default)
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{key} must be an integer in [{low}, {high}]")
    return value


@dataclass(frozen=True)
class Program:
    project: str
    goal: str
    prior: str
    providers: tuple[str, ...]
    home_category: str
    interval_hours: int
    retry_limit: int
    limits: Limits
    pdf_requests: int
    model_timeout: int
    monthly: dict[str, int]
    lifetime: dict[str, int]
    fingerprint: str

    @classmethod
    def load(cls, path: Path) -> Program:
        data = path.read_bytes()
        if len(data) > 24_000:
            raise ValueError("Research program configuration is too large")
        settings = tomllib.loads(data.decode("utf-8-sig"))
        project = settings.get("project", "")
        goal, prior = settings.get("goal", ""), settings.get("prior", "")
        if not isinstance(project, str) or not ISSUE_ID.fullmatch(project):
            raise ValueError("Invalid project ID")
        if not isinstance(goal, str) or not goal.strip() or len(goal) > 800 or not isinstance(prior, str) or len(prior) > 800:
            raise ValueError("Provide a goal of 1–800 characters and a prior of at most 800 characters")
        if settings.get("external_scope") != "public":
            raise ValueError("Set external_scope = 'public' for research inputs safe to send to configured services")
        listed = settings.get("providers", ["catalog", "arxiv", "crossref"])
        if (not isinstance(listed, list) or not listed or any(source not in PROVIDERS for source in listed)
                or len(set(listed)) != len(listed)):
            raise ValueError("providers must list distinct catalog, arxiv or crossref sources")
        home = settings.get("home_category", "")
        if not isinstance(home, str) or ((home or "arxiv" in listed) and not CATEGORY.fullmatch(home)):
            raise ValueError("Set home_category to the project's arXiv class when using arxiv")
        schedule, cycle = settings.get("schedule", {}), settings.get("cycle", {})
        monthly, lifetime = settings.get("monthly", {}), settings.get("lifetime", {})
        if not all(isinstance(table, dict) for table in (schedule, cycle, monthly, lifetime)):
            raise ValueError("schedule, cycle, monthly and lifetime must be TOML tables")
        monthly = {key: bounded(monthly, key, 0, 2_000_000) for key in RESOURCES}
        lifetime = {key: bounded(lifetime, key, monthly[key], 20_000_000) for key in RESOURCES}
        limits = Limits(bounded(cycle, "queries", 1, 18, 6), bounded(cycle, "hits", 1, 8, 5),
                        bounded(cycle, "rounds", 1, 4, 3), bounded(cycle, "api_calls", 2, 8, 5),
                        bounded(cycle, "api_output_tokens", 4_900, 40_000, 12_400))
        return cls(project, goal, prior, tuple(listed), home, bounded(schedule, "interval_hours", 4, 168, 24),
                   bounded(schedule, "retry_limit", 1, 3, 2), limits, bounded(cycle, "pdf_requests", 0, 4, 2),
                   bounded(cycle, "model_timeout", 1, 180, 120), monthly, lifetime, hashlib.sha256(data).hexdigest())


def methodology() -> dict:
    with (ROOT / "resources" / "research-methodology.toml").open("rb") as handle:
        rules = tomllib.load(handle)
    ids = {rule["id"] for rule in rules["rules"]}
    if rules["version"] != 1 or any(set(phase["rules"]) - ids for phase in rules["phases"].values()):
        raise ValueError("Unsupported methodology knowledge base")
    return rules


def next_plan(program: Program, memory: Memory, history: list[dict], remaining: dict[str, int]) -> dict:
    rules = methodology()
    latest = history[0] if history else {}
    last_event = latest.get("plan", {}).get("feedback_event", 0)
    recent = next((item for item in memory.recent_updates if item["kind"] in {"experiment", "review"}), None)
    observation = (recent or {}).get("detail", {})
    revised = observation.get("after") in {"refuted", "mixed"} or observation.get("outcome") == "revise"
    if recent and recent["id"] > last_event and revised:
        phase, reason = "challenge", "new_conflicting_observation"
    elif len(history) >= 2 and all(run.get("outcome") in OUTCOME_FAILURES for run in history[:2]):
        if latest.get("plan", {}).get("phase") == "repair":
            phase, reason = "diversify", "same_gap_after_repair"
        else:
            phase, reason = "repair", "repeated_retrieval_or_evidence_shortfall"
    elif latest.get("outcome") == "saturated" or (
        len(history) >= 2 and all(run.get("metrics", {}).get("unique_papers", 0) > 0
                                  and run["metrics"].get("new_to_memory", 0) == 0 for run in history[:2])
    ):
        phase, reason = "diversify", "repeated_evidence"
    elif latest.get("outcome") == "proposal_ready":
        phase, reason = "verify", "testable_claim_needs_primary_provenance"
    else:
        phase, reason = "survey", "insufficient_history_for_a_specialized_stage"

    policy = rules["phases"][phase]
    requested = asdict(program.limits)
    requested["queries"] = min(18, max(1, requested["queries"] + policy["query_delta"]))
    if phase in {"verify", "challenge"}:
        requested["rounds"] = min(2, requested["rounds"])
    unavailable = {row["source"] for row in latest.get("failures", []) if row.get("http") in {403, 429}}
    preferred = next((source for source in ("crossref", "arxiv", "catalog")
                      if source in program.providers and source not in unavailable), "")
    pdfs = min(4, max(0, program.pdf_requests + policy["document_delta"])) if program.pdf_requests else 0
    allowance = {
        "model_calls": min(requested["api_calls"], remaining["model_calls"]),
        "output_tokens": min(requested["api_tokens"], remaining["output_tokens"]),
        "search_attempts": min(requested["queries"], remaining["search_attempts"]),
        "pdf_requests": min(pdfs, remaining["pdf_requests"]),
    }
    requested.update(api_calls=allowance["model_calls"], api_tokens=allowance["output_tokens"],
                     queries=allowance["search_attempts"])
    return {
        "phase": phase, "reason": reason, "rules": policy["rules"], "methodology_version": rules["version"],
        "focus": policy["focus"], "feedback_event": recent["id"] if recent else last_event,
        "limits": requested, "allowance": allowance,
        "preferred_source": preferred if phase in {"repair", "diversify"} else "",
        "cooldown_sources": sorted(unavailable),
        "history": [{"outcome": r.get("outcome"), "reason": clip(r.get("reason"), 110),
                     "failures": r.get("failures", [])[:3]} for r in history[:3]],
        "findings": memory.findings[:4],
    }
