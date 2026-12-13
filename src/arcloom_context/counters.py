"""Counters consume the full serialized request. Cache keys never contain plaintext."""

from __future__ import annotations

from collections import OrderedDict
from hashlib import sha256
from threading import Lock
from typing import Protocol


class TokenCounter(Protocol):
    name: str

    def __call__(self, request: str) -> int:
        ...


class Utf8Bytes:
    name = "utf8-bytes@1"

    def __call__(self, request: str) -> int:
        return len(request.encode("utf-8"))


class TiktokenCounter:
    def __init__(self, encoding: str):
        import tiktoken

        self.encoding = tiktoken.get_encoding(encoding)
        self.name = f"tiktoken:{encoding}"

    def __call__(self, request: str) -> int:
        return len(self.encoding.encode_ordinary(request))


class CachedCounter:
    """Bounded, thread-safe cache of integer costs for one deterministic counter."""

    def __init__(self, counter: TokenCounter, capacity: int = 128):
        if type(capacity) is not int or capacity < 1:
            raise ValueError("Cache capacity must be positive")
        self.counter = counter
        self.name = counter.name
        self.capacity = capacity
        self._values = OrderedDict()
        self._lock = Lock()

    def __call__(self, request: str) -> int:
        key = sha256(request.encode("utf-8")).digest()
        with self._lock:
            if key in self._values:
                self._values.move_to_end(key)
                return self._values[key]
        value = self.counter(request)
        with self._lock:
            self._values[key] = value
            self._values.move_to_end(key)
            if len(self._values) > self.capacity:
                self._values.popitem(last=False)
        return value
