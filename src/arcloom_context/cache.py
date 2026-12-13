"""Bounded exact request counts. Never retain prompts or user identifiers."""

from collections import OrderedDict
from hashlib import sha256
from threading import Lock

from .contracts import Measurement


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
