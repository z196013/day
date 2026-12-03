"""Contracts at the research I/O boundary; no model, network or SQLite implementation."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from .collect_cv_papers import Paper
    from .research_domain import Memory
    from .research_query import Query


class ReceiptJournal(Protocol):
    def begin(self, kind: str, ordinal: int, request: object, charges: dict, detail: dict) -> dict | None: ...

    def complete(self, kind: str, ordinal: int, receipt: dict) -> None: ...


class ModelError(RuntimeError):
    pass


class BudgetExhausted(ModelError):
    pass


@dataclass
class ApiBudget:
    max_calls: int
    max_output_tokens: int
    calls: int = 0
    reserved_output_tokens: int = 0
    request_bytes: int = 0
    reported_prompt_tokens: int = 0
    reported_completion_tokens: int = 0
    responses_with_usage: int = 0
    before_attempt: Callable[[int], None] | None = None

    def can_call(self, tokens: int, reserve: int = 0) -> bool:
        return (type(tokens) is int and tokens > 0 and type(reserve) is int and reserve >= 0
                and self.calls + 1 + bool(reserve) <= self.max_calls
                and self.reserved_output_tokens + tokens + reserve <= self.max_output_tokens)

    def snapshot(self) -> dict:
        fields = vars(self).copy()
        fields.pop("before_attempt")
        return fields


@dataclass
class RetrievalBudget:
    maximum: int
    attempts: list[dict] = field(default_factory=list)
    arxiv_blocked: bool = False
    crossref_blocked: bool = False
    before_attempt: Callable[[dict], None] | None = None
    journal: ReceiptJournal | None = None

    @property
    def remaining(self) -> int:
        return self.maximum - len(self.attempts)


@dataclass(frozen=True)
class SearchResult:
    papers: list[Paper]
    detail: str = ""
    cached: bool = False
    attempts: tuple[dict, ...] = ()
    can_continue: bool = False


@runtime_checkable
class ResearchModel(Protocol):
    budget: ApiBudget
    attempts: list[dict]

    def complete(self, system: str, data: dict, tokens: int, reserve: int = 0,
                 *, retry_data: dict | None = None) -> dict: ...


@runtime_checkable
class PaperSource(Protocol):
    providers: tuple[str, ...]
    home_category: str

    def search(self, query: Query, limit: int, *, budget: RetrievalBudget | None = None,
               max_attempts: int = 2) -> SearchResult: ...


@runtime_checkable
class ResearchKnowledge(Protocol):
    """Knowledge-owner API. Callbacks join the SQLite transaction of the mutation."""

    def project(self, project: str, goal: str | None = None, prior: str | None = None,
                create: bool = False) -> tuple[str, str]: ...
    def snapshot(self, project: str, mode: str, *, long_term: bool = False) -> Memory: ...
    def reviewed_papers(self, project: str, issue: str, maximum: int = 3) -> list[dict]: ...
    def registration(self, project: str, hypothesis: str) -> dict | None: ...
    def saved_run(self, project: str, run_id: str | None = None) -> dict | None: ...
    def save(self, result: dict, on_saved: Callable[[], None] | None = None) -> None: ...
    def finish_run(self, result: dict, on_saved: Callable[[], None]) -> None: ...
    def feedback(self, hypothesis: str, kind: str, note: str, *, judgment: str = "", value: float | None = None,
                 reference: str = "", provenance: dict | None = None, on_recorded: Callable[[dict], None] | None = None) -> dict: ...
