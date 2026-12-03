"""Build bounded planning requests and compile their proposed queries for the authorized sources."""
from __future__ import annotations

from dataclasses import replace

from .research_domain import DATA_BOUNDARY, Memory, clip
from .research_ports import ResearchModel
from .research_query import Query, compile_query


QUERY_SCHEMA = """Each query: {provider, terms:["anchor concept", "optional modifier"], category,
lane:"direct"|"counter"|"transfer", issue, reason}. Use 1-4 short English phrases (up to 60
characters each) with the essential concept first. Do not put operators inside phrases. Optional
synonyms may contain verified variants of the first concept. Use a listed provider. Use an empty
category for catalog and Crossref, and a real arXiv category or an empty string for arXiv.
Do not repeat searches shown in this run. Return a single JSON object without commentary."""
DYNAMIC_PROMPT = """Choose your next literature searches from the goal, earlier results and feedback.
Use independent judgment about which terms and disciplines to explore and when to stop.
Return {queries:[...], stop:boolean, reason:string}. Supply up to 8 queries. """ + QUERY_SCHEMA
METHOD_PROMPT = """Identify 1 to 3 bottleneck questions for this specific goal. For each give
two competing explanations, and justify independent 1-5 integer estimates of impact, uncertainty
and testability. Reuse a known issue ID for the same question, especially after feedback.
For each promising question offer queries to find primary evidence, tests or failures of the
working explanation, and an adjacent discipline with a concrete transferable mechanism.
A transfer query should name an arXiv class outside cs.CV when arXiv is available.
A counter query should seek a specific rival explanation or boundary condition, not just more support.
Return {issues:[{id,question,claim_a,claim_b,impact,uncertainty,testability,reason}], queries:[...]}.
Use lowercase ASCII issue IDs. Supply at most 8 queries. """ + QUERY_SCHEMA


def investigation_context(goal: str, prior: str, memory: Memory, principal: str,
                          program_context: dict | None) -> dict:
    ordered = sorted(memory.hypotheses, key=lambda item: item["issue"] != principal)
    previous = [{"id": item["id"], "issue": item["issue"], "status": item["status"],
                 "claim": clip(item["claim"], 200), "scope": clip(item["scope"], 120),
                 "metric": clip(item["test"]["metric"], 100), "threshold": item["test"]["threshold"],
                 "direction": item["test"]["direction"]} for item in ordered[:2 if program_context is not None else 3]]
    feedback = [
        {"issue": event["issue"], "kind": event["kind"], "outcome": event["detail"]["outcome"],
         "note": clip(event["detail"]["note"], 200), "value": event["detail"].get("value"),
         "metric": clip(event["detail"].get("metric"), 100), "state": event["detail"]["after"]}
        for event in (memory.recent_updates[:2] if program_context is not None else memory.recent_updates)
    ]
    data = {"goal": goal, "prior": prior, "previous_hypotheses": previous, "feedback": feedback}
    if program_context is not None:
        data["investigation_context"] = program_context
    return data


def request_plan(model: ResearchModel, *, mode: str, home_category: str, context: dict,
                 providers: tuple[str, ...], remaining: int, rounds_left: int, logs: list[dict],
                 compilations: list[dict], excerpts: list[dict], principal: str, issues: dict,
                 program_context: dict | None, plan_tokens: int, synthesis_tokens: int) -> dict:
    prompt = METHOD_PROMPT if mode == "method" else DYNAMIC_PROMPT
    if mode == "method" and program_context is not None and home_category:
        prompt = prompt.replace("outside cs.CV", f"outside {home_category}")
    if program_context is not None:
        prompt = prompt.replace("Supply at most 8 queries.", "Supply at most 4 short queries.")
    data = {
        **context, "providers": providers, "remaining_searches": remaining,
        "remaining_rounds": rounds_left,
        "searched": [
            {**{field: row[field] for field in ("provider", "issue", "lane", "terms", "category", "novel", "outcome")},
             "detail": clip(row.get("detail") or row.get("error"), 180)}
            for row in logs[-6:]
        ],
        "query_format_errors": [row["rejection"] for row in compilations[-8:] if row["rejection"]],
        "excerpts": excerpts,
    }
    if mode == "method":
        data["known_issues"] = list(issues.values())[:4]
        data["last_focus"] = principal
    compact_plan = None
    if program_context is not None:
        data["excerpts"] = [{**item, "abstract": item["abstract"][:350]} for item in data["excerpts"]]
        compact_plan = {**data, "searched": data["searched"][-2:], "excerpts": data["excerpts"][:1],
                        "investigation_context": {key: program_context[key] for key in ("phase", "focus")}}
    return model.complete(DATA_BOUNDARY + " " + prompt, data, plan_tokens, reserve=synthesis_tokens,
                          retry_data=compact_plan)


def compile_candidates(plan: dict, mode: str, providers: tuple[str, ...], home_category: str,
                       number: int) -> tuple[list[Query], list[dict]]:
    candidates = []
    traces = []
    proposed = plan.get("queries")
    for raw in proposed[:8] if isinstance(proposed, list) else [proposed]:
        query, compiled = compile_query(raw, providers, home_category)
        traces.append({**compiled, "round": number})
        if query is not None:
            candidates.append(replace(query, issue="goal") if mode == "dynamic" else query)
    return candidates, traces
