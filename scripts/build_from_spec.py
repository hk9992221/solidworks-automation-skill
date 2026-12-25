"""
设计规格执行器：把校验后的 design spec 幂等地构建为 SolidWorks 零件。

与"AI 每次生成一套建模调用"相比，这里的价值在于：
- **幂等**：同一份规格产出的特征树结构一致，可重复构建、可比对。
- **可追溯**：每一步都记录实际创建的特征名与回读尺寸。
- **内建验证**：构建后自动回读包围盒/孔数/质量并与规格 verify 段比对。

单位为毫米；内部统一换算为米后传给 SolidWorks API。
"""
from __future__ import annotations

import math
from typing import Any, Dict, List

try:
    from .sw_connect import get_com_member, mm
    from .sw_part import (
        linear_pattern,
        circular_pattern,
        extrude_boss,
        fillet,
        sketch_circle,
        sketch_corner_rectangle,
        sketch,
    )
    from .sw_hole_features import (
        create_blind_hole,
        create_counterbore_hole,
        create_countersink_hole,
        create_through_hole,
    )
    from .sw_edge_select import select_edges
    from . import sw_measure
    from .design_spec import compare_verification, normalize_pattern, MAX_HOLES
    from .sw_sketch_quality import fully_define_sketch
    from .sw_review import collect_geometry_measurements, validate_hole_positions
except ImportError:  # 直接以 scripts/ 为 sys.path 时
    from sw_connect import get_com_member, mm
    from sw_part import (
        linear_pattern,
        circular_pattern,
        extrude_boss,
        fillet,
        sketch_circle,
        sketch_corner_rectangle,
        sketch,
    )
    from sw_hole_features import (
        create_blind_hole,
        create_counterbore_hole,
        create_countersink_hole,
        create_through_hole,
    )
    from sw_edge_select import select_edges
    import sw_measure
    from design_spec import compare_verification, normalize_pattern, MAX_HOLES
    from sw_sketch_quality import fully_define_sketch
    from sw_review import collect_geometry_measurements, validate_hole_positions


def _safe(obj, name, *args, default=None):
    """@brief 安全读取 COM 成员。"""
    try:
        member = getattr(obj, name)
        value = member(*args) if args or callable(member) else member
    except Exception:
        return default
    return default if value is None else value


def _feature_name(feature, fallback):
    """@brief 读取特征名，失败时回退。"""
    name = _safe(feature, "Name")
    return str(name) if name else fallback


def _rotate_point(x_mm, y_mm, angle_deg):
    """@brief 绕原点旋转二维点（用于圆周阵列孔的坐标计算）。"""
    radians = math.radians(angle_deg)
    cos_a, sin_a = math.cos(radians), math.sin(radians)
    return (x_mm * cos_a - y_mm * sin_a, x_mm * sin_a + y_mm * cos_a)


def expand_hole_patterns(holes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """计算孔位用于边界检查及 B-Rep 验收。创建时只建母孔，阵列交给原生特征。"""
    expanded = []
    for hole in holes:
        if "pattern" not in hole:
            expanded.append(dict(hole))
        else:
            if hole.get("type") not in {"through", "blind"}:
                raise ValueError("仅单特征通孔和盲孔支持原生阵列")
            pattern = normalize_pattern(hole["pattern"], "pattern")
            x, y, *z = hole["position_mm"]
            count = pattern["count"]
            for index in range(count * pattern.get("count2", 1)):
                if pattern["type"] == "circular":
                    angle = pattern["start_angle"] + 360.0 * index / count
                    dx, dy = _rotate_point(pattern["radius"], 0.0, angle)
                else:
                    row, col = divmod(index, count)
                    dx = col * pattern["dx"] + row * pattern.get("dx2", 0.0)
                    dy = col * pattern["dy"] + row * pattern.get("dy2", 0.0)
                variant = dict(hole, id=f"{hole.get('id', 'H')}_{index + 1}")
                del variant["pattern"]
                variant["position_mm"] = [round(x + dx, 6), round(y + dy, 6), z[0] if z else 0.0]
                expanded.append(variant)
        if len(expanded) > MAX_HOLES:
            raise ValueError(f"含阵列的总孔数不得超过 {MAX_HOLES}")
    return expanded


def _circular_axis(model, center):
    """选取与给定 XY 中心共轴的圆柱面。可用圆柱基体或先创建的中心孔。"""
    for body in get_com_member(model, "GetBodies2", 0, False) or []:
        for face in get_com_member(body, "GetFaces") or []:
            surface = get_com_member(face, "GetSurface")
            if surface is None or not get_com_member(surface, "IsCylinder"):
                continue
            params = get_com_member(surface, "CylinderParams")
            if (math.hypot(params[3], params[4]) < 1e-8
                    and math.dist([1000 * params[0], 1000 * params[1]], center[:2]) <= 1e-5):
                return face
    raise ValueError("未找到与阵列圆心同轴的圆柱面。请先创建中心孔或指定现有 axis_name")


def _build_pattern(model, hole, positions, seed_name):
    """用实际回读名称选择母孔。COM 失败后停止，不重复切除。"""
    pattern = normalize_pattern(hole["pattern"], "pattern")
    seed = get_com_member(model, "FeatureByName", seed_name)
    definition = get_com_member(seed, "GetDefinition")
    condition = int(get_com_member(definition, "GetEndCondition", True))
    if condition != (1 if hole["type"] == "through" else 0):
        raise RuntimeError("母孔切除终止条件与规格不一致")
    if hole["type"] == "blind":
        depth_mm = float(get_com_member(definition, "GetDepth", True)) * 1000
        if not math.isclose(depth_mm, hole["depth_mm"], abs_tol=1e-5):
            raise RuntimeError(f"母孔深度 {depth_mm} mm 与规格不一致")

    count = pattern["count"]
    if pattern["type"] == "linear":
        dx, dy = pattern["dx"], pattern["dy"]
        dx2, dy2 = pattern.get("dx2", 0), pattern.get("dy2", 0)
        feature = linear_pattern(
            model, seed_name, dx, dy, 0, mm(math.hypot(dx, dy)), count,
            dx2, dy2, 0, mm(math.hypot(dx2, dy2)), pattern.get("count2", 1),
        )
    else:
        axis = pattern.get("axis_name") or _circular_axis(model, hole["position_mm"])
        feature = circular_pattern(model, seed_name, axis, math.tau, count, equal_spacing=True)
    if not feature or not model.ForceRebuild3(False):
        raise RuntimeError("原生阵列创建或重建失败")
    name = _feature_name(feature, None)
    if not name:
        raise RuntimeError("原生阵列名称无法回读")
    return {"feature": name, "type": pattern["type"], "seed": seed_name,
            "end_condition": condition, "count": len(positions)}


def _verify_pattern_geometry(model, holes, base):
    """核对所有孔轴与数量，母孔的真实终止条件另由特征定义验证。"""
    data = collect_geometry_measurements(model)
    if data.get("errors"):
        raise RuntimeError(f"阵列 B-Rep 回读不完整: {data['errors']}")
    expected = [item for item in holes if item["type"] in {"blind", "through"}]
    candidates = [item for item in data["holes"] if abs(abs(item["axis"][2]) - 1.0) < 1e-7]
    check = validate_hole_positions({"holes": candidates}, expected, 0.01, 0.01)
    if check["status"] != "pass":
        failed = [item["id"] for item in check["checks"] if not item["passed"]]
        raise RuntimeError(f"阵列重建后孔位或孔径不符: {failed}")
    # 当前构建器仅在零件的入射面钻孔。检查孔壁覆盖长度，防止盲孔意外穿透。
    thickness = base.get("thickness_mm") if base.get("type") == "rect_plate" else base.get("height_mm")
    if thickness is not None:
        for item in expected:
            length = item["depth_mm"] if item["type"] == "blind" else thickness
            if not any(math.dist(c["position_mm"][:2], item["position_mm"][:2]) <= 0.01
                       and abs(c["diameter_mm"] - item["diameter_mm"]) <= 0.01
                       and abs(c["axial_length_mm"] - length) <= 0.01 for c in candidates):
                raise RuntimeError(f"孔 {item['id']} 孔壁深度与规格不符")
        if len(data["hole_groups"]) != len(holes):
            raise RuntimeError(f"规格共 {len(holes)} 孔，重建后识别到 {len(data['hole_groups'])} 个独立孔轴")
    return check


def _define_base(model):
    """在仍可编辑草图时阻断欠定义或只有参考尺寸的基体。"""
    quality = fully_define_sketch(model)
    if not quality or quality.get("status") != "pass":
        raise RuntimeError(f"基础草图未通过完全定义检查: {quality}")
    return quality


def _create_base(model, base):
    """
    创建基础实体，返回 (feature, sketch_quality, errors)。

    坐标系约定：板料的**左下角在原点**，板面位于 XY 平面第一象限，沿 +Z 拉伸。
    这样规格里的孔位可以直接按图纸尺寸标注（"距左边 10、距下边 15"），不必做
    居中偏移的心算——这是机械工程师标注孔位的默认方式。
    """
    base_type = base.get("type")
    if base_type == "rect_plate":
        width_mm = base["width_mm"]
        height_mm = base["height_mm"]
        thickness_mm = base["thickness_mm"]
        with sketch(model, "Front Plane") as sketch_ref:
            sketch_corner_rectangle(model, 0.0, 0.0, mm(width_mm), mm(height_mm))
            quality = _define_base(model)
        feature = extrude_boss(model, sketch_ref, mm(thickness_mm), direction=False)
        return feature, quality, []

    if base_type == "cylinder":
        diameter_mm = base["diameter_mm"]
        height_mm = base["height_mm"]
        with sketch(model, "Front Plane") as sketch_ref:
            sketch_circle(model, 0.0, 0.0, mm(diameter_mm / 2.0))
            quality = _define_base(model)
        feature = extrude_boss(model, sketch_ref, mm(height_mm), direction=False)
        return feature, quality, []

    if base_type == "none":
        return None, None, []

    return None, None, [f"不支持的 base.type={base_type!r}"]


def _outer_diameter(hole):
    return max(hole["diameter_mm"], hole.get("counterbore_diameter_mm", 0), hole.get("countersink_diameter_mm", 0))


def validate_holes_inside_base(holes, base):
    """
    检查孔位是否落在基础实体范围内。

    越界的孔会被 SolidWorks 静默拒绝（切除草图完全在实体外，不产生特征），表现为
    "创建成功但特征不存在"。提前显式报错能让用户立刻知道是坐标问题而不是 API 问题。
    """
    problems = []
    base = base or {}
    thickness = base.get("thickness_mm") if base.get("type") == "rect_plate" else base.get("height_mm")
    for index, hole in enumerate(holes):
        point = hole["position_mm"]
        if not all(math.isfinite(v) for v in point) or any(point[2:]):
            problems.append(f"孔 {hole.get('id')} 仅支持 XY 面有限坐标，Z 必须为零")
        if thickness:
            if hole.get("type") == "blind" and hole["depth_mm"] >= thickness:
                problems.append(f"孔 {hole.get('id')} 盲孔深度必须小于材料厚度")
            if hole.get("type") == "counterbore" and hole["counterbore_depth_mm"] >= thickness:
                problems.append(f"孔 {hole.get('id')} 沉孔深度必须小于材料厚度")
        for other in holes[:index]:
            if math.dist(point[:2], other["position_mm"][:2]) <= (_outer_diameter(hole) + _outer_diameter(other)) / 2:
                problems.append(f"孔 {hole.get('id')} 与 {other.get('id')} 相交或相切")
                break
    if base.get("type") == "rect_plate":
        width = base["width_mm"]
        height = base["height_mm"]
        for hole in holes:
            x_mm, y_mm = hole["position_mm"][0], hole["position_mm"][1]
            radius = _outer_diameter(hole) / 2.0
            if min(x_mm, y_mm, width - x_mm, height - y_mm) <= radius:
                problems.append(
                    f"孔 {hole.get('id')} 位于 ({x_mm}, {y_mm})，外径 {_outer_diameter(hole)}mm，"
                    f"超出了板料范围 {width}x{height}mm（原点在左下角）。"
                )
    elif base.get("type") == "cylinder":
        diameter = base["diameter_mm"]
        radius_base = diameter / 2.0
        for hole in holes:
            x_mm, y_mm = hole["position_mm"][0], hole["position_mm"][1]
            distance = math.hypot(x_mm, y_mm)
            if distance + _outer_diameter(hole) / 2.0 >= radius_base:
                problems.append(
                    f"孔 {hole.get('id')} 中心距轴心 {distance:.3f}mm，超出圆柱半径 {radius_base}mm。"
                )
    return problems


def _hole_center_m(hole):
    """孔中心（规格中的 mm）转 SolidWorks API 需要的米。"""
    return (mm(hole["position_mm"][0]), mm(hole["position_mm"][1]))


def _create_hole(model, hole):
    """
    按孔类型分派到 sw_hole_features 的创建函数。

    注意：这些函数的长度参数都期望**米**，而规格统一用毫米，因此这里必须显式
    换算——把毫米直接传进去会得到 1000 倍大的草图，SolidWorks 会静默拒绝切除
    （表现为"创建成功但特征不存在"），实测把 100mm 的板撑到 13300mm。

    函数通过本模块的属性查找，而不是在导入期绑定：这样既便于单独替换某一种孔
    的行为做测试，也避免模块导入顺序影响实际调用的实现。
    """
    hole_type = hole.get("type")
    hole_name = hole.get("id", "孔")

    if hole_type == "through":
        return create_through_hole(
            model,
            center=_hole_center_m(hole),
            diameter=mm(hole["diameter_mm"]),
            name=hole.get("id", "通孔"),
        )
    if hole_type == "blind":
        return create_blind_hole(
            model,
            center=_hole_center_m(hole),
            diameter=mm(hole["diameter_mm"]),
            depth=mm(hole["depth_mm"]),
            name=hole_name,
        )
    if hole_type == "counterbore":
        return create_counterbore_hole(
            model,
            center=_hole_center_m(hole),
            hole_diameter=mm(hole["diameter_mm"]),
            counterbore_diameter=mm(hole["counterbore_diameter_mm"]),
            counterbore_depth=mm(hole["counterbore_depth_mm"]),
            name=hole_name,
        )
    if hole_type == "countersink":
        return create_countersink_hole(
            model,
            center=_hole_center_m(hole),
            hole_diameter=mm(hole["diameter_mm"]),
            countersink_diameter=mm(hole["countersink_diameter_mm"]),
            included_angle_deg=hole.get("angle_deg", 90.0),
            name=hole_name,
        )
    raise ValueError(f"不支持的孔类型: {hole_type!r}")


def build_from_spec(model, spec: Dict[str, Any], apply_fillets=True, verify_geometry=True):
    """
    按设计规格构建零件。

    参数:
        model: 新建的空白 IModelDoc2 零件文档。
        spec: **已通过 validate_design_spec 校验**的归一化规格
            （即校验结果中的 "normalized"）。
        apply_fillets: 是否执行 fillets 段。倒角/圆角失败时只记录警告，
            不回滚已建好的实体——几何失败通常是参数问题，用户需要看到
            已经建成的部分来定位。
        verify_geometry: 是否回读几何并与 verify 段比对。

    返回:
        dict：status / steps / warnings / errors / verification / measurements。
    """
    steps: List[Dict[str, Any]] = []
    warnings: List[str] = []
    errors: List[str] = []

    base = spec.get("base") or {}
    requested = spec.get("holes") or []
    holes = []
    actual_hole_count = 0

    def failure():
        return {"status": "error", "steps": steps, "warnings": warnings, "errors": errors,
                "hole_count_requested": len(holes), "hole_count_created": actual_hole_count,
                "verification": {"status": "skipped", "checks": []}}

    # 先计算完整孔位用于预检，绝不把规则阵列改成按坐标逐个切除。
    try:
        holes = expand_hole_patterns(requested)
        errors.extend(validate_holes_inside_base(holes, base))
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        errors.append(f"孔位预检失败: {exc}")
    if errors:
        steps.append({"step": "holes", "ok": False, "reason": "孔位预检未通过，未开始建模"})
        return failure()

    base_quality = None
    try:
        feature, base_quality, base_errors = _create_base(model, base)
        errors.extend(base_errors)
        if feature is None and not base_errors and base.get("type") != "none":
            errors.append("基础实体创建失败：特征未生成。请检查模板是否可用。")
        if feature is not None:
            if not model.ForceRebuild3(False):
                errors.append("基础实体重建失败")
            if not _feature_name(feature, None):
                errors.append("基础实体特征名无法回读")
    except Exception as exc:
        feature = None
        errors.append(f"基础实体创建失败: {exc}")
    steps.append({"step": "base", "type": base.get("type"), "sketch_quality": base_quality,
                  "feature": _feature_name(feature, None) if feature else None, "ok": not errors})
    if errors:
        return failure()

    for hole in requested:
        positions = expand_hole_patterns([hole])
        seed = dict(positions[0], id=hole.get("id", "孔"))
        entry = {"step": "hole", "id": seed["id"], "type": seed["type"],
                 "position_mm": seed["position_mm"], "diameter_mm": seed["diameter_mm"],
                 "ok": False}
        steps.append(entry)
        try:
            # 先确定能否选到同轴面。母孔会改变拓扑，切除后再获取一次有效引用。
            pattern = hole.get("pattern", {})
            if pattern.get("type") == "circular" and not pattern.get("axis_name"):
                _circular_axis(model, hole["position_mm"])
            result = _create_hole(model, seed)
            names = (result or {}).get("feature_names") or ()
            if not names or not all(isinstance(name, str) and name.strip() for name in names):
                raise RuntimeError("未成功创建或无法回读特征名称")
            entry.update(feature=names[0], feature_names=list(names), evidence=result)
            if "pattern" in hole:
                if len(names) != 1:
                    raise RuntimeError("原生阵列需要单一母孔特征")
                entry["pattern"] = _build_pattern(model, hole, positions, names[0])
            else:
                actual_hole_count += 1
            entry["ok"] = True
        except Exception as exc:
            errors.append(f"孔 {seed['id']} 创建失败: {exc}")
            return failure()

    # ---- 圆角 ----
    # 循环变量名必须是 fillet_spec：用 `fillet` 会遮蔽上面 import 的 fillet 函数，
    # 使 fillet(model, radius) 变成调用一个 dict（'dict' object is not callable）。
    fillet_results = []
    if apply_fillets and spec.get("fillets"):
        for index, fillet_spec in enumerate(spec["fillets"]):
            radius_mm = fillet_spec.get("radius_mm")
            if radius_mm is None:
                continue
            edge_spec = {
                "axis": fillet_spec.get("axis", "z"),
                "convex_only": bool(fillet_spec.get("convex_only")),
                "concave_only": bool(fillet_spec.get("concave_only")),
            }
            selection = select_edges(model, edge_spec)
            entry = {
                "step": "fillet",
                "index": index,
                "radius_mm": radius_mm,
                "selected_count": selection.get("selected_count", 0),
                "ok": False,
            }
            if selection.get("status") != "ok":
                warnings.append(
                    f"圆角 {index}: 未选中任何边线（条件 {edge_spec}）；已跳过该圆角。"
                    f"可用 solidworks_list_edges 查看模型边线。"
                )
                fillet_results.append(entry)
                steps.append(entry)
                try:
                    model.ClearSelection2(True)
                except Exception:
                    pass
                continue
            try:
                created = fillet(model, mm(radius_mm))
                entry["ok"] = created is not None
                entry["feature"] = _feature_name(created, None)
                if created is None:
                    warnings.append(f"圆角 {index}: 选中了 {entry['selected_count']} 条边但特征未生成，"
                                    "通常是半径过大导致自交。")
            except Exception as exc:
                entry["error"] = str(exc)
                warnings.append(f"圆角 {index} 失败: {exc}")
            finally:
                try:
                    model.ClearSelection2(True)
                except Exception:
                    pass
            fillet_results.append(entry)
            steps.append(entry)

    if any("pattern" in item for item in requested):
        # 不论是否请求其它几何测量，原生阵列都必须通过孔位和孔数复核。
        try:
            if not model.ForceRebuild3(False):
                raise RuntimeError("阵列模型重建失败")
            checks = _verify_pattern_geometry(model, holes, base)
            steps.append({"step": "pattern_verification", "ok": True, "evidence": checks})
            actual_hole_count = len(holes)
        except Exception as exc:
            errors.append(f"阵列验收失败: {exc}")
            steps.append({"step": "pattern_verification", "ok": False})
            return failure()

    # ---- 回读与验证 ----
    measurements: Dict[str, Any] = {}
    verification: Dict[str, Any] = {"status": "skipped", "checks": []}
    if verify_geometry:
        expected = spec.get("verify") or {}
        try:
            if not model.ForceRebuild3(False):
                raise RuntimeError("ForceRebuild3 返回失败")
        except Exception as exc:
            errors.append(f"最终重建失败: {exc}")
            return failure()
        try:
            if expected.get("envelope_mm"):
                bounding = sw_measure.collect_exact_part_bounding_box(model)
            else:
                bounding = sw_measure.collect_bounding_box(model)
        except Exception as exc:
            bounding = {"errors": [f"包围盒回读失败: {exc}"]}
        try:
            mass = sw_measure.collect_mass_properties(model)
        except Exception as exc:
            mass = {"errors": [f"质量属性回读失败: {exc}"]}

        measurements = {
            "bounding_box": {key: value for key, value in bounding.items() if key != "errors"},
            "mass_properties": {
                key: value for key, value in mass.items()
                if key in {"mass_g", "volume_mm3", "surface_area_mm2", "material", "material_assigned"}
            },
            "errors": list(bounding.get("errors") or []) + list(mass.get("errors") or []),
        }

        actual = {
            "envelope_mm": bounding.get("size_mm"),
            "hole_count": actual_hole_count,
            "mass_g": mass.get("mass_g"),
        }
        verification = compare_verification(actual, expected)
        if verification["status"] == "warn":
            warnings.append(f"几何验收未通过: {verification['failed']}")
        for error in measurements["errors"]:
            warnings.append(error)

    status = "ok"
    if errors:
        status = "error"
    elif warnings:
        status = "warn"

    return {
        "status": status,
        "steps": steps,
        "hole_count_requested": len(holes),
        "hole_count_created": actual_hole_count,
        "fillet_results": fillet_results,
        "warnings": warnings,
        "errors": errors,
        "measurements": measurements,
        "verification": verification,
    }
