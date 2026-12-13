"""Source-aware filters and ranking. Fail closed for protected material."""

import math
import time
from dataclasses import replace

from .stages import _content


def _keep(item, allowed):
    if not allowed and not item.removable:
        raise PermissionError("Policy rejected a required context item")
    return allowed


def _names(values):
    if not isinstance(values, (tuple, list, set, frozenset)) or not all(
        isinstance(value, str) and value.strip() for value in values
    ):
        raise ValueError("Expected a collection of nonempty names")
    return frozenset(values)


class PermissionFilter:
    """Documents need a matching tenant or explicit public flag. Roles use any-match."""

    name = "permissions@1"

    def __init__(self, tenant_id, roles=(), user_id=None):
        if not isinstance(tenant_id, str) or not tenant_id.strip():
            raise ValueError("Expected a tenant")
        self.tenant_id = tenant_id
        self.roles = _names(roles)
        self.user_id = user_id

    def validate_session(self, session):
        if self.tenant_id != session.store.tenant_id or (
            self.user_id is not None and self.user_id != session.store.user_id
        ):
            raise PermissionError("Context authorization scope mismatch")

    def _allowed(self, item):
        meta = item.metadata
        if "tenant_id" in meta:
            if meta["tenant_id"] != self.tenant_id:
                return False
        elif item.source in ("document", "retrieved", "artifact") and meta.get("public") is not True:
            return False
        if "user_id" in meta and (not self.user_id or meta["user_id"] != self.user_id):
            return False
        roles = _names(meta.get("roles", ()))
        return not roles or bool(self.roles & roles)

    def __call__(self, context, items):
        for item in items:
            if _keep(item, self._allowed(item)):
                yield item


def _number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("Expected a finite numeric metadata value")
    return value


class ExpiryFilter:
    name = "expiry@1"

    def __init__(self, clock=time.time):
        self.clock = clock

    def __call__(self, context, items):
        now = _number(self.clock())
        for item in items:
            valid = "expires_at" not in item.metadata or _number(item.metadata["expires_at"]) > now
            if _keep(item, valid):
                yield item


class SensitiveFilter:
    """Drop complete optional units containing configured literal markers."""

    name = "sensitive@1"

    def __init__(self, markers):
        self.markers = tuple(marker.casefold() for marker in _names(markers))
        if not self.markers:
            raise ValueError("Expected at least one sensitive marker")

    def _matches(self, text):
        lowered = text.casefold()
        return any(marker in lowered for marker in self.markers)

    def __call__(self, context, items):
        if self._matches(str((context.task, context.tools))):
            raise PermissionError("Sensitive marker in fixed input")
        for item in items:
            if _keep(item, not self._matches(item.key) and not self._matches(_content(item))):
                yield item


class MetadataRanker:
    """Give equal values the same priority boost while retaining stable input order."""

    def __init__(self, field="importance", boost=10):
        if field not in ("importance", "timestamp") or type(boost) is not int or boost < 1:
            raise ValueError("Expected importance or timestamp and a positive integer boost")
        self.name = f"{field}@1"
        self.field = field
        self.boost = boost

    def __call__(self, context, items):
        values = {item.key: _number(item.metadata[self.field]) for item in items
                  if item.removable and self.field in item.metadata}
        ranks = {value: rank for rank, value in enumerate(sorted(set(values.values())), 1)}
        for item in items:
            if item.key in values:
                item = replace(item, priority=item.priority + self.boost * ranks[values[item.key]])
            yield item
