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
