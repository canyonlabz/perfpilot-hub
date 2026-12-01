"""Replay of a prior tool call must not kill the next orchestrator turn.

AG2 parses assistant tool-call arguments with ``json.loads`` when it
rebuilds the next model request. A string that is one complete JSON
value plus extra text raises ``Extra data`` and the run ends before
the model is called. The repair keeps a valid object as written and
rewrites only the strings that do not parse as one object.
"""

from __future__ import annotations

import json
from unittest.mock import patch

from ag_ui.core import AssistantMessage, FunctionCall, ToolCall, UserMessage

from services.helpers.replayed_tool_arguments import (
    repair_replayed_tool_arguments,
    repair_tool_arguments,
)


def test_valid_object_is_unchanged() -> None:
    raw = '{ "workspace_id": "2069166" }'
    updated, reason = repair_tool_arguments(raw)
    assert updated == raw
    assert reason is None


def test_empty_string_is_unchanged() -> None:
    updated, reason = repair_tool_arguments("")
    assert updated == ""
    assert reason is None


def test_empty_object_prefix_keeps_the_following_object() -> None:
    updated, reason = repair_tool_arguments(
        '{}{"agent_name":"execution-agent","task":"list workspaces"}'
    )
    assert reason == "empty_object_prefix"
    assert json.loads(updated) == {
        "agent_name": "execution-agent",
        "task": "list workspaces",
    }


def test_concatenated_objects_keep_the_first() -> None:
    updated, reason = repair_tool_arguments('{"a":1}{"b":2}')
    assert reason == "concatenated_values"
    assert json.loads(updated) == {"a": 1}


def test_trailing_junk_after_one_object_is_dropped() -> None:
    updated, reason = repair_tool_arguments('{"a":1} trailing')
    assert reason == "trailing_extra"
    assert json.loads(updated) == {"a": 1}


def test_non_object_json_becomes_an_empty_object() -> None:
    updated, reason = repair_tool_arguments("[1, 2]")
    assert reason == "not_object"
    assert updated == "{}"


def test_unparseable_text_becomes_an_empty_object() -> None:
    updated, reason = repair_tool_arguments("not-json")
    assert reason == "unparseable"
    assert updated == "{}"


def test_message_repair_updates_only_the_bad_call() -> None:
    bad = ToolCall(
        id="call-bad",
        function=FunctionCall(
            name="delegate_to_specialist",
            arguments='{}{"agent_name":"execution-agent"}',
        ),
    )
    good = ToolCall(
        id="call-good",
        function=FunctionCall(
            name="check_task_status",
            arguments='{"task_id":"ec713b1b-d4c6-4338-ab60-879edfa5324c"}',
        ),
    )
    assistant = AssistantMessage(
        id="assistant-1",
        content="Starting the check.",
        tool_calls=[bad, good],
    )
    user = UserMessage(id="user-1", role="user", content="pull the results")
    sentinel = "not-a-real-token"

    with patch("utils.logging_config.log_event") as log_event:
        changed = repair_replayed_tool_arguments(
            [
                assistant,
                user,
                AssistantMessage(
                    id="assistant-2",
                    tool_calls=[
                        ToolCall(
                            id="call-secret",
                            function=FunctionCall(
                                name="delegate_to_specialist",
                                arguments='{}{"note":"%s"}' % sentinel,
                            ),
                        )
                    ],
                ),
            ]
        )

    assert changed == 2
    assert json.loads(bad.function.arguments) == {"agent_name": "execution-agent"}
    assert good.function.arguments.startswith('{"task_id":')
    assert user.content == "pull the results"
    assert log_event.call_count == 2
    for call in log_event.call_args_list:
        body = call.args[2]
        attributes = call.args[3]
        rendered = json.dumps({"body": body, "attributes": attributes})
        assert sentinel not in rendered
        assert "replayed_tool_arguments_repaired" == body
        assert attributes["tool.arguments_repair"] == "empty_object_prefix"
