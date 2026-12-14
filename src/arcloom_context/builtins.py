"""Installed descriptors. Import optional integrations only in their factories."""

from .cache import LocalCache, PrefixCache
from .compression import chat_summary
from .counters import TiktokenCounter, Utf8Bytes
from .pipeline import Excerpt
from .plugins import ContextPlugin
from .policies import ExpiryFilter, MetadataRanker, PermissionFilter, SensitiveFilter
from .selection import (
    PhaseRanker, PrefixAllocator, DynamicAllocator, FixedRatioAllocator, MessageAssembler, TemplateAssembler, UsageInspector,
)
from .sources import Documents, session_memory
from .stages import Deduplicate, RankByQuery


deduplicate = ContextPlugin("filter", "deduplicate", "1", Deduplicate)
query = ContextPlugin("ranker", "query", "1", RankByQuery)
excerpt = ContextPlugin("compressor", "excerpt", "1", Excerpt)
utf8 = ContextPlugin("counter", "utf8", "1", Utf8Bytes)
tiktoken = ContextPlugin("counter", "tiktoken", "1", TiktokenCounter)
dynamic = ContextPlugin("allocator", "dynamic", "1", DynamicAllocator)
messages = ContextPlugin("assembler", "messages", "1", MessageAssembler)
local = ContextPlugin("cache", "local", "1", LocalCache)
usage = ContextPlugin("inspector", "usage", "1", UsageInspector)

documents = ContextPlugin("provider", "documents", "1", Documents)
memory = ContextPlugin("provider", "memory", "1", session_memory)
permissions = ContextPlugin("filter", "permissions", "1", PermissionFilter)
expiry = ContextPlugin("filter", "expiry", "1", ExpiryFilter)
sensitive = ContextPlugin("filter", "sensitive", "1", SensitiveFilter)
metadata = ContextPlugin("ranker", "metadata", "1", MetadataRanker)
fixed = ContextPlugin("allocator", "fixed", "1", FixedRatioAllocator)
template = ContextPlugin("assembler", "template", "1", TemplateAssembler)


def _offloader(**options):
    from .offload import artifact_offloader

    return artifact_offloader(**options)


artifacts = ContextPlugin("offloader", "artifacts", "1", _offloader)
prefix = ContextPlugin("cache", "prefix", "1", PrefixCache)
model = ContextPlugin("compressor", "model", "1", chat_summary)

ranked_prefix = ContextPlugin("allocator", "ranked-prefix", "1", PrefixAllocator)
phase = ContextPlugin("ranker", "phase", "1", PhaseRanker)
