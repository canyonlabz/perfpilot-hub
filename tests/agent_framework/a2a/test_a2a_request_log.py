"""A2A inbound request logs: warning on rejects, debug on GetTask polls."""

from __future__ import annotations

import logging
from typing import Any

import pytest

from a2a_protocol.server.utils.request_log import (
    error_fields_from_jsonrpc,
    ids_from_jsonrpc_result,
    log_a2a_accept,
    log_a2a_reject,
    log_jsonrpc_envelope,
)
from a2a_protocol.shared.jsonrpc import a2a_error_data, jsonrpc_error, jsonrpc_success
from utils.logging_config import log_event, otel_span_id, otel_trace_id


def _attrs(record: logging.LogRecord) -> dict[str, Any]:
    raw = getattr(record, "attributes", None)
    return raw if isinstance(raw, dict) else {}


@pytest.fixture
def request_log_caplog(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    caplog.set_level(logging.DEBUG, logger="a2a.server.request")
    return caplog


def test_ingress_reject_is_warning(
    request_log_caplog: pytest.LogCaptureFixture,
) -> None:
    envelope = jsonrpc_error(
        "yaak-1",
        -32602,
        "Invalid parameters",
        a2a_error_data(
            "INVALID_PARAMS",
            metadata={
                "detail": "message.parts must be a non-empty array",
                "field": "message.parts",
            },
        ),
    )
    log_jsonrpc_envelope("SendMessage", "yaak-1", envelope)

    records = [r for r in request_log_caplog.records if r.name == "a2a.server.request"]
    assert len(records) == 1
    rec = records[0]
    attrs = _attrs(rec)
    assert rec.levelno == logging.WARNING
    assert rec.getMessage() == "a2a.request.reject"
    assert attrs["rpc_method"] == "SendMessage"
    assert attrs["rpc_id"] == "yaak-1"
    assert attrs["error_reason"] == "INVALID_PARAMS"
    assert attrs["error_field"] == "message.parts"
    assert "parts" in attrs["error_detail"]
    assert rec.trace_id == ""
    assert rec.span_id == ""


def test_get_task_poll_is_debug_not_info(
    request_log_caplog: pytest.LogCaptureFixture,
) -> None:
    envelope = jsonrpc_success(
        "yaak-2",
        {"id": "task-1", "contextId": "ctx-1", "status": {"state": "TASK_STATE_WORKING"}},
    )
    log_jsonrpc_envelope("GetTask", "yaak-2", envelope)

    records = [r for r in request_log_caplog.records if r.name == "a2a.server.request"]
    assert len(records) == 1
    attrs = _attrs(records[0])
    assert records[0].levelno == logging.DEBUG
    assert records[0].getMessage() == "a2a.request.poll"
    assert attrs["task_id"] == "task-1"
    assert attrs["context_id"] == "ctx-1"


def test_send_accept_is_info(
    request_log_caplog: pytest.LogCaptureFixture,
) -> None:
    envelope = jsonrpc_success(
        "yaak-3",
        {"task": {"id": "task-9", "contextId": "ctx-9"}},
    )
    log_jsonrpc_envelope("SendMessage", "yaak-3", envelope)

    records = [r for r in request_log_caplog.records if r.name == "a2a.server.request"]
    assert len(records) == 1
    attrs = _attrs(records[0])
    assert records[0].levelno == logging.INFO
    assert records[0].getMessage() == "a2a.request.accept"
    assert attrs["task_id"] == "task-9"
    assert attrs["context_id"] == "ctx-9"


def test_error_fields_from_jsonrpc_reads_metadata() -> None:
    envelope = jsonrpc_error(
        "r1",
        -32602,
        "Invalid parameters",
        a2a_error_data("INVALID_PARAMS", metadata={"field": "message.parts"}),
    )
    fields = error_fields_from_jsonrpc(envelope)
    assert fields["reason"] == "INVALID_PARAMS"
    assert fields["field"] == "message.parts"


def test_ids_from_wrapped_and_bare_task() -> None:
    wrapped = jsonrpc_success("r", {"task": {"id": "t1", "contextId": "c1"}})
    bare = jsonrpc_success("r", {"id": "t2", "contextId": "c2"})
    assert ids_from_jsonrpc_result(wrapped) == ("t1", "c1")
    assert ids_from_jsonrpc_result(bare) == ("t2", "c2")


def test_direct_reject_and_accept_helpers(
    request_log_caplog: pytest.LogCaptureFixture,
) -> None:
    log_a2a_reject(
        method="SendMessage",
        rpc_id="x",
        reason="INVALID_PARAMS",
        field="message.parts",
        detail="message.parts must be a non-empty array",
    )
    log_a2a_accept(method="GetAgentCard")
    messages = [r.getMessage() for r in request_log_caplog.records if r.name == "a2a.server.request"]
    assert "a2a.request.reject" in messages
    assert "a2a.request.accept" in messages


def test_log_event_nests_fields_and_binds_span_context(
    request_log_caplog: pytest.LogCaptureFixture,
) -> None:
    token_trace = otel_trace_id.set("a" * 32)
    token_span = otel_span_id.set("b" * 16)
    try:
        log_event(
            "a2a.server.request",
            logging.INFO,
            "probe",
            attributes={"rpc_method": "SendMessage"},
        )
    finally:
        otel_trace_id.reset(token_trace)
        otel_span_id.reset(token_span)

    rec = [r for r in request_log_caplog.records if r.getMessage() == "probe"][-1]
    assert _attrs(rec)["rpc_method"] == "SendMessage"
    assert rec.trace_id == "a" * 32
    assert rec.span_id == "b" * 16
