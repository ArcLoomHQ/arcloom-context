"""Bounded exact request counts. Never retain prompts or user identifiers."""

from collections import OrderedDict
from hashlib import sha256
from threading import Lock

from .contracts import Measurement
from .counters import Utf8Bytes


class LocalCache:
    name = "local@1"

    def __init__(self, capacity=128):
        if type(capacity) is not int or capacity < 1:
            raise ValueError("Expected positive capacity")
        self.capacity = capacity
        self._values = OrderedDict()
        self._lock = Lock()

    def measure(self, request, counter):
        key = (counter.name, sha256(request.encode()).digest())
        with self._lock:
            if key in self._values:
                self._values.move_to_end(key)
                return Measurement(self._values[key], True)
        units = counter(request)
        with self._lock:
            self._values[key] = units
            self._values.move_to_end(key)
            if len(self._values) > self.capacity:
                self._values.popitem(last=False)
        return Measurement(units)

    def close(self):
        with self._lock:
            self._values.clear()


class PrefixCache(LocalCache):
    """Reuse counts for complete leading blocks of additive UTF-8 byte requests."""

    name = "prefix@1"

    def __init__(self, capacity=128, block_chars=256):
        super().__init__(capacity)
        if type(block_chars) is not int or block_chars < 1:
            raise ValueError("Expected positive block size")
        self.block_chars = block_chars

    def measure(self, request, counter):
        if type(counter) is not Utf8Bytes:
            return super().measure(request, counter)
        digest = sha256()
        units = shared = offset = 0
        for end in range(self.block_chars, len(request) + 1, self.block_chars):
            block = request[offset:end]
            digest.update(block.encode("utf-8"))
            key = ("prefix", digest.digest())
            with self._lock:
                cached = self._values.get(key)
                if cached is not None:
                    self._values.move_to_end(key)
                    units = cached
                    shared = end
                else:
                    units += counter(block)
                    self._values[key] = units
                    if len(self._values) > self.capacity:
                        self._values.popitem(last=False)
            offset = end
        return Measurement(units + counter(request[offset:]), shared > 0, shared)
