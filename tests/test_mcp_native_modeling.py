"""MCP contracts for native names, solver failures, grid patterns and the ISO wizard."""
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace as Obj

import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp-server"))
import policy
import server
from scripts.core.execution import normalize_tool_payload


@pytest.fixture
def cad(monkeypatch):
    monkeypatch.setattr("scripts.sw_sketch_quality.audit_model", lambda model, **kwargs: {"status": "pass"})
    model = Obj(ForceRebuild3=lambda _: True, ClearSelection2=lambda _: None)
    calls = []

    def cut(*args, **kwargs):
        calls.append((args, kwargs))
        return Obj(Name="切除-拉伸4")

    for key, value in {
        "_active_part_required": lambda: (None, model),
        "_run_locked": lambda op, fmt: normalize_tool_payload(op()),
        "_model_summary": lambda _: {"title": "test"},
        "_host_version_blocked": lambda *_: None,
        "get_com_member": lambda obj, key, *args: getattr(obj, key)(*args) if args else getattr(obj, key),
        "mm": lambda x: x / 1000,
        "sketch": lambda *_: nullcontext("草图3"),
        "sketch_circle": lambda *_: object(),
        "verify_circle_profile": lambda *a: None,
        "sketch_slot": lambda *_: object(),
        "fully_define_sketch": lambda _: {"status": "pass"},
        "list_feature_dimensions": lambda *_: [],
        "extrude_cut": cut, "linear_pattern": cut,
    }.items():
        monkeypatch.setattr(server, key, value, raising=False)
    return model, calls


def test_defaults_and_through_all(cad):
    p = server.SolidWorksSketchOnPlaneInput(cut=True, depth_mm=0, radius_mm=3, feature_name="孔组1")
    assert p.fully_define
    r = server.solidworks_sketch_and_extrude(p)
    assert r["status"] == "ok" and r["fully_defined"] and r["semantic_id"] == "孔组1"
    assert r["feature_name"] == "切除-拉伸4" and cad[1][0][0][2] == 0


@pytest.mark.parametrize("overrides", [{}, {"cut": True, "midplane": True}])
def test_no_zero_depth_boss_or_midplane(overrides):
    with pytest.raises(ValidationError):
        server.SolidWorksSketchOnPlaneInput(radius_mm=3, depth_mm=0, **overrides)


@pytest.mark.parametrize("throws", [True, False])
def test_failing_sketch_never_calls_cut(cad, monkeypatch, throws):
    def reject(_):
        if throws:
            raise ValueError("underdefined")
        return {"status": "review_required"}

    monkeypatch.setattr(server, "fully_define_sketch", reject)
    r = server.solidworks_sketch_and_extrude(server.SolidWorksSketchOnPlaneInput(cut=True, depth_mm=0, radius_mm=3))
    assert r["status"] == "error" and not r["feature_created"] and not r["retryable"]
    assert r["sketch_name"] == "草图3" and not cad[1]


@pytest.mark.parametrize("shape", ["circle", "slot"])
def test_generic_extrude_cannot_bypass_profile_verification(cad, monkeypatch, shape):
    seen = []

    def verify(*args):
        seen.append(args)
        raise RuntimeError("solver shifted the profile")

    monkeypatch.setattr(server, f"verify_{shape}_profile", verify, raising=False)
    p = server.SolidWorksSketchOnPlaneInput(shape=shape, cut=True, depth_mm=0, center_x_mm=20,
                                           center_y_mm=10, radius_mm=3, slot_end_x_mm=40, slot_end_y_mm=10)
    result = server.solidworks_sketch_and_extrude(p)
    assert result["status"] == "error" and not cad[1]
    assert seen[0][1] == (0.020, 0.010) and seen[0][-2] == 0.006
    if shape == "slot":
        assert seen[0][2] == (0.040, 0.010)


def test_explicit_draft_is_visible(cad):
    p = server.SolidWorksSketchOnPlaneInput(cut=True, depth_mm=0, radius_mm=3, fully_define=False)
    r = server.solidworks_sketch_and_extrude(p)
    assert r["status"] == "review_required" and r["feature_created"] and not r["fully_defined"]


def test_hole_semantic_id_does_not_imply_rename(cad, monkeypatch):
    def through(*args, **kwargs):
        cad[1].append(kwargs)
        return {"fully_defined": kwargs["fully_define"], "feature_names": ["切除-拉伸4"]}

    monkeypatch.setattr(server, "create_through_hole", through, raising=False)
    for opt_in in (False, True):
        p = server.SolidWorksHoleFeatureInput(feature_kind="through", feature_name="孔组1", rename_features=opt_in)
        assert server.solidworks_create_hole_feature(p)["fully_defined"]
        assert cad[1][-1]["rename_features"] is opt_in and cad[1][-1]["name"] == "孔组1"
    assert not server.SolidWorksHoleFeatureInput(feature_kind="through").rename_features
    with pytest.raises(ValidationError):
        server.SolidWorksHoleFeatureInput(feature_kind="through", rename_features=True)


def test_two_direction_pattern_passes_real_name_and_metre_spacing(cad):
    p = server.SolidWorksPatternInput(feature_name="切除-拉伸4", count=2, spacing_mm=80,
                                      second_direction="y", second_count=3, second_spacing_mm=40)
    r = server.solidworks_pattern(p)
    assert r["requested_instances"] == 6
    assert cad[1][0][0][1:] == ("切除-拉伸4", 1, 0, 0, .08, 2, 0, 1, 0, .04, 3)


@pytest.mark.parametrize("extra", [
    {"second_direction": "y"}, {"second_count": 3}, {"second_spacing_mm": 0},
    {"second_direction": "x", "second_count": 3, "second_spacing_mm": 4},
    {"second_direction": "y", "second_count": 501, "second_spacing_mm": 4},
])
def test_incomplete_or_invalid_grid_is_rejected(extra):
    with pytest.raises(ValidationError):
        server.SolidWorksPatternInput(feature_name="Cut1", **extra)


@pytest.mark.parametrize("q", ["异形孔向导", "创建异型孔特征", "ISO Hole Wizard", "M6 攻丝孔", "标准孔"])
def test_native_wizard_is_discoverable_and_bound(q):
    tool = "solidworks_create_hole_wizard"
    assert server._gate.catalog().search(q)[0]["name"] == tool
    assert policy.classify(tool)[0] == policy.Effect.WRITE
    assert policy.supports_document_identity(tool)


@pytest.mark.parametrize("status,created", [("blocked", False), ("review_required", None),
                                             ("review_required", True), ("ok", True)])
def test_wizard_does_not_fall_back_to_cut_or_retry(cad, monkeypatch, status, created):
    def wizard(model, **kwargs):
        assert kwargs["positions_mm"] == [(10.0, 20.0, 0.0)] and "response_format" not in kwargs
        return {"status": status, "feature_created": created}

    monkeypatch.setitem(sys.modules, "scripts.sw_hole_wizard", Obj(create_hole_wizard=wizard))
    p = server.SolidWorksHoleWizardInput(hole_type="clearance", size="M6", positions_mm=[[10, 20, 0]])
    r = server.solidworks_create_hole_wizard(p)
    assert r["status"] == status and not cad[1] and r["capability_level"] == "pilot"
    if status != "ok":
        assert r["retryable"] is False and r["manual_review_required"]


@pytest.mark.parametrize("extra", [
    {"depth_mm": 8}, {"thread_depth_mm": 7}, {"end_condition": "blind"},
    {"end_condition": "blind", "depth_mm": 6, "thread_depth_mm": 7},
    {"standard": "UNKNOWN"}, {"thread_representation": "sketch"}, {"positions_mm": [[0, 1]]}, {"positions_mm": [[0, 1, float("nan")]]},
])
def test_bad_wizard_arguments_fail_at_the_boundary(extra):
    args = {"hole_type": "tapped", "size": "M6", "positions_mm": [[20, 25, 0]], **extra}
    with pytest.raises(ValidationError):
        server.SolidWorksHoleWizardInput(**args)


def test_failed_spec_is_not_saved(cad, monkeypatch, tmp_path):
    for key, value in {
        "load_design_spec": lambda _: {"status": "ok", "normalized": {"part_name": "plate"}},
        "connect_solidworks": lambda **kw: (None, None), "new_document": lambda *_: cad[0],
        "build_from_spec": lambda *a, **kw: {"status": "error", "errors": ["bad profile"]},
        "_save_after_audit": lambda *_: pytest.fail("unexpected save"),
    }.items():
        monkeypatch.setattr(server, key, value, raising=False)
    p = server.DesignSpecBuildInput(spec_path=str(tmp_path/"input.json"), output_path=str(tmp_path/"out.sldprt"))
    r = server.design_spec_build(p)
    assert r["save_skipped"] and r["errors"] == ["bad profile"] and r["saved"] is None


def test_motor_defaults_leave_native_feature_and_study_names():
    params = server.SolidWorksRotaryMotorInput(shaft_component_keyword="A", rotor_component_keyword="B")
    assert params.study_name is None and params.motor_name is None


def test_global_quality_prevents_save_even_when_current_feature_succeeds(cad, monkeypatch):
    checks = []

    def inspect(model, *, rebuild):
        checks.append(rebuild)
        assert model is cad[0]
        return {"status": "review_required", "under_defined": ["草图1"]}

    monkeypatch.setattr("scripts.sw_sketch_quality.audit_model", inspect)
    monkeypatch.setattr(server, "_active_model_required", lambda: (None, cad[0]))
    monkeypatch.setattr(server, "_active_edit_model", lambda _: (None, cad[0], "active"))
    monkeypatch.setattr(server, "_save_after_audit", lambda *_: pytest.fail("unexpected save"), raising=False)
    op = server.solidworks_sketch_and_extrude(server.SolidWorksSketchOnPlaneInput(cut=True, depth_mm=0, radius_mm=3))
    assert op["status"] == "review_required" and op["feature_created"] and not op["retryable"]
    assert op["model_audit"]["under_defined"] == ["草图1"]
    result = server.solidworks_save_document()
    assert result["save_skipped"] and result["status"] == "review_required"
    read = server.solidworks_list_dimensions(server.SolidWorksDimensionListInput(audit_only=True))
    assert read["model_audit"] == result["model_audit"] and checks == [False, True, False]


def test_dimension_save_needs_whole_part_pass(cad, monkeypatch):
    calls = []
    monkeypatch.setattr(server, "_active_edit_model", lambda _: (None, cad[0], "active"))
    monkeypatch.setattr(server, "update_dimension_mm", lambda *a, **kw: calls.append(kw["save"]) or {"success": True}, raising=False)
    monkeypatch.setattr(server, "_save_after_audit", lambda *_: calls.append("write") or True, raising=False)
    args = server.SolidWorksDimensionUpdateInput(dimension_name="D1@草图1", value_mm=10, save=True)
    result = server.solidworks_update_dimension(args)
    assert result["success"] and result["save_success"] and calls == [False, "write"]
    monkeypatch.setattr("scripts.sw_sketch_quality.audit_model", lambda *a, **kw: {"status": "review_required"})
    result = server.solidworks_update_dimension(args)
    assert result["status"] == "review_required" and result["save_skipped"] and calls == [False, "write", False]


@pytest.mark.parametrize("standard", ["ISO", "GB", "DIN", "JIS", "ANSI_METRIC", "KS"])
def test_thread_choice_in_both_mcp_schemas(standard):
    size = "M6x1.0" if standard in {"JIS", "ANSI_METRIC"} else "M6"
    common = dict(positions_mm=[[10, 20, 20]], standard=standard)
    for ctor, kwargs in (
        (server.SolidWorksHoleWizardInput, dict(hole_type="tapped", size=size)),
        (server.SolidWorksAdvancedHoleInput, dict(near_side=[
            dict(kind="counterbore", size="M6", diameter_mm=11, depth_mm=6),
            dict(kind="tapped", size=size, diameter_mm=5, end_condition="through_all")])),
    ):
        assert ctor(**common, **kwargs).thread_representation == "cosmetic"
        explicit = ctor(**common, **kwargs, thread_representation="modeled")
        assert explicit.thread_representation == "modeled" and explicit.standard == standard
