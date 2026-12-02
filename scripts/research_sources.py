"""Cloud model transport and retrieval shared by the three research strategies."""

from __future__ import annotations

import http.client
import json
import os
import re
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from xml.etree.ElementTree import ParseError

from . import collect_cv_papers as watch


PROVIDERS = ("catalog", "arxiv")
LANES = ("direct", "counter", "transfer")
HOME_CATEGORY = "cs.CV"
TERM = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9 /_+().,-]{0,59}")
CATEGORY = re.compile(r"[a-z][a-z-]{0,19}(?:\.[a-zA-Z][a-zA-Z-]{0,19})?")
TRANSIENT = {408, 429, 500, 502, 503, 504}
MAX_PROMPT_BYTES = 24_000
SEARCH_POLICY = watch.RequestPolicy(timeout=12, retries=1, backoff=3.2, max_wait=10)


@dataclass(frozen=True)
class Query:
    provider: str
    terms: tuple[str, ...]
    category: str = ""
    lane: str = "direct"
    issue: str = ""
    reason: str = ""

    @property
    def key(self) -> str:
        return json.dumps([self.provider, self.category, sorted(term.casefold() for term in self.terms)])

    @property
    def cross_domain(self) -> bool:
        return self.provider == "arxiv" and self.category not in {"", HOME_CATEGORY}

    @classmethod
    def read(cls, raw: object, providers: tuple[str, ...]) -> Query | None:
        if not isinstance(raw, dict):
            return None
        provider, terms = raw.get("provider"), raw.get("terms")
        category, lane = raw.get("category", ""), raw.get("lane", "direct")
        if provider not in providers or lane not in LANES or not isinstance(terms, list) or not 1 <= len(terms) <= 4:
            return None
        if any(not isinstance(term, str) or not TERM.fullmatch(term.strip()) for term in terms):
            return None
        if not isinstance(category, str) or (category and not CATEGORY.fullmatch(category)):
            return None
        issue, reason = raw.get("issue", ""), raw.get("reason", "")
        if not isinstance(issue, str) or not isinstance(reason, str):
            return None
        terms = tuple(dict.fromkeys(term.strip().casefold() for term in terms))
        return cls(provider, terms, category if provider == "arxiv" else "", lane, issue[:40], reason[:300])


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


@dataclass(frozen=True)
class SearchResult:
    papers: list[watch.Paper]
    detail: str = ""
    cached: bool = False


class PaperSearch:
    """Read the existing catalog once and search arXiv by structured query."""

    def __init__(self, path: Path, providers: tuple[str, ...]) -> None:
        self.providers = providers
        self.catalog: list[tuple[watch.Paper, str, str]] = []
        self.cache: dict[str, SearchResult] = {}
        self.failures: dict[str, str] = {}
        self.feeds: dict[str, list[watch.Paper]] = {}
        self.arxiv_api_error = ""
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
        finally:
            conn.close()

    def search(self, query: Query, limit: int) -> SearchResult:
        key = f"{query.key}:{limit}"
        if key in self.cache:
            saved = self.cache[key]
            return SearchResult(saved.papers, saved.detail, cached=True)
        if key in self.failures:
            raise RuntimeError(self.failures[key])
        try:
            if query.provider == "catalog":
                result = SearchResult(self.match_terms(self.catalog, query, limit))
            else:
                result = self.search_arxiv(query, limit)
        except (RuntimeError, ParseError) as exc:
            self.failures[key] = str(exc)
            raise
        self.cache[key] = result
        return result

    def search_arxiv(self, query: Query, limit: int) -> SearchResult:
        expression = " AND ".join(f'all:"{term}"' for term in query.terms)
        if query.category:
            expression = f"cat:{query.category} AND ({expression})"
        error = self.arxiv_api_error
        if not error:
            try:
                return SearchResult(watch.search_arxiv(expression, limit, policy=SEARCH_POLICY))
            except (RuntimeError, ParseError) as exc:
                error = str(exc)
                if isinstance(exc, watch.FetchError) and exc.status in {403, 429}:
                    self.arxiv_api_error = error
        if not query.category:
            raise RuntimeError(f"arXiv API unavailable for unrestricted search ({error})")
        if query.category not in self.feeds:
            try:
                xml = watch.fetch_url(f"https://rss.arxiv.org/atom/{query.category}", min_delay=3.2, policy=SEARCH_POLICY)
                self.feeds[query.category] = watch.parse_arxiv_feed(xml)
            except (RuntimeError, ParseError) as exc:
                raise RuntimeError(f"arXiv API: {error}; {query.category} Atom feed: {exc}") from exc
        indexed = map(self.index_terms, self.feeds[query.category])
        papers = self.match_terms(indexed, query, limit)
        return SearchResult(papers, f"arXiv API: {error}. Used the {query.category} daily Atom batch only.")

    @staticmethod
    def index_terms(paper: watch.Paper) -> tuple[watch.Paper, str, str]:
        return paper, f" {watch.normalize_title(paper.title)} ", f" {watch.normalize_title(paper.abstract)} "

    @staticmethod
    def match_terms(indexed: Iterable[tuple[watch.Paper, str, str]], query: Query, limit: int) -> list[watch.Paper]:
        normalized = [watch.normalize_title(term) for term in query.terms]
        phrases = [f" {term} " for term in normalized if term]
        if not phrases:
            return []
        matches = []
        for index, (paper, title, abstract) in enumerate(indexed):
            if all(phrase in title or phrase in abstract for phrase in phrases):
                title_matches = sum(phrase in title for phrase in phrases)
                matches.append((title_matches, index, paper))
        matches.sort(key=lambda item: (item[0], item[2].published_date, item[1]), reverse=True)
        return [paper for _, _, paper in matches[:limit]]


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

    def can_call(self, tokens: int, reserve: int = 0) -> bool:
        return (self.calls + 1 + bool(reserve) <= self.max_calls
                and self.reserved_output_tokens + tokens + reserve <= self.max_output_tokens)

    def snapshot(self) -> dict:
        return asdict(self)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Keep the API credential on the endpoint explicitly set by the user.
        return None


class CloudModel:
    def __init__(self, config: ModelConfig, budget: ApiBudget, timeout: int = 45) -> None:
        self.config = config
        self.budget = budget
        self.timeout = timeout
        self.opener = urllib.request.build_opener(NoRedirect())

    def complete(self, system: str, data: dict, tokens: int, reserve: int = 0) -> dict:
        messages = [{"role": "system", "content": system},
                    {"role": "user", "content": json.dumps(data, ensure_ascii=False, separators=(",", ":"))}]
        if sum(len(message["content"].encode("utf-8")) for message in messages) > MAX_PROMPT_BYTES:
            raise ModelError("Model prompt exceeds the per-request size limit")
        body = json.dumps({"model": self.config.model, "messages": messages,
                           self.config.token_field: tokens}, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            self.config.endpoint, data=body, method="POST",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.config.api_key}"},
        )
        error = "Model request failed"
        for attempt in range(2):
            if not self.budget.can_call(tokens, reserve):
                raise BudgetExhausted(f"{error}; API budget reserved for synthesis" if reserve else
                                      f"{error}; API budget exhausted")
            self.budget.calls += 1
            self.budget.reserved_output_tokens += tokens
            self.budget.request_bytes += len(body)
            delay = 2.0
            retryable = True
            try:
                with self.opener.open(request, timeout=self.timeout) as response:
                    envelope = json.loads(response.read(1_000_001))
                return self.read_response(envelope)
            except urllib.error.HTTPError as exc:
                error = f"Model HTTP {exc.code}"
                retryable = exc.code in TRANSIENT
                if exc.headers:
                    delay = max(delay, watch.retry_after_seconds(exc.headers.get("Retry-After", "")))
                exc.close()
            except (OSError, http.client.HTTPException):
                error = "Model endpoint timed out or could not be reached"
            except (ModelError, UnicodeError, ValueError, TypeError, KeyError, IndexError):
                error = "Model returned invalid or incomplete JSON"
            if attempt or not retryable or delay > 30 or not self.budget.can_call(tokens, reserve):
                break
            time.sleep(delay)
        raise ModelError(error)

    def read_response(self, envelope: dict) -> dict:
        usage = envelope.get("usage") if isinstance(envelope, dict) else None
        if isinstance(usage, dict):
            self.budget.responses_with_usage += 1
            for field, attr in (("prompt_tokens", "reported_prompt_tokens"),
                                ("completion_tokens", "reported_completion_tokens")):
                value = usage.get(field)
                if type(value) is int and value >= 0:
                    setattr(self.budget, attr, getattr(self.budget, attr) + value)
        content = envelope["choices"][0]["message"]["content"]
        if not isinstance(content, str):
            raise ModelError("Expected a JSON object in assistant content")
        content = re.sub(r"^\x60{3}(?:json)?\s*|\s*\x60{3}$", "", content.strip(), flags=re.I)
        result = json.loads(content)
        if not isinstance(result, dict):
            raise ModelError("Expected a JSON object in assistant content")
        return result
