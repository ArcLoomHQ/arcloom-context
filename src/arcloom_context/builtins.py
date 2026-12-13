"""Installed descriptors. Import optional integrations only in their factories."""

from .cache import LocalCache
from .counters import TiktokenCounter, Utf8Bytes
from .pipeline import Excerpt
from .plugins import ContextPlugin
from .selection import DynamicAllocator, MessageAssembler, UsageInspector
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
