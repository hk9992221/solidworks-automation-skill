"""The script is an MCP client. Every write must pass through the existing gate."""
from contextlib import asynccontextmanager
import json
from types import SimpleNamespace as Obj

import pytest

from scripts import sw_mcp_job as job


STEP = {"name": "solidworks_create_basic_part", "params": {"width_mm": 40}}
PLATE = {"name": "solidworks_create_plate", "params": {"width_mm": 40}}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("SW_MCP_DISCOVERY", "search")
    monkeypatch.setenv("SW_MCP_APPROVAL", "server")
    state = Obj(calls=[], servers=[], replies=[], initialized=0)

    @asynccontextmanager
    async def stdio(server):
        state.servers.append(server)
        yield None, None

    async def initialize():
        state.initialized += 1

    async def call(name, arguments):
        state.calls.append((name, arguments))
        result = state.replies.pop(0)
        if isinstance(result, Exception):
            raise result
        if isinstance(result, dict):
            result = Obj(isError=False, content=[], structuredContent=result)
        return result

    @asynccontextmanager
    async def session(*args):
        yield Obj(initialize=initialize, call_tool=call)

    monkeypatch.setattr(job, "stdio_client", stdio)
    monkeypatch.setattr(job, "ClientSession", session)
    return state


def test_one_session_preserves_policy_and_target(client):
    target = {"process_id": 42, "path": "D:/jobs/plate.SLDPRT"}
    edit = {"name": "solidworks_create_hole_feature", "params": {}, "document_target": target}
    audit = {"status": "pass", "sketch_count": 3, "fully_defined_count": 3, "feature_issues": []}
    client.replies = [{"result": json.dumps({"status": "ok", "output_path": target["path"], "model_audit": audit})},
                      Obj(isError=False, content=[Obj(type="text", text='{"status":"ok"}')], structuredContent=None)]
    results = job.run_job([STEP, edit])
    assert len(client.servers) == client.initialized == 1
    assert client.servers[0].env["SW_MCP_APPROVAL"] == "server"
    assert client.calls == [
        ("sw_call_tool", {"name": STEP["name"], "arguments": {"params": STEP["params"]}}),
        ("sw_call_tool", {"name": edit["name"], "arguments": {"params": {}}, "document_target": target}),
    ]
    assert results[0]["model_audit"] == {"status": "pass", "sketch_count": 3, "fully_defined_count": 3}
    assert results[1] == {"name": edit["name"], "status": "ok"}


def test_plate_preserves_depth_assumption_and_thread_details(client):
    tap = {"size": "M4", "standard": "ISO", "thread_representation": "cosmetic",
           "thread_depth_mm": 3, "depth_mm": 3.7, "thread_count": 1}
    client.replies = [{"status": "ok", "saved": True, "closed": True, "assumptions": ["one pitch"],
                       "tap": {**tap, "positions_mm": [[20, 20, 5]]}}]
    client.replies[0].update(output_path="plate.SLDPRT", geometry={"through_hole_count": 4},
                             model_audit={"status": "pass"})
    item, = job.run_job([PLATE])
    assert item["assumptions"] == ["one pitch"] and item["tap"] == tap


@pytest.mark.parametrize("failure", [
    {"status": "blocked"}, {"status": "review_required"}, {"status": "ok", "manual_review_required": True},
    {"status": "ok", "model_audit": {"status": "review_required"}}, {"status": "ok", "saved": False},
    {"status": "ok", "approval_required": True}, {"unknown": True}, ConnectionError("disconnected"),
    Obj(isError=False, content=[Obj(type="text", text="malformed")], structuredContent=None),
    Obj(isError=True, content=[Obj(type="text", text="需要人工批准")]),
])
def test_stop_at_first_problem_without_replay(client, failure):
    client.replies = [{"status": "ok"}, failure, {"status": "ok"}]
    with pytest.raises(job.JobError) as exc:
        job.run_job([STEP] * 3)
    assert exc.value.step == 2 and len(exc.value.completed) == 1
    assert len(client.calls) == 2 and len(client.servers) == 1


@pytest.mark.parametrize("extra", [{"approved": True}, {"params": {"width_mm": float("nan")}},
                                    {"params": {"response_format": "markdown"}}, {"document_target": {}}])
def test_reject_invalid_step_before_writes(client, extra):
    with pytest.raises(ValueError):
        job.run_job([STEP, {**STEP, **extra}])
    assert client.servers == []


@pytest.mark.parametrize("key,value", [("SW_MCP_DISCOVERY", "full"), ("SW_MCP_APPROVAL", "client")])
def test_never_switch_approval_or_discovery(client, monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    with pytest.raises(RuntimeError, match="已配置"):
        job.run_job([STEP])
    assert client.servers == []


def test_real_stdio_with_read_only_tool(tmp_path, monkeypatch):
    monkeypatch.setenv("SW_MCP_DISCOVERY", "search")
    monkeypatch.setenv("SW_MCP_APPROVAL", "server")
    monkeypatch.setenv("SW_AUTO_INSTALL_DEPENDENCIES", "off")
    path = tmp_path / "spec.json"
    path.write_text(json.dumps({"schema_version": "1.0", "units": "mm", "part_name": "plate",
                                "base": {"type": "rect_plate", "width": 40, "height": 40, "thickness": 5}}))
    step = {"name": "design_spec_validate", "params": {"spec_path": str(path)}}
    assert job.run_job([step, step]) == [{"name": "design_spec_validate", "status": "ok"}] * 2


def test_real_stdio_stops_on_approval_before_dispatch(tmp_path, monkeypatch):
    monkeypatch.setenv("SW_MCP_DISCOVERY", "search")
    monkeypatch.setenv("SW_MCP_APPROVAL", "server")
    monkeypatch.setenv("SW_MCP_APPROVAL_DIR", str(tmp_path / "approvals"))
    monkeypatch.setenv("SW_AUTO_INSTALL_DEPENDENCIES", "off")
    # No output path or complete parameters. No part can be created even if the gate regresses.
    with pytest.raises(job.JobError, match="需要人工批准") as exc:
        job.run_job([PLATE, PLATE])
    assert exc.value.step == 1 and not exc.value.completed


def test_partial_plate_response_is_not_completion(client):
    client.replies = [{"status": "ok", "saved": True, "closed": False}]
    with pytest.raises(job.JobError, match="终检"):
        job.run_job([PLATE, STEP])
    assert len(client.calls) == 1
