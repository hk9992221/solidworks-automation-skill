"""Native metric Advanced Hole feature for one planar entry face of a solid part.

API references: IFeatureManager.AdvancedHole2, IAdvancedHoleElementData and
Create Advanced Hole Feature Example (VBA). Public units are mm and degrees.
"""
from __future__ import annotations

import math
from functools import lru_cache

if __package__:
    from .advanced_hole_spec import validate_advanced_hole
    from .sw_connect import (VARIANT, create_empty_dispatch_variant, get_com_member as read,
                             pythoncom, win32com_client)
    from .sw_hole_standards import STANDARD_IDS, fastener_id
    from .sw_hole_wizard import _feature_type, _local_points, _location_feature, _dimension_locations, _cosmetic_threads
    from .sw_sketch_quality import inspect_sketch
else:
    from advanced_hole_spec import validate_advanced_hole
    from sw_connect import (VARIANT, create_empty_dispatch_variant, get_com_member as read,
                            pythoncom, win32com_client)
    from sw_hole_standards import STANDARD_IDS, fastener_id
    from sw_hole_wizard import _feature_type, _local_points, _location_feature, _dimension_locations, _cosmetic_threads
    from sw_sketch_quality import inspect_sketch


# swAdvWzdGeneralHoleTypes_e is NOT swWzdGeneralHoleTypes_e.
_ELEMENTS = {
    "counterbore": (0, "ICounterboreElementData"),
    "countersink": (1, "ICountersinkElementData"),
    "straight": (2, "IStraightElementData"),
    "tapped": (3, "IStraightTapElementData"),
}
_END = {"blind": 0, "through_all": 1, "up_to_next": 11}
_OVERRIDE = {"counterbore", "countersink"}
# swStraightTapHoleCustomSizing_e. The physical path starts from an unannotated pilot.
_TAP_SIZING = {"cosmetic": 1, "modeled": 0}
_TOL_M = 1e-6
_TOL_MM = _TOL_M * 1000


def _require(condition, message):
    if not condition:
        raise RuntimeError(message)


def _thread_api():
    if __package__:
        from . import sw_modeled_thread
    else:
        import sw_modeled_thread
    return sw_modeled_thread


def _thread_plan(spec):
    """Resolve all section starts in model space before creating the base feature."""
    near, far = spec["near_side"], spec["far_side"]
    _require(not any(e["kind"] == "tapered_tap" for e in near + far),
             "尚不支持锥管螺纹，未创建高级孔")
    if spec["thread_representation"] == "cosmetic":
        return []  # Native annotation is part of the element, independent of Thread profiles.
    positions, normal, thickness = spec["positions_mm"], spec["near_normal"], spec["thickness_mm"]
    jobs = []
    for stack, sign in ((near, 1), (far, -1)):
        offset = 0.0
        for index, section in enumerate(stack):
            if section["kind"] == "tapped":
                metric = _thread_api().resolve_metric(section["size"])
                _require(abs(section["diameter_mm"] - metric["drill_mm"]) <= _TOL_MM,
                         f'{metric["size"]} 需要直径 {metric["drill_mm"]} mm 的攻丝底孔')
                if index:
                    _require(abs(section["diameter_mm"] - stack[index-1]["diameter_mm"]) > _TOL_MM,
                             "攻丝段与前段等径，缺少独立的螺纹起始圆边")
                station = offset if sign == 1 else thickness - offset
                depth = section["depth_mm"]
                if depth is None and thickness is not None:
                    depth = thickness - offset - sum(e["depth_mm"] for e in far)
                    _require(depth > 0, "攻丝段长度无效")
                jobs.append(dict(points_mm=[[v - station*n for v, n in zip(p, normal)] for p in positions],
                                 outward=[sign*n for n in normal], spec=metric, depth_mm=depth))
            offset += section["depth_mm"] or 0
    if jobs:
        widest = max(job["spec"]["nominal_mm"] for job in jobs)
        for i, p in enumerate(positions):
            _require(all(math.dist(p, other) > widest for other in positions[:i]),
                     "孔距不足，实体螺纹可能相交")
    return jobs


@lru_cache(maxsize=1)
def _element_iids():
    """Read interface IDs once. Never cache a document, element or apartment-bound object."""
    if __package__:
        from .sw_capability_probe import TYPELIB_PATTERNS, _find_typelib
    else:
        from sw_capability_probe import TYPELIB_PATTERNS, _find_typelib
    path = _find_typelib(TYPELIB_PATTERNS["solidworks_core"])
    if not path:
        return {}
    library = pythoncom.LoadTypeLib(str(path))
    wanted = {item[1] for item in _ELEMENTS.values()} | {"IAdvancedHoleElementData"}
    result = {}
    for i in range(library.GetTypeInfoCount()):
        name = library.GetDocumentation(i)[0]
        if name in wanted:
            result[name] = library.GetTypeInfo(i).GetTypeAttr()[0]
    return result


def _cast(obj, interface):
    """SW2024 element dispatch objects may expose no type info to makepy."""
    raw = getattr(obj, "_oleobj_", None)
    if raw is None:  # already bound adapter
        return obj
    if hasattr(raw, "QueryInterface"):
        iid = _element_iids().get(interface)
        if iid is not None:
            typed = raw.QueryInterface(iid, pythoncom.IID_IDispatch)
            return win32com_client.dynamic.Dispatch(typed)
    return win32com_client.CastTo(obj, interface)


def _element(extension, spec, side, group):
    kind = spec["kind"]
    element_type, interface = _ELEMENTS[kind]
    standard = group["standard"]
    fastener = fastener_id(standard, kind)
    data = extension.CreateAdvancedHoleElementData(element_type)
    _require(data is not None, f"无法创建 {kind} 定义")
    data.Orientation = side
    data.Size = spec["size"]
    data.Standard = STANDARD_IDS[standard]
    data.FastenerType = fastener
    typed = _cast(data, interface)
    if kind in _OVERRIDE:
        typed.EndConditionOverride = True
    if kind == "countersink":
        typed.AngleOverride = spec["angle_deg"] is not None
        if spec["angle_deg"] is not None:
            typed.Angle = math.radians(spec["angle_deg"])
    elif kind == "tapped":
        typed.CustomSizing = _TAP_SIZING[group["thread_representation"]]
    data.DiameterOverride = True
    data.Diameter = spec["diameter_mm"] / 1000
    data.EndCondition = _END[spec["end_condition"]]
    if spec["depth_mm"] is not None:
        if kind == "tapped":
            typed.Equation = 3  # swStraightTapHoleEquation_UserDefinedValue
        data.BlindDepth = spec["depth_mm"] / 1000
    _check_element(data, spec, side, group, typed)
    return typed


def _check_element(data, spec, side, group, typed=None):
    kind = spec["kind"]
    element_type, interface = _ELEMENTS[kind]
    standard = group["standard"]
    fastener = fastener_id(standard, kind)
    if typed is None:
        data = _cast(data, "IAdvancedHoleElementData")
        typed = _cast(data, interface)
    expected = {"ElementType": element_type, "Orientation": side, "Standard": STANDARD_IDS[standard],
                "FastenerType": fastener, "EndCondition": _END[spec["end_condition"]]}
    for field, wanted in expected.items():
        value = int(read(data, field))
        _require(value == wanted, f"{kind} 的 {field} 不符，预期 {wanted}，实际 {value}")
    size = str(read(data, "Size") or "").strip()
    _require(size.casefold() == spec["size"].casefold(), f"本机 {standard} 规格不符，实际 {size!r}")
    _require(read(data, "DiameterOverride"), f"{kind} 直径覆盖未生效")
    if kind in _OVERRIDE:
        _require(read(typed, "EndConditionOverride"), f"{kind} 终止条件覆盖未生效")
    measured = {**spec, "size": size, "element_type": element_type, "fastener_type": fastener,
                "standard_id": STANDARD_IDS[standard]}
    if kind == "tapped":
        thread_representation = group["thread_representation"]
        sizing = int(read(typed, "CustomSizing"))
        _require(sizing == _TAP_SIZING[thread_representation],
                 f"直攻丝段与请求的 {thread_representation} 模式不符，实际 CustomSizing={sizing}")
        measured["custom_sizing"] = sizing
        if spec["depth_mm"] is not None:
            _require(int(read(typed, "Equation")) == 3, "直攻丝段未采用指定深度")
    for field, key in (("Diameter", "diameter_mm"), ("BlindDepth", "depth_mm")):
        if spec[key] is not None:
            value = float(read(data, field)) * 1000
            _require(value > 0 and abs(value - spec[key]) <= _TOL_MM, f"{kind} {field} 不符，实际 {value} mm")
            measured[key] = value
    if kind == "countersink" and spec["angle_deg"] is not None:
        _require(read(typed, "AngleOverride"), "锥沉头角度覆盖未生效")
        actual = math.degrees(float(read(typed, "Angle")))
        _require(abs(actual - spec["angle_deg"]) <= 1e-5, f"锥沉头角度不符，实际 {actual}°")
        measured["angle_deg"] = actual
    return measured


def _read_stacks(model, feature, spec):
    """AccessSelections rolls the feature back. Always release before reading faces."""
    data = read(feature, "GetDefinition")
    _require(data is not None and data.AccessSelections(model, create_empty_dispatch_variant()),
             "无法访问高级孔定义")
    try:
        _require(not read(data, "UseBaselineDimensions"), "高级孔深度已变为基准标注")
        output = {}
        for side, (key, label) in enumerate((("near_side", "Near"), ("far_side", "Far"))):
            expected = spec[key]
            count = int(read(data, label + "SideElementsCount"))
            _require(count == len(expected), f"{key} 孔段数不符，实际 {count}")
            items = list(read(data, "Get" + label + "SideElements") or ()) if count else []
            _require(len(items) == count, f"{key} 孔段数组长度不符")
            output[key] = [_check_element(item, request, side, spec)
                           for item, request in zip(items, expected)]
        return output
    finally:
        read(data, "ReleaseSelectionAccess")


def _points_m(spec):
    return [tuple(v / 1000 for v in point) for point in spec["positions_mm"]]


def _select(model, points, normal, mark):
    # A location pick is mandatory. Entity.Select4 discards the placement point.
    origin = tuple(p + n * 1e-4 for p, n in zip(points[0], normal))
    direction = tuple(-v for v in normal)
    _require(model.Extension.SelectByRay(*origin, *direction, _TOL_M, 2, mark == 512, mark, 0),
             f"射线未选中目标面 (mark={mark})")
    selection = model.SelectionManager
    _require(selection.GetSelectedObjectCount2(mark) == 1, "选面数量不唯一")
    face = selection.GetSelectedObject6(1, mark)
    _require(face is not None and read(read(face, "GetSurface"), "IsPlane"), "高级孔要求平面")
    _require(math.dist(normal, read(face, "Normal")) < 1e-6, "选面外法向与声明不一致")
    for point in points:
        closest = read(face, "GetClosestPointOn", *point)
        _require(closest and math.dist(point, closest[:3]) <= _TOL_M, "孔位不在指定面上或板厚不符")


def _select_faces(model, spec):
    model.ClearSelection2(True)
    normal = spec["near_normal"]
    points = _points_m(spec)
    _select(model, points, normal, 256)
    if spec["thickness_mm"] is not None:
        offset = spec["thickness_mm"] / 1000
        opposite = [tuple(x - offset * n for x, n in zip(p, normal)) for p in points]
        _select(model, opposite, tuple(-n for n in normal), 512)
        if not spec["far_side"]:
            # Optional thickness is still a geometric assertion. Leave only the
            # near face selected for the actual single-sided feature.
            model.ClearSelection2(True)
            _select(model, points, normal, 256)
    selection = model.SelectionManager
    _require(selection.GetSelectedObjectCount2(256) == 1
             and selection.GetSelectedObjectCount2(-1) == (2 if spec["far_side"] else 1),
             "创建前选面标记或数量不符")


def _prepare_call(model, spec):
    stacks = []
    for side, key in enumerate(("near_side", "far_side")):
        items = [_element(model.Extension, e, side, spec) for e in spec[key]]
        stacks.append(VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_DISPATCH, items))
    # Dynamic dispatch keeps the explicit VARIANT* out parameter. Never retry a
    # possibly successful write to probe an alternative method signature.
    manager = model.FeatureManager
    if getattr(manager, "_oleobj_", None) is not None:
        manager = win32com_client.dynamic.DumbDispatch(manager._oleobj_, "SldWorks.FeatureManager")
        manager._FlagAsMethod("AdvancedHole2")
    output = VARIANT(pythoncom.VT_BYREF | pythoncom.VT_VARIANT, None)
    return manager.AdvancedHole2, stacks, output


def _check_points(sketch, points):
    expected = _local_points(sketch, points)
    actual = [tuple(float(read(p, key)) for key in "XYZ") for p in read(sketch, "GetSketchPoints2") or ()]
    _require(len(expected) == len(actual), f"高级孔定位点数量不符，实际 {len(actual)}")
    remaining = actual.copy()
    for p in expected:
        found = next((v for v in remaining if math.dist(p, v) <= _TOL_M), None)
        _require(found is not None, f"定位点偏移，预期草图局部坐标 {p} m")
        remaining.remove(found)
    return [[v * 1000 for v in p] for p in actual]


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _geometry(feature, spec):
    """Read circular boundaries owned by this feature, relative to each entry.

    Signed depths are positive into the part. Planar annuli can share an edge
    with a wall, so collect each distinct axis/depth/diameter only once.
    """
    entries = spec["positions_mm"]
    normal = spec["near_normal"]
    rings = [set() for _ in entries]
    for face in read(feature, "GetFaces") or ():
        for edge in read(face, "GetEdges") or ():
            curve = read(edge, "GetCurve")
            if curve is None or not read(curve, "IsCircle"):
                continue
            circle = read(curve, "CircleParams")
            _require(len(circle) == 7 and all(math.isfinite(v) for v in circle) and circle[6] > 0,
                     "高级孔圆边参数异常")
            if abs(abs(_dot(circle[3:6], normal)) - 1) > 1e-6:
                continue
            for point, group in zip(entries, rings):
                delta = [p - 1000 * c for p, c in zip(point, circle)]
                depth = _dot(delta, normal)
                if math.dist(delta, [depth * n for n in normal]) <= _TOL_MM:
                    group.add((round(depth, 6), round(2000 * circle[6], 6)))
                    break

    thickness = spec["thickness_mm"]
    near, far = spec["near_side"], spec["far_side"]
    for i, group in enumerate(rings):
        def check_ring(depth, item):
            target = item["diameter_mm"]
            _require(any(abs(z - depth) <= _TOL_MM and abs(d - target) <= _TOL_MM
                         for z, d in group), f"孔位 {i+1} 缺少深度 {depth:g} mm 的预期圆边")

        check_ring(0, near[0])
        if far:
            check_ring(thickness, far[0])
        # Verify the cylindrical tap drills before the Thread cuts interrupt their circular edges.
        if all(e["kind"] in {"counterbore", "straight", "tapped"} for e in near + far):
            for stack, sign in ((near, 1), (far, -1)):
                station = 0.0 if sign == 1 else thickness
                for j, item in enumerate(stack):
                    if j == 0 or stack[j-1]["diameter_mm"] != item["diameter_mm"]:
                        check_ring(station, item)
                    if item["depth_mm"] is not None:
                        station += sign * item["depth_mm"]
                    elif thickness is not None:
                        station = thickness - sum(e["depth_mm"] for e in far)
                    else:
                        _require(any(z > station + _TOL_MM and abs(d - item["diameter_mm"]) <= _TOL_MM
                                     for z, d in group), f"孔位 {i+1} 缺少末段孔壁")
                        break
                    # Two contiguous sections of equal diameter share one
                    # wall. There may be no physical seam at their interface.
                    if j + 1 < len(stack):
                        following = stack[j+1]
                    elif far:
                        following = far[-1] if sign == 1 else near[-1]
                    else:
                        following = None
                    if following is None or following["diameter_mm"] != item["diameter_mm"]:
                        check_ring(station, item)
    return [{"position_mm": p, "rings_mm": [{"depth": z, "diameter": d} for z, d in sorted(group)]}
            for p, group in zip(entries, rings)]


def inspect_advanced_hole(model, feature, **request):
    """Inspect the native stack including cosmetic taps. Verify physical cuts separately after cutting."""
    spec = validate_advanced_hole(**request)
    _require(_feature_type(feature) == "AdvHoleWzd", "返回特征不是原生高级孔 AdvHoleWzd")
    stacks = _read_stacks(model, feature, spec)
    _require(len(read(model, "GetBodies2", 0, False) or ()) == 1, "高级孔重建后实体数异常")
    location = _location_feature(feature)
    sketch = read(location, "GetSpecificFeature2")
    positions = _check_points(sketch, _points_m(spec))
    quality = inspect_sketch(sketch, model)
    _require(quality["status"] == "pass", f"定位草图未完全定义或缺少驱动尺寸: {quality}")
    name, sketch_name = read(feature, "Name"), read(location, "Name")
    _require(name and sketch_name, "无法回读高级孔或定位草图的名称")
    geometry = _geometry(feature, spec)
    tap_count = sum(section["kind"] == "tapped" for section in spec["near_side"] + spec["far_side"])
    if tap_count:
        stacks["thread_representation"] = spec["thread_representation"]
        if spec["thread_representation"] == "cosmetic":
            stacks["cosmetic_threads"] = _cosmetic_threads(feature, len(positions) * tap_count)
    return {**stacks, "feature_name": name, "feature_type": "AdvHoleWzd", "standard": spec["standard"],
            "sketch_name": sketch_name, "sketch_positions_mm": positions, "sketch_quality": quality,
            "hole_count": len(positions), "fully_defined": True, "geometry": geometry}


def create_advanced_hole(model, *, positions_mm, near_side, far_side=(), standard="ISO",
                         near_normal=(0, 0, 1), thickness_mm=None, thread_representation="cosmetic"):
    """Create one native Advanced Hole. Straight taps are cosmetic unless explicitly modeled."""
    result = {"status": "blocked", "feature_created": False, "stage": "preflight",
              "feature_name": None, "sketch_name": None, "fully_defined": False, "retryable": False}
    selecting = False
    try:
        spec = validate_advanced_hole(positions_mm=positions_mm, near_side=near_side, far_side=far_side,
                                      standard=standard, near_normal=near_normal, thickness_mm=thickness_mm,
                                      thread_representation=thread_representation)
        jobs = _thread_plan(spec)
        _require(read(model, "GetType") == 1 and len(read(model, "GetBodies2", 0, False) or ()) == 1,
                 "仅支持单实体零件")
        _require(read(model.SketchManager, "ActiveSketch") is None, "请先退出当前草图")
        result["stage"] = "catalog"
        create, stacks, output = _prepare_call(model, spec)
        result["stage"] = "faces"
        selecting = True
        _select_faces(model, spec)
        result.update(status="review_required", stage="create", feature_created=None)
        feature = create(*stacks, False, False, False, output)
        if feature is not None:
            result.update(feature_created=True, feature_name=read(feature, "Name"))
        codes = list(output.value or ())
        result["element_results"] = codes
        _require(len(codes) == len(spec["near_side"]) + len(spec["far_side"]) and all(c == 0 for c in codes),
                 f"高级孔段返回码缺失或错误: {codes}")
        _require(feature is not None and result["feature_name"] and _feature_type(feature) == "AdvHoleWzd",
                 "未能确认 AdvHoleWzd 特征，请检查选面和各段几何")
        result["stage"] = "locate"
        location = _location_feature(feature)
        result["sketch_name"] = read(location, "Name")
        points = _points_m(spec)
        # A correct first pick creates the first defining point. Never delete a
        # point to disguise a mismatched ray pick or edit an unrelated sketch.
        _check_points(read(location, "GetSpecificFeature2"), points[:1])
        _dimension_locations(model, location, points)
        result["stage"] = "rebuild"
        _require(read(model.SketchManager, "ActiveSketch") is None and model.ForceRebuild3(False),
                 "无法退出定位草图或重建高级孔")
        result["stage"] = "verify"
        evidence = inspect_advanced_hole(model, feature, **spec)
        _require(all(evidence[k] == result[k] for k in ("feature_name", "sketch_name")),
                 "重建后特征或定位草图的名称变化")
        if jobs:
            result["stage"] = "model_threads"
            records = result["modeled_threads"] = []
            for job in jobs:
                created = _thread_api().model_threads(model, **job)
                _require(len(created) == len(points), "未完成全部孔位的实体螺纹")
                records.extend(created)
            names = {item["feature_name"] for item in records}
            _require(all(names) and len(names) == len(records) and
                     all(item["volume_removed_mm3"] > 0 for item in records), "实体螺纹特征或切除体积异常")
            _require(model.ForceRebuild3(False) and len(read(model, "GetBodies2", 0, False) or ()) == 1
                     and read(feature, "Name") == result["feature_name"], "实体螺纹重建后高级孔异常")
        result.update(evidence, status="ok", stage="complete")
    except Exception as exc:
        result["error"] = str(exc)
    finally:
        if selecting:
            try:
                model.ClearSelection2(True)
            except Exception as exc:
                result.update(status="review_required", cleanup_error=str(exc))
    if result["status"] != "ok":
        result["manual_review_required"] = True
        if result["feature_created"] is not False:
            result["suggestion"] = "可能留下部分高级孔，请检查当前零件，不要自动重试、保存或降级为切除。"
    return result
