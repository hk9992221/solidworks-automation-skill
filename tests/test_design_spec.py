"""设计规格校验回归测试。"""
import json

import pytest

from scripts.design_spec import (
    DesignSpecError,
    compare_verification,
    load_design_spec,
    to_mm,
    unit_scale,
    validate_design_spec,
)


def minimal_spec(**overrides):
    """构造一个最小可用的规格。"""
    spec = {
        "schema_version": "1.0",
        "part_name": "bracket",
        "units": "mm",
        "base": {"type": "rect_plate", "width": 100, "height": 60, "thickness": 6},
        "holes": [{"id": "H1", "type": "through", "diameter": 6.6, "position": [10, 10]}],
    }
    spec.update(overrides)
    return spec


def test_valid_spec_passes():
    """@brief 合法规格应通过并给出归一化结果。"""
    result = validate_design_spec(minimal_spec())

    assert result["status"] == "ok"
    assert result["errors"] == []
    normalized = result["normalized"]
    assert normalized["part_name"] == "bracket"
    assert normalized["base"]["width_mm"] == 100.0
    assert normalized["holes"][0]["diameter_mm"] == 6.6


def test_units_are_normalized_to_mm():
    """@brief 英寸制规格必须换算为毫米，避免 25.4 倍错误。"""
    spec = minimal_spec(
        units="in",
        base={"type": "rect_plate", "width": 2.0, "height": 1.0, "thickness": 0.25},
    )
    result = validate_design_spec(spec)

    assert result["status"] == "ok"
    base = result["normalized"]["base"]
    assert base["width_mm"] == pytest.approx(50.8)
    assert base["height_mm"] == pytest.approx(25.4)
    assert base["thickness_mm"] == pytest.approx(6.35)


def test_unsupported_unit_is_rejected():
    """@brief 未知单位必须报错，不能默默按毫米处理。"""
    result = validate_design_spec(minimal_spec(units="furlong"))

    assert result["status"] == "error"
    assert any(item["code"] == "SPEC_UNIT_UNSUPPORTED" for item in result["errors"])


def test_all_errors_reported_at_once():
    """@brief 应一次性返回全部问题，避免用户逐个试错。"""
    spec = minimal_spec(
        base={"type": "rect_plate", "width": -1, "height": 0, "thickness": 6},
        holes=[{"id": "H1", "type": "wrong_type", "diameter": 6.6, "position": [10, 10]}],
    )
    result = validate_design_spec(spec)

    assert result["status"] == "error"
    assert len(result["errors"]) >= 3


def test_duplicate_hole_id_is_rejected():
    """@brief 孔 id 重复会让检验记录无法追溯，必须报错。"""
    spec = minimal_spec(holes=[
        {"id": "H1", "type": "through", "diameter": 6.6, "position": [10, 10]},
        {"id": "H1", "type": "through", "diameter": 6.6, "position": [20, 10]},
    ])
    result = validate_design_spec(spec)

    assert any(item["code"] == "SPEC_HOLE_ID_DUPLICATE" for item in result["errors"])


def test_hole_without_id_gets_generated_id_and_warning():
    """@brief 缺 id 时自动补号，但要提示用户显式命名。"""
    spec = minimal_spec(holes=[{"type": "through", "diameter": 6.6, "position": [10, 10]}])
    result = validate_design_spec(spec)

    assert result["status"] == "ok"
    assert result["normalized"]["holes"][0]["id"] == "H1"
    assert any("未提供 id" in warning for warning in result["warnings"])


def test_blind_hole_requires_depth():
    """@brief 盲孔缺 depth 必须报错。"""
    spec = minimal_spec(holes=[{"id": "H1", "type": "blind", "diameter": 5.0, "position": [10, 10]}])
    result = validate_design_spec(spec)

    assert any(item["code"] == "SPEC_FIELD_MISSING" for item in result["errors"])


def test_counterbore_requires_extra_fields():
    """@brief 沉头孔缺沉孔直径/深度必须报错。"""
    spec = minimal_spec(holes=[{"id": "H1", "type": "counterbore", "diameter": 6.6, "position": [10, 10]}])
    result = validate_design_spec(spec)

    codes = {item["code"] for item in result["errors"]}
    assert "SPEC_FIELD_MISSING" in codes
    assert len(result["errors"]) >= 2


def test_oversized_fillet_radius_warns():
    """@brief 圆角半径超过板厚一半时应给出 DFM 警告。"""
    spec = minimal_spec(fillets=[{"radius": 10, "axis": "z"}])
    result = validate_design_spec(spec)

    assert result["status"] == "ok"
    assert any("板厚" in warning for warning in result["warnings"])


def test_conflicting_fillet_flags_rejected():
    """@brief convex_only 与 concave_only 同时为真必须报错。"""
    spec = minimal_spec(fillets=[{"radius": 2, "convex_only": True, "concave_only": True}])
    result = validate_design_spec(spec)

    assert any(item["code"] == "SPEC_FILLET_FLAGS" for item in result["errors"])


def test_schema_version_mismatch_warns_but_proceeds():
    """@brief 版本不一致只警告，不阻断。"""
    result = validate_design_spec(minimal_spec(schema_version="0.9"))

    assert result["status"] == "ok"
    assert any("schema_version" in warning for warning in result["warnings"])


def test_too_many_holes_rejected():
    """@brief 孔数超过上限应报错，防止意外的海量几何。"""
    spec = minimal_spec(holes=[
        {"id": f"H{index}", "type": "through", "diameter": 3.0, "position": [index, 0]}
        for index in range(250)
    ])
    result = validate_design_spec(spec)

    assert any(item["code"] == "SPEC_HOLES_TOO_MANY" for item in result["errors"])


def test_non_dict_spec_rejected():
    """@brief 非对象输入应明确报错。"""
    result = validate_design_spec(["not", "a", "spec"])

    assert result["status"] == "error"
    assert result["errors"][0]["code"] == "SPEC_NOT_OBJECT"


def test_empty_spec_rejected():
    """@brief 没有任何几何的规格应报错，避免建出空文档。"""
    result = validate_design_spec({"schema_version": "1.0", "units": "mm"})

    assert any(item["code"] == "SPEC_EMPTY" for item in result["errors"])


def test_base_type_none_is_allowed():
    """@brief 明确声明 base.type=none 表示只建孔等后续特征。"""
    result = validate_design_spec(minimal_spec(base={"type": "none"}))

    assert result["status"] == "ok"


def test_load_spec_missing_file():
    """@brief 文件不存在时给出明确错误而不是抛异常。"""
    result = load_design_spec("definitely/not/here.json")

    assert result["status"] == "error"
    assert result["errors"][0]["code"] == "SPEC_FILE_MISSING"


def test_load_spec_invalid_json(tmp_path):
    """@brief JSON 语法错误应被捕获并报告。"""
    path = tmp_path / "bad.json"
    path.write_text("{not json", encoding="utf-8")

    result = load_design_spec(path)

    assert result["errors"][0]["code"] == "SPEC_JSON_INVALID"


def test_load_spec_round_trip(tmp_path):
    """@brief 从磁盘读取合法规格。"""
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(minimal_spec()), encoding="utf-8")

    result = load_design_spec(path)

    assert result["status"] == "ok"
    assert result["source_path"].endswith("spec.json")


def test_unit_scale_and_to_mm():
    """@brief 单位换算函数本身。"""
    assert unit_scale("mm") == 1.0
    assert unit_scale("IN") == 25.4
    assert to_mm(2, "in") == pytest.approx(50.8)
    with pytest.raises(DesignSpecError):
        unit_scale("stone")


# ---------------------------------------------------------------- 验证比对

def test_compare_verification_passes_on_match():
    """@brief 实测与期望一致时通过。"""
    result = compare_verification(
        {"envelope_mm": [100.0, 60.0, 6.0], "hole_count": 4, "mass_g": 500.0},
        {"envelope_mm": [100.0, 60.0, 6.0], "hole_count": 4, "tolerance_mm": 0.1},
    )

    assert result["status"] == "pass"
    assert result["failed"] == []


def test_compare_verification_flags_dimension_mismatch():
    """@brief 尺寸超差必须报告为警告并要求人工复核。"""
    result = compare_verification(
        {"envelope_mm": [100.0, 60.0, 6.0], "hole_count": 4},
        {"envelope_mm": [120.0, 60.0, 6.0], "hole_count": 4, "tolerance_mm": 0.1},
    )

    assert result["status"] == "warn"
    assert "envelope_mm" in result["failed"]
    assert result["manual_review_required"] is True


def test_compare_verification_tolerance_is_honoured():
    """@brief 偏差在公差内应通过。"""
    result = compare_verification(
        {"envelope_mm": [100.05, 60.0, 6.0], "hole_count": 4},
        {"envelope_mm": [100.0, 60.0, 6.0], "hole_count": 4, "tolerance_mm": 0.1},
    )

    assert result["status"] == "pass"


def test_compare_verification_skipped_without_expectations():
    """@brief 未提供 verify 段时明确标记跳过，而不是假装通过。"""
    result = compare_verification({"envelope_mm": [1, 2, 3]}, {})

    assert result["status"] == "skipped"


def test_compare_verification_reports_unreadable_geometry():
    """@brief 读不到几何时该项判为失败，不能默认通过。"""
    result = compare_verification(
        {"envelope_mm": None, "hole_count": 2},
        {"envelope_mm": [100.0, 60.0, 6.0], "hole_count": 2},
    )

    assert result["status"] == "warn"
    assert "envelope_mm" in result["failed"]


def test_compare_verification_mass_bounds():
    """@brief 质量上下限分别校验。"""
    result = compare_verification(
        {"mass_g": 400.0},
        {"min_mass_g": 300.0, "max_mass_g": 500.0},
    )
    assert result["status"] == "pass"

    too_heavy = compare_verification({"mass_g": 900.0}, {"max_mass_g": 500.0})
    assert too_heavy["status"] == "warn"


@pytest.mark.parametrize("bad_angle", ["ninety", [90]])
def test_countersink_invalid_angle_reports_error(bad_angle):
    """@brief 锥沉孔 angle 非数值时应返回结构化错误，而不是抛异常。"""
    spec = minimal_spec(holes=[{
        "id": "H1",
        "type": "countersink",
        "diameter": 6.6,
        "position": [10, 10],
        "countersink_diameter": 12,
        "angle": bad_angle,
    }])
    result = validate_design_spec(spec)

    assert result["status"] == "error"
    assert any(
        item["code"] == "SPEC_NUMBER_INVALID" and item["field"] == "holes[0].angle"
        for item in result["errors"]
    )


def test_linear_pattern_units_and_counts_survive_validation():
    spec = minimal_spec(units="in")
    spec["holes"][0]["pattern"] = {"type": "linear", "count": 3, "dx": -1, "count2": 2, "dy2": 0.5}
    pattern = validate_design_spec(spec)["normalized"]["holes"][0]["pattern"]
    assert pattern == {"type": "linear", "count": 3, "dx": -25.4, "dy": 0, "count2": 2, "dx2": 0, "dy2": 12.7}


def test_circular_pattern_scales_radius_only():
    spec = minimal_spec(units="cm")
    spec["holes"][0]["pattern"] = {"type": "circular", "count": 4, "radius": 2,
                                     "start_angle": 90, "axis_name": "Axis1"}
    pattern = validate_design_spec(spec)["normalized"]["holes"][0]["pattern"]
    assert pattern == {"type": "circular", "count": 4, "radius": 20, "start_angle": 90, "axis_name": "Axis1"}


@pytest.mark.parametrize("pattern", [
    None, {}, {"type": "unsupported", "count": 5},
    {"type": "linear", "count": 1, "dx": 5},
    {"type": "linear", "count": 3.5, "dx": 5},
    {"type": "linear", "count": 3, "dx": 0},
    {"type": "linear", "count": 3, "dx": 1, "dy": 1},
    {"type": "linear", "count": 3, "dx": 5, "dz": 5},
    {"type": "linear", "count": 3, "dx": float("nan")},
    {"type": "linear", "count": 3, "dx": 1, "count2": 2, "dx2": 1},
    {"type": "linear", "count": 11, "dx": 1, "count2": 20, "dy2": 1},
    {"type": "circular", "count": 3, "radius": float("inf")},
    {"type": "circular", "count": 3, "radius": 5, "angle": 180},
    {"type": "circular", "count": 3, "radius": -1},
])
def test_pattern_never_silently_ignored(pattern):
    spec = minimal_spec()
    spec["holes"][0]["pattern"] = pattern
    result = validate_design_spec(spec)
    assert result["status"] == "error"
    assert result["errors"][0]["code"] == "SPEC_PATTERN_INVALID"


def test_combined_pattern_limit_and_instance_id_collisions():
    spec = minimal_spec()
    spec["holes"][0]["pattern"] = {"type": "linear", "count": 200, "dx": 10}
    spec["holes"].append({"type": "through", "id": "H1_2", "diameter": 3, "position": [5, 4]})
    codes = {error["code"] for error in validate_design_spec(spec)["errors"]}
    assert {"SPEC_HOLES_TOO_MANY", "SPEC_HOLE_ID_DUPLICATE"} <= codes


def test_composite_hole_pattern_rejected_before_modeling():
    spec = minimal_spec()
    spec["holes"][0].update(type="counterbore", counterbore_depth=2, counterbore_diameter=10,
                            pattern={"type": "linear", "count": 3, "dx": 15})
    assert validate_design_spec(spec)["errors"][0]["code"] == "SPEC_PATTERN_UNSUPPORTED"
