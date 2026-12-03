"""Compatibility imports for integrations written before v1.0."""

# Retain the original stdlib module aliases used by existing client instrumentation.
import time
import urllib.request

from .research_cloud import MAX_PROMPT_BYTES, TRANSIENT, CloudModel, ModelConfig
from .research_ports import ApiBudget, BudgetExhausted, ModelError, RetrievalBudget, SearchResult
from .research_query import HOME_CATEGORY, Query, paper_keys
from .research_retrieval import SEARCH_POLICY, PaperSearch, Variant, crossref_papers
from .research_transport import NoRedirect

__all__ = [
    "ApiBudget", "BudgetExhausted", "CloudModel", "HOME_CATEGORY", "MAX_PROMPT_BYTES",
    "ModelConfig", "ModelError", "NoRedirect", "PaperSearch", "Query", "RetrievalBudget",
    "SEARCH_POLICY", "SearchResult", "TRANSIENT", "Variant", "crossref_papers", "paper_keys",
]
