"""Composable context preparation for ArcLoom."""

from .cache import LocalCache
from .plugins import CONTEXT_API, ROLES, ContextPlugin, Use
from .selection import DynamicAllocator, MessageAssembler, UsageInspector
from .contracts import (
    Budget, BudgetAllocator, ContextAssembler, ContextCache, ContextCompressor, ContextFilter,
    ContextInspector, ContextOffloader, ContextProvider, ContextRanker, ContextRetriever, Measurement,
)
from .counters import CachedCounter, TiktokenCounter, TokenCounter, Utf8Bytes
from .items import ContextItem
from .stages import CompactTurns, Deduplicate, RankByQuery, SessionRecall
from .pipeline import ContextPipeline, Excerpt, render_context

__all__ = [
    "CONTEXT_API", "ROLES", "ContextPlugin", "Use", "LocalCache", "DynamicAllocator",
    "MessageAssembler", "UsageInspector",
    "Budget", "BudgetAllocator", "ContextAssembler", "ContextCache", "ContextCompressor",
    "ContextFilter", "ContextInspector", "ContextOffloader", "ContextProvider", "ContextRanker",
    "ContextRetriever", "Measurement",
    "CompactTurns", "Deduplicate", "RankByQuery", "SessionRecall",
    "CachedCounter", "ContextItem", "ContextPipeline", "Excerpt", "TiktokenCounter",
    "TokenCounter", "Utf8Bytes", "render_context",
]
