"""Prioritize principal issues and allocate searches against current coverage and feedback."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .research_domain import ISSUE_ID, Memory, clip
from .research_query import LANES, Query


def read_issue(raw: object) -> dict | None:
    if not isinstance(raw, dict):
        return None
    issue = {key: clip(raw.get(key), 200) for key in ("id", "question", "claim_a", "claim_b", "reason")}
    if not all(issue.values()) or not ISSUE_ID.fullmatch(issue["id"]) or issue["claim_a"] == issue["claim_b"]:
        return None
    for key in ("impact", "uncertainty", "testability"):
        number = raw.get(key)
        if type(number) is not int or not 1 <= number <= 5:
            return None
        issue[key] = number
    return issue


def rank_issues(issues: dict[str, dict], memory: Memory, searches: list[dict], previous: str) -> list[dict]:
    ranking = []
    for key, issue in issues.items():
        feedback = memory.feedback.get(key, {})
        review = feedback.get("review", {}).get("outcome")
        experiment = feedback.get("experiment", {}).get("after")
        adjustments = {
            "review": {"prioritize": 8, "revise": 6, "deprioritize": -12}.get(review, 0),
            "experiment": {"refuted": 6, "mixed": 6, "supported": -6}.get(experiment, 0),
            "repetition": -2 * min(3, sum(
                search["issue"] == key and search["novel"] == 0 and search["status"] == "ok" for search in searches
            )),
            "continuity": 2 if key == previous else 0,
        }
        priority = 3 * issue["impact"] + 2 * issue["uncertainty"] + issue["testability"] + sum(adjustments.values())
        ranking.append({"issue": key, "priority": priority, "adjustments": adjustments})
    return sorted(ranking, key=lambda row: (-row["priority"], row["issue"]))


def coverage(searches: list[dict], issue: str) -> dict[str, set[str]]:
    lanes: dict[str, set[str]] = {lane: set() for lane in LANES}
    for search in searches:
        if search["issue"] != issue or search["status"] != "ok":
            continue
        lanes[search["lane"]].update(search["qualified_evidence"])
    return lanes


def method_query(queries: list[Query], searches: list[dict], memory: Memory, issue: str,
                 remaining: int, providers: tuple[str, ...]) -> tuple[Query | None, str]:
    """Allocate a slot using observed coverage and protect untried lanes."""
    actions = [search for search in searches if search["issue"] == issue]
    tried = {search["lane"] for search in actions}
    feedback = memory.feedback.get(issue, {})
    revising = (feedback.get("experiment", {}).get("after") in {"refuted", "mixed"}
                or feedback.get("review", {}).get("outcome") == "revise")
    required = ["counter", "direct"] if revising else ["direct", "counter"]
    if "arxiv" in providers:
        required.append("transfer")
    missing = [lane for lane in required if lane not in tried]
    stage = "survey" if not actions and not revising else "challenge"
    by_lane = coverage(searches, issue)
    if all(by_lane[lane] for lane in required):
        stage = "consolidate"
    choices = [query for query in queries if query.issue == issue and
               (query.lane != "transfer" or query.cross_domain or "arxiv" not in providers)]
    for lane in missing:
        options = [query for query in choices if query.lane == lane]
        if options:
            return min(options, key=lambda query: memory.recent_queries.get(query.key, 0)), stage
    if not choices or remaining <= len(missing):
        return None, stage
    return min(choices, key=lambda query: (
        len(by_lane[query.lane]), memory.recent_queries.get(query.key, 0),
    )), stage


def ready_for_synthesis(searches: list[dict], issue: str, providers: tuple[str, ...]) -> bool:
    lanes = coverage(searches, issue)
    cross_coverage = "arxiv" not in providers or bool(lanes["transfer"] - lanes["direct"])
    return bool(lanes["direct"] and lanes["counter"] - lanes["direct"] and cross_coverage
                and len(set.union(*lanes.values())) >= 3)


@dataclass(frozen=True)
class FocusDecision:
    issue: str
    ranking: list[dict]
    newly_proposed: dict[str, dict]
    chose_alternate: bool


class DecisionStrategy(Protocol):
    def select_focus(self, plan: dict, known: dict[str, dict], principal: str, candidates: list[Query],
                     memory: Memory, searches: list[dict], alternate: str | None) -> FocusDecision: ...

    def select_query(self, queries: list[Query], searches: list[dict], memory: Memory, issue: str,
                     remaining: int, providers: tuple[str, ...]) -> tuple[Query | None, str]: ...


class MethodStrategy:
    """An issue remains active while it is proposed, under investigation or still has a candidate query."""
    def select_focus(self, plan: dict, known: dict[str, dict], principal: str, candidates: list[Query],
                     memory: Memory, searches: list[dict], alternate: str | None) -> FocusDecision:
        proposed = plan.get("issues")
        fresh = {}
        for raw in proposed[:3] if isinstance(proposed, list) else []:
            item = read_issue(raw)
            if item is not None:
                fresh[item["id"]] = item
        active = {key: item for key, item in (known | fresh).items() if
                  key in fresh or key == principal or any(query.issue == key for query in candidates)}
        ranking = rank_issues(active, memory, searches, principal)
        if not ranking:
            return FocusDecision(principal, ranking, fresh, False)
        alternate_score = next((row["priority"] for row in ranking if row["issue"] == alternate), None)
        if (alternate is not None and alternate_score is not None and ranking[0]["priority"] - alternate_score <= 4
                and any(query.issue == alternate for query in candidates)):
            return FocusDecision(alternate, ranking, fresh, True)
        return FocusDecision(ranking[0]["issue"], ranking, fresh, False)

    select_query = staticmethod(method_query)
