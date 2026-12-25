"""@brief 完全定义以求解回读及可编辑尺寸为准，不接受返回码假通过。"""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from scripts.sw_sketch_quality import fully_define_sketch, inspect_sketch


def sketch_fixture(status=3, fix=False):
    """@brief 构造可检查的草图证据。"""
    dim = SimpleNamespace(GetNameForSelection=lambda: "D1@Sketch1",
                          GetDimension2=lambda i: SimpleNamespace(DrivenState=2))
    relation = SimpleNamespace(GetRelationType=lambda: 17 if fix else 1, GetDisplayDimension=lambda: dim)
    return SimpleNamespace(GetConstrainedStatus=lambda: status,
        RelationManager=SimpleNamespace(GetRelations=lambda _: [relation]))


def test_actual_dimensions_and_no_fix_are_required():
    record = inspect_sketch(sketch_fixture())
    assert record["status"] == "pass"
    assert record["dimension_count"] == 1
    assert inspect_sketch(sketch_fixture(fix=True))["status"] == "review_required"


def test_api_return_does_not_override_underdefined_state():
    active = sketch_fixture(status=2)
    model = SimpleNamespace(SketchManager=SimpleNamespace(ActiveSketch=active, FullyDefineSketch=lambda *args: 0),
        Extension=SimpleNamespace(SelectByID2=lambda *args: True), ClearSelection2=lambda _: None)
    with pytest.raises(RuntimeError, match="草图未通过"):
        fully_define_sketch(model)


def test_missing_evidence_is_blocked():
    record = inspect_sketch(SimpleNamespace(GetConstrainedStatus=lambda: 3))
    assert record["status"] == "blocked"
    assert record["dimension_count"] is None


def _dimension_relation(index, state):
    display = SimpleNamespace(
        GetNameForSelection=lambda: f"D{index}@Sketch1",
        GetDimension2=lambda i: SimpleNamespace(DrivenState=state),
    )
    return SimpleNamespace(GetRelationType=lambda: 15, GetDisplayDimension=lambda: display)


def test_unknown_or_reference_dimensions_are_not_driving():
    active = sketch_fixture()
    active.RelationManager.GetRelations = lambda _: [_dimension_relation(1, 1)]
    record = inspect_sketch(active)
    assert record["status"] == "review_required"
    assert record["reference_dimensions"] == ["D1@Sketch1"]
    assert record["driving_dimension_count"] == 0
    active.RelationManager.GetRelations = lambda _: [_dimension_relation(1, 2), _dimension_relation(2, 0)]
    record = inspect_sketch(active)
    assert record["status"] == "review_required"
    assert record["driving_dimension_count"] == 1
    assert record["unknown_dimensions"] == ["D2@Sketch1"]
    assert record["errors"]


def test_dimension_names_are_deduplicated_and_references_can_coexist():
    active = sketch_fixture()
    active.RelationManager.GetRelations = lambda _: [
        _dimension_relation(1, 2), _dimension_relation(1, 2), _dimension_relation(2, 1),
    ]
    record = inspect_sketch(active)
    assert record["status"] == "pass"
    assert record["dimension_count"] == 2
    assert record["driving_dimensions"] == ["D1@Sketch1"]
    assert record["reference_dimensions"] == ["D2@Sketch1"]
    assert record["dimension_relation_types"]["D1@Sketch1"] == 15


def test_missing_display_dimension_interface_uses_model_parameter_or_requires_review():
    active = sketch_fixture()
    rel = active.RelationManager.GetRelations(0)[0]
    del rel.GetDisplayDimension().GetDimension2
    record = inspect_sketch(active)
    assert record["unknown_dimension_count"] == 1
    assert record["status"] == "review_required"
    model = SimpleNamespace(Parameter=lambda name: SimpleNamespace(DrivenState=lambda: 2))
    assert inspect_sketch(active, model)["status"] == "pass"


def _feature(name, kind, *, nested=(), sketch=None, code=0, warning=False, suppressed=False):
    f = SimpleNamespace(Name=name, GetTypeName2=kind, GetSpecificFeature2=sketch,
                        GetFirstSubFeature=nested[0] if nested else None, GetNextSubFeature=None,
                        GetNextFeature=None, GetChildren=[], GetOwnerFeature=None,
                        IsSuppressed=suppressed, GetErrorCode2=lambda flag: (code, warning))
    for i, child in enumerate(nested):
        child.GetOwnerFeature = f
        child.GetNextSubFeature = nested[i+1] if i + 1 < len(nested) else None
    return f


def _part(*features):
    for left, right in zip(features, features[1:]):
        left.GetNextFeature = right
    return SimpleNamespace(FirstFeature=features[0] if features else None,
                           GetType=1, ForceRebuild3=lambda _: True)


@pytest.mark.parametrize("code,reason", [(1, "unknown"), (2, "under_defined"), (4, "over_defined"),
    (5, "no_solution"), (6, "invalid_solution"), (7, "autosolve_off"), (99, "unknown")])
def test_absorbed_sketch_audit_reports_solver_and_owner_even_on_rebuild_success(code, reason):
    from scripts.sw_sketch_quality import require_model_quality, ModelQualityError
    sketch = _feature("草图1", "3DProfileFeature", sketch=sketch_fixture(code))
    model = _part(sketch, _feature("拉伸1", "Extrusion", nested=[sketch]))
    with pytest.raises(ModelQualityError, match="草图1") as err:
        require_model_quality(model)
    r = err.value.report
    assert r["rebuild_ok"] and r["sketch_count"] == 1
    assert r["under_defined"] == (["草图1"] if code == 2 else [])
    assert r["sketch_issues"][0]["consumed_by"] == ["拉伸1"]
    assert r["sketch_issues"][0]["solver_status"] == reason


@pytest.mark.parametrize("kind", ["HoleWzd", "AdvHoleWzd"])
def test_generated_sections_allow_internal_fix_but_position_sketch_does_not(kind):
    from scripts.sw_sketch_quality import audit_model
    pos = _feature("草图3", "ProfileFeature", sketch=sketch_fixture())
    section = _feature("草图2", "ProfileFeature", sketch=sketch_fixture(fix=True))
    profile = _feature("螺纹线轮廓1", "ProfileFeature", sketch=sketch_fixture(fix=True))
    model = _part(_feature("孔1", kind, nested=[pos, section]),
                  _feature("螺纹线1", "SweepThread", nested=[profile]))
    del model.ForceRebuild3  # no rebuild for read-only inspection
    r = audit_model(model)
    assert r["status"] == "pass" and r["fully_defined_count"] == 3
    assert r["generated_profiles"] == ["草图2", "螺纹线轮廓1"]
    pos.GetSpecificFeature2 = sketch_fixture(fix=True)
    section.GetSpecificFeature2 = sketch_fixture(2, fix=True)
    r = audit_model(model)
    assert r["status"] == "review_required" and r["under_defined"] == ["草图2"]
    assert r["sketch_issues"][0]["reasons"] == ["fixed_geometry"]
    assert r["sketch_issues"][1]["reasons"] == ["under_defined"]


def test_empty_import_unknown_sketch_and_nested_feature_diagnostics_are_distinct():
    from scripts.sw_sketch_quality import audit_model
    assert audit_model(_part())["status"] == "review_required"
    assert audit_model(_part(_feature("导入1", "Imported")))["status"] == "not_applicable"
    assert audit_model(SimpleNamespace(GetType=2), rebuild=True)["scope"] == "non_part"
    bad = _feature("坏轮廓", "ProfileFeature", sketch=None)
    inactive = _feature("已压缩", "ProfileFeature", sketch=sketch_fixture(2), suppressed=True)
    failed = _feature("切除1", "Cut", code=5)
    parent = _feature("组1", "FtrFolder", nested=[bad, inactive, failed], code=6, warning=True)
    r = audit_model(_part(parent))
    assert r["status"] == "review_required" and r["suppressed"] == ["已压缩"]
    assert not r["under_defined"] and r["sketch_issues"][0]["solver_status"] == "unknown"
    assert r["feature_issues"][0]["name"] == "切除1" and r["warnings"][0]["name"] == "组1"


def test_unreadable_tree_failed_rebuild_and_unreadable_feature_are_not_passes():
    from scripts.sw_sketch_quality import audit_model
    feature = _feature("第一个", "Imported")
    feature.GetNextFeature = lambda: 1 / 0
    feature.GetErrorCode2 = lambda flag: 1 / 0
    model = _part(feature)
    model.ForceRebuild3 = lambda _: False
    r = audit_model(model, rebuild=True)
    assert r["status"] == "review_required" and r["rebuild_ok"] is False
    assert len(r["errors"]) == 2
    assert r["feature_issues"][0]["health_status"] == "unknown"


def test_shared_save_rejects_underdefined_part_before_writing(monkeypatch):
    from scripts import sw_connect
    from scripts.sw_sketch_quality import ModelQualityError
    pos = _feature("草图4", "ProfileFeature", sketch=sketch_fixture(2))
    model = _part(_feature("切除1", "Cut", nested=[pos]))
    writes = []
    monkeypatch.setattr(sw_connect, "_save_after_audit", lambda m, p: writes.append(p) or True)
    with pytest.raises(ModelQualityError, match="草图4"):
        sw_connect.save_document(model, "part.SLDPRT")
    assert not writes
    pos.GetSpecificFeature2 = sketch_fixture()
    assert sw_connect.save_document(model, "part.SLDPRT")
    assert sw_connect.save_document(SimpleNamespace(GetType=2), "assembly.SLDASM")
    assert writes == ["part.SLDPRT", "assembly.SLDASM"]
