"""Scientific admission at the boundary between investigation and durable knowledge."""

from dataclasses import dataclass

from .research_evidence import RELATIONS, observed_adverse_result
from .research_governance import AuthorityError, digest


@dataclass(frozen=True)
class ScienceReview:
    disposition: str
    evidence_sha256: str
    proposal_sha256: str
    citations: int


def source_part(paper: dict, anchor: dict | None, quote: str, passage: str, page: int | None) -> str:
    if not anchor or len(quote) < 12 or (anchor["text"], anchor["passage"]) != (quote, passage):
        raise AuthorityError("Scientific citation does not match a supplied evidence anchor")
    if passage:
        document = paper.get("document", {})
        paragraphs = [p["text"] for p in document.get("passages", []) if (p["id"], p["page"]) == (passage, page)]
        if document.get("sha256") and any(quote.casefold() in text.casefold() for text in paragraphs):
            return "full_text"
    else:
        title = paper.get("title", "").casefold()
        if not anchor["id"].endswith("-T") and quote.casefold() != title and quote.casefold() in paper.get("abstract", "").casefold():
            return "abstract"
        if quote.casefold() in title:
            return "title"
    raise AuthorityError("Scientific citation is missing from the acquired record")


def review_sources(result: dict) -> ScienceReview:
    """Bind an accepted scientific judgement to the same passages and source records supplied to synthesis."""
    evidence = result["evidence"]
    proposal = result["proposal"]
    if not proposal:
        return ScienceReview("no_new_hypothesis", digest(evidence), "", 0)
    papers = {paper["id"]: paper for paper in evidence}
    anchors = {(paper["id"], a["id"]): a for paper in result.get("synthesis_trace", {}).get("evidence", [])
               for a in paper["anchors"]}
    citations = proposal.get("citations", [])
    if not citations:
        raise AuthorityError("Cannot register a formal hypothesis without source-checked citations")
    parts = set()
    for item in citations:
        paper = papers.get(item["id"], {})
        anchor = anchors.get((item["id"], item.get("anchor")))
        quote = item.get("quote", "")
        passage_id = item.get("passage", "")
        part = source_part(paper, anchor, quote, passage_id, item.get("page"))
        parts.add(part)
        role = item.get("relation")
        if (role not in RELATIONS or item.get("source_part") != part or (part == "title" and role != "background")
                or item.get("origin_run") != paper.get("origin_run")):
            raise AuthorityError("Scientific role or provenance differs from the source record")
        if part == "full_text":
            doc = paper.get("document", {})
            if doc["sha256"] != item.get("document_sha256") or doc["url"] != item.get("document_url"):
                raise AuthorityError("Scientific citation has an unmatched source document")
        if role == "challenges":
            condition = item.get("condition_quote", "")
            condition_part = source_part(paper, anchors.get((item["id"], item.get("condition_anchor"))), condition,
                                         item.get("condition_passage", ""), item.get("condition_page"))
            if (condition_part == "title" or not observed_adverse_result(quote) or not item.get("comparison")
                    or condition.casefold() in quote.casefold() or quote.casefold() in condition.casefold()):
                raise AuthorityError("Counterevidence lacks a distinct observed result and compared condition")
        if role == "transfer" and (not paper.get("outside_category") or item.get("outside_category") != paper["outside_category"]
                                   or not item.get("mapping") or not item.get("assumption")):
            raise AuthorityError("Transfer evidence lacks discipline, mechanism or assumption")
    if parts == {"title"}:
        raise AuthorityError("A formal hypothesis requires at least one abstract or full-text citation")
    return ScienceReview("source_checked", digest(evidence), digest({k: v for k, v in proposal.items() if k != "id"}), len(citations))
