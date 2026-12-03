"""Stopping rules, evidence sufficiency, and comparison metrics shared by every investigation mode."""
from __future__ import annotations

from enum import StrEnum


class StopReason(StrEnum):
    BALANCED = "balanced_search"
    SATURATED = "saturated"
    SATURATION_CANDIDATE = "saturation_candidate"
    EVIDENCE_REVIEW = "evidence_review"
    ROUND_LIMIT = "round_limit"
    SEARCH_BUDGET = "search_budget"
    AGGREGATE_BUDGET = "aggregate_budget"
    API_BUDGET = "api_budget"
    MODEL_STOP = "model_stop"
    MODEL_ERROR = "model_error"
    NO_QUERIES = "no_distinct_queries"


class ResearchOutcome(StrEnum):
    READY = "proposal_ready"
    SATURATED = "saturated"
    MONITORING = "monitoring"
    INSUFFICIENT = "insufficient_evidence"
    ZERO = "zero_hits"
    FAILED = "retrieval_failed"
    FORMAT_ERROR = "query_format_error"
    NO_QUERY = "no_executable_query"
    MODEL_ERROR = "model_error"
    BUDGET = "budget_exhausted"


def stop_after_round(mode: str, principal: str, balanced: bool, previous: tuple[str, set[str]] | None,
                     qualified: set[str], round_rows: list[dict]) -> StopReason | None:
    if (balanced and previous and previous[0] == principal and len(qualified) >= 2
            and qualified <= previous[1] and all(row["outcome"] == "hits" for row in round_rows)
            and not any(row["novel"] for row in round_rows)):
        return StopReason.SATURATION_CANDIDATE
    if mode == "method" and balanced:
        return StopReason.BALANCED
    if mode == "fixed" and not round_rows:
        return StopReason.NO_QUERIES
    return None


def conclude(stop: StopReason, proposal: dict | None, model_failed: bool, has_excerpts: bool,
             searches: list[dict], compilations: list[dict],
             providers: tuple[str, ...]) -> tuple[StopReason, ResearchOutcome]:
    if stop == StopReason.SATURATION_CANDIDATE:
        roles = {row["relation"] for row in proposal["citations"]} if proposal else set()
        if "challenges" in roles and ("arxiv" not in providers or "transfer" in roles):
            return StopReason.SATURATED, ResearchOutcome.SATURATED
        stop = StopReason.EVIDENCE_REVIEW
    if proposal:
        return stop, ResearchOutcome.READY
    if stop in {StopReason.AGGREGATE_BUDGET, StopReason.API_BUDGET}:
        return stop, ResearchOutcome.BUDGET
    if model_failed:
        return stop, ResearchOutcome.MODEL_ERROR
    if has_excerpts or any(row["outcome"] == "filtered_out" for row in searches):
        return stop, ResearchOutcome.INSUFFICIENT
    if any(row["outcome"] == "zero_hits" for row in searches):
        return stop, ResearchOutcome.ZERO
    if searches:
        return stop, ResearchOutcome.FAILED
    if compilations and all(row["compiled"] is None for row in compilations):
        return stop, ResearchOutcome.FORMAT_ERROR
    return stop, ResearchOutcome.NO_QUERY


def outcome_metrics(result: dict) -> dict:
    queries, evidence, proposal = result["searches"], result["evidence"], result["proposal"]
    cited = proposal["citations"] if proposal else []
    attempts = result["retrieval"]["attempts"]
    first = {}
    for row in attempts:
        first.setdefault(row["root_key"], row)
    zero = {key for key, row in first.items() if row["status"] == "ok" and row["raw_hits"] == 0}
    recovered = {row["root_key"] for row in attempts if row["accepted"]} & zero
    compiled = result["query_compilation"]
    return {
        "searches": len(first),
        "successful_searches": len({row["root_key"] for row in attempts if row["status"] == "ok"}),
        "query_candidates": len(compiled),
        "compiled_queries": sum(row["compiled"] is not None for row in compiled),
        "repaired_queries": sum(row["compiled"] is not None and bool(row["repairs"]) for row in compiled),
        "effective_queries": len({row["root_key"] for row in attempts if row["accepted"]}),
        "initial_zero_hits": len(zero), "zero_hits_recovered": len(recovered),
        "retrieval_attempts": len(attempts), "retrieval_failures": sum(row["status"] == "failed" for row in attempts),
        "retrieval_cache_hits": sum(row["cached"] for row in attempts),
        "retrieval_network_calls": sum(row["network_calls"] for row in attempts),
        "raw_hits": sum(row["raw_hits"] for row in attempts),
        "filtered_hits": sum(len(row["rejected"]) for row in attempts),
        "unique_papers": sum(not item.get("origin_run") for item in evidence),
        "reused_papers": sum(bool(item.get("origin_run")) for item in evidence),
        "new_to_memory": sum(item["new_to_memory"] for item in evidence),
        "counter_searches": sum(query["lane"] == "counter" for query in queries),
        "cross_domain_categories": sorted({item["outside_category"] for item in evidence
                                           if item.get("outside_category") and not item.get("origin_run")}),
        "cited_papers": len({citation["id"] for citation in cited}),
        "challenging_papers_cited": len({citation["id"] for citation in cited if citation["relation"] == "challenges"}),
        "transfer_papers_cited": len({citation["id"] for citation in cited if citation["relation"] == "transfer"}),
        "test_proposed": proposal is not None,
        "api_calls": result["api"]["calls"],
        "reserved_output_tokens": result["api"]["reserved_output_tokens"],
    }
