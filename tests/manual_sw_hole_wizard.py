r"""Windows live pilot. Requires an idle, empty SOLIDWORKS 2024 or 2026 session.

From the root: python tests/manual_sw_hole_wizard.py --output-dir .\wizard-check-01 --size M6
Do not interact with the session during this check. Only the new test part
is saved and closed. A successful run leaves it open read-only for inspection.
"""
import argparse
import json
import math
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

CENTERS = [(x, y) for x in (-30.0, 30.0) for y in (-18.0, 18.0)]


def _require(ok, message):
    if not ok:
        raise RuntimeError(message)


def _owned(sw, model, read, *, path=None):
    """Reject ambiguous, unsaved-on-disk, stale or switched documents."""
    docs = list(read(sw, "GetDocuments") or ())
    active = read(sw, "ActiveDoc")
    _require(len(docs) == 1 and model is not None and active is not None, "测试会话的文档数量异常")
    title = read(model, "GetTitle")
    for doc in (model, docs[0], active):
        actual = read(doc, "GetPathName")
        matches = actual == "" if path is None else bool(actual) and Path(actual).resolve() == path
        _require(title and title == read(doc, "GetTitle") and read(doc, "GetType") == 1 and matches,
                 "测试件身份不符，拒绝继续")
    return title


def _check_walls(model, read, measurements):
    """Cross-check geometric cylinders on the known plate independently of sketch data."""
    bodies = list(read(model, "GetBodies2", 0, False) or ())
    _require(len(bodies) == 1, "试件必须为单实体")
    walls = []
    for face in read(bodies[0], "GetFaces") or ():
        surface = read(face, "GetSurface")
        if not read(surface, "IsCylinder"):
            continue
        x, y, _z, _ux, _uy, uz, r = read(surface, "CylinderParams")
        _require(abs(abs(uz) - 1) < 1e-7, "圆柱面轴线偏离 Z 方向")
        walls.append([x * 1000, y * 1000, 2 * r * 1000])
    diameters = [value for key, value in measurements.items()
                 if key.endswith(("HoleDiameter_mm", "TapDrillDiameter_mm", "CounterBoreDiameter_mm"))]
    _require(diameters and walls, "没有可复核的孔径或圆柱面")
    for x, y in CENTERS:
        for diameter in diameters:
            _require(any(math.dist((x, y, diameter), wall) <= 0.002 for wall in walls),
                     f"未找到孔位 ({x}, {y}) mm 的直径 {diameter} mm 圆柱面")
    _require(all(any(math.dist(wall[:2], c) <= 0.002 for c in CENTERS) for wall in walls), "检测到额外孔轴")
    return walls


def _check_cones(model, read, measurements):
    """Compare feature angle to the actual half-angle of each conical face."""
    body = read(model, "GetBodies2", 0, False)[0]
    cones = []
    for face in read(body, "GetFaces") or ():
        surface = read(face, "GetSurface")
        if read(surface, "IsCone"):
            params = read(surface, "ConeParams2")
            _require(abs(abs(params[5]) - 1) < 1e-7, "锥孔轴线偏离 Z 方向")
            cones.append([params[0] * 1000, params[1] * 1000, math.degrees(abs(params[7])) * 2])
    for center in CENTERS:
        _require(any(math.dist(center, cone[:2]) <= 0.002
                     and abs(cone[2] - measurements["CounterSinkAngle_deg"]) < 1e-5 for cone in cones),
                 f"未找到孔位 {center} mm 的预期锥面")
    return cones


def _recheck(model, wizard, request, created):
    read = wizard.read
    feature = model.FeatureByName(created["feature_name"])
    _require(feature is not None and wizard._feature_type(feature) == "HoleWzd"
             and read(feature, "Name") == created["feature_name"], "找不到同名原生异型孔")
    location = wizard._location_feature(feature)
    _require(read(location, "Name") == created["sketch_name"], "定位草图名称变化")
    sketch = read(location, "GetSpecificFeature2")
    data = read(feature, "GetDefinition")
    kind = request["hole_type"]
    end = int(request["end_condition"] == "through_all")
    mode = request.get("thread_representation", "cosmetic")
    if kind == "tapped":
        _require(created["thread_representation"] == mode, "螺纹表达方式不符")
        if mode == "modeled":
            kind = "tap_drill"
    spec = wizard._check_spec(data, kind, request["size"], end, standard=request.get("standard", "ISO"),
                              catalog=created["catalog"])
    measured = wizard._measure(data, kind, request["depth_mm"], request["thread_depth_mm"])
    _require(spec == created["specification"] and all(
        math.isclose(value, created["measurements"][key], abs_tol=1e-6) for key, value in measured.items()),
        "特征参数发生变化")
    points = wizard._assert_positions(sketch, data, wizard._positions(request["positions_mm"]))
    quality = wizard.inspect_sketch(sketch, model)
    _require(quality["status"] == "pass" and quality["driving_dimension_count"] > 0,
             f"定位草图未通过检查: {quality}")
    result = {"specification": spec, "measurements": measured, "sketch_positions_mm": points,
              "sketch_quality": quality, "cylindrical_walls_mm": _check_walls(model, read, measured)}
    if kind == "countersink":
        result["conical_walls_xy_mm_angle_deg"] = _check_cones(model, read, measured)
    if kind == "tapped":
        names = wizard._cosmetic_threads(feature, len(points))
        _require(set(names) == set(created["cosmetic_threads"]), "装饰螺纹线发生变化")
        result["cosmetic_threads"] = names
    if kind == "tap_drill":
        from scripts.sw_modeled_thread import verify_threads
        records = verify_threads(model, created["modeled_threads"])
        expected = request["thread_depth_mm"] if not end else 20.0
        _require(len(records) == len(CENTERS) and all(
            t["volume_removed_mm3"] > 0 and abs(t["depth_mm"] - expected) <= .001
            and t["feature_type"] == "SweepThread" and t["flank_faces"] >= 2 for t in records),
            "实体内螺纹数量、轴向长度或牙面不符")
        result["modeled_threads"] = records
    return result


def run(args, directory, report):
    from scripts import sw_hole_wizard as wizard
    from scripts.sw_connect import connect_solidworks, find_template, open_document, save_document
    from scripts.sw_part import extrude_boss, sketch, sketch_rectangle
    from scripts.sw_sketch_quality import fully_define_sketch

    read = wizard.read
    sw, current, metadata = connect_solidworks(version=args.version, return_metadata=True)
    report["revision"] = metadata["actual_revision"]
    _require(current is None and not read(sw, "GetDocuments") and read(sw, "ActiveDoc") is None,
             "检测到已打开的文档，请使用空白会话。脚本不会关闭用户文档。")
    report["stage"] = "plate"
    template = find_template(sw, "part")
    _require(template, "需要标准空白零件模板")
    # Do not accept ActiveDoc or title-based fallbacks for the creation step.
    model = sw.NewDocument(template, 0, 0, 0)
    _owned(sw, model, read)
    _require(not read(model, "GetBodies2", 0, False), "新零件模板不是空白实体模板")
    with sketch(model, "Front Plane") as ref:
        sketch_rectangle(model, 0, 0, 0.120, 0.080)
        report["plate_quality"] = fully_define_sketch(model)
    boss = extrude_boss(model, ref, 0.020, direction=False)
    _require(boss is not None and model.ForceRebuild3(False), "无法创建 120 × 80 × 20 mm 安装板")
    _owned(sw, model, read)
    report["stage"] = "wizard"
    request = dict(hole_type=args.hole_type, size=args.size.strip(), standard=args.standard,
                   thread_representation=args.thread_representation,
                   positions_mm=[[x, y, 20.0] for x, y in CENTERS],
                   end_condition="blind" if args.depth_mm is not None else "through_all",
                   depth_mm=args.depth_mm, thread_depth_mm=args.thread_depth_mm)
    report["request"] = request
    created = wizard.create_hole_wizard(model, **request)
    report["created"] = created
    _require(created["status"] == "ok", f"原生向导未通过，停止保存: {created}")
    report["before_save"] = _recheck(model, wizard, request, created)
    report["stage"] = "save"
    target = directory / "wizard_plate.SLDPRT"
    _owned(sw, model, read)
    _require(not os.path.lexists(target) and os.path.expandvars(str(target)) == str(target),
             "目标路径已存在或包含可展开的环境变量")
    _require(save_document(model, str(target)) and target.is_file() and target.stat().st_size > 0,
             "测试件保存失败")
    title = _owned(sw, model, read, path=target)
    _require(not read(model, "GetSaveFlag"), "文档仍有待保存的修改，拒绝关闭")
    sw.CloseDoc(title)
    _require(not read(sw, "GetDocuments") and read(sw, "ActiveDoc") is None, "未能确认试件已关闭")
    report["stage"] = "reopen"
    reopened = open_document(sw, str(target), read_only=True, silent=True, raise_on_error=True)
    _owned(sw, reopened, read, path=target)
    _require(read(reopened, "IsOpenedReadOnly"), "重开测试件未进入只读状态")
    _require(reopened.ForceRebuild3(False), "重开后重建失败")
    report["after_reopen"] = _recheck(reopened, wizard, request, created)
    report.update(status="pass", stage="complete")


def main():
    parser = argparse.ArgumentParser(description="SW2024/2026 原生异型孔四孔板实机复验。仅适用于空白会话。")
    parser.add_argument("--version", type=int, choices=(2024, 2026), default=2026)
    parser.add_argument("--output-dir", required=True, type=Path, help="必须为新目录")
    from scripts.sw_hole_standards import STANDARD_IDS
    parser.add_argument("--standard", choices=list(STANDARD_IDS), default="ISO")
    parser.add_argument("--thread-representation", choices=("cosmetic", "modeled"), default="cosmetic")
    parser.add_argument("--size", default="M6", help="本机所选孔库的精确尺寸字符串")
    parser.add_argument("--hole-type", choices=["counterbore", "clearance", "countersink", "tapped"],
                        default="counterbore")
    parser.add_argument("--depth-mm", type=float, help="盲孔深度，省略表示贯穿")
    parser.add_argument("--thread-depth-mm", type=float, help="仅盲攻丝孔需要")
    args = parser.parse_args()
    directory = args.output_dir.expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=False)
    report = {"status": "failed", "stage": "connect"}
    try:
        run(args, directory, report)
    except Exception as exc:
        report["error"] = str(exc)
        print(exc, file=sys.stderr)
    output = directory / "wizard_check.json"
    with output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
    print(output)
    return int(report["status"] != "pass")


if __name__ == "__main__":
    raise SystemExit(main())
