"""Native metric Hole Wizard pilot for a single planar face of a single solid part.

SW API Help: Create Hole Wizard Feature Data Object and Hole Wizard Feature
(VBA), Get and Add Sketch Points in Hole Wizard Feature (VB.NET),
swWzdHoleStandardFastenerTypes_e, swWzdHoleTypes_e. All public lengths are mm.
"""
from __future__ import annotations

import math

try:
    from .sw_hole_standards import STANDARD_IDS, fastener_id, metric_nominal_mm
    from .sw_connect import create_empty_dispatch_variant, get_com_member as read
    from .sw_sketch_quality import fully_define_sketch, inspect_sketch
except ImportError:
    from sw_hole_standards import STANDARD_IDS, fastener_id, metric_nominal_mm
    from sw_connect import create_empty_dispatch_variant, get_com_member as read
    from sw_sketch_quality import fully_define_sketch, inspect_sketch


# General kind and concrete swWzdHoleTypes_e for blind and through holes.
# "tap_drill" is internal to the explicit physical-thread route.
_KINDS = {
    "counterbore": (0, range(10, 14), range(14, 22)),
    "countersink": (1, {24, 43}, {29, 30, 44, 45}),
    "clearance": (2, {22, 23}, {25, 26, 27, 28}),
    "tap_drill": (2, {22, 23}, {25, 26, 27, 28}),
    "tapped": (4, {31, 32, 46, 47}, {33, 34, 35, 36, *range(48, 52)}),
}
_TOL_M = 1e-6


def _feature_id():
    """Read the local swFmHoleWzd enum; avoid assuming a dispatch ID or version."""
    if __package__:
        from .sw_capability_probe import _find_typelib
        from .sw_connect import pythoncom
    else:
        from sw_capability_probe import _find_typelib
        from sw_connect import pythoncom

    path = _find_typelib([r"C:\Program Files\SOLIDWORKS Corp\SOLIDWORKS*\swconst.tlb"])
    if not path:
        raise RuntimeError("找不到 swconst.tlb，请检查 SOLIDWORKS_TYPELIB_DIRS")
    library = pythoncom.LoadTypeLib(str(path))
    for index in range(library.GetTypeInfoCount()):
        if library.GetDocumentation(index)[0] != "swFeatureNameID_e":
            continue
        info = library.GetTypeInfo(index)
        for i in range(info.GetTypeAttr()[7]):  # TYPEATTR.cVars, as in pywin32 genpy
            item = info.GetVarDesc(i)
            if info.GetNames(item[0])[0] == "swFmHoleWzd":
                return int(item[1])
    raise RuntimeError("swconst.tlb 缺少 swFeatureNameID_e.swFmHoleWzd")


def _positive(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} 必须为有限正数")
    return value


def _positions(positions_mm):
    if not isinstance(positions_mm, (list, tuple)) or not 1 <= len(positions_mm) <= 100:
        raise ValueError("positions_mm 需要 1–100 个三维孔位")
    points = []
    for xyz in positions_mm:
        if not isinstance(xyz, (list, tuple)) or len(xyz) != 3:
            raise ValueError("每个孔位都必须是模型空间的 [x, y, z]，单位 mm")
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in xyz):
            raise ValueError("孔位必须为有限数")
        point = tuple(v / 1000 for v in xyz)
        if any(math.dist(point, other) <= 2 * _TOL_M for other in points):
            raise ValueError("孔位重复或无法在定位公差内区分")
        points.append(point)
    return points


def _check_spec(data, kind, size, end, *, standard="ISO", catalog=None):
    """Detect rejected sizes, substituted standards and wrong end conditions."""
    _, blind_types, through_types = _KINDS[kind]
    fastener = fastener_id(standard, kind)
    values = {key: int(read(data, key)) for key in ("Standard2", "FastenerType2", "EndCondition", "Type")}
    values["FastenerSize"] = str(read(data, "FastenerSize")).strip()
    # SW2024 may expose the numeric type only on InitializeHole, returning
    # -1 after creation. Compare the actual local catalog string, never a
    # translated constant or the feature name. Reject other numeric mismatches.
    try:
        values["FastenerType"] = str(read(data, "FastenerType", default="") or "").strip()
    except Exception:
        values["FastenerType"] = ""
    matched = values["FastenerType2"] == fastener
    # InitializeHole describes a plain tap. HoleWizard5 creates the requested
    # variant with a cosmetic thread (46/47 blind, 48..51 through).
    if kind in ("tapped", "tap_drill"):
        if not values["FastenerType"]:
            raise RuntimeError(f"本机 {standard} 孔库未返回攻丝类型，请核对精确规格名")
    if kind == "tapped":
        if catalog is not None and (values["Type"] not in (range(48, 52) if end else (46, 47))
                                    or values["FastenerType"] != catalog["FastenerType"]):
            raise RuntimeError("未能核对原生攻丝孔规格及装饰螺纹")
    if catalog is not None and values["FastenerType2"] == -1:
        matched = (catalog["FastenerType2"] == fastener and (kind == "tapped" or catalog["Type"] == values["Type"])
                   and bool(values["FastenerType"]) and values["FastenerType"] == catalog["FastenerType"])
    if (values["Standard2"] != STANDARD_IDS[standard] or not matched
            or values["FastenerSize"].casefold() != size.casefold()
            or values["EndCondition"] != end
            or values["Type"] not in (through_types if end else blind_types)):
        raise RuntimeError(f"异型孔库返回的标准、紧固件、规格或终止条件不符，请核查本机孔库: {values}")
    return values


def _measure(data, kind, depth, thread_depth):
    """Use the properties valid for this concrete hole type. Lengths are in metres."""
    through = depth is None
    diameter = "TapDrillDiameter" if kind == "tapped" else "HoleDiameter"
    main = ("Thru" if through else "") + diameter
    fields = [main]
    if kind == "counterbore":
        fields.extend(("CounterBoreDiameter", "CounterBoreDepth"))
    if kind == "countersink":
        fields.extend(("CounterSinkDiameter", "CounterSinkAngle"))
    if kind == "tapped":
        if int(read(data, "ThreadEndCondition")) != int(through):
            raise RuntimeError("螺纹终止条件不符")
        fields.append("ThreadDiameter")
    if not through:
        fields.append("TapDrillDepth" if kind == "tapped" else "HoleDepth")
    if kind == "tapped" and thread_depth is not None:
        fields.append("ThreadDepth")
    measured = {}
    for key in fields:
        value = _positive(float(read(data, key)), key)
        if key == "CounterSinkAngle":
            if value >= math.pi:
                raise RuntimeError("锥形沉头孔角度超出范围")
            measured[key + "_deg"] = math.degrees(value)
        else:
            measured[key + "_mm"] = value * 1000
        if key in {"HoleDepth", "TapDrillDepth", "ThreadDepth"}:
            expected = thread_depth if key == "ThreadDepth" else depth
            if abs(value - expected / 1000) > _TOL_M:
                raise RuntimeError(f"{key} 深度不符，实际 {value * 1000} mm")
    if kind == "tapped" and measured[main + "_mm"] >= measured["ThreadDiameter_mm"]:
        raise RuntimeError("攻丝底孔直径必须小于螺纹公称直径")
    if kind == "tap_drill":
        measured[main.replace("Hole", "TapDrill") + "_mm"] = measured.pop(main + "_mm")
        if not through:
            measured["TapDrillDepth_mm"] = measured.pop("HoleDepth_mm")
    return measured


def _create_tap(manager, standard, size, end, depth, thread_depth):
    # IFeatureManager.HoleWizard5, Pipe/Straight Tap Holes, values 1..12.
    # Value1 is thread depth, 7 requests a cosmetic thread with callout,
    # 8 controls thread termination independently of the drill end.
    generic = _KINDS["tapped"][0]
    fastener = fastener_id(standard, "tapped")
    values = (thread_depth / 1000 if thread_depth is not None else -1, -1, -1, -1, -1, -1,
              1, end, -1, -1, -1, -1)
    return manager.HoleWizard5(generic, STANDARD_IDS[standard], fastener, size, end, -1, depth / 1000 if depth else -1, -1,
                               *values, "", False, True, True, False, False, False)


def _thread_api():
    if __package__:
        from . import sw_modeled_thread
    else:
        import sw_modeled_thread
    return sw_modeled_thread


def _check_walls(feature, points, *, drill_mm=None, angle_deg=None):
    """Check the actual tap drill cylinders or countersink cones, one per location."""
    remaining = list(points)
    for face in read(feature, "GetFaces") or ():
        surface = read(face, "GetSurface")
        if drill_mm is not None:
            if not read(surface, "IsCylinder"):
                continue
            params = read(surface, "CylinderParams")
            if not abs(2 * params[6] - drill_mm / 1000) <= _TOL_M:
                continue
        else:
            if not read(surface, "IsCone"):
                continue
            params = read(surface, "ConeParams2")
            if not math.isclose(2 * math.degrees(abs(params[7])), angle_deg, abs_tol=1e-5):
                continue
        axis = params[3:6]
        for point in remaining:
            delta = [x - y for x, y in zip(point, params[:3])]
            along = sum(x * y for x, y in zip(delta, axis))
            if math.dist(delta, [along * a for a in axis]) <= _TOL_M:
                remaining.remove(point)
                break
    if remaining:
        wall = "攻丝底孔圆柱面" if drill_mm is not None else "沉头孔锥面"
        raise RuntimeError(f"有 {len(remaining)} 个孔位未找到预期的{wall}")


def _select_face(model, points):
    if not model.Extension.SelectByID2("", "FACE", *points[0], False, 0, create_empty_dispatch_variant(), 0):
        raise RuntimeError("首孔坐标未选中实体面")
    face = model.SelectionManager.GetSelectedObject6(1, -1)
    if face is None or not read(read(face, "GetSurface"), "IsPlane"):
        raise ValueError("仅支持单一平面上的孔组")
    for point in points:
        nearest = read(face, "GetClosestPointOn", *point)
        if not nearest or not math.dist(point, nearest[:3]) <= _TOL_M:
            raise ValueError("所有孔位必须落在同一个平面实体面上")
    return face


def _feature_type(feature):
    """Instant3D can mask the underlying feature type with ICE."""
    kind = read(feature, "GetTypeName2")
    return read(feature, "GetTypeName") if kind == "ICE" else kind


def _cosmetic_threads(feature, expected):
    """Verify the actual annotations on this hole, excluding unrelated part threads."""
    names = []
    child = read(feature, "GetFirstSubFeature")
    while child is not None:
        if _feature_type(child) == "CosmeticThread":
            name = read(child, "Name")
            if not name or name in names or read(child, "IsSuppressed") is not False:
                raise RuntimeError("装饰螺纹线被压缩、名称重复或无法核实")
            names.append(name)
        child = read(child, "GetNextSubFeature")
    if len(names) != expected:
        raise RuntimeError(f"装饰螺纹线数量不符，预期 {expected}，实际 {len(names)}")
    return names


def _location_feature(feature):
    # SW Hole Wizard Positions: location sketch precedes the profile sketch.
    child = read(feature, "GetFirstSubFeature")
    while child is not None:
        kind = _feature_type(child)
        if kind == "3DProfileFeature":
            raise RuntimeError("不支持 3D 定位草图")
        if kind == "ProfileFeature":
            return child
        child = read(child, "GetNextSubFeature")
    raise RuntimeError("找不到原生异型孔定位草图")


def _local_points(sketch, points):
    # IMathTransform.ArrayData: row-vector rotation, translation, scale.
    a = read(read(sketch, "ModelToSketchTransform"), "ArrayData")
    if len(a) != 16 or not all(math.isfinite(x) for x in a[:13]) or not math.isclose(a[12], 1.0):
        raise RuntimeError("无法核对草图坐标变换")
    local = [tuple(sum(p[j] * a[3*j+i] for j in range(3)) + a[9+i] for i in range(3)) for p in points]
    if any(abs(p[2]) > _TOL_M for p in local):
        raise RuntimeError("定位草图平面和目标面不一致")
    return local


def _assert_positions(sketch, data, points):
    expected = _local_points(sketch, points)
    actual = [tuple(float(read(pt, axis)) for axis in "XYZ") for pt in read(data, "GetSketchPoints") or ()]
    if len(actual) != len(expected) or int(read(data, "GetSketchPointCount")) != len(expected):
        raise RuntimeError(f"异型孔孔数不符，预期 {len(expected)}，实际 {len(actual)}")
    remaining = actual.copy()
    for point in expected:
        match = next((p for p in remaining if math.dist(point, p) <= _TOL_M), None)
        if match is None:
            raise RuntimeError(f"孔位偏差超限，目标草图坐标 {point} m")
        remaining.remove(match)
    return [[v * 1000 for v in p] for p in actual]


def _coordinates(point):
    return tuple(float(read(point, axis)) for axis in "XYZ")


def _wizard_seed(sketch, data, points):
    """Locate the one point just created by the wizard, before editing its sketch."""
    seed = list(read(data, "GetSketchPoints") or ())
    if len(seed) != 1 or int(read(data, "GetSketchPointCount")) != 1:
        raise RuntimeError("新建异型孔必须只有一个初始定位点")
    initial = _coordinates(seed[0])
    target = _local_points(sketch, points[:1])[0]
    drift = math.dist(initial, target)
    # Some SW2024 picks are quantized to a screen pixel. Reject a grossly
    # different pick, never loosen the final position acceptance tolerance.
    if not drift <= 0.001 or abs(initial[2]) > _TOL_M:
        raise RuntimeError("异型孔初始定位点与目标不符，请核查选面")
    return initial, drift


def _set_seed(active, initial, target):
    seed = list(read(active, "GetSketchPoints2") or ())
    if len(seed) != 1 or not math.dist(_coordinates(seed[0]), initial) <= _TOL_M:
        raise RuntimeError("无法确认定位草图中的初始点")
    if not seed[0].SetCoords(target[0], target[1], 0.0) or not math.dist(_coordinates(seed[0]), target) <= _TOL_M:
        raise RuntimeError("无法精确设置异型孔初始定位点，请检查草图约束")


def _dimension_locations(model, location, points, *, correct_seed=None):
    manager = model.SketchManager
    model.ClearSelection2(True)
    if not location.Select2(False, 0):
        raise RuntimeError("无法选中异型孔定位草图")
    try:
        read(model, "EditSketch")
        active = read(manager, "ActiveSketch")
        if active is None:
            raise RuntimeError("无法编辑异型孔定位草图")
        local = _local_points(active, points)
        previous = manager.AddToDB
        try:
            manager.AddToDB = True
            if correct_seed is not None:
                _set_seed(active, correct_seed, local[0])
            for x, y, _ in local[1:]:
                if manager.CreatePoint(x, y, 0.0) is None:
                    raise RuntimeError("添加异型孔定位点失败")
        finally:
            manager.AddToDB = previous
        fully_define_sketch(model)
    finally:
        if read(manager, "ActiveSketch") is not None:
            manager.InsertSketch(True)


def create_hole_wizard(model, *, hole_type, size, positions_mm, standard="ISO",
                       end_condition="through_all", depth_mm=None, thread_depth_mm=None,
                       thread_representation="cosmetic"):
    """Create one native HoleWzd; never rename, degrade, auto-retry or save.

    positions_mm contains model-space entry points on one planar face. A
    failed mutation can leave a partial feature, indicated by review_required.
    """
    result = {"status": "blocked", "feature_created": False, "stage": "preflight",
              "feature_name": None, "sketch_name": None, "fully_defined": False}
    selection_used = False
    try:
        if standard not in STANDARD_IDS or hole_type not in _KINDS or hole_type == "tap_drill":
            raise ValueError("不支持的孔标准或异型孔类型")
        if end_condition not in ("blind", "through_all"):
            raise ValueError("无效的终止条件")
        if thread_representation not in ("cosmetic", "modeled"):
            raise ValueError("thread_representation 必须为 cosmetic 或 modeled")
        result["standard"] = standard
        if not isinstance(size, str) or not size.strip() or len(size) > 100 or "\x00" in size:
            raise ValueError("请提供本机所选孔库中的精确尺寸字符串")
        size = size.strip()
        points = _positions(positions_mm)
        end = int(end_condition == "through_all")
        if end and depth_mm is not None:
            raise ValueError("贯穿孔不可指定深度")
        if not end:
            _positive(depth_mm, "depth_mm")
        if hole_type == "tapped" and not end:
            if _positive(thread_depth_mm, "thread_depth_mm") > depth_mm:
                raise ValueError("螺纹深度超过底孔深度")
        elif thread_depth_mm is not None:
            raise ValueError("仅盲攻丝孔接受 thread_depth_mm")
        tapped = hole_type == "tapped"
        modeled = tapped and thread_representation == "modeled"
        kind = "tap_drill" if modeled else hole_type
        metric = _thread_api().resolve_metric(size) if modeled else None
        nominal = metric_nominal_mm(size) if tapped else None
        if nominal is not None:
            for i, pt in enumerate(points):
                if any(math.dist(pt, q) * 1000 <= nominal + 1e-9 for q in points[:i]):
                    raise ValueError("孔距不足，螺纹公称直径相交或相切")
        if read(model, "GetType") != 1 or len(read(model, "GetBodies2", 0, False) or ()) != 1:
            raise ValueError("异型孔试用功能仅支持单实体零件")
        if read(model.SketchManager, "ActiveSketch") is not None:
            raise ValueError("请先退出当前草图")
        result["stage"] = "catalog"
        manager = model.FeatureManager
        data = manager.CreateDefinition(_feature_id())
        if data is None:
            raise RuntimeError("无法创建 swFmHoleWzd 定义")
        generic = _KINDS[kind][0]
        data.InitializeHole(generic, STANDARD_IDS[standard], fastener_id(standard, kind), size, end)
        if not end and kind != "tapped":
            data.HoleDepth = depth_mm / 1000
        result["catalog"] = _check_spec(data, kind, size, end, standard=standard)
        if hole_type == "countersink":
            # SW2024 ISO InitializeHole can return 90 degrees here, but
            # CreateFeature interprets the value as radians, cutting a 116.62° cone.
            raw = _positive(float(read(data, "CounterSinkAngle")), "CounterSinkAngle")
            if math.pi < raw < 180:
                data.CounterSinkAngle = math.radians(raw)
        if tapped:
            # SW2024 can fault on HoleDiameter of an uncreated blind ISO tap
            # drill. Check the resolved profile against the finished feature
            # and its cylindrical wall before attempting any thread cut.
            field = "ThruTapDrillDiameter_mm" if end else "TapDrillDiameter_mm"
            catalog_dimensions = {field: metric["drill_mm"]} if modeled else {}
            if not modeled and nominal is not None:
                catalog_dimensions["ThreadDiameter_mm"] = nominal
        else:
            catalog_dimensions = _measure(data, kind, depth_mm, thread_depth_mm)

        result["stage"] = "face"
        selection_used = True
        model.ClearSelection2(True)
        face = _select_face(model, points)
        if modeled:
            normal = list(read(face, "Normal"))
            if len(normal) != 3 or not math.isclose(math.hypot(*normal), 1, abs_tol=1e-7):
                raise RuntimeError("无法核对攻丝入口面的法向")
        result.update(stage="create", status="review_required", feature_created=None)
        feature = (_create_tap(manager, standard, size, end, depth_mm, thread_depth_mm)
                   if kind == "tapped" else manager.CreateFeature(data))
        if feature is None:
            raise RuntimeError("原生向导未返回异型孔，请核对特征树")
        result["feature_created"] = True
        result["feature_name"] = read(feature, "Name")
        if _feature_type(feature) != "HoleWzd" or not result["feature_name"]:
            raise RuntimeError("未能确认 HoleWzd 特征及其实际名称")
        result["stage"] = "locate"
        location = _location_feature(feature)
        result["sketch_name"] = read(location, "Name")
        if not result["sketch_name"]:
            raise RuntimeError("无法回读定位草图名称")
        seed, drift = _wizard_seed(read(location, "GetSpecificFeature2"), read(feature, "GetDefinition"), points)
        result["initial_pick_error_mm"] = drift * 1000
        _dimension_locations(model, location, points, correct_seed=seed if drift > _TOL_M else None)
        result["seed_adjusted"] = drift > _TOL_M
        result["stage"] = "rebuild"
        if read(model.SketchManager, "ActiveSketch") is not None or not model.ForceRebuild3(False):
            raise RuntimeError("退出定位草图或重建失败")
        result["stage"] = "verify"
        data = read(feature, "GetDefinition")
        result["specification"] = _check_spec(data, kind, size, end, standard=standard, catalog=result["catalog"])
        result["measurements"] = _measure(data, kind, depth_mm, thread_depth_mm)
        if tapped:
            _check_walls(feature, points, drill_mm=result["measurements"][field])
        elif hole_type == "countersink":
            _check_walls(feature, points, angle_deg=catalog_dimensions["CounterSinkAngle_deg"])
        for key, expected in catalog_dimensions.items():
            if not math.isclose(result["measurements"][key], expected, abs_tol=1e-6):
                raise RuntimeError(f"异型孔 {key} 与初始化的孔库参数不一致")
        location = _location_feature(feature)
        sketch = read(location, "GetSpecificFeature2")
        result["sketch_positions_mm"] = _assert_positions(sketch, data, points)
        result["hole_count"] = len(result["sketch_positions_mm"])
        result["sketch_quality"] = inspect_sketch(sketch, model)
        if result["sketch_quality"]["status"] != "pass":
            raise RuntimeError("重建后定位草图未通过驱动尺寸及约束检查")
        if (read(feature, "Name") != result["feature_name"]
                or read(location, "Name") != result["sketch_name"] or _feature_type(feature) != "HoleWzd"):
            raise RuntimeError("重建后异型孔或定位草图的身份变化")
        if kind == "tapped":
            result["cosmetic_threads"] = _cosmetic_threads(feature, len(points))
        if modeled:
            result["stage"] = "model_thread"
            threads = _thread_api().model_threads(model, points_mm=positions_mm, outward=normal, spec=metric,
                                                  depth_mm=thread_depth_mm)
            if len(threads) != len(points):
                raise RuntimeError("实体内螺纹数量与孔数不一致")
            result["modeled_threads"] = threads
            result["measurements"]["ThreadDiameter_mm"] = metric["nominal_mm"]
            if not end:
                result["measurements"]["ThreadDepth_mm"] = threads[0]["depth_mm"]
        if tapped:
            result["thread_representation"] = thread_representation
        result.update(status="ok", stage="complete", fully_defined=True, feature_type="HoleWzd")
    except Exception as exc:
        result["error"] = str(exc)
    finally:
        if selection_used:
            try:
                model.ClearSelection2(True)
            except Exception as exc:
                result.update(status="review_required", cleanup_error=str(exc))
    if result["status"] != "ok" and result["feature_created"] is not False:
        result["suggestion"] = "可能已经创建部分特征，请检查当前零件。不要自动重试或保存。"
    return result
