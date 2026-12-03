"""Compile the planner's query format and keep relaxed searches tied to a concept."""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import asdict, dataclass

from . import collect_cv_papers as watch


PROVIDERS = ("catalog", "arxiv", "crossref")
LANES = ("direct", "counter", "transfer")
HOME_CATEGORY = "cs.CV"
TERM = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9 /_+().,'-]{0,59}")
CATEGORY = re.compile(r"[a-z][a-z-]{0,19}(?:\.[a-zA-Z][a-zA-Z-]{0,19})?")
AND = re.compile(r"\s+AND\s+", re.I)
UNSUPPORTED_BOOLEAN = re.compile(r"\b(?:OR|NOT|ANDNOT)\b")
WORD = re.compile(r"[a-z0-9]+")
COUNTER_RESULT = re.compile(
    r"\b(?:fail(?:s|ed|ures?)?|did not (?:improve|outperform)|does not (?:improve|outperform)|"
    r"no (?:significant |consistent )?(?:gain|improvement|benefit)|"
    r"(?:decreased|reduced|lower|worse) (?:accuracy|performance|robustness)|"
    r"(?:performance|accuracy|robustness) (?:drops?|decreases?|decreased|degrades?))\b", re.I,
)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = text.translate(str.maketrans("‐‑–—−’", "-----'"))
    return " ".join(text.split())


def stem(word: str) -> str:
    if len(word) > 4 and word.endswith("our"):
        word = word[:-3] + "or"
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def words(text: str) -> tuple[str, ...]:
    return tuple(stem(word) for word in WORD.findall(normalize(text).casefold())
                 if word not in watch.STOPWORDS)


@dataclass(frozen=True)
class Query:
    provider: str
    terms: tuple[str, ...]
    category: str = ""
    lane: str = "direct"
    issue: str = ""
    reason: str = ""
    synonyms: tuple[str, ...] = ()
    home_category: str = HOME_CATEGORY

    @property
    def key(self) -> str:
        return json.dumps([self.provider, self.category, sorted(term.casefold() for term in self.terms)])

    @property
    def cross_domain(self) -> bool:
        return self.provider == "arxiv" and self.category not in {"", self.home_category}

    @classmethod
    def read(cls, raw: object, providers: tuple[str, ...]) -> Query | None:
        return compile_query(raw, providers)[0]


def compile_query(raw: object, providers: tuple[str, ...], home_category: str = HOME_CATEGORY) -> tuple[Query | None, dict]:
    """Repair representation without inventing a missing concept, source or lane."""
    trace: dict = {"raw": raw, "input_issues": [], "repairs": [], "rejection": None, "compiled": None}

    def reject(reason: str) -> tuple[None, dict]:
        trace["rejection"] = reason
        return None, trace

    if not isinstance(raw, dict):
        return reject("query_not_object")
    provider, lane = raw.get("provider"), raw.get("lane", "direct")
    if provider not in providers:
        return reject("unknown_or_disabled_provider")
    if lane not in LANES:
        return reject("unknown_lane")
    issue, reason = raw.get("issue", ""), raw.get("reason", "")
    if not isinstance(issue, str) or not isinstance(reason, str):
        return reject("invalid_issue_or_reason")

    terms = raw.get("terms")
    if isinstance(terms, str):
        terms = [terms]
        trace["input_issues"].append("terms_not_a_list")
        trace["repairs"].append("string_to_phrase_list")
    if not isinstance(terms, (list, tuple)) or not terms or not all(isinstance(t, str) for t in terms):
        return reject("missing_or_nontext_terms")
    phrases = []
    for item in terms:
        clean = normalize(item).strip('"')
        if len(clean) > 60 and "input_phrase_over_60_characters" not in trace["input_issues"]:
            trace["input_issues"].append("input_phrase_over_60_characters")
        parts = [part.strip().strip('"') for part in AND.split(clean)]
        if len(parts) > 1 and "split_inline_and" not in trace["repairs"]:
            trace["input_issues"].append("boolean_operator_inside_phrase")
            trace["repairs"].append("split_inline_and")
        for phrase in parts:
            if UNSUPPORTED_BOOLEAN.search(phrase):
                return reject("unsupported_or_not_operator")
            if len(phrase) > 60:
                return reject("phrase_too_long_after_split")
            if not TERM.fullmatch(phrase) or not words(phrase):
                return reject("unsafe_or_empty_phrase")
            phrases.append(phrase.casefold())
    unique = tuple(dict.fromkeys(phrases))
    if len(unique) < len(phrases):
        trace["repairs"].append("deduplicated_phrases")
    if len(unique) > 4:
        trace["repairs"].append("kept_anchor_and_first_optional_phrases")
    category = raw.get("category", "")
    if provider != "arxiv":
        if category:
            trace["input_issues"].append("category_not_supported_by_provider")
            trace["repairs"].append(f"removed_{provider}_category")
        category = ""
    elif not isinstance(category, str):
        return reject("invalid_arxiv_category")
    else:
        canonical = category.strip()
        if "." in canonical:
            archive, suffix = canonical.split(".", 1)
            canonical = archive.lower() + "." + (suffix.upper() if len(suffix) == 2 and suffix.isalpha() else suffix.lower())
        canonical = canonical if "." in canonical else canonical.lower()
        if canonical and not CATEGORY.fullmatch(canonical):
            return reject("invalid_arxiv_category")
        if canonical != category:
            trace["repairs"].append("normalized_category")
        category = canonical

    aliases = raw.get("synonyms", [])
    accepted_aliases = []
    if isinstance(aliases, list):
        anchor = words(unique[0])
        initials = "".join(word[0] for word in anchor)
        for alias in aliases[:4]:
            if not isinstance(alias, str):
                continue
            alias = normalize(alias).casefold()
            other = words(alias)
            overlap = set(anchor) & set(other)
            if TERM.fullmatch(alias) and alias != unique[0] and (
                (len(anchor) > 1 and alias == initials) or (anchor[0] in overlap and len(overlap) >= min(2, len(anchor)))
            ):
                accepted_aliases.append(alias)
    query = Query(provider, unique[:4], category, lane, issue[:40], reason[:300],
                  tuple(dict.fromkeys(accepted_aliases))[:2], home_category)
    trace["compiled"] = asdict(query)
    return query, trace


ACRONYM = re.compile(r"\(([A-Z][A-Z0-9]{1,5})\)")


def corpus_aliases(text: str) -> list[tuple[str, str]]:
    """Learn only acronym/long-form pairs explicitly written in the catalog."""
    result = []
    for match in ACRONYM.finditer(text):
        short = match.group(1).casefold()
        preceding = re.findall(r"[A-Za-z][A-Za-z0-9-]*", text[max(0, match.start() - 96):match.start()])
        for start in range(max(0, len(preceding) - len(short) - 3), len(preceding) - 1):
            long = " ".join(preceding[start:]).casefold()
            if TERM.fullmatch(long) and "".join(word[0] for word in words(long)) == short:
                result.append((long, short))
                break
    return result


def concept_matches(text: str, concepts: tuple[str, ...]) -> bool:
    """Keep the terms of the anchor together, allowing variation in word order."""
    required = [set(words(concept)) for concept in concepts]
    for sentence in re.split(r"(?<=[.!?;])\s+|\n", text):
        actual = set(words(sentence))
        for parts in required:
            if parts and len(parts & actual) >= max(min(3, len(parts)), len(parts) - 1):
                return True
    return False


def outside_category(paper: watch.Paper, home_category: str = HOME_CATEGORY) -> str:
    primary = paper.raw.get("primary_category", "")
    categories = paper.raw.get("categories", [])
    # A cross-list and a search category are not primary disciplines.
    if not primary and len(categories) == 1:
        primary = categories[0]
    return primary if (home_category and isinstance(primary, str) and primary != home_category
                       and CATEGORY.fullmatch(primary)) else ""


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
