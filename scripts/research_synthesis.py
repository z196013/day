"""Draft a bounded hypothesis using a cloud port; independent review owns acceptance."""
from __future__ import annotations

from dataclasses import dataclass

from .research_domain import DATA_BOUNDARY
from .research_evidence import anchor_packet, with_anchors
from .research_ports import ResearchModel


SYNTHESIS_PROMPT = """Use only the supplied excerpts as documentary evidence. Propose one conditional
research hypothesis and a feasible, human-run test for this goal and issue. Say why this is new or
how it revises the earlier working view or responds to the observed results. Separate competing
explanations and empirical observations. Cite actual excerpt IDs and copy an exact short phrase
from an excerpt or title as the quote. If a document passage is the source, include its passage ID.
Use titles and general context only as background; cite an abstract or passage before proposing a test.
Use alternative for a
rival explanation, and boundary for a limit. For challenges, quote a measured adverse or null
result and a different condition_quote from the same paper. For conditions quoted from a
document passage, include condition_passage. In comparison,
state the tested claim and comparable conditions. For transfer, use a paper with an outside_category,
quote its mechanism from the abstract or a document passage, and state a specific mapping and a transfer assumption.
Base the role on the document, independent of the query lane. If evidence is insufficient
return {"insufficient":true,"reason":"..."}.
Otherwise return one JSON object:
{claim, scope, alternative, update_reason,
 citations:[{id,relation,quote,interpretation,passage?,condition_passage?,condition_quote?,comparison?,mapping?,assumption?}],
 test:{dataset,split,baseline,intervention,metric,direction:"at_least"|"at_most",
 threshold:number,protocol,confound_check}}.
The metric must be the exact number to report, including baseline delta and unit when relevant.
Describe a test that controls for the listed confounder, with a repeatable split and measurable
criterion. If earlier empirical feedback is provided, explain exactly what it changes and propose
a new discriminating test, without repeating a refuted claim. Evidence with an origin_run is
documentary material from an earlier investigation, not a new result or a validated hypothesis.
Do not claim to have run the test. Write explanations in the language of the goal."""

PROGRAM_SYNTHESIS = """Return one concise JSON object, without commentary. Use supplied evidence only.
If no grounded, falsifiable hypothesis is possible, return {insufficient:true,reason}.
Otherwise return {claim,scope,alternative,update_reason,citations:[{anchor,relation,interpretation,
condition_anchor?,comparison?,mapping?,assumption?}],test:{dataset,split,baseline,intervention,
metric,direction,threshold,protocol,confound_check},experiment_option?}. In each citation copy one anchor ID
exactly as shown in evidence (for example E1-A1). Never cite feedback IDs or experiment options as documents.
Relations: supports, alternative, boundary, background, challenges, transfer. Use titles only as background.
Include at least one abstract or full-text citation. Challenges must show a compared
adverse finding and conditions in another anchor from the same paper; transfer needs a verified discipline and mapping.
Claim and test must address prior measured feedback when provided. Direction is at_least or at_most.
Give one scalar threshold and concise, reproducible steps. Use the goal language. A real paper may motivate a
bounded synthetic subclaim without measuring its result. If a configured option tests that subclaim, set
experiment_option to its exact ID (e.g. "X1"), copy its metric ID, and use its stated experiment design and limits.
Omit experiment_option for external work. Do not emit or change option parameters.
Never emit executable code, results or measurements. Preserve the limits of synthetic evidence."""


@dataclass(frozen=True)
class HypothesisDraft:
    content: dict
    excerpts: list[dict]
    trace: dict | None


def draft_hypothesis(model: ResearchModel, context: dict, issue: dict, excerpts: list[dict],
                     tokens: int, offers: dict | None) -> HypothesisDraft:
    data = {**context, "issue": issue, "evidence": excerpts}
    data.pop("investigation_context", None)
    compact = None
    if offers is not None:
        excerpts = with_anchors(excerpts)
        data["evidence"] = anchor_packet(excerpts)
        data["experiment_options"] = offers
        compact = {**data, "evidence": anchor_packet(excerpts[:2]),
                   "previous_hypotheses": data["previous_hypotheses"][:1]}
    prompt = PROGRAM_SYNTHESIS if offers is not None else SYNTHESIS_PROMPT
    content = model.complete(DATA_BOUNDARY + " " + prompt, data, tokens, retry_data=compact)
    reviewed = excerpts[:2] if compact is not None and model.attempts[-1]["compact_request"] else excerpts
    trace = {"evidence": anchor_packet(reviewed), "experiment_options": offers} if offers is not None else None
    return HypothesisDraft(content, reviewed, trace)
