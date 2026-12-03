"""Documentary evidence custody and independent scientific review of proposed claims."""
from __future__ import annotations

import re
from collections.abc import Callable
from copy import deepcopy
from dataclasses import replace

from . import collect_cv_papers as watch
from .research_domain import clip
from .research_query import COUNTER_RESULT, HOME_CATEGORY, outside_category, paper_keys

RELATIONS = {"supports", "challenges", "alternative", "boundary", "background", "transfer"}


# Retrieval deliberately accepts broad failure vocabulary. A scientific counterexample
# needs an observed adverse outcome rather than an objective or a hypothetical risk.
ADVERSE_OBSERVATION = re.compile(
    r"\b(?:performance|accuracy|robustness|sensitivity|specificity|precision|recall)"
    r"\s+(?:(?:was|were|is|are|significantly|consistently)\s+){0,3}"
    r"(?:drop(?:s|ped)?|decreas(?:e[ds]?)|degrad(?:e[ds]?)|lower|worse)\b"
    r"|\b(?:lower|worse|reduced|decreased) (?:accuracy|performance|robustness|precision|recall)\b"
    r"|\b(?:show(?:ed|s)?|observed|found|measured|yield(?:ed|s)?) no (?:significant |consistent )?"
    r"(?:gain|improvement|benefit)\b"
    r"|\b(?:did|does) not (?:improve|outperform)\b|\bfailed to (?:improve|outperform|generalize|replicate)\b"
    r"|\berror(?:s| rate)? (?:increas(?:e[ds]?)|rose)\b"
    r"|(?:准确率|精度|性能|鲁棒性)(?:显著)?(?:下降|降低|未提升)|误差(?:显著)?(?:增加|上升)", re.I,
)
NON_OBSERVATION = re.compile(
    r"\b(?:if|whether|might|may|could|would|hypothesi[sz]e|hypothetic(?:al|ally)|expect(?:ed)? to|"
    r"aim to|potential(?:ly)?|should)\b|(?:可能|假设|是否|预期|若|如果)", re.I,
)

NEGATED_ADVERSE = re.compile(
    r"\b(?:no|not|without) (?:evidence (?:for|of|that)|lower accuracy|worse performance|reduced accuracy)\b"
    r"|\b(?:did|does|do) not (?:observe|find|show|detect|confirm)\b|(?:没有证据|未观察到|未发现)", re.I,
)
STUDY_INTENT = re.compile(
    r"\b(?:we (?:aim|seek|plan|intend|propose) to|(?:this study|this paper) (?:investigates whether|aims to)|"
    r"(?:our|the) (?:objective|research question) is|(?:code|dataset|software) (?:is|will be) (?:available|released))\b"
    r"|(?:旨在|本文探讨是否|研究目标为|将会发布|代码已开源)", re.I,
)


def observed_adverse_result(quote: str) -> bool:
    return any(ADVERSE_OBSERVATION.search(sentence) and not (NON_OBSERVATION.search(sentence) or NEGATED_ADVERSE.search(sentence))
               for sentence in re.split(r"[.!?;。！？；]", quote))


class Evidence:
    def __init__(self, seen_keys: set[str], home_category: str = HOME_CATEGORY) -> None:
        self.previous = seen_keys
        self.home_category = home_category
        self.index: dict[str, str] = {}
        self.items: dict[str, dict] = {}

    def add(self, papers: list[watch.Paper]) -> tuple[list[str], int]:
        identifiers: list[str] = []
        novel = 0
        for paper in papers:
            keys = paper_keys(paper)
            paper_id = next((self.index[key] for key in keys if key in self.index), None)
            if paper_id is None:
                paper_id = f"E{len(self.items) + 1}"
                first_seen = self.previous.isdisjoint(keys)
                novel += int(first_seen)
                # Scoring enriches Paper in place. Keep cached source records independent across modes.
                paper = replace(paper, raw=dict(paper.raw))
                watch.classify_paper(paper)
                self.items[paper_id] = {
                    "id": paper_id, "keys": list(keys), "new_to_memory": first_seen, "title": clip(paper.title, 330),
                    "abstract": clip(paper.abstract, 1_600), "source": paper.source, "venue": paper.venue,
                    "url": paper.paper_url, "pdf_url": paper.pdf_url, "published": paper.published_date,
                    "rating": paper.recommendation,
                    "daily_score": paper.score, "categories": paper.raw.get("categories", []),
                    "outside_category": outside_category(paper, self.home_category),
                }
            else:
                item = self.items[paper_id]
                item["keys"] = list(dict.fromkeys(item["keys"] + list(keys)))
                category = outside_category(paper, self.home_category)
                if category and not item["outside_category"]:
                    item["outside_category"] = category
                    item["categories"] = paper.raw.get("categories", [])
                if not item["pdf_url"] and paper.pdf_url:
                    item["pdf_url"] = paper.pdf_url
                if not item["abstract"] and paper.abstract:
                    item["abstract"] = clip(paper.abstract, 1_600)
            self.index.update(dict.fromkeys(keys, paper_id))
            if paper_id not in identifiers:
                identifiers.append(paper_id)
        return identifiers, novel

    def qualify(self, lane: str, ids: list[str]) -> list[str]:
        """Screen candidate roles. Only proposal review can accept a scientific citation."""
        return [key for key in ids if (
            lane == "direct"
            or lane == "counter" and COUNTER_RESULT.search(self.items[key]["abstract"])
            or lane == "transfer" and self.items[key]["outside_category"]
        )]

    def excerpts(self, searches: list[dict], issue: str, limit: int = 8) -> list[dict]:
        relevant = [search for search in searches if not issue or search["issue"] == issue]
        available = [search for search in relevant if search["evidence"]]
        # Give rival and transfer evidence room even after many direct hits.
        ids = dict.fromkeys(key for search in available for key in search["qualified_evidence"][:1])
        ids.update(dict.fromkeys(search["evidence"][0] for search in available))
        ids.update(dict.fromkeys(key for search in available for key in search["evidence"]))
        return [
            {"id": key, "title": self.items[key]["title"], "source": self.items[key]["source"],
             "abstract": self.items[key]["abstract"][:1100], "outside_category": self.items[key]["outside_category"]}
            for key in list(ids)[:limit]
        ]

    def review_documents(self, excerpts: list[dict], searches: list[dict],
                         reader: Callable[[list[dict], dict[str, dict], list[dict]], None]) -> None:
        """Import only the document attachments produced by a reader on a bounded working copy."""
        working = deepcopy(excerpts)
        records = {item["id"]: deepcopy(self.items[item["id"]]) for item in excerpts}
        reader(working, records, deepcopy(searches))
        for excerpt in excerpts:
            record = records[excerpt["id"]]
            document = record.get("document")
            if document:
                owned = deepcopy(document)
                self.items[excerpt["id"]]["document"] = excerpt["document"] = owned

    def add_reviewed(self, papers: list[dict], evidence: list[dict], limit: int) -> int:
        added = 0
        for paper in papers:
            if len(evidence) == limit:
                break
            if any(key in self.index for key in paper["keys"]):
                continue
            paper_id = f"E{len(self.items) + 1}"
            item = {**paper, "id": paper_id, "new_to_memory": False}
            self.items[paper_id] = item
            self.index.update(dict.fromkeys(item["keys"], paper_id))
            excerpt = {key: item[key] for key in ("id", "title", "source", "origin_run", "prior_hypothesis_status")}
            excerpt.update(abstract=item["abstract"][:850], outside_category=item.get("outside_category", ""))
            if item.get("document"):
                excerpt["document"] = item["document"]
            evidence.append(excerpt)
            added += 1
        return added


def with_anchors(items: list[dict]) -> list[dict]:
    result = []
    for item in items:
        entry = {**item, "anchors": []}
        passages = item.get("document", {}).get("passages", [])
        for passage in [None, *passages[:1]]:
            content = passage["text"] if passage else item["abstract"]
            sentences = re.split(r"(?<=[.!?])\s+", content)
            chosen = sorted(sentences, key=lambda text: not bool(COUNTER_RESULT.search(text)))[:2 if not passage else 1]
            for sentence in chosen:
                snippet = clip(sentence, 200)
                if len(snippet) >= 12:
                    n = len(entry["anchors"]) + 1
                    entry["anchors"].append({"id": f"{item['id']}-A{n}", "text": snippet,
                                             "passage": passage["id"] if passage else ""})
        if len(item["title"]) >= 12:
            entry["anchors"].append({"id": f"{item['id']}-T", "text": clip(item["title"], 200), "passage": ""})
        result.append(entry)
    return result


def anchor_packet(excerpts: list[dict]) -> list[dict]:
    return [{key: item[key] for key in ("id", "title", "source", "outside_category", "origin_run", "anchors")
             if key in item} for item in excerpts]


def validate_proposal(raw: dict, excerpts: list[dict], issue: str) -> tuple[dict | None, str]:
    if raw.get("insufficient") is True:
        return None, clip(raw.get("reason"), 350) or "模型认为材料不足"
    known = {item["id"]: item for item in excerpts}
    anchors = {anchor["id"]: (item["id"], anchor) for item in excerpts for anchor in item.get("anchors", [])}
    citations = []
    rows = raw.get("citations")
    for row in rows[:8] if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        key, relation = clip(row.get("id"), 20), clip(row.get("relation"), 20)
        quote, interpretation = clip(row.get("quote"), 240), clip(row.get("interpretation"))
        passage_id = clip(row.get("passage"), 8)
        anchor_id = clip(row.get("anchor"), 32)
        if anchor_id:
            found = anchors.get(anchor_id)
            if not found or (key and found[0] != key):
                continue
            key, anchor = found
            quote, passage_id = anchor["text"], anchor["passage"]
        if key not in known or relation not in RELATIONS or not interpretation or len(quote) < 12:
            continue
        item = known[key]
        if "anchors" in item and not anchor_id:
            continue
        abstract = item["abstract"].casefold()
        document = item.get("document", {})
        passages = {p["id"]: p for p in document.get("passages", [])}
        passage = passages.get(passage_id)
        quote_text = quote.casefold()
        if passage_id and (passage is None or quote_text not in passage["text"].casefold()):
            continue
        if not passage and quote_text not in abstract and quote_text not in item["title"].casefold():
            continue
        citation = {"id": key, "relation": relation, "quote": quote, "interpretation": interpretation}
        if anchor_id:
            citation["anchor"] = anchor_id
        if item.get("origin_run"):
            citation["origin_run"] = item["origin_run"]
        if passage:
            citation.update(passage=passage_id, page=passage["page"], document_sha256=document["sha256"],
                            document_url=document["url"], section=passage["section"])
        substantive_quote = bool(passage or (quote_text in abstract and not anchor_id.endswith("-T")
                                              and quote_text != item["title"].casefold()))
        citation["source_part"] = "full_text" if passage else "abstract" if substantive_quote else "title"
        if not substantive_quote and relation != "background":
            citation.update(relation="background", proposed_relation=relation, role_rejection="title_only")
            citations.append(citation)
            continue
        if relation == "supports" and all(
            NON_OBSERVATION.search(sentence) or STUDY_INTENT.search(sentence)
            for sentence in re.split(r"(?<=[.!?。！？])\s+", quote) if sentence.strip()
        ):
            citation.update(relation="background", proposed_relation=relation, role_rejection="intent_or_hypothesis_only")
        elif relation == "challenges":
            condition, comparison = clip(row.get("condition_quote"), 240), clip(row.get("comparison"))
            condition_id = clip(row.get("condition_passage"), 8)
            if "anchors" in item:
                condition_key = clip(row.get("condition_anchor"), 32)
                condition_anchor = anchors.get(condition_key)
                condition = (condition_anchor[1]["text"] if condition_anchor and condition_anchor[0] == key
                             and not condition_key.endswith("-T") else "")
                condition_id = condition_anchor[1]["passage"] if condition else ""
                location = passages.get(condition_id, {})
            else:
                location = passages.get(condition_id, {}) if condition_id else passage or {}
            condition_source = location.get("text", "" if condition_id else item["abstract"])
            condition_text = condition.casefold()
            if (observed_adverse_result(quote) and len(condition) >= 12
                    and condition_text in condition_source.casefold() and condition_text not in quote_text
                    and quote_text not in condition_text and comparison):
                citation.update(condition_quote=condition, comparison=comparison)
                if "anchors" in item:
                    citation["condition_anchor"] = condition_key
                if location:
                    citation.update(condition_passage=location["id"], condition_page=location["page"])
            else:
                citation.update(relation="background", proposed_relation=relation,
                                role_rejection="missing_quoted_adverse_result_or_compared_condition")
        elif relation == "transfer":
            mapping, assumption = clip(row.get("mapping")), clip(row.get("assumption"))
            category = item.get("outside_category")
            if category and substantive_quote and mapping and assumption:
                citation.update(outside_category=category, mapping=mapping, assumption=assumption)
            else:
                citation.update(relation="background", proposed_relation=relation,
                                role_rejection="missing_outside_discipline_or_mechanism_mapping")
        citations.append(citation)
    if not citations:
        return None, "缺少可在实际检索摘要或标题中核对的引文"
    if all(cite["source_part"] == "title" for cite in citations):
        return None, "只有标题引文，缺少可核查的摘要或正文材料"
    fields = {key: clip(raw.get(key), 450) for key in ("claim", "scope", "alternative", "update_reason")}
    test = raw.get("test")
    if not all(fields.values()) or not isinstance(test, dict):
        return None, "假设、适用条件、竞争解释或更新理由不完整"
    protocol = {key: clip(test.get(key), 420) for key in [
        "dataset", "split", "baseline", "intervention", "metric", "direction", "protocol", "confound_check"
    ]}
    threshold = test.get("threshold")
    if (not all(protocol.values()) or protocol["direction"] not in {"at_least", "at_most"}
            or type(threshold) not in {int, float} or not -1e308 <= threshold <= 1e308):
        return None, "验证方案缺少可执行步骤或数值判定条件"
    basis = "context_only" if all(cite["relation"] == "background" for cite in citations) else "interpreted_evidence"
    return {**fields, "issue": issue, "citations": citations, "evidence_basis": basis,
            "test": {**protocol, "threshold": threshold}}, ""


# A project may apply a stricter scientific criterion after provenance and protocol checks.
# The additional assessor can reject a draft, but cannot edit the accepted evidence.
Assessment = Callable[[dict], str | None]


def review_proposal(draft: dict, excerpts: list[dict], issue: str,
                    assessment: Assessment | None = None) -> tuple[dict | None, str]:
    proposal, reason = validate_proposal(draft, excerpts, issue)
    if proposal is not None and assessment is not None:
        rejection = assessment(deepcopy(proposal))
        if rejection:
            return None, str(rejection)
    return proposal, reason
