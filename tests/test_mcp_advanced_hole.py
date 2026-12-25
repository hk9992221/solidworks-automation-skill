"""Offline contracts for the native Advanced Hole MCP endpoint."""
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp-server"))
import policy
import server
from scripts.core.execution import normalize_tool_payload


TOOL = "solidworks_create_advanced_hole"
COUNTERBORE = {"kind": "counterbore", "size": "M6", "diameter_mm": 11, "depth_mm": 6}
THROUGH = {"kind": "straight", "size": "M6", "diameter_mm": 6.6, "end_condition": "through_all"}
ARGS = {"positions_mm": [[30, 18, 20]], "near_side": [COUNTERBORE, THROUGH]}


@pytest.mark.parametrize("query", ["创建高级孔特征", "多段孔", "ISO Advanced Hole", "AdvancedHole2", "AdvHoleWzd"])
def test_search_and_document_policy(query):
    assert server._gate.catalog().search(query)[0]["name"] == TOOL
    assert policy.classify(TOOL)[0] == policy.Effect.WRITE
    assert policy.needs_active_document_identity(TOOL)
    assert policy.supports_document_identity(TOOL)


@pytest.mark.parametrize("query,tool", [
    ("创建孔特征", "solidworks_create_hole_feature"),
    ("孔特征", "solidworks_create_hole_feature"),
    ("创建异形孔特征", "solidworks_create_hole_wizard"),
])
def test_advanced_hole_does_not_displace_other_hole_tools(query, tool):
    assert server._gate.catalog().search(query)[0]["name"] == tool


@pytest.mark.parametrize("change", [
    {"standard": "UNKNOWN"}, {"thread_representation": "sketch"}, {"positions_mm": []}, {"positions_mm": [[x * 20, 0, 0] for x in range(101)]},
    {"positions_mm": [[0, 0]]}, {"positions_mm": [[0, 0, float("nan")]]}, {"positions_mm": [[True, 0, 0]]},
    {"positions_mm": [[0, 0, 0], [30, 0, 2]]}, {"positions_mm": [[0, 0, 0], [5, 0, 0]]},
    {"near_normal": [0, 0, 0]}, {"thickness_mm": 6}, {"near_side": []}, {"near_side": [THROUGH]},
    {"near_side": [COUNTERBORE] * 17}, {"far_side": [COUNTERBORE] * 17},
    {"far_side": [COUNTERBORE], "thickness_mm": 20}, {"rename_features": True},
])
def test_rejects_bad_stacks_before_com(change):
    with pytest.raises(ValidationError):
        server.SolidWorksAdvancedHoleInput(**{**ARGS, **change})


@pytest.mark.parametrize("change", [
    {"kind": "cut"}, {"size": " "}, {"diameter_mm": 0}, {"diameter_mm": True},
    {"diameter_mm": float("inf")}, {"end_condition": "unknown"}, {"depth_mm": None},
    {"angle_deg": 90}, {"kind": "countersink", "angle_deg": 180}, {"unexpected": 1},
])
def test_rejects_invalid_elements(change):
    with pytest.raises(ValidationError):
        server.SolidWorksAdvancedHoleInput(**{**ARGS, "near_side": [{**COUNTERBORE, **change}, THROUGH]})


@pytest.fixture
def cad(monkeypatch):
    monkeypatch.setattr("scripts.sw_sketch_quality.audit_model", lambda model, **kwargs: {"status": "pass"})
    sw, model = object(), object()
    check, create = Mock(return_value=None), Mock()
    monkeypatch.setattr(server, "_run_locked", lambda op, fmt: normalize_tool_payload(op()))
    monkeypatch.setattr(server, "_active_part_required", lambda: (sw, model))
    monkeypatch.setattr(server, "_model_summary", lambda _: {"title": "plate"})
    monkeypatch.setattr(server, "_host_version_blocked", check)
    monkeypatch.setitem(sys.modules, "scripts.sw_advanced_hole", SimpleNamespace(create_advanced_hole=create))
    return sw, model, check, create


def test_unverified_host_cannot_write(cad):
    sw, _, check, create = cad
    check.return_value = {"status": "blocked", "error_code": "SW_HOST_VERSION_UNVERIFIED"}
    result = server.solidworks_create_advanced_hole(server.SolidWorksAdvancedHoleInput(**ARGS))
    check.assert_called_once_with(sw, "native_advanced_hole")
    create.assert_not_called()
    assert result["status"] == "blocked" and result["capability_level"] == "pilot"


@pytest.mark.parametrize("status,created", [
    ("blocked", False), ("review_required", None), ("review_required", True), ("ok", True),
])
def test_passes_native_arguments_once_and_preserves_outcome(cad, status, created):
    sw, model, check, create = cad
    create.return_value = {"status": status, "feature_created": created}
    params = server.SolidWorksAdvancedHoleInput(**ARGS)
    result = server.solidworks_create_advanced_hole(params)
    check.assert_called_once_with(sw, "native_advanced_hole")
    create.assert_called_once_with(model, **params.model_dump(exclude={"response_format"}))
    args = create.call_args.kwargs
    assert args["positions_mm"] == [(30, 18, 20)] and args["near_normal"] == (0, 0, 1)
    assert args["standard"] == "ISO" and args["far_side"] == [] and args["thickness_mm"] is None
    assert args["near_side"][0]["end_condition"] == "blind"
    assert result["status"] == status and result["document"]["title"] == "plate"
    assert result["capability_level"] == "pilot" and result["capability_id"] == "native_advanced_hole"
    if status != "ok":
        assert result["retryable"] is False and result["manual_review_required"]
        assert result.get("feature_created", result.get("creation_confirmed")) is created


def test_two_sided_stack_keeps_order_and_model_coordinates(cad):
    _, model, _, create = cad
    create.return_value = {"status": "ok", "feature_created": True}
    params = server.SolidWorksAdvancedHoleInput(
        positions_mm=[[5, 30, 18], [5, 50, 18]], near_normal=[-1, 0, 0], thickness_mm=20,
        near_side=[COUNTERBORE, {**THROUGH, "end_condition": "up_to_next"}],
        far_side=[{"kind": "countersink", "size": "M6", "diameter_mm": 12, "depth_mm": 2.7, "angle_deg": 90}],
    )
    server.solidworks_create_advanced_hole(params)
    create.assert_called_once_with(model, **params.model_dump(exclude={"response_format"}))
