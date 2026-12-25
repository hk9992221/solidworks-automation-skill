"""Native ISO internal threads for drilled straight bores. No cosmetic fallback."""
from __future__ import annotations

import math
import re

if __package__:
    from .sw_connect import get_com_member as read
else:
    from sw_connect import get_com_member as read

# These are the supported stock Metric Tap profiles, not a general drill formula.
# Nominal diameter -> (profile pitch and recommended pilot diameter), all mm.
_METRIC = {3: (0.5, 2.5), 4: (0.7, 3.3), 5: (0.8, 4.2), 6: (1.0, 5.0),
           8: (1.25, 6.8), 10: (1.5, 8.5), 12: (1.75, 10.2)}
_TOL = 0.001  # mm


def _require(test, message):
    if not test:
        raise RuntimeError(message)


def resolve_metric(size):
    """Resolve a supported coarse metric size without silently changing pitch."""
    match = re.fullmatch(r"M(3|4|5|6|8|10|12)(?:[x×]([0-9]+(?:\.[0-9]+)?))?", str(size).strip(), re.I)
    if not match:
        raise ValueError("当前仅支持 M3、M4、M5、M6、M8、M10、M12 公制粗牙实体内螺纹")
    nominal = int(match[1])
    pitch, drill = _METRIC[nominal]
    if match[2] and float(match[2]) != pitch:
        raise ValueError(f"M{nominal} 目前只支持螺距 {pitch:g} mm，未替换请求的螺距")
    return dict(size=f"M{nominal}x{pitch}", nominal_mm=nominal, pitch_mm=pitch, drill_mm=drill)


def _body(model):
    bodies = list(read(model, "GetBodies2", 0, False) or ())
    _require(len(bodies) == 1, "实体螺纹需要单实体零件")
    return bodies[0]


def _volume(model):
    volume = float(read(_body(model), "GetMassProperties", 1.0)[3]) * 1e9
    _require(math.isfinite(volume) and volume > 0, "无法核对螺纹切削体积")
    return volume


def _dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def _bore(model, entry, normal, drill):
    """Match both circles on the same interior cylinder, including recessed starts."""
    matches = []
    for face in read(_body(model), "GetFaces") or ():
        surface = read(face, "GetSurface")
        if not read(surface, "IsCylinder") or not read(face, "FaceInSurfaceSense"):
            continue
        p = read(surface, "CylinderParams")
        if abs(2000*p[6] - drill) > _TOL or abs(abs(_dot(p[3:6], normal)) - 1) > 1e-7:
            continue
        mouths, depths = [], []
        for edge in read(face, "GetEdges") or ():
            curve = read(edge, "GetCurve")
            if curve is None or not read(curve, "IsCircle"):
                continue
            c = read(curve, "CircleParams")
            if abs(2000*c[6] - drill) > _TOL or abs(abs(_dot(c[3:6], normal)) - 1) > 1e-7:
                continue
            delta = [x - y*1000 for x, y in zip(entry, c[:3])]
            depth = _dot(delta, normal)
            if math.dist(delta, [depth*n for n in normal]) > _TOL:
                continue
            if math.hypot(*delta) <= _TOL:
                mouths.append(edge)
            elif depth > _TOL:
                depths.append(depth)
        if len(mouths) == len(depths) == 1:
            # A partial cylinder with interrupted walls is not a simple tap drill.
            area = float(read(face, "GetArea")) * 1e6
            if math.isclose(area, math.pi * drill * depths[0], rel_tol=1e-5):
                matches.append((mouths[0], depths[0]))
    _require(len(matches) == 1, f"无法唯一确认孔位 {entry} mm 的完整 Ø{drill:g} 攻丝底孔及孔口")
    return matches[0]


def _cut(model, edge, spec, length, through):
    manager = model.FeatureManager
    data = manager.CreateDefinition(87)  # swFmSweepThread
    _require(data is not None, "无法创建原生 Thread 定义")
    read(data, "InitializeThreadData")
    model.ClearSelection2(True)
    _require(edge.Select2(False, 1), "无法选择螺纹入口圆边")
    data.Edge = edge
    data.Type = "Metric Tap"
    data.ThreadMethod = 0  # swThreadMethod_Cut
    data.EndCondition = 1 if through else 0  # revolutions / blind
    if through:
        data.Revolutions = length / spec["pitch_mm"]
    else:
        data.BlindDepth = length / 1000
    data.Size = spec["size"]
    data.PitchOverride = True
    data.Pitch = spec["pitch_mm"] / 1000
    data.DiameterOverride = False
    data.RightHanded = True
    feature = manager.CreateFeature(data)
    _require(feature is not None, "实体内螺纹切削失败，请核对 Metric Tap.SLDLFP 轮廓")
    name = read(feature, "Name")
    _require(name and model.ForceRebuild3(False), "实体内螺纹重建失败")
    return name


def _verify(model, record):
    from pathlib import PureWindowsPath

    feature = model.FeatureByName(record["feature_name"])
    _require(feature is not None, "找不到已建的实体螺纹")
    kind = read(feature, "GetTypeName2")
    if kind == "ICE":
        kind = read(feature, "GetTypeName")
    _require(kind == "SweepThread", "未找到原生 SweepThread 特征")
    data = read(feature, "GetDefinition")
    _require(PureWindowsPath(str(read(data, "Type"))).stem.casefold() == "metric tap"
             and read(data, "Size") == record["size"] and int(read(data, "ThreadMethod")) == 0
             and read(data, "RightHanded") and not read(data, "ReverseDirection"),
             "原生螺纹轮廓、切削方式或旋向不符")
    pitch = read(data, "Pitch") * 1000
    _require(read(data, "PitchOverride") and math.isclose(pitch, record["pitch_mm"], abs_tol=1e-6),
             "实体螺纹螺距不符")
    through = record["through"]
    _require(int(read(data, "EndCondition")) == int(through), "螺纹终止条件不符")
    length = pitch * read(data, "Revolutions") if through else 1000 * read(data, "BlindDepth")
    _require(math.isclose(length, record["depth_mm"], abs_tol=_TOL), "螺纹轴向长度不符")
    # Stock SweepThread produces spline faces on SW2024. Planar end caps and
    # remnants of the drill cylinder alone are insufficient evidence of a helix.
    flanks = 0
    for face in read(feature, "GetFaces") or ():
        surface = read(face, "GetSurface")
        if not any(read(surface, name) for name in ("IsPlane", "IsCylinder", "IsCone")) and read(face, "GetArea") > 0:
            flanks += 1
    _require(flanks >= 2, "未找到切削后的两侧螺旋牙面")
    return {**record, "feature_type": kind, "flank_faces": flanks, "depth_mm": length, "pitch_mm": pitch}


def verify_threads(model, records):
    """Re-read existing modeled thread features, including after save/reopen."""
    _require(records and len({r["feature_name"] for r in records}) == len(records), "螺纹特征缺失或重复")
    return [_verify(model, record) for record in records]


def model_threads(model, *, points_mm, outward, spec, depth_mm):
    """Cut one editable right-hand thread per existing bore, no retry or save."""
    through = depth_mm is None
    _require(points_mm and math.isclose(math.hypot(*outward), 1, abs_tol=1e-7), "缺少入口或单位法向")
    _require(through or (math.isfinite(depth_mm) and depth_mm > 0), "螺纹深度无效")
    records = []
    try:
        for entry in points_mm:
            # Never keep COM edges from a previous state across a rebuild.
            edge, height = _bore(model, entry, outward, spec["drill_mm"])
            length = height if through else depth_mm
            _require(length <= height + _TOL, "螺纹深度超过实际圆柱孔壁")
            before = _volume(model)
            name = _cut(model, edge, spec, length, through)
            removed = before - _volume(model)
            _require(removed > 1e-6, f"{name} 未切除实体材料")
            record = dict(feature_name=name, size=spec["size"], pitch_mm=spec["pitch_mm"],
                          depth_mm=length, through=through, position_mm=list(entry),
                          volume_removed_mm3=removed, right_handed=True)
            records.append(_verify(model, record))
        return verify_threads(model, records)
    finally:
        model.ClearSelection2(True)
