"""Turn a request into ordered, independently selectable units and assemble its model view."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Iterable, Mapping

from arcloom.contracts import Context, Feedback, Observation


@dataclass(frozen=True)
class ContextItem:
    """An atomic contribution. Provider items use a unique key in references."""

    key: str
    content: object
    source: str = "reference"
    priority: int = 50
    removable: bool = True
    compressible: bool = False
    metadata: Mapping[str, object] = field(default_factory=dict)

    def __post_init__(self):
        if not isinstance(self.key, str) or not self.key or not isinstance(self.source, str) or not self.source:
            raise ValueError("Context items need a key and a source")
        if not isinstance(self.metadata, Mapping):
            raise TypeError("Item metadata must be a mapping")
        if type(self.priority) is not int:
            raise TypeError("Context priority must be an integer")


def collect(context: Context) -> list[ContextItem]:
    items = []
    messages = context.messages
    index = 0
    while index < len(messages):
        end = index + 1
        if messages[index].role == "user" and end < len(messages) and messages[end].role == "assistant":
            end += 1
        items.append(ContextItem(f"turn:{index}", messages[index:end], "turn", 40))
        index = end

    for key, value in context.references.items():
        if key == "session" and isinstance(value, dict) and value:
            for part, content in value.items():
                items.append(ContextItem(f"session:{part}", content, "session", 70,
                                         removable=part != "continuation"))
        else:
            items.append(ContextItem(f"ref:{key}", value))

    latest_tool = latest_feedback = None
    for index, entry in enumerate(context.history):
        if isinstance(entry, Observation):
            latest_tool = index
        if isinstance(entry, Feedback):
            latest_feedback = index
    for index, entry in enumerate(context.history):
        if isinstance(entry, Feedback):
            items.append(ContextItem(f"history:{index}", entry, "feedback", 85, index != latest_feedback))
        else:
            skill = entry.tool.startswith("load_skill__")
            items.append(ContextItem(
                f"history:{index}", entry, "skill" if skill else "tool", 80 if skill else 60,
                removable=index != latest_tool, compressible=entry.result is not None and not skill and entry.tool != "read_context_page",
            ))
    return items


def assemble(original: Context, items: Iterable[ContextItem]) -> Context:
    messages = []
    history = []
    references = {}
    session = {}
    for item in items:
        if item.source == "turn":
            messages.extend(item.content)
        elif item.source in ("feedback", "skill", "tool"):
            history.append(item.content)
        elif item.source == "session":
            session[item.key.split(":", 1)[1]] = item.content
        else:
            key = item.key[4:] if item.key.startswith("ref:") else item.key
            if key in references:
                raise ValueError("Duplicate reference key")
            references[key] = item.content
    if session:
        if "session" in references:
            raise ValueError("Duplicate session reference")
        references["session"] = session
    return replace(original, messages=tuple(messages), history=tuple(history), references=references)
