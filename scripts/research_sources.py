"""Cloud model transport and retrieval shared by the three research strategies."""

from __future__ import annotations

import http.client
import hashlib
import json
import os
import re
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING
from xml.etree import ElementTree
from xml.etree.ElementTree import ParseError

from . import collect_cv_papers as watch
from .research_query import (
    COUNTER_RESULT, HOME_CATEGORY, Query,
    concept_matches, corpus_aliases, outside_category, words,
)
from .research_transport import NoRedirect

if TYPE_CHECKING:
    from .research_runtime import Journal


TRANSIENT = {408, 429, 500, 502, 503, 504}
MAX_PROMPT_BYTES = 24_000
# Each provider call is dispatched once. The exploration ledger owns retries.
SEARCH_POLICY = watch.RequestPolicy(timeout=12, retries=0)


def paper_keys(paper: watch.Paper) -> tuple[str, ...]:
    doi = watch.normalize_doi(paper.doi)
    arxiv = watch.canonical_arxiv_id(paper.paper_url)
    title = watch.normalize_title(paper.title)
    keys = [watch.source_key_for(paper)]
    if doi:
        keys.append(f"doi:{doi}")
    if arxiv:
        keys.append(f"arxiv:{arxiv}")
    if title:
        keys.append(f"title:{title}")
    return tuple(keys)


def crossref_papers(payload: str) -> list[watch.Paper]:
    try:
        items = json.loads(payload)["message"]["items"]
        if not isinstance(items, list):
            raise TypeError
    except (ValueError, KeyError, TypeError) as exc:
        raise RuntimeError("Invalid Crossref works response") from exc
    papers = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("type") not in {"journal-article", "proceedings-article", "posted-content"}:
            continue
        titles, raw_doi = item.get("title"), item.get("DOI")
        if not isinstance(titles, list) or not titles or not isinstance(titles[0], str) or not isinstance(raw_doi, str):
            continue
        title = watch.normalize_whitespace(titles[0])
        doi = watch.normalize_doi(raw_doi)
        if not title or not doi:
            continue
        abstract = item.get("abstract", "")
        if isinstance(abstract, str) and abstract:
            # Crossref abstracts use JATS tags, sometimes without declaring the namespace.
            try:
                root = ElementTree.fromstring(f'<abstract xmlns:jats="urn:jats">{abstract}</abstract>')
                abstract = watch.normalize_whitespace(" ".join(root.itertext()))
            except ParseError:
                abstract = ""
        else:
            abstract = ""
        papers.append(watch.Paper(title=title, abstract=abstract, doi=doi, external_id=doi,
                                  paper_url=f"https://doi.org/{urllib.parse.quote(doi, safe='/')}",
                                  source="Crossref", venue=(item.get("container-title") or [""])[0],
                                  raw={"metadata_type": item["type"]}))
    return papers


@dataclass
class RetrievalBudget:
    maximum: int
    attempts: list[dict] = field(default_factory=list)
    arxiv_blocked: bool = False
    crossref_blocked: bool = False
    before_attempt: Callable[[dict], None] | None = None
    journal: Journal | None = None

    @property
    def remaining(self) -> int:
        return self.maximum - len(self.attempts)


@dataclass(frozen=True)
class Variant:
    step: str
    source: str
    category: str
    broadened: bool = False


@dataclass(frozen=True)
class SearchResult:
    papers: list[watch.Paper]
    detail: str = ""
    cached: bool = False
    attempts: tuple[dict, ...] = ()
    can_continue: bool = False


class PaperSearch:
    """Keep source responses shared, with a separate retrieval ledger for each arm."""

    def __init__(self, path: Path, providers: tuple[str, ...], home_category: str = HOME_CATEGORY) -> None:
        self.providers = providers
        self.home_category = home_category
        self.catalog: list[tuple[watch.Paper, str, str]] = []
        self.aliases: dict[str, set[str]] = {}
        self.cache: dict[tuple, list[watch.Paper] | watch.FetchError] = {}
        self.feeds: dict[str, list[watch.Paper]] = {}
        if "catalog" in providers:
            try:
                self.load_catalog(path)
            except (OSError, sqlite3.Error, ValueError) as exc:
                raise ValueError(f"Cannot read the paper catalog at {path}: {exc}") from None

    def load_catalog(self, path: Path) -> None:
        conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            for row in conn.execute(
                """SELECT title, authors, source, venue, paper_url, pdf_url, code_url, abstract,
                          published_date, updated_date, doi, external_id, raw_json FROM papers
                   ORDER BY id"""
            ):
                fields = {key: (row[key] or "") for key in row.keys() if key not in {"authors", "raw_json"}}
                paper = watch.Paper(**fields, authors=json.loads(row["authors"] or "[]"),
                                    raw=json.loads(row["raw_json"] or "{}"))
                self.catalog.append(self.index_terms(paper))
                for long, short in corpus_aliases(paper.title + " " + paper.abstract):
                    self.aliases.setdefault(watch.normalize_title(long), set()).add(short)
                    self.aliases.setdefault(short, set()).add(long)
        finally:
            conn.close()

    def concepts(self, query: Query) -> tuple[str, ...]:
        anchor = watch.normalize_title(query.terms[0])
        aliases = sorted(self.aliases.get(anchor, ()))[:2]
        return tuple(dict.fromkeys([query.terms[0], *query.synonyms, *aliases]))

    def variants(self, query: Query, budget: RetrievalBudget, tried: list[dict]) -> list[Variant]:
        crossref = "crossref" in self.providers and not budget.crossref_blocked
        arxiv = "arxiv" in self.providers and not budget.arxiv_blocked
        if query.provider == "catalog":
            routes = [Variant("exact", "catalog", ""), Variant("relax_and_expand", "catalog", "", True)]
            if arxiv or crossref:
                routes.append(Variant("switch_source", "arxiv" if arxiv else "crossref", "", True))
        elif query.provider == "arxiv":
            routes = []
            if not budget.arxiv_blocked:
                routes.extend([Variant("exact", "arxiv", query.category),
                               Variant("relax_and_expand", "arxiv", query.category, True)])
                if query.category:
                    routes.append(Variant("widen_category", "arxiv", "", True))
            if query.category and (budget.arxiv_blocked or any(
                row["source"] == "arxiv" and row["status"] == "failed" for row in tried
            )):
                # Atom is restricted to its actual daily batch, even when the phrase gate is relaxed.
                routes.insert(0, Variant("daily_atom", "atom", query.category, True))
            if crossref or "catalog" in self.providers:
                source = "catalog" if "catalog" in self.providers and (not query.cross_domain or not crossref) else "crossref"
                alternative = Variant("switch_source", source, "", True)
                if budget.arxiv_blocked and not query.cross_domain:
                    routes.insert(0, alternative)
                else:
                    routes.append(alternative)
                if crossref and source == "catalog":
                    routes.append(Variant("switch_source", "crossref", "", True))
        else:
            routes = [Variant("exact", "crossref", ""), Variant("relax_and_expand", "crossref", "", True)] if crossref else []
            if "catalog" in self.providers or arxiv:
                routes.append(Variant("switch_source", "catalog" if "catalog" in self.providers else "arxiv", "", True))
        if tried:
            last = tried[-1]
            if (last["status"] == "failed" and last["retryable"] and last["retry_after"] <= 10
                    and not any(row["step"] == "retry" for row in tried)):
                routes.insert(0, Variant("retry", last["source"], last["category"], last["broadened"]))
        used = {(row["step"], row["source"]) for row in tried}
        return [option for option in routes if (option.step, option.source) not in used]

    def search(self, query: Query, limit: int, *, budget: RetrievalBudget | None = None,
               max_attempts: int = 2) -> SearchResult:
        budget = budget if budget is not None else RetrievalBudget(max_attempts)
        root = query.key
        previous = [row for row in budget.attempts if row["root_key"] == root]
        records: list[dict] = []
        papers: list[watch.Paper] = []
        concepts = self.concepts(query)
        for _ in range(min(max_attempts, budget.remaining)):
            tried = previous + records
            alternatives = self.variants(query, budget, tried)
            if not alternatives:
                break
            variant = alternatives[0]
            attempt = {**asdict(variant), "id": len(budget.attempts) + 1, "root_key": root,
                       "status": "ok", "retryable": False, "retry_after": 0,
                       "cached": False, "network_calls": 0, "raw_hits": 0, "accepted": [], "rejected": []}
            attempt["terms"] = list(query.terms if not variant.broadened else concepts)
            attempt["dropped_optional_terms"] = list(query.terms[1:]) if variant.broadened else []
            saved = None
            if budget.journal:
                saved = budget.journal.begin("search", attempt["id"], [asdict(query), asdict(variant), limit],
                                             {"search_attempts": 1}, {"source": variant.source, "step": variant.step})
            elif budget.before_attempt is not None:
                budget.before_attempt(attempt)
            budget.attempts.append(attempt)
            records.append(attempt)
            if saved and not saved.get("interrupted"):
                attempt.update(saved["attempt"], replayed=True)
                papers = [watch.Paper(**paper) for paper in saved["papers"]]
            else:
                if saved:
                    attempt.update(status="failed", error="interrupted_search", retryable=True, duration_seconds=0)
                    papers = []
                else:
                    retry_after = tried[-1]["retry_after"] if variant.step == "retry" else 0
                    papers = self.attempt(variant, query, concepts, limit, attempt, retry_after)
                if budget.journal:
                    budget.journal.complete("search", attempt["id"],
                                            {"attempt": attempt, "papers": [asdict(paper) for paper in papers]})
            if variant.source == "arxiv" and attempt.get("http_status") in {403, 429}:
                budget.arxiv_blocked = True
            if variant.source == "crossref" and attempt.get("http_status") in {403, 429}:
                budget.crossref_blocked = True
            if papers:
                break
        detail = ""
        if any(row["source"] == "atom" for row in records):
            detail = f"Used the {query.category} daily Atom batch only for the degraded arXiv lookup."
        if any(row["step"] == "switch_source" for row in records):
            detail = (detail + " Switched source while retaining the anchor concept.").strip()
        return SearchResult(papers, detail, bool(records and records[-1]["cached"]), tuple(records),
                            bool(not papers and budget.remaining and self.variants(query, budget, previous + records)))

    def attempt(self, variant: Variant, query: Query, concepts: tuple[str, ...], limit: int,
                attempt: dict, retry_after: float) -> list[watch.Paper]:
        started = time.monotonic()
        if retry_after:
            time.sleep(retry_after)
        papers = []
        try:
            raw = self.lookup(variant, query, concepts, limit, attempt)
            attempt["raw_hits"] = len(raw)
            for paper in raw:
                metadata = {"title": paper.title, "url": paper.paper_url}
                if not self.relevant(paper, query, concepts, variant.broadened):
                    attempt["rejected"].append({**metadata, "reason": "missing_original_concept"})
                    continue
                abstract = watch.normalize_whitespace(paper.abstract)
                attempt["accepted"].append({**metadata, "outside_category": outside_category(paper, query.home_category),
                                            "reported_counter_outcome": bool(COUNTER_RESULT.search(abstract))})
                papers.append(paper)
        except (RuntimeError, ParseError) as exc:
            status = exc.status if isinstance(exc, watch.FetchError) else None
            retry_after = exc.retry_after if isinstance(exc, watch.FetchError) else 0
            attempt.update(status="failed", error=str(exc)[:300], http_status=status, retry_after=retry_after,
                           retryable=isinstance(exc, watch.FetchError) and status in {None, 408, 500, 502, 503, 504})
        attempt["duration_seconds"] = round(time.monotonic() - started, 3)
        return papers

    def lookup(self, variant: Variant, query: Query, concepts: tuple[str, ...],
               limit: int, attempt: dict) -> list[watch.Paper]:
        key = (variant.source, variant.category, query.terms, concepts if variant.broadened else (), limit)
        if key in self.cache:
            attempt["cached"] = True
            saved = self.cache[key]
            if isinstance(saved, watch.FetchError):
                raise saved
            return saved
        if variant.source == "catalog":
            papers = self.match_terms(self.catalog, query, limit, concepts if variant.broadened else ())
        elif variant.source == "arxiv":
            if variant.broadened:
                clauses = [" AND ".join(f'all:"{part}"' for part in words(form)[:2]) for form in concepts]
                expression = " OR ".join(f"({clause})" for clause in dict.fromkeys(clauses))
            else:
                expression = " AND ".join(f'all:"{term}"' for term in query.terms)
            if variant.category:
                expression = f"cat:{variant.category} AND ({expression})"
            attempt.update(network_calls=1, source_query=expression)
            try:
                papers = watch.search_arxiv(expression, limit, policy=SEARCH_POLICY)
            except watch.FetchError as exc:
                if exc.status in {400, 403, 404}:
                    self.cache[key] = exc
                raise
        elif variant.source == "crossref":
            expression = " ".join(words(concepts[0])[:2]) if variant.broadened else " ".join(query.terms)
            parameters = {"query.bibliographic": expression, "rows": limit,
                          "select": "DOI,title,abstract,container-title,type"}
            url = "https://api.crossref.org/works?" + urllib.parse.urlencode(parameters)
            attempt.update(network_calls=1, source_query=expression)
            papers = crossref_papers(watch.fetch_url(url, min_delay=1.0, policy=SEARCH_POLICY))
        else:
            category = variant.category
            if category not in self.feeds:
                attempt["network_calls"] = 1
                xml = watch.fetch_url(f"https://rss.arxiv.org/atom/{category}", min_delay=3.2, policy=SEARCH_POLICY)
                self.feeds[category] = watch.parse_arxiv_feed(xml)
            else:
                attempt["cached"] = True
            papers = self.match_terms(map(self.index_terms, self.feeds[category]), query, limit, concepts)
        self.cache[key] = papers
        return papers

    @staticmethod
    def index_terms(paper: watch.Paper) -> tuple[watch.Paper, str, str]:
        return paper, f" {watch.normalize_title(paper.title)} ", f" {watch.normalize_title(paper.abstract)} "

    @classmethod
    def relevant(cls, paper: watch.Paper, query: Query, concepts: tuple[str, ...], broadened: bool) -> bool:
        if broadened:
            return concept_matches(paper.title, concepts) or concept_matches(paper.abstract, concepts)
        _, title, abstract = cls.index_terms(paper)
        return all(f" {watch.normalize_title(term)} " in title or f" {watch.normalize_title(term)} " in abstract
                   for term in query.terms)

    @staticmethod
    def match_terms(indexed: Iterable[tuple[watch.Paper, str, str]], query: Query, limit: int,
                    concepts: tuple[str, ...] = ()) -> list[watch.Paper]:
        phrases = [f" {watch.normalize_title(term)} " for term in query.terms]
        matches = []
        for index, (paper, title, abstract) in enumerate(indexed):
            overlap = sum(phrase in title or phrase in abstract for phrase in phrases)
            if concepts:
                title_match = concept_matches(paper.title, concepts)
                if not title_match and not concept_matches(paper.abstract, concepts):
                    continue
            else:
                title_match = phrases[0] in title
                if overlap != len(phrases):
                    continue
            matches.append((overlap, title_match, index, paper))
        matches.sort(key=lambda item: (item[0], item[1], item[3].published_date, item[2]), reverse=True)
        return [paper for _, _, _, paper in matches[:limit]]


class ModelError(RuntimeError):
    pass


class BudgetExhausted(ModelError):
    pass


@dataclass(frozen=True)
class ModelConfig:
    base_url: str
    api_key: str
    model: str
    token_field: str = "max_tokens"

    @classmethod
    def from_env(cls) -> ModelConfig:
        base = os.getenv("RESEARCH_LLM_BASE_URL", "").strip().rstrip("/")
        key = os.getenv("RESEARCH_LLM_API_KEY", "").strip()
        model = os.getenv("RESEARCH_LLM_MODEL", "").strip()
        token_field = os.getenv("RESEARCH_LLM_TOKEN_FIELD", "").strip() or "max_tokens"
        if not (base and key and model):
            raise ValueError("Set RESEARCH_LLM_BASE_URL, RESEARCH_LLM_API_KEY and RESEARCH_LLM_MODEL")
        url = urllib.parse.urlsplit(base)
        if url.scheme != "https" or not url.hostname or url.username or url.password or url.query or url.fragment:
            raise ValueError("RESEARCH_LLM_BASE_URL must be an HTTPS API prefix without credentials, query or fragment")
        if token_field not in {"max_tokens", "max_completion_tokens"}:
            raise ValueError("RESEARCH_LLM_TOKEN_FIELD must be max_tokens or max_completion_tokens")
        return cls(base, key, model, token_field)

    @property
    def endpoint(self) -> str:
        if self.base_url.endswith("/chat/completions"):
            return self.base_url
        return self.base_url + "/chat/completions"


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
        return (self.calls + 1 + bool(reserve) <= self.max_calls
                and self.reserved_output_tokens + tokens + reserve <= self.max_output_tokens)

    def snapshot(self) -> dict:
        fields = vars(self).copy()
        fields.pop("before_attempt")
        return fields


class CloudModel:
    def __init__(self, config: ModelConfig, budget: ApiBudget, timeout: int = 120, *, retain_responses: bool = False,
                 journal: Journal | None = None, transport: Callable[[str, str, bytes, int], bytes] | None = None) -> None:
        self.config = config
        self.budget = budget
        self.timeout = timeout
        self.opener = urllib.request.build_opener(NoRedirect())
        self.attempts: list[dict] = []
        self.retain_responses = retain_responses
        self.journal = journal
        self.transport = transport

    def complete(self, system: str, data: dict, tokens: int, reserve: int = 0,
                 *, retry_data: dict | None = None) -> dict:
        error = "Model request failed"
        for attempt in range(2):
            if not self.budget.can_call(tokens, reserve):
                raise BudgetExhausted(f"{error}; API budget reserved for synthesis" if reserve else
                                      f"{error}; API budget exhausted")
            compact = bool(attempt and retry_data is not None)
            user_data = retry_data if compact else data
            messages = [{"role": "system", "content": system},
                        {"role": "user", "content": json.dumps(user_data, ensure_ascii=False, separators=(",", ":"))}]
            if sum(len(message["content"].encode("utf-8")) for message in messages) > MAX_PROMPT_BYTES:
                if compact or retry_data is None:
                    raise ModelError("Model prompt exceeds the per-request size limit")
                compact = True
                messages[1]["content"] = json.dumps(retry_data, ensure_ascii=False, separators=(",", ":"))
                if sum(len(message["content"].encode("utf-8")) for message in messages) > MAX_PROMPT_BYTES:
                    raise ModelError("Compact model prompt exceeds the per-request size limit")
            body = json.dumps({"model": self.config.model, "messages": messages,
                               self.config.token_field: tokens}, ensure_ascii=False).encode("utf-8")
            ordinal = self.budget.calls + 1
            phase = "planning" if reserve else "synthesis"
            saved = None
            if self.journal:
                saved = self.journal.begin("model", ordinal, [self.config.endpoint, hashlib.sha256(body).hexdigest()],
                                           {"model_calls": 1, "output_tokens": tokens}, {"phase": phase})
            elif self.budget.before_attempt is not None:
                self.budget.before_attempt(tokens)
            self.budget.calls += 1
            self.budget.reserved_output_tokens += tokens
            self.budget.request_bytes += len(body)
            record = {"id": ordinal, "phase": phase,
                      "timeout_seconds": self.timeout, "reserved_output_tokens": tokens,
                      "retry": bool(attempt), "compact_request": compact,
                      "request_bytes": len(body), "backoff_seconds": 0}
            if saved and not saved.get("interrupted"):
                record.update(saved["record"], replayed=True)
                result = saved["result"]
            else:
                if saved:
                    record.update(status="interrupted", error="Model dispatch did not leave a response receipt",
                                  retry_delay=0, duration_seconds=0)
                    result = None
                else:
                    result = self.request(body, record)
                if self.journal:
                    self.journal.complete("model", ordinal, {"record": record, "result": result})
            self.attempts.append(record)
            self.add_usage(record.get("reported_usage"))
            if result is not None:
                return result
            error = record["error"]
            delay = record.get("retry_delay")
            if attempt or delay is None or delay > 30 or not self.budget.can_call(tokens, reserve):
                break
            record["backoff_seconds"] = delay
            if not saved and delay:
                time.sleep(delay)
        raise ModelError(error)

    def request(self, body: bytes, record: dict) -> dict | None:
        started = time.monotonic()
        delay = 2.0
        retryable = True
        try:
            if self.transport is not None:
                payload = self.transport(self.config.endpoint, self.config.api_key, body, self.timeout)
            else:
                request = urllib.request.Request(self.config.endpoint, data=body, method="POST", headers={
                    "Content-Type": "application/json", "Authorization": f"Bearer {self.config.api_key}",
                })
                with self.opener.open(request, timeout=self.timeout) as response:
                    payload = response.read(1_000_001)
            if len(payload) > 1_000_000:
                raise ModelError("Model response exceeds response size limit")
            body_text = payload.decode("utf-8-sig")
            # Redact a credential echoed by the upstream service before any persistence.
            if self.config.api_key:
                for secret in {self.config.api_key, json.dumps(self.config.api_key)[1:-1]}:
                    body_text = body_text.replace(secret, "[REDACTED]")
            if self.retain_responses:
                record["response_body"] = body_text
            envelope = json.loads(body_text)
            if isinstance(envelope, dict) and isinstance(envelope.get("usage"), dict):
                record["reported_usage"] = envelope["usage"]
            result = self.read_response(envelope)
            record["status"] = "ok"
            return result
        except urllib.error.HTTPError as exc:
            record.update(status="http_error", http_status=exc.code, error=f"Model HTTP {exc.code}")
            retryable = exc.code in TRANSIENT
            if exc.headers:
                delay = max(delay, watch.retry_after_seconds(exc.headers.get("Retry-After", "")))
            exc.close()
        except (OSError, http.client.HTTPException) as exc:
            cause = exc.reason if isinstance(exc, urllib.error.URLError) else exc
            if isinstance(cause, TimeoutError):
                record.update(status="timeout", error=f"Model request timed out ({self.timeout}s)")
            else:
                record.update(status="transport_error", error="Model transport failed")
        except (ModelError, UnicodeError, ValueError, TypeError, KeyError, IndexError):
            record.update(status="invalid_response", error="Model returned invalid or incomplete JSON")
        finally:
            record["duration_seconds"] = round(time.monotonic() - started, 3)
        record["retry_delay"] = delay if retryable else None
        return None

    def add_usage(self, usage: object) -> None:
        if isinstance(usage, dict):
            self.budget.responses_with_usage += 1
            for field, attr in (("prompt_tokens", "reported_prompt_tokens"),
                                ("completion_tokens", "reported_completion_tokens")):
                value = usage.get(field)
                if type(value) is int and value >= 0:
                    setattr(self.budget, attr, getattr(self.budget, attr) + value)

    @staticmethod
    def read_response(envelope: dict) -> dict:
        content = envelope["choices"][0]["message"]["content"]
        if not isinstance(content, str):
            raise ModelError("Expected a JSON object in assistant content")
        content = re.sub(r"^\x60{3}(?:json)?\s*|\s*\x60{3}$", "", content.strip(), flags=re.I)
        result = json.loads(content)
        if not isinstance(result, dict):
            raise ModelError("Expected a JSON object in assistant content")
        return result
