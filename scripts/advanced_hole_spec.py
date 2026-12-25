"""Validate a planar Advanced Hole group before accessing SOLIDWORKS.

Lengths stay in millimetres. Each side is ordered from the outside in,
with blind depths measured from the start of the corresponding element.
"""
from __future__ import annotations

import math

if __package__:
    from .sw_hole_standards import STANDARD_IDS, metric_nominal_mm
else:
    from sw_hole_standards import STANDARD_IDS, metric_nominal_mm


_KINDS = ("counterbore", "countersink", "straight", "tapped", "tapered_tap")
_FIELDS = {"kind", "size", "diameter_mm", "end_condition", "depth_mm", "angle_deg"}
_PLANE_TOL_MM = 1e-6


def _number(value, field, *, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} 必须为数值")
    try:
        value = float(value)
    except OverflowError as exc:
        raise ValueError(f"{field} 超出数值范围") from exc
    if not math.isfinite(value) or (positive and value <= 0):
        raise ValueError(f"{field} 必须为有限正数" if positive else f"{field} 必须为有限数")
    return value


def _xyz(value, field):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"{field} 需要三个分量 [x, y, z]")
    return [_number(v, field) for v in value]


def _unit_normal(value):
    normal = _xyz(value, "near_normal")
    scale = max(map(abs, normal))
    if scale == 0:
        raise ValueError("near_normal 近面外法向不能为零向量")
    scaled = [v / scale for v in normal]
    length = math.hypot(*scaled)
    return [v / length for v in scaled]


def _element(item, field):
    if not isinstance(item, dict):
        raise ValueError(f"{field} 必须为孔段对象")
    extra = item.keys() - _FIELDS
    if extra:
        raise ValueError(f"{field} 包含不支持的字段 {', '.join(sorted(map(str, extra)))}")
    kind = item.get("kind")
    if kind not in _KINDS:
        raise ValueError(f"{field}.kind 必须为 {', '.join(_KINDS)} 之一")
    size = item.get("size")
    if not isinstance(size, str) or not size.strip() or "\x00" in size:
        raise ValueError(f"{field}.size 需要指定标准在本机孔库中的规格字符串")
    diameter = _number(item.get("diameter_mm"), f"{field}.diameter_mm", positive=True)
    end = item.get("end_condition", "blind")
    depth = item.get("depth_mm")
    if end not in ("blind", "through_all", "up_to_next"):
        raise ValueError(f"{field}.end_condition 不受支持")
    if end == "blind":
        depth = _number(depth, f"{field}.depth_mm", positive=True)
    elif depth is not None:
        raise ValueError(f"{field} 仅盲段可指定 depth_mm")
    angle = item.get("angle_deg")
    if angle is not None:
        if kind != "countersink":
            raise ValueError(f"{field} 仅锥沉头段可指定 angle_deg")
        angle = _number(angle, f"{field}.angle_deg", positive=True)
        if angle >= 180:
            raise ValueError(f"{field}.angle_deg 必须小于 180°")
    return dict(kind=kind, size=size.strip(), diameter_mm=diameter,
                end_condition=end, depth_mm=depth, angle_deg=angle)


def _side(items, field, minimum):
    if not isinstance(items, (list, tuple)) or not minimum <= len(items) <= 16:
        raise ValueError(f"{field} 需要 {minimum}–16 个孔段")
    return [_element(item, f"{field}[{i}]") for i, item in enumerate(items)]


def _positions(values, normal, diameter):
    if not isinstance(values, (list, tuple)) or not 1 <= len(values) <= 100:
        raise ValueError("positions_mm 需要 1–100 个近面三维孔位")
    points = []
    for i, value in enumerate(values):
        point = _xyz(value, f"positions_mm[{i}]")
        if points:
            offset = sum((p - base) * n for p, base, n in zip(point, points[0], normal))
            if not abs(offset) <= _PLANE_TOL_MM:
                raise ValueError(f"positions_mm[{i}] 偏离 near_normal 定义的近面")
        # All holes share this stack, so their widest sections occur at the
        # same axial position, even when the widest section is on the far side.
        for j, other in enumerate(points):
            if math.dist(point, other) < diameter:
                raise ValueError(f"positions_mm[{i}] 与孔位 [{j}] 重复或重叠")
        points.append(point)
    return points


def validate_advanced_hole(*, positions_mm, near_side, far_side=(), standard="ISO",
                           near_normal=(0, 0, 1), thickness_mm=None, thread_representation="cosmetic"):
    """Return a normalized, independent specification or raise ValueError.

    The caller must still check the local catalog, outward face orientation,
    solid boundaries and actual thickness against the selected part.
    """
    if not isinstance(standard, str) or standard not in STANDARD_IDS:
        raise ValueError(f"standard 必须为 {', '.join(STANDARD_IDS)} 之一")
    if thread_representation not in ("cosmetic", "modeled"):
        raise ValueError("thread_representation 必须为 cosmetic 或 modeled")
    near = _side(near_side, "near_side", 1)
    far = _side(far_side, "far_side", 0)
    elements = near + far
    if len(elements) < 2:
        raise ValueError("高级孔至少需要两个孔段")
    if any(item["end_condition"] != "blind" for item in near[:-1] + far):
        raise ValueError("near_side 除末段外及 far_side 所有孔段必须为 blind")
    if far and near[-1]["end_condition"] != "up_to_next":
        raise ValueError("双面孔的 near_side 末段必须为 up_to_next")
    if far or thickness_mm is not None:
        thickness_mm = _number(thickness_mm, "thickness_mm", positive=True)
        try:
            blind_depth = math.fsum(e["depth_mm"] for e in elements if e["end_condition"] == "blind")
        except OverflowError as exc:
            raise ValueError("盲段深度总和超出数值范围") from exc
        if blind_depth >= thickness_mm:
            raise ValueError("两侧盲段深度总和必须小于 thickness_mm")
    normal = _unit_normal(near_normal)
    widest = max(e["diameter_mm"] for e in elements)
    for section in elements:
        if section["kind"] == "tapped":
            nominal = metric_nominal_mm(section["size"])
            if nominal is not None:
                if section["diameter_mm"] >= nominal:
                    raise ValueError("攻丝底径须小于螺纹公称直径")
                widest = max(widest, math.nextafter(nominal, math.inf))
    points = _positions(positions_mm, normal, widest)
    return dict(positions_mm=points, near_side=near, far_side=far, standard=standard,
                near_normal=normal, thickness_mm=thickness_mm, thread_representation=thread_representation)
