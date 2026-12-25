"""@brief SolidWorks 复杂孔、复合孔和半圆端槽的稳定草图切除封装。"""

from __future__ import annotations

import math
import json
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from typing import Iterable, Sequence

try:
    from .sw_connect import get_com_member
    from .sw_sketch_quality import fully_define_sketch
    from .sw_part import _select_com_object, extrude_cut, sketch, sketch_circle, sketch_slot
except ImportError:
    from sw_connect import get_com_member
    from sw_sketch_quality import fully_define_sketch
    from sw_part import _select_com_object, extrude_cut, sketch, sketch_circle, sketch_slot


class HoleProfileError(RuntimeError):
    """Stop on a rejected profile, retaining the name of the failed sketch."""

    code = "SW_HOLE_PROFILE_REJECTED"

    def __init__(self, plane, ref, cause):
        self.diagnostics = {"stage": "profile", "plane_name": str(plane), "sketch_name": str(ref),
                            "cut_attempted_for_this_profile": False}
        super().__init__(f"草图 {ref} 校验失败: {cause}")


@contextmanager
def _profile(model, plane):
    with sketch(model, plane) as ref:
        try:
            yield ref
        except Exception as exc:
            raise HoleProfileError(plane, ref, exc) from exc


class HoleFeatureCreationError(RuntimeError):
    """切除返回空时提供只读诊断，不改变方向或重复执行写操作。"""

    code = "SW_HOLE_NOT_CREATED"
    stage = "cut"

    def __init__(self, feature_name, diagnostics):
        self.diagnostics = diagnostics
        super().__init__(f"SolidWorks 未创建特征: {feature_name}; "
                         f"diagnostics={json.dumps(diagnostics, ensure_ascii=False)}")


def _failed_cut_diagnostics(model, sketch_ref, plane_name, depth, direction=True):
    """尽力回读失败后的状态；字段读取失败不能覆盖原始创建失败。"""
    result = {"operation": "FeatureCut4", "state": "after_failed_cut",
              "plane_name": str(plane_name), "sketch_name": str(sketch_ref),
              "depth_m": depth, "direction_reversed": bool(direction), "both_directions": False}
    reads = {
        "selection_count": lambda: int(get_com_member(model.SelectionManager, "GetSelectedObjectCount2", -1)),
        "editing_sketch": lambda: get_com_member(model.SketchManager, "ActiveSketch") is not None,
        "solid_body_count": lambda: len(get_com_member(model, "GetBodies2", 0, False) or []),
        "sketch_segment_count": lambda: len(get_com_member(sketch_ref.sketch, "GetSketchSegments") or []),
        "sketch_contour_count": lambda: len(get_com_member(sketch_ref.sketch, "GetSketchContours") or []),
    }
    for key, read in reads.items():
        try:
            result[key] = read()
        except Exception:
            result[key] = None
    return result


@dataclass(frozen=True)
class HoleFeatureEvidence:
    """@brief 创建侧参数证据；长度统一使用米。"""

    feature_kind: str
    center_m: tuple[float, float]
    diameter_m: float
    depth_m: float | None
    through: bool
    plane_name: str
    feature_names: tuple[str, ...]
    counterbore_diameter_m: float | None = None
    counterbore_depth_m: float | None = None
    countersink_diameter_m: float | None = None
    countersink_angle_deg: float | None = None
    reverse_direction: bool = False
    semantic_id: str = ""
    sketch_quality: tuple[dict, ...] = ()

    def to_dict(self) -> dict:
        """@brief 返回可序列化证据，并附加毫米值。"""
        value = asdict(self)
        value["fully_defined"] = _all_verified(self.sketch_quality)
        value["center_mm"] = [round(item * 1000.0, 6) for item in self.center_m]
        for key in ("diameter_m", "depth_m", "counterbore_diameter_m", "counterbore_depth_m", "countersink_diameter_m"):
            if value.get(key) is not None:
                value[key.replace("_m", "_mm")] = round(value[key] * 1000.0, 6)
        return value


def _positive(name: str, value: float) -> float:
    """@brief 校验正有限长度。"""
    number = float(value)
    if not math.isfinite(number) or number <= 0.0:
        raise ValueError(f"{name} 必须是正有限值，单位为米")
    return number


def _center(center: Sequence[float]) -> tuple[float, float]:
    """@brief 校验二维孔中心坐标。"""
    if len(center) != 2:
        raise ValueError("center 必须包含两个草图平面坐标，单位为米")
    values = (float(center[0]), float(center[1]))
    if not all(math.isfinite(value) for value in values):
        raise ValueError("center 必须是有限值")
    return values


def _feature_name(feature, label: str, *, rename_features=False) -> str:
    """Keep the native name unless explicitly asked. Never invent a lookup key."""
    if feature is None:
        raise RuntimeError(f"SolidWorks 未创建特征: {label}")
    if rename_features:
        feature.Name = label
    actual = str(get_com_member(feature, "Name") or "")
    if not actual.strip():
        raise RuntimeError(f"已创建特征但名称回读失败，请检查现有特征后再继续: {label}")
    if rename_features and actual != label:
        raise RuntimeError(f"已创建特征但改名未生效: {actual!r}，期望 {label!r}")
    return actual


def _all_verified(records):
    return bool(records) and all(record["status"] == "pass" for record in records)


def _define_profile(model, sketch_ref, enabled):
    if not enabled:
        return {"sketch_name": str(sketch_ref), "status": "skipped"}
    record = fully_define_sketch(model)
    if record.get("status") != "pass":
        raise RuntimeError(f"草图 {sketch_ref} 未通过约束检查，已停止切除: {record}")
    return {**record, "sketch_name": str(sketch_ref)}


# Metres. A new sketch may silently snap to existing geometry during creation.
_GEOMETRY_TOLERANCE = 1e-8


def _xy(point):
    return tuple(float(get_com_member(point, axis)) for axis in ("X", "Y"))


def verify_circle_profile(segment, center, diameter, quality, concentric=False):
    """Verify the solved local coordinates, size and actual dimensional control."""
    point = get_com_member(segment, "GetCenterPoint2", default=None)
    if point is None:
        # Some wrappers expose only ISketchSegment, not ISketchArc.
        curve = get_com_member(segment, "GetCurve")
        values = get_com_member(curve, "CircleParams")
        actual, size = (float(values[0]), float(values[1])), 2 * float(values[6])
    else:
        actual, size = _xy(point), 2 * float(get_com_member(segment, "GetRadius"))
    if not (math.dist(actual, center) <= _GEOMETRY_TOLERANCE
            and abs(size - diameter) <= _GEOMETRY_TOLERANCE):
        raise RuntimeError(f"约束后孔位或孔径偏移，已停止切除: {actual}, Ø{size} m")
    # swConstraintType_RADIUS=3, DIAMETER=15, CONCENTRIC=10.
    sizes = [name for name in quality["driving_dimensions"]
             if quality["dimension_relation_types"].get(name) in (3, 15)]
    if not sizes:
        raise RuntimeError("孔缺少可验证的半径或直径驱动尺寸，已停止切除")
    locations = [name for name in quality["driving_dimensions"] if name not in sizes]
    # A point at the origin has no independent offsets. A second counterbore
    # circle inherits both coordinates from its pilot, never dimension it twice.
    expected_offsets = 0 if concentric else sum(abs(value) > _GEOMETRY_TOLERANCE for value in center)
    if len(locations) < expected_offsets:
        raise RuntimeError(f"孔位驱动尺寸不足，需至少 {expected_offsets} 个独立偏移量，已停止切除")
    if concentric and 10 not in quality["relation_types"]:
        raise RuntimeError("未回读到沉孔与底孔的同心关系，已停止沉孔切除")
    quality.update(solved_center_m=actual, solved_diameter_m=size, size_dimensions=sizes,
                   position_dimensions=locations, concentric_to_pilot=concentric)


def verify_slot_profile(segments, start, end, width, quality):
    """Check that solving the slot did not move its two ends or resize it."""
    actual_width = float(get_com_member(segments, "Width"))
    ends = [_xy(pt) for pt in get_com_member(segments, "GetSlotPoints") or []]
    if not (abs(actual_width - width) <= _GEOMETRY_TOLERANCE and all(
            any(math.dist(point, xy) <= _GEOMETRY_TOLERANCE for xy in ends)
            for point in (start, end))):
        raise RuntimeError("约束后槽宽或槽位置偏移，已停止切除")
    quality.update(solved_width_m=actual_width, solved_slot_points_m=ends)


def _constrain_to_pilot(model, segment, edge):
    """Reference the pilot entrance edge instead of repeating its XY dimensions."""
    model.ClearSelection2(True)
    try:
        if not _select_com_object(segment) or not _select_com_object(edge, append=True):
            raise RuntimeError("无法选中沉孔轮廓及底孔圆边，已停止沉孔切除")
        model.SketchAddConstraints("sgCONCENTRIC")
    finally:
        model.ClearSelection2(True)


def _circle_cut(model, plane_name, center, diameter, depth, feature_name, reverse_direction,
                *, rename_features, fully_define, pilot_edge=None):
    """Create and verify the sketch before cutting. Return the resolved name and evidence."""
    direction = not reverse_direction
    with _profile(model, plane_name) as sketch_name:
        segment = sketch_circle(model, center[0], center[1], diameter / 2.0)
        if segment is None:
            raise RuntimeError(f"创建圆草图失败: {feature_name}")
        if pilot_edge is not None:
            _constrain_to_pilot(model, segment, pilot_edge)
        quality = _define_profile(model, sketch_name, fully_define)
        if fully_define:
            verify_circle_profile(segment, center, diameter, quality, pilot_edge is not None)
    feature = extrude_cut(model, sketch_name, depth, direction=direction)
    if feature is None:
        raise HoleFeatureCreationError(feature_name,
            _failed_cut_diagnostics(model, sketch_name, plane_name, depth, direction))
    return _feature_name(feature, feature_name, rename_features=rename_features), quality


def _entry_point_3d(plane_name: str, center: tuple[float, float]) -> tuple[float, float, float]:
    """@brief 把标准基准面的二维坐标映射到入口平面三维点。"""
    normalized = str(plane_name).strip().lower()
    if "top" in normalized or "上视" in normalized:
        return center[0], 0.0, center[1]
    if "right" in normalized or "右视" in normalized:
        return 0.0, center[0], center[1]
    return center[0], center[1], 0.0


def _find_hole_entry_edge(model, plane_name: str, center: tuple[float, float], radius: float, tolerance=1e-6):
    """@brief 按圆心和半径寻找通孔在草图基准面一侧的圆边。"""
    target = _entry_point_3d(plane_name, center)
    candidates = []
    for body in get_com_member(model, "GetBodies2", 0, False) or []:
        for face in get_com_member(body, "GetFaces") or []:
            for edge in get_com_member(face, "GetEdges") or []:
                try:
                    curve = get_com_member(edge, "GetCurve")
                    if curve is None or not bool(get_com_member(curve, "IsCircle")):
                        continue
                    params = list(get_com_member(curve, "CircleParams") or [])
                    if len(params) < 7 or abs(float(params[6]) - radius) > tolerance:
                        continue
                    distance = math.dist([float(value) for value in params[:3]], target)
                    candidates.append((distance, edge))
                except Exception:
                    continue
    if not candidates:
        raise RuntimeError("无法按圆心和半径找到沉头孔入口圆边")
    candidates.sort(key=lambda item: item[0])
    if candidates[0][0] > max(tolerance * 10.0, 1e-5):
        raise RuntimeError(f"找到的圆边偏离沉头入口位置: {candidates[0][0] * 1000.0:.3f} mm")
    return candidates[0][1]


def _chamfer_hole_entry(model, plane_name, center, hole_diameter, countersink_diameter, half_angle_rad, feature_name, *, rename_features):
    """@brief 选择通孔入口圆边并创建角度/距离倒角。"""
    edge = _find_hole_entry_edge(model, plane_name, center, hole_diameter / 2.0)
    model.ClearSelection2(True)
    if not _select_com_object(edge, append=False, mark=0):
        raise RuntimeError(f"选择沉头孔入口圆边失败: {feature_name}")
    radial_distance = (countersink_diameter - hole_diameter) / 2.0
    feature = model.FeatureManager.InsertFeatureChamfer(
        4, 1, radial_distance, half_angle_rad, 0.0, 0.0, 0.0, 0.0
    )
    model.ClearSelection2(True)
    return _feature_name(feature, feature_name, rename_features=rename_features)


def create_blind_hole(model, center, diameter, depth, plane_name="Front Plane", name="盲孔",
                      reverse_direction=False, *, rename_features=False, fully_define=True) -> dict:
    """@brief 创建定深盲孔，并返回创建参数证据。"""
    center = _center(center)
    diameter = _positive("diameter", diameter)
    depth = _positive("depth", depth)
    feature_name, quality = _circle_cut(
        model, plane_name, center, diameter, depth, name, reverse_direction,
        rename_features=rename_features, fully_define=fully_define,
    )
    return HoleFeatureEvidence("blind", center, diameter, depth, False, plane_name, (feature_name,),
                               reverse_direction=bool(reverse_direction), semantic_id=name,
                               sketch_quality=(quality,)).to_dict()


def create_through_hole(model, center, diameter, plane_name="Front Plane", name="通孔",
                        reverse_direction=False, *, rename_features=False, fully_define=True) -> dict:
    """@brief 创建完全贯穿圆孔，并返回创建参数证据。"""
    center = _center(center)
    diameter = _positive("diameter", diameter)
    feature_name, quality = _circle_cut(
        model, plane_name, center, diameter, 0.0, name, reverse_direction,
        rename_features=rename_features, fully_define=fully_define,
    )
    return HoleFeatureEvidence("through", center, diameter, None, True, plane_name, (feature_name,),
                               reverse_direction=bool(reverse_direction), semantic_id=name,
                               sketch_quality=(quality,)).to_dict()


def create_counterbore_hole(
    model,
    center,
    hole_diameter,
    counterbore_diameter,
    counterbore_depth,
    plane_name="Front Plane",
    name="沉孔",
    reverse_direction=False,
    *,
    rename_features=False,
    fully_define=True,
) -> dict:
    """@brief 创建通孔加同轴圆柱沉孔的两级复合孔。"""
    center = _center(center)
    hole_diameter = _positive("hole_diameter", hole_diameter)
    counterbore_diameter = _positive("counterbore_diameter", counterbore_diameter)
    counterbore_depth = _positive("counterbore_depth", counterbore_depth)
    if counterbore_diameter <= hole_diameter:
        raise ValueError("counterbore_diameter 必须大于 hole_diameter")
    through_name, quality = _circle_cut(
        model, plane_name, center, hole_diameter, 0.0, f"{name}_通孔", reverse_direction,
        rename_features=rename_features, fully_define=fully_define,
    )
    pilot_edge = _find_hole_entry_edge(model, plane_name, center, hole_diameter / 2.0) if fully_define else None
    recess_name, recess_quality = _circle_cut(
        model, plane_name, center, counterbore_diameter, counterbore_depth, f"{name}_沉孔",
        reverse_direction, rename_features=rename_features, fully_define=fully_define, pilot_edge=pilot_edge,
    )
    return HoleFeatureEvidence(
        "counterbore", center, hole_diameter, None, True, plane_name, (through_name, recess_name),
        semantic_id=name, sketch_quality=(quality, recess_quality),
        counterbore_diameter_m=counterbore_diameter,
        counterbore_depth_m=counterbore_depth,
        reverse_direction=bool(reverse_direction),
    ).to_dict()


def create_countersink_hole(
    model,
    center,
    hole_diameter,
    countersink_diameter,
    included_angle_deg=90.0,
    plane_name="Front Plane",
    name="沉头孔",
    reverse_direction=False,
    *,
    rename_features=False,
    fully_define=True,
) -> dict:
    """@brief 创建通孔加锥形沉头；角度为沉头包含角，reverse_direction 只作用于通孔切除。"""
    center = _center(center)
    hole_diameter = _positive("hole_diameter", hole_diameter)
    countersink_diameter = _positive("countersink_diameter", countersink_diameter)
    angle = float(included_angle_deg)
    if countersink_diameter <= hole_diameter:
        raise ValueError("countersink_diameter 必须大于 hole_diameter")
    if not math.isfinite(angle) or not 10.0 <= angle < 170.0:
        raise ValueError("included_angle_deg 必须在 [10, 170) 范围内")
    half_angle = math.radians(angle / 2.0)
    through_name, quality = _circle_cut(
        model, plane_name, center, hole_diameter, 0.0, f"{name}_通孔", reverse_direction,
        rename_features=rename_features, fully_define=fully_define,
    )
    sink_name = _chamfer_hole_entry(
        model, plane_name, center, hole_diameter, countersink_diameter, half_angle, f"{name}_锥面",
        rename_features=rename_features,
    )
    return HoleFeatureEvidence(
        "countersink", center, hole_diameter, None, True, plane_name, (through_name, sink_name),
        semantic_id=name, sketch_quality=(quality,),
        countersink_diameter_m=countersink_diameter,
        countersink_angle_deg=angle,
        reverse_direction=bool(reverse_direction),
    ).to_dict()


def create_semicircular_slot(
    model,
    start,
    end,
    width,
    depth=0.0,
    plane_name="Front Plane",
    name="半圆端槽",
    reverse_direction=False,
    *,
    rename_features=False,
    fully_define=True,
) -> dict:
    """@brief 创建两端为半圆的直槽；depth=0 表示贯穿。"""
    start = _center(start)
    end = _center(end)
    width = _positive("width", width)
    depth = 0.0 if float(depth) == 0.0 else _positive("depth", depth)
    if math.dist(start, end) <= 1e-12:
        raise ValueError("槽起点和终点不能重合")
    with _profile(model, plane_name) as sketch_name:
        segments = sketch_slot(model, start[0], start[1], end[0], end[1], width / 2.0)
        if segments is None:
            raise RuntimeError(f"创建半圆端槽草图失败: {name}")
        quality = _define_profile(model, sketch_name, fully_define)
        if fully_define:
            verify_slot_profile(segments, start, end, width, quality)
    feature_name = _feature_name(
        extrude_cut(model, sketch_name, depth, direction=not reverse_direction), name,
        rename_features=rename_features,
    )
    return {
        "feature_kind": "semicircular_slot",
        "semantic_id": name,
        "sketch_quality": [quality],
        "fully_defined": _all_verified([quality]),
        "start_m": list(start),
        "end_m": list(end),
        "start_mm": [round(value * 1000.0, 6) for value in start],
        "end_mm": [round(value * 1000.0, 6) for value in end],
        "width_m": width,
        "width_mm": round(width * 1000.0, 6),
        "depth_m": None if depth == 0.0 else depth,
        "depth_mm": None if depth == 0.0 else round(depth * 1000.0, 6),
        "through": depth == 0.0,
        "plane_name": plane_name,
        "feature_names": [feature_name],
        "reverse_direction": bool(reverse_direction),
    }


def create_hole_pattern(model, positions: Iterable[Sequence[float]], creator, *,
                        rename_features=False, fully_define=True, **kwargs) -> list[dict]:
    """@brief 按显式孔位逐个创建孔；creator 为本模块任一孔创建函数。"""
    evidence = []
    for index, position in enumerate(positions, start=1):
        item_kwargs = dict(kwargs)
        base_name = str(item_kwargs.pop("name", "孔"))
        evidence.append(creator(model, position, name=f"{base_name}_{index}",
                                rename_features=rename_features, fully_define=fully_define, **item_kwargs))
    if not evidence:
        raise ValueError("positions 至少包含一个孔位")
    return evidence
