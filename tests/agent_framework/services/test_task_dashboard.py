"""HTTP boundary between a completed Web-UI task and its inline dashboard."""

from types import SimpleNamespace
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI


def test_renderer_pin_matches_perfviz_in_local_and_docker_installs():
    import tomllib

    root = Path(__file__).resolve().parents[3]
    backend = root / "agent-framework/backend"
    with (backend / "pyproject.toml").open("rb") as project:
        dependencies = tomllib.load(project)["project"]["dependencies"]
    pins = [dep for dep in dependencies if dep.startswith("prefab-ui==")]
    assert len(pins) == 1
    for directory in (
        backend, root / "docker/agent-backend",
        root / "mcp-perf-suite/perfviz-mcp", root / "docker/perfviz-mcp",
    ):
        manifest = directory / "requirements.txt"
        assert pins[0] in manifest.read_text(encoding="utf-8").splitlines(), manifest


@pytest.mark.asyncio
async def test_renderer_route_serves_bundled_assets(dashboard):
    dashboard.path = "/api/dashboards/renderer"
    response = await dashboard.get()
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert '<script type="module"' in response.text
    assert "<style" in response.text
    dashboard.gateway.assert_not_awaited()


@pytest.fixture
def dashboard(monkeypatch):
    monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: False)
    import agui_server as server
    from services import mcp_tool_registry as registry

    api = FastAPI()
    server._register_routes(api)
    task = SimpleNamespace(
        task_id=uuid4(), session_id=uuid4(), thread_id="chat", agent_name="execution-agent",
        status="completed", payload={"caller_surface": "web_ui"},
        result={"dashboard_refs": [{"kind": "performance", "test_run_id": "00123"}]},
    )
    state = SimpleNamespace(
        task=task, thread=SimpleNamespace(user_id="alice"), user="alice",
        session=SimpleNamespace(user_id="alice", source="web_ui"), config={}, enabled=True,
        path=f"/api/threads/chat/tasks/{task.task_id}/dashboards/0",
        view={"$prefab": {"version": "0.3"}, "view": {"type": "Div"}, "state": {"a": 1}},
    )
    state.gateway = AsyncMock(return_value=({}, SimpleNamespace(
        is_error=False, structured_content=state.view, content=["private text"],
    )))

    @api.middleware("http")
    async def identify(request, call_next):
        request.state.user_id = state.user
        return await call_next(request)

    monkeypatch.setattr(server.thread_store, "get_thread", AsyncMock(return_value=state.thread))
    monkeypatch.setattr(server.task_store, "get_task", AsyncMock(return_value=task))
    monkeypatch.setattr(server.session_store, "get_session", AsyncMock(return_value=state.session))
    monkeypatch.setattr(server.agents_config, "is_agent_enabled", lambda *_: state.enabled)
    monkeypatch.setattr("utils.config_loader.load_agent_config", lambda *_: state.config)
    monkeypatch.setattr("services.mcp_client.resolve_gateway_url", lambda: "http://gateway/mcp")
    monkeypatch.setattr(registry, "request_gateway_result", state.gateway)

    async def get(suffix=""):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api), base_url="http://test") as client:
            return await client.get(state.path + suffix)

    state.get = get
    return state


@pytest.mark.asyncio
async def test_dashboard_uses_recorded_run_and_task_identity(dashboard):
    response = await dashboard.get("?test_run_id=999&tool=other")
    assert response.status_code == 200
    assert "no-store" in response.headers["cache-control"]
    assert response.json() == {"kind": "performance", "test_run_id": "00123", "app": dashboard.view}
    dashboard.gateway.assert_awaited_once_with(
        "perfviz_show_test_run_dashboard", "http://gateway/mcp", {"test_run_id": "00123"},
        task_id=str(dashboard.task.task_id),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("target,field,value,status", [
    ("self", "user", None, 401),
    ("thread", "user_id", "bob", 403),
    ("session", "user_id", "bob", 403),
    ("session", "source", "a2a", 404),
    ("task", "thread_id", "other", 404),
    ("task", "agent_name", "analysis-agent", 404),
    ("task", "status", "running", 404),
    ("task", "payload", {"caller_surface": "a2a"}, 404),
    ("task", "result", None, 404),
    ("task", "result", {"dashboard_refs": [{"kind": "performance", "test_run_id": "../7"}]}, 404),
    ("task", "result", {"dashboard_refs": [{"kind": "other", "test_run_id": "7"}]}, 404),
    ("self", "config", {"mcp_tools": {"allowed_tools": []}}, 404),
    ("self", "enabled", False, 404),
])
async def test_dashboard_rejects_before_gateway(dashboard, target, field, value, status):
    setattr(dashboard if target == "self" else getattr(dashboard, target), field, value)
    assert (await dashboard.get()).status_code == status
    dashboard.gateway.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("index", ["-1", "1"])
async def test_dashboard_index_is_bounded(dashboard, index):
    dashboard.path = dashboard.path[:-1] + index
    assert (await dashboard.get()).status_code == 404
    dashboard.gateway.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("error,status", [(TimeoutError, 504), (RuntimeError, 502), (None, 502)])
async def test_dashboard_failure_keeps_gateway_details_private(dashboard, error, status):
    if error:
        dashboard.gateway.side_effect = error("private details")
    else:
        dashboard.view.pop("view")
    response = await dashboard.get()
    assert response.status_code == status
    assert "private" not in response.text
