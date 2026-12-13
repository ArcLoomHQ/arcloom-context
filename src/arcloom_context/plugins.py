"""Named factories are loaded only from the requested ArcLoom entry-point group."""

from __future__ import annotations

import json
from contextlib import ExitStack
from dataclasses import dataclass, field
from hashlib import sha256
from inspect import signature
from typing import Callable, Mapping

from arcloom.discovery import load_entry_point


CONTEXT_API = 1
_ARITY = {
    "provider": 1, "filter": 2, "retriever": 2, "ranker": 2, "compressor": 1,
    "counter": 1, "allocator": 2, "assembler": 2, "inspector": 1,
}
_METHODS = {"cache": {"measure": 2}, "offloader": {"reference": 1, "persist": 3, "read": 1}}
ROLES = tuple(_ARITY) + tuple(_METHODS)


@dataclass(frozen=True)
class ContextPlugin:
    role: str
    name: str
    version: str
    factory: Callable[..., object]
    api_version: int = CONTEXT_API


@dataclass(frozen=True)
class Use:
    name: str
    options: Mapping[str, object] = field(default_factory=dict)

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip() or not isinstance(self.options, Mapping):
            raise ValueError("Expected a plugin name and an options mapping")


def _validate(role, component):
    methods = _METHODS.get(role) or {None: _ARITY[role]}
    for method, arity in methods.items():
        func = component if method is None else getattr(component, method, None)
        try:
            signature(func).bind(*([None] * arity))
        except (ValueError, TypeError) as error:
            raise TypeError(f"Invalid context {role} signature for {method or '__call__'}") from error
    if role == "counter" and not isinstance(getattr(component, "name", None), str):
        raise TypeError("A counter needs a name")


class Bindings:
    def __init__(self):
        self.stack = ExitStack()
        self.names = []
        self.components = []
        self.identities = []

    def bind(self, role, spec):
        if spec is None:
            return None
        if isinstance(spec, str):
            spec = Use(spec)
        if isinstance(spec, dict):
            spec = Use(**spec)
        if isinstance(spec, Use):
            plugin = load_entry_point("arcloom.context." + role, spec.name)
            if not isinstance(plugin, ContextPlugin) or (plugin.role, plugin.name) != (role, spec.name):
                raise ValueError(f"Incorrect context {role} descriptor for {spec.name}")
            if type(plugin.api_version) is not int or plugin.api_version != CONTEXT_API:
                raise ValueError(f"Incompatible context API for {spec.name}")
            if not isinstance(plugin.version, str) or not plugin.version.strip():
                raise ValueError("Expected plugin version")
            config = json.dumps(dict(spec.options), sort_keys=True, allow_nan=False)
            identity = sha256(config.encode()).hexdigest()
            component = plugin.factory(**json.loads(config))
            close = getattr(component, "close", None)
            if close is not None:
                self.stack.callback(close)
            label = f"{plugin.name}@{plugin.version}"
        else:
            component = spec
            label = getattr(component, "name", getattr(component, "__name__", type(component).__name__))
            identity = "direct"
        _validate(role, component)
        self.names.append(f"{role}={label}")
        self.identities.append(identity)
        self.components.append(component)
        return component

    def many(self, role, specs):
        if isinstance(specs, (str, dict)):
            raise TypeError(f"Expected a sequence of {role} components")
        results = tuple(self.bind(role, spec) for spec in specs)
        if None in results:
            raise TypeError(f"Empty {role} component")
        return results
