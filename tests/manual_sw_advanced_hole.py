r"""SW2024/2026 Advanced Hole live regression on a new, isolated ISO M6 test plate.

python tests/manual_sw_advanced_hole.py --output-dir .\advanced-both
python tests/manual_sw_advanced_hole.py --output-dir .\advanced-near --near-only

Start each run with an idle, empty session. Close the previous read-only
test document yourself. This script never closes an existing document.
"""
import argparse
import json
import math
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from manual_sw_hole_wizard import CENTERS, _owned, _require

TOL_MM = 0.002


def _request(near_only):
    return dict(positions_mm=[[x, y, 20.0] for x, y in CENTERS],
                standard="ISO", near_normal=(0, 0, 1), thickness_mm=20.0,
                near_side=[dict(kind="counterbore", size="M6", diameter_mm=11.0, depth_mm=6.0),
                           dict(kind="straight", size="M6", diameter_mm=6.6,
                                end_condition="through_all" if near_only else "up_to_next")],
                far_side=[] if near_only else [dict(kind="counterbore", size="M6", diameter_mm=10.0, depth_mm=3.0)])


def _geometry(model, read, near_only):
    """Measure segment bounds from circular edges, not the approximate face box."""
    bodies = tuple(read(model, "GetBodies2", 0, False) or ())
    _require(len(bodies) == 1, "需要一个实体")
    body = bodies[0]
    # Independent fixture expectations: (diameter, lower Z, upper Z), all in mm.
    segments = [(11.0, 14.0, 20.0), (6.6, 0.0 if near_only else 3.0, 14.0)]
    if not near_only:
        segments.append((10.0, 0.0, 3.0))
    expected = {(x, y, d, lo, hi): 0.0 for x, y in CENTERS for d, lo, hi in segments}
    walls = []
    for face in read(body, "GetFaces") or ():
        surface = read(face, "GetSurface")
        if not read(surface, "IsCylinder"):
            _require(read(surface, "IsPlane"), "出现意外曲面，试件只应含平面和圆柱面")
            continue
        x, y, _, _, _, uz, r = read(surface, "CylinderParams")
        _require(abs(abs(uz) - 1) < 1e-7 and read(face, "FaceInSurfaceSense"), "非轴向内圆柱面")
        bounds = []
        for edge in read(face, "GetEdges") or ():
            curve = read(edge, "GetCurve")
            if not read(curve, "IsCircle"):
                continue
            cx, cy, z, _, _, nz, radius = read(curve, "CircleParams")
            _require(abs(abs(nz) - 1) < 1e-7 and math.dist((x, y, r), (cx, cy, radius)) * 1000 <= TOL_MM,
                     "圆边与孔壁不共轴或半径不符")
            bounds.append(z * 1000)
        _require(len(bounds) >= 2, "圆柱面缺少可测量的上下口圆边")
        wall = (1000*x, 1000*y, 2000*r, min(bounds), max(bounds))
        key = next((k for k in expected if max(abs(a-b) for a, b in zip(k, wall)) <= TOL_MM), None)
        _require(key is not None, f"非预期的孔位、直径或深度 (x,y,d,z_min,z_max) mm: {wall}")
        expected[key] += read(face, "GetArea") * 1e6  # Allow split cylindrical seams.
        walls.append(dict(x_mm=wall[0], y_mm=wall[1], diameter_mm=wall[2],
                          z_min_mm=wall[3], z_max_mm=wall[4], length_mm=wall[4]-wall[3]))
    for key, area in expected.items():
        _, _, d, lo, hi = key
        _require(math.isclose(area, math.pi * d * (hi-lo), rel_tol=1e-5),
                 f"孔壁缺失或圆柱面积不符: {key}，实测面积 {area} mm²")
    target = 120*80*20 - sum(math.pi * (d/2)**2 * (hi-lo) for _, _, d, lo, hi in expected)
    measured = float(read(body, "GetMassProperties", 1.0)[3]) * 1e9
    _require(math.isclose(measured, target, abs_tol=0.1), f"试件体积不符，预期 {target}，实测 {measured} mm³")
    return dict(hole_count=len(CENTERS), segment_count=len(expected), walls=walls,
                volume_mm3=measured, expected_volume_mm3=target)


def _recheck(model, read, advanced, request, created):
    feature = model.FeatureByName(created["feature_name"])
    _require(feature is not None and read(feature, "Name") == created["feature_name"], "未找到原高级孔")
    kind = read(feature, "GetTypeName2")
    if kind == "ICE":
        kind = read(feature, "GetTypeName")
    _require(kind == "AdvHoleWzd", "测试件缺少原生高级孔")
    result = advanced.inspect_advanced_hole(model, feature, **request)
    for key in ("feature_name", "sketch_name"):
        _require(result[key] and result[key] == created[key], f"{key} 变化")
    _require(result["hole_count"] == len(CENTERS) and result["fully_defined"]
             and result["sketch_quality"]["status"] == "pass"
             and result["sketch_quality"]["driving_dimension_count"] > 0, "孔数或定位草图驱动检查失败")
    for side in ("near_side", "far_side"):
        _require(len(result[side]) == len(request[side]), f"{side} 段数变化")
    return dict(native=result, geometry=_geometry(model, read, not request["far_side"]))


def run(directory, near_only, report, version=2026):
    from scripts import sw_advanced_hole as advanced
    from scripts.sw_connect import connect_solidworks, find_template, get_com_member as read, open_document, save_document
    from scripts.sw_part import extrude_boss, sketch, sketch_rectangle
    from scripts.sw_sketch_quality import fully_define_sketch

    sw, current, metadata = connect_solidworks(version=version, return_metadata=True)
    report["revision"] = metadata["actual_revision"]
    _require(current is None and not read(sw, "GetDocuments") and read(sw, "ActiveDoc") is None,
             "需空白会话，脚本不会关闭已有文档")
    report["stage"] = "plate"
    template = find_template(sw, "part")
    _require(template, "需要标准空白零件模板")
    model = sw.NewDocument(template, 0, 0, 0)
    _owned(sw, model, read)
    _require(not read(model, "GetBodies2", 0, False), "零件模板已含实体")
    with sketch(model, "Front Plane") as ref:
        sketch_rectangle(model, 0, 0, 0.120, 0.080)
        report["plate_quality"] = fully_define_sketch(model)
    _require(extrude_boss(model, ref, 0.020, direction=False) is not None and model.ForceRebuild3(False),
             "创建 120×80×20 mm 安装板失败")
    _owned(sw, model, read)
    report["stage"] = "advanced_hole"
    request = report["request"] = _request(near_only)
    created = report["created"] = advanced.create_advanced_hole(model, **request)
    _require(created["status"] == "ok" and created["feature_type"] == "AdvHoleWzd",
             f"原生高级孔未通过，不保存: {created}")
    report["stage"] = "verify"
    _require(model.ForceRebuild3(False), "创建高级孔后重建失败")
    report["before_save"] = _recheck(model, read, advanced, request, created)
    report["stage"] = "save"
    target = directory / "advanced_plate.SLDPRT"
    _owned(sw, model, read)
    _require(not os.path.lexists(target) and os.path.expandvars(str(target)) == str(target), "拒绝覆盖或展开目标路径")
    _require(save_document(model, str(target)) and target.is_file() and target.stat().st_size > 0, "测试件保存失败")
    title = _owned(sw, model, read, path=target)
    _require(not read(model, "GetSaveFlag"), "存在未保存修改，拒绝关闭")
    sw.CloseDoc(title)
    _require(not read(sw, "GetDocuments") and read(sw, "ActiveDoc") is None, "无法确认测试件已关闭")
    report["stage"] = "reopen"
    reopened = open_document(sw, str(target), read_only=True, silent=True, raise_on_error=True)
    _owned(sw, reopened, read, path=target)
    _require(read(reopened, "IsOpenedReadOnly") and reopened.ForceRebuild3(False), "只读重开或重建失败")
    report["after_reopen"] = _recheck(reopened, read, advanced, request, created)
    report.update(status="pass", stage="complete")


def main():
    parser = argparse.ArgumentParser(description="SW2024/2026 高级孔四孔板实机复验。仅适用于空白会话。")
    parser.add_argument("--version", type=int, choices=(2024, 2026), default=2026)
    parser.add_argument("--output-dir", required=True, type=Path, help="必须为新目录")
    parser.add_argument("--near-only", action="store_true", help="仅测近端沉孔和贯穿直孔。默认双面。")
    args = parser.parse_args()
    directory = args.output_dir.expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=False)
    report = {"status": "failed", "stage": "connect"}
    try:
        run(directory, args.near_only, report, args.version)
    except Exception as exc:
        report["error"] = str(exc)
        print(exc, file=sys.stderr)
    output = directory / "advanced_check.json"
    with output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
    print(output)
    return int(report["status"] != "pass")


if __name__ == "__main__":
    raise SystemExit(main())
