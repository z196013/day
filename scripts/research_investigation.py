"""Coordinate a bounded investigation through strategy, paper-source, model, and review interfaces."""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import asdict, dataclass

from . import collect_cv_papers as watch
from .research_domain import (
    PLAN_TOKENS, PROGRAM_PLAN_TOKENS, PROGRAM_SYNTHESIS_TOKENS, SYNTHESIS_TOKENS, Limits, Memory, clip, identifier,
)
from .research_evidence import Assessment, Evidence, review_proposal
from .research_experiments import ExperimentPolicy, registration
from .research_outcomes import ResearchOutcome, StopReason, conclude, outcome_metrics, stop_after_round
from .research_planning import compile_candidates, investigation_context, request_plan
from .research_ports import BudgetExhausted, ModelError, PaperSource, ResearchModel, RetrievalBudget
from .research_query import Query, compile_query
from .research_strategy import DecisionStrategy, MethodStrategy, coverage, ready_for_synthesis
from .research_synthesis import draft_hypothesis


@dataclass(frozen=True)
class InvestigationOptions:
    context: dict
    retrieval: RetrievalBudget
    document_review: Callable[[list[dict], dict[str, dict], list[dict]], None]
    previous_evidence: Callable[[str], list[dict]]
    experiments: ExperimentPolicy = ExperimentPolicy()
    experiment_seed: int = 0
    planning_tokens: int = PROGRAM_PLAN_TOKENS
    synthesis_tokens: int = PROGRAM_SYNTHESIS_TOKENS


def register_offered_experiment(proposal: dict, selection: object, offers: dict, policy: ExperimentPolicy) -> dict:
    """Only an offered ID crosses from the untrusted draft to the experiment supervisor."""
    if selection is None:
        return registration(proposal, None, policy)
    if not isinstance(selection, str) or selection not in offers:
        return {"status": "external", "reason": "unrecognized_experiment_option"}
    return registration(proposal, offers[selection]["spec"], policy)


def investigate(project: str, goal: str, prior: str, mode: str, memory: Memory,
                searcher: PaperSource, model: ResearchModel, limits: Limits,
                options: InvestigationOptions | None = None, *, strategy: DecisionStrategy = MethodStrategy(),
                assessment: Assessment | None = None) -> dict:
    evidence = Evidence(memory.seen_keys, searcher.home_category)
    providers = searcher.providers
    issues = dict(memory.issues) if mode == "method" else {}
    logs: list[dict] = []
    retrieval = options.retrieval if options else RetrievalBudget(limits.queries)
    compilations: list[dict] = []
    decisions: list[dict] = []
    warnings: list[str] = []
    attempted: set[str] = set()
    deferred: dict[str, Query] = {}
    principal = memory.last_focus if mode == "method" else "goal"
    stop, reason = StopReason.ROUND_LIMIT, ""
    previous_covered: tuple[str, set[str]] | None = None
    plan_tokens = options.planning_tokens if options else PLAN_TOKENS
    synthesis_tokens = options.synthesis_tokens if options else SYNTHESIS_TOKENS
    fixed = [
        Query(providers[i % len(providers)], (term,), searcher.home_category if providers[i % len(providers)] == "arxiv" else "",
              issue="goal", reason="原论文采集器的固定关键词")
        for i, term in enumerate(watch.FOCUS_QUERIES)
    ]
    program_context = options.context if options else None

    for number in range(1, limits.rounds + 1):
        remaining = retrieval.remaining
        if not remaining:
            stop = StopReason.SEARCH_BUDGET
            break
        batches = math.ceil(limits.queries / limits.rounds)
        candidates = fixed
        decision: dict = {"round": number, "focus": principal, "ranking": [], "stages": [], "searches": []}
        if mode != "fixed":
            try:
                plan = request_plan(
                    model, mode=mode, home_category=searcher.home_category,
                    context=investigation_context(goal, prior, memory, principal, program_context),
                    providers=providers, remaining=remaining, rounds_left=limits.rounds - number + 1,
                    logs=logs, compilations=compilations, excerpts=evidence.excerpts(logs, "", limit=3 if options else 5),
                    principal=principal, issues=issues, program_context=program_context,
                    plan_tokens=plan_tokens, synthesis_tokens=synthesis_tokens,
                )
            except BudgetExhausted as exc:
                stop, reason = StopReason.API_BUDGET, str(exc)
                decisions.append(decision)
                break
            except ModelError as exc:
                stop, reason = StopReason.MODEL_ERROR, str(exc)
                warnings.append(reason)
                decisions.append(decision)
                break
            candidates, traces = compile_candidates(plan, mode, providers, searcher.home_category, number)
            compilations.extend(traces)
            model_stop = mode == "dynamic" and plan.get("stop") is True
            if model_stop:
                decision["model_stop_reason"] = clip(plan.get("reason"), 350)
                if evidence.excerpts(logs, principal):
                    stop, reason = StopReason.MODEL_STOP, decision["model_stop_reason"]
                    decisions.append(decision)
                    break
            if mode == "method":
                alternate = options.context.get("alternate_issue") if options else None
                focus = strategy.select_focus(plan, issues, principal, candidates, memory, logs, alternate)
                issues.update(focus.newly_proposed)
                principal = focus.issue
                if focus.chose_alternate:
                    decision["strategic_focus"] = "alternate_issue_after_repetition"
                decision.update(focus=principal, ranking=focus.ranking)
                if options and options.context.get("preferred_source"):
                    candidates.sort(key=lambda query: query.provider != options.context["preferred_source"])

        end_at = len(retrieval.attempts) + min(remaining, batches)
        continued: set[str] = set()
        while len(retrieval.attempts) < end_at:
            pending = [query for query in candidates if query.key not in attempted]
            if mode == "method":
                query, stage = strategy.select_query(pending, logs, memory, principal, retrieval.remaining, providers)
                decision["stages"].append(stage)
            else:
                query = pending[0] if pending else None
            initial = query is not None
            if query is None:
                query = next((item for key, item in deferred.items() if key not in continued
                              and (mode != "method" or item.issue == principal)), None)
                if query is None:
                    break
                continued.add(query.key)
            attempted.add(query.key)
            if mode == "fixed" and initial:
                _, compiled = compile_query(asdict(query), providers, searcher.home_category)
                compilations.append({**compiled, "round": number})
            try:
                outcome = searcher.search(query, limits.hits, budget=retrieval,
                                          max_attempts=min(2, end_at - len(retrieval.attempts)))
            except BudgetExhausted as exc:
                stop, reason = StopReason.AGGREGATE_BUDGET, str(exc)
                break
            if outcome.can_continue:
                deferred[query.key] = query
            else:
                deferred.pop(query.key, None)
            row = {**asdict(query), "key": query.key, "cross_domain": query.cross_domain,
                   "attempt_ids": [record["id"] for record in outcome.attempts],
                   "detail": outcome.detail, "cache_hit": outcome.cached}
            ids, novel = evidence.add(outcome.papers)
            qualified = evidence.qualify(query.lane, ids)
            row.update(evidence=ids, novel=novel, qualified_evidence=qualified)
            if ids:
                row.update(status="ok", outcome="hits")
            elif any(record["status"] == "ok" for record in outcome.attempts):
                row.update(status="ok", outcome="filtered_out" if any(
                    record["raw_hits"] for record in outcome.attempts) else "zero_hits")
            else:
                error = next((record["error"] for record in reversed(outcome.attempts) if "error" in record),
                             "No remaining enabled route for this query")
                row.update(status="failed", outcome="retrieval_failed", error=clip(error, 300))
            decision["searches"].append(len(logs) + 1)
            logs.append(row)
            if mode == "method" and ready_for_synthesis(logs, principal, providers):
                break
        round_rows = [logs[index - 1] for index in decision["searches"]]
        qualified_ids = {key for row in round_rows if row["issue"] == principal for key in row["qualified_evidence"]}
        decision["qualified_evidence"] = sorted(qualified_ids)
        decisions.append(decision)
        if stop == StopReason.AGGREGATE_BUDGET:
            break
        balanced = ready_for_synthesis(logs, principal, providers)
        round_stop = stop_after_round(mode, principal, balanced, previous_covered, qualified_ids, round_rows)
        if round_stop is not None:
            stop = round_stop
            break
        previous_covered = (principal, qualified_ids) if qualified_ids else None
    if stop == StopReason.ROUND_LIMIT and not retrieval.remaining:
        stop = StopReason.SEARCH_BUDGET

    proposal = None
    synthesis_trace = None
    model_failed = stop == StopReason.MODEL_ERROR
    excerpts = evidence.excerpts(logs, principal, limit=3 if options else 8) if principal else []
    if options and principal and len(excerpts) < 3 and options.context["phase"] in {"challenge", "replicate", "verify"}:
        if evidence.add_reviewed(options.previous_evidence(principal), excerpts, limit=3):
            warnings.append("研判结合此前可核对的文献与本次实际观测。历史引文保留原运行标识。")
    if excerpts:
        if options:
            evidence.review_documents(excerpts, logs, options.document_review)
        try:
            offers = options.experiments.offers(options.experiment_seed) if options else None
            draft = draft_hypothesis(model, investigation_context(goal, prior, memory, principal, program_context),
                                     issues.get(principal, {"id": principal, "question": goal}), excerpts,
                                     synthesis_tokens, offers)
            synthesis_trace = draft.trace
            proposal, problem = review_proposal(draft.content, draft.excerpts, principal, assessment)
            if problem:
                warnings.append(problem)
            if proposal:
                parent = next((item for item in memory.hypotheses if item["issue"] == principal), None)
                proposal["parent"] = parent["id"] if parent else None
                if options:
                    proposal["automation"] = register_offered_experiment(
                        proposal, draft.content.get("experiment_option"), offers, options.experiments
                    )
        except BudgetExhausted as exc:
            stop, reason = StopReason.API_BUDGET, str(exc)
            warnings.append(reason)
        except ModelError as exc:
            model_failed = True
            warnings.append(str(exc))
    else:
        warnings.append("当前问题缺少可供研判的文献摘录")
    if mode == "method" and "arxiv" in providers and not coverage(logs, principal)["transfer"]:
        warnings.append("本轮主要问题未取得可核对学科出处的迁移候选")
    if mode == "method" and not coverage(logs, principal)["counter"]:
        warnings.append("本轮主要问题未检出报告了不利或无效结果的反证候选")
    stop, conclusion = conclude(stop, proposal, model_failed, bool(excerpts), logs, compilations, providers)
    result = {
        "id": identifier(), "project": project, "goal": goal, "mode": mode, "issue": principal,
        "issues": list(issues.values()), "searches": logs, "decisions": decisions, "evidence": list(evidence.items.values()),
        "proposal": proposal, "stop": stop.value, "stop_reason": reason, "outcome": conclusion.value,
        "query_compilation": compilations, "retrieval": {"maximum": retrieval.maximum, "attempts": retrieval.attempts},
        "api": model.budget.snapshot(), "model_attempts": model.attempts,
        "limits": asdict(limits), "warnings": warnings, "providers": providers,
        "ok": conclusion in {ResearchOutcome.READY, ResearchOutcome.SATURATED},
    }
    if options:
        result["investigation_context"] = options.context
        if synthesis_trace:
            result["synthesis_trace"] = synthesis_trace
    result["metrics"] = outcome_metrics(result)
    return result


def reuse_identical_proposal(result: dict, memory: Memory) -> None:
    proposal = result["proposal"]
    parent = next((item for item in memory.hypotheses if proposal and item["id"] == proposal["parent"]), None)
    if parent and all(proposal[key] == parent[key] for key in ("claim", "scope", "alternative", "test")):
        result["proposal"] = None
        result["existing_hypothesis"] = parent["id"]
        result["warnings"].append(f"相同假设和验证方案已登记为 {parent['id']}，可继续在该记录下登记结果")
        result["metrics"] = outcome_metrics(result)
