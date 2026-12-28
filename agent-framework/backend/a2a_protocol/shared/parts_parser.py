"""Parse upstream A2A request bodies into orchestrator-ready prompts.

This module handles the ``parts[]`` array, ``metadata`` block, and message
precedence resolution for incoming A2A requests.  It converts enriched
upstream payloads into a single coherent prompt string that the orchestrator
LLM can reason over, while preserving structured context for downstream use.

Supported media types are defined in ``a2a_protocol.shared.media_types`` (the MIME type
registry).  This module imports from that registry and uses it for media type
resolution and validation.

A2A ingress stores the first text Part as ``message`` and the full
``parts[]`` array on the normalized payload. This parser reads that
shape. ``test_run_id`` and workflow fields come from ``metadata`` and
``parts[].metadata`` (not from a ``data`` part body).

Security notes:

    - This module NEVER reads .env files or credential stores.
    - URL fields in Parts (e.g. ADO work item URLs) are passed through
      as-is; the orchestrator LLM decides whether to surface them.
    - No file-system writes occur here.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Optional

log = logging.getLogger(__name__)

# ── Media type constants (sourced from the MIME type registry) ──────────────

from .media_types import (  # noqa: E402
    MEDIA_ADO_FEATURE,
    MEDIA_ADO_PBI,
    MEDIA_ADO_TESTCASE,
    MEDIA_JSON,
    MEDIA_TEXT_MARKDOWN,
    MEDIA_TEXT_PLAIN,
    SUPPORTED_MEDIA_TYPES,
)


# ── Result dataclass ───────────────────────────────────────────────────────

@dataclass
class ParsedRequest:
    """Result of parsing an upstream A2A request body.

    Attributes:
        prompt:            Composed prompt string for the orchestrator LLM.
                           Includes all Parts content formatted for readability.
        parts_summary:     List of dicts summarising each parsed Part
                           (mediaType, has_text, has_data, has_url).
        metadata:          Merged request ``metadata`` plus any
                           ``parts[].metadata`` keys not already set
                           (environment, source_type, task, etc.).
        test_run_id:       Resolved from ``body.test_run_id``, then
                           ``metadata.test_run_id``, then
                           ``parts[].metadata.test_run_id``.
        has_parts:         True when the request contained a non-empty
                           ``parts[]`` array.
        task_classifier:   Short task-type tag extracted from
                           ``parts[0].metadata.task``. ``None`` when
                           the field is missing, empty, or not a string.
                           Clients that do not set this metadata key see
                           no behavior change — the field simply stays
                           ``None`` and the composed prompt is unaffected.
    """

    prompt: str = ""
    parts_summary: list[dict] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)
    test_run_id: Optional[str] = None
    has_parts: bool = False
    task_classifier: Optional[str] = None


# ── Public API ─────────────────────────────────────────────────────────────

def parse_request_body(body: dict) -> ParsedRequest:
    """Parse an upstream A2A request body per the upstream data contract.

    Reads the normalized A2A payload (``parts[]`` + merged ``metadata``).
    Flat top-level ``text`` / ``prompt`` envelopes are rejected at
    ingress; this helper still accepts a dict so executor-side callers
    can parse an already-normalized body.

    Args:
        body: The raw JSON-decoded request body dict.

    Returns:
        A ``ParsedRequest`` with the composed prompt, parts summary,
        extracted metadata, and resolved test_run_id.
    """
    if not isinstance(body, dict):
        return ParsedRequest()

    result = ParsedRequest()

    raw_meta = body.get("metadata")
    if isinstance(raw_meta, dict):
        result.metadata = {
            k: v for k, v in raw_meta.items()
            if isinstance(k, str) and v is not None
        }

    raw_parts = body.get("parts")
    if isinstance(raw_parts, list):
        for part in raw_parts:
            if not isinstance(part, dict):
                continue
            part_meta = part.get("metadata")
            if not isinstance(part_meta, dict):
                continue
            for key, value in part_meta.items():
                if not isinstance(key, str) or value is None:
                    continue
                if key not in result.metadata:
                    result.metadata[key] = value

    result.test_run_id = _resolve_test_run_id(body, result.metadata, raw_parts)

    if not isinstance(raw_parts, list) or not raw_parts:
        return result

    result.has_parts = True
    prompt_sections: list[str] = []

    # Extract parts[0].metadata.task when the client sets it. The field is
    # a short task-type tag used by the resolver / orchestrator for
    # classification. Prompt composition is unaffected regardless of
    # whether this field is present.
    first_part = raw_parts[0] if raw_parts else None
    if isinstance(first_part, dict):
        meta0 = first_part.get("metadata")
        if isinstance(meta0, dict):
            task_val = meta0.get("task")
            if isinstance(task_val, str) and task_val.strip():
                result.task_classifier = task_val.strip()

    for idx, part in enumerate(raw_parts):
        if not isinstance(part, dict):
            log.warning("parts[%d]: expected dict, got %s; skipping", idx, type(part).__name__)
            continue

        media_type = _resolve_media_type(part)
        summary: dict[str, Any] = {"index": idx, "mediaType": media_type}

        # ── Text Part ──
        if isinstance(part.get("text"), str):
            text_content = part["text"]
            summary["has_text"] = True
            section = _format_text_part(text_content, media_type, idx)
            if section:
                prompt_sections.append(section)

        # ── Data Part ──
        elif isinstance(part.get("data"), dict):
            data_content = part["data"]
            summary["has_data"] = True
            section = _format_data_part(data_content, media_type, idx)
            if section:
                prompt_sections.append(section)

        # ── URL Part ──
        elif isinstance(part.get("url"), str):
            summary["has_url"] = True
            prompt_sections.append(
                f"[Part {idx + 1} — URL reference]\nURL: {part['url']}"
            )

        else:
            summary["empty"] = True
            log.debug("parts[%d]: no text, data, or url field found", idx)

        result.parts_summary.append(summary)

    # ── Compose the final prompt ──
    if prompt_sections:
        result.prompt = "\n\n---\n\n".join(prompt_sections)

    return result


def resolve_user_message(body: dict) -> Optional[str]:
    """Resolve the user's primary message per precedence rules.

    Resolution order:
        ``message`` > ``text`` > ``prompt`` > first text Part in ``parts[]``

    Args:
        body: The raw JSON-decoded request body dict.

    Returns:
        The resolved user message string, or ``None`` if no message
        could be extracted.
    """
    if not isinstance(body, dict):
        return None

    for key in ("message", "text", "prompt"):
        value = body.get(key)
        if isinstance(value, str) and value.strip():
            return value

    # Fall back to first text Part in parts[]
    raw_parts = body.get("parts")
    if isinstance(raw_parts, list):
        for part in raw_parts:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                text = part["text"].strip()
                if text:
                    return text

    return None


# ── Internal helpers ───────────────────────────────────────────────────────

def _resolve_test_run_id(
    body: dict,
    metadata: dict,
    raw_parts: Any,
) -> Optional[str]:
    """Resolve ``test_run_id`` from metadata sources, never from ``data``."""
    top = body.get("test_run_id")
    if isinstance(top, str) and top.strip():
        return top.strip()
    meta = metadata.get("test_run_id")
    if isinstance(meta, str) and meta.strip():
        return meta.strip()
    if isinstance(raw_parts, list):
        for part in raw_parts:
            if not isinstance(part, dict):
                continue
            part_meta = part.get("metadata")
            if not isinstance(part_meta, dict):
                continue
            value = part_meta.get("test_run_id")
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def _resolve_media_type(part: dict) -> str:
    """Determine the effective mediaType for a Part.

    If an explicit ``mediaType`` is provided, it is returned as-is (even if
    unrecognized) for forward compatibility.  A warning is logged when the
    value is not in ``SUPPORTED_MEDIA_TYPES``.

    Defaults when ``mediaType`` is absent:
        - ``text/plain`` for Parts with ``text``
        - ``application/json`` for Parts with ``data``
        - ``text/plain`` for Parts with ``url``
    """
    explicit = part.get("mediaType")
    if isinstance(explicit, str) and explicit.strip():
        resolved = explicit.strip()
        if resolved not in SUPPORTED_MEDIA_TYPES:
            log.warning(
                "Unrecognized mediaType '%s'; passing through for "
                "forward compatibility",
                resolved,
            )
        return resolved

    if "text" in part:
        return MEDIA_TEXT_PLAIN
    if "data" in part:
        return MEDIA_JSON
    return MEDIA_TEXT_PLAIN


def _format_text_part(text: str, media_type: str, idx: int) -> str:
    """Format a text Part into a prompt section."""
    if not text.strip():
        return ""

    if media_type == MEDIA_TEXT_MARKDOWN:
        part_meta = ""
        return f"[Part {idx + 1} — Markdown content]\n{text}"
    return f"[Part {idx + 1} — Text]\n{text}"


def _format_data_part(data: dict, media_type: str, idx: int) -> str:
    """Format a data Part into a prompt section based on its mediaType."""

    if media_type == MEDIA_ADO_PBI:
        return _format_ado_pbi(data, idx)

    if media_type == MEDIA_ADO_FEATURE:
        return _format_ado_feature(data, idx)

    if media_type == MEDIA_ADO_TESTCASE:
        return _format_ado_testcase(data, idx)

    # Generic JSON
    return f"[Part {idx + 1} — Structured data ({media_type})]\n{json.dumps(data, indent=2)}"


def _format_ado_work_item_fields(data: dict) -> list[str]:
    """Extract common ADO work item fields into formatted lines.

    Shared by the PBI and Feature formatters since both work item types
    carry the same field set.
    """
    lines: list[str] = []

    wi_id = data.get("id")
    wi_type = data.get("type")
    title = data.get("title")

    if wi_id is not None:
        lines.append(f"  ID: {wi_id}")
    if wi_type:
        lines.append(f"  Type: {wi_type}")
    if title:
        lines.append(f"  Title: {title}")

    url = data.get("url")
    if isinstance(url, str) and url.strip():
        lines.append(f"  URL: {url}")

    state = data.get("state")
    if state:
        lines.append(f"  State: {state}")

    area = data.get("area_path")
    if area:
        lines.append(f"  Area Path: {area}")

    parent = data.get("parent_feature_id")
    if parent is not None:
        lines.append(f"  Parent Feature ID: {parent}")

    tags = data.get("tags")
    if isinstance(tags, list) and tags:
        lines.append(f"  Tags: {', '.join(str(t) for t in tags)}")

    desc = data.get("description")
    if isinstance(desc, str) and desc.strip():
        lines.append(f"  Description: {desc}")

    ac = data.get("acceptance_criteria")
    if isinstance(ac, list) and ac:
        lines.append("  Acceptance Criteria:")
        for criterion in ac:
            lines.append(f"    - {criterion}")

    return lines


def _format_ado_pbi(data: dict, idx: int) -> str:
    """Format an ADO Product Backlog Item Part into a readable prompt section."""
    lines = [f"[Part {idx + 1} — ADO Product Backlog Item]"]
    lines.extend(_format_ado_work_item_fields(data))
    return "\n".join(lines)


def _format_ado_feature(data: dict, idx: int) -> str:
    """Format an ADO Feature work item Part into a readable prompt section."""
    lines = [f"[Part {idx + 1} — ADO Feature]"]
    lines.extend(_format_ado_work_item_fields(data))
    return "\n".join(lines)


def _format_ado_testcase(data: dict, idx: int) -> str:
    """Format an ADO Test Case Part into a readable prompt section."""
    lines = [f"[Part {idx + 1} — ADO Test Case (structured)]"]

    cases = data.get("test_cases")
    if not isinstance(cases, list):
        lines.append(f"  {json.dumps(data, indent=2)}")
        return "\n".join(lines)

    lines.append(f"  Total test cases: {len(cases)}")

    source = data.get("source")
    if source:
        lines.append(f"  Source: {source}")

    approval = data.get("approval_status")
    if approval:
        lines.append(f"  Approval status: {approval}")

    for i, tc in enumerate(cases):
        if not isinstance(tc, dict):
            continue
        name = tc.get("name", f"Test Case {i + 1}")
        priority = tc.get("priority", "")
        lines.append(f"\n  [{i + 1}] {name}")
        if priority:
            lines.append(f"      Priority: {priority}")
        objective = tc.get("objective")
        if isinstance(objective, str) and objective.strip():
            lines.append(f"      Objective: {objective}")
        steps = tc.get("steps")
        if isinstance(steps, list):
            lines.append(f"      Steps: {len(steps)}")

    return "\n".join(lines)
