"""Structural contracts for context API 1. Implementations need no base class."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable, Mapping, Protocol, Tuple

from arcloom.contracts import Context

from .counters import TokenCounter
from .items import ContextItem


Items = Tuple[ContextItem, ...]


@dataclass(frozen=True)
class Budget:
    """Input ceiling after output reservation. Measure whole subsets by their keys."""

    available: int
    measure: Callable[[Iterable[str]], int]


@dataclass(frozen=True)
class Measurement:
    units: int
    hit: bool = False
    prefix_chars: int = 0


class ContextProvider(Protocol):
    def __call__(self, context: Context) -> Iterable[ContextItem]: ...


class ContextFilter(Protocol):
    def __call__(self, context: Context, items: Items) -> Iterable[ContextItem]: ...


class ContextRetriever(Protocol):
    def __call__(self, context: Context, items: Items) -> Iterable[ContextItem]: ...


class ContextRanker(Protocol):
    def __call__(self, context: Context, items: Items) -> Iterable[ContextItem]: ...


class ContextCompressor(Protocol):
    def __call__(self, payload: object) -> object: ...


class BudgetAllocator(Protocol):
    def __call__(self, items: Items, budget: Budget) -> Iterable[str]: ...


class ContextAssembler(Protocol):
    def __call__(self, base: Context, items: Items) -> Context: ...


class ContextCache(Protocol):
    def measure(self, request: str, counter: TokenCounter) -> Measurement: ...


class ContextOffloader(Protocol):
    def reference(self, result: object) -> Mapping[str, object]: ...

    def persist(self, result: object, reference: Mapping[str, object], run_id: str) -> None: ...

    def read(self, reference: Mapping[str, object]) -> object: ...


class ContextInspector(Protocol):
    def __call__(self, report: Mapping[str, object]) -> Mapping[str, int]: ...
