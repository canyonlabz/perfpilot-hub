"""Repair tool-call argument strings before an AG-UI history replay.

AG2 parses each prior assistant tool call with ``json.loads`` when it
builds the next model request. A string whose first JSON value is
complete and is followed by more text raises ``JSONDecodeError``
(``Extra data``) and the run ends before the model is called. One
observed shape is an empty object concatenated with the real argument
object, which a strict parser rejects at the third character.

Only strings that do not parse as one JSON object are rewritten. A
valid object is returned unchanged, including its original whitespace.
The raw argument text is never logged.
"""

from __future__ import annotations

import json
import logging
from typing import Any

_LOGGER_NAME = "services.replayed_tool_arguments"


def repair_tool_arguments(raw: str) -> tuple[str, str | None]:
    """Return ``(arguments, reason)``. ``reason`` is ``None`` when unchanged.

    ``reason`` is a short token: ``empty_object_prefix``,
    ``trailing_extra``, ``concatenated_values``, ``not_object``, or
    ``unparseable``.
    """
    if not isinstance(raw, str):
        return "{}", "unparseable"
    if not raw.strip():
        return raw, None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        parsed = None
    else:
        if isinstance(parsed, dict):
            return raw, None
        return "{}", "not_object"

    objects = _dict_values(raw)
    if not objects:
        return "{}", "unparseable"
    if objects[0] == {} and any(item for item in objects[1:]):
        chosen = next(item for item in reversed(objects) if item)
        return json.dumps(chosen), "empty_object_prefix"
    if len(objects) == 1:
        return json.dumps(objects[0]), "trailing_extra"
    return json.dumps(objects[0]), "concatenated_values"


def repair_replayed_tool_arguments(messages: list[Any]) -> int:
    """Repair assistant tool-call arguments in place. Return how many changed."""
    repaired = 0
    for message in messages:
        if getattr(message, "role", None) != "assistant":
            continue
        tool_calls = getattr(message, "tool_calls", None) or ()
        for call in tool_calls:
            function = getattr(call, "function", None)
            if function is None:
                continue
            current = getattr(function, "arguments", "")
            updated, reason = repair_tool_arguments(current)
            if reason is None:
                continue
            function.arguments = updated
            repaired += 1
            _log_repair(getattr(function, "name", "") or "", reason)
    return repaired


def _dict_values(text: str) -> list[dict]:
    """JSON objects found by scanning ``text`` from the left.

    Scanning stops at the first fragment that is not a JSON value.
    Non-object values are skipped so a leading ``[]`` or ``""`` does
    not hide a following object.
    """
    decoder = json.JSONDecoder()
    found: list[dict] = []
    index = 0
    length = len(text)
    while index < length:
        while index < length and text[index].isspace():
            index += 1
        if index >= length:
            break
        try:
            value, index = decoder.raw_decode(text, index)
        except json.JSONDecodeError:
            break
        if isinstance(value, dict):
            found.append(value)
    return found


def _log_repair(tool_name: str, reason: str) -> None:
    from utils.logging_config import log_event

    log_event(
        _LOGGER_NAME,
        logging.WARNING,
        "replayed_tool_arguments_repaired",
        {
            "tool.name": tool_name[:120],
            "tool.arguments_repair": reason,
        },
    )
