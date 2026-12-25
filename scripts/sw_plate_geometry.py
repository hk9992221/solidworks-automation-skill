"""Grouped round cuts and read-only checks for an XY plate extending along +Z."""
import math

if __package__:
    from .sw_connect import get_com_member as read
    from .sw_hole_features import verify_circle_profile
    from .sw_part import extrude_cut, sketch, sketch_circle
    from .sw_sketch_quality import fully_define_sketch
    from .sw_spring import exact_body_bounds_mm
else:
    from sw_connect import get_com_member as read
    from sw_hole_features import verify_circle_profile
    from sw_part import extrude_cut, sketch, sketch_circle
    from sw_sketch_quality import fully_define_sketch
    from sw_spring import exact_body_bounds_mm


_TOL = 0.001  # mm


def cut_through_group(model, centers_mm, diameter_mm):
    """One sketch, one solve and one through-all cut for a single diameter."""
    centers = [(x / 1000, y / 1000) for x, y in centers_mm]
    if not centers or not math.isfinite(diameter_mm) or diameter_mm <= 0:
        raise RuntimeError("通孔组需要孔位和正孔径")
    with sketch(model, "Front Plane", add_to_db=True) as ref:
        circles = [sketch_circle(model, x, y, diameter_mm / 2000) for x, y in centers]
        if any(circle is None for circle in circles):
            raise RuntimeError("通孔圆草图创建失败")
        quality = fully_define_sketch(model)
        for circle, center in zip(circles, centers):
            verify_circle_profile(circle, center, diameter_mm / 1000, quality.copy())
    feature = extrude_cut(model, ref, 0.0, direction=True)
    name = read(feature, "Name") if feature is not None else None
    if not name:
        raise RuntimeError("通孔组切除失败或无法确认特征名")
    return {"feature_name": name, "sketch_name": str(ref), "hole_count": len(centers),
            "sketch_quality": quality}


def verify_plate_geometry(model, width_mm, height_mm, thickness_mm, groups, tap=None):
    """Check the final solid in one face pass without changing or rebuilding it."""
    bodies = list(read(model, "GetBodies2", 0, False) or ())
    if len(bodies) != 1:
        raise RuntimeError("板件应只有一个实体")
    bounds = exact_body_bounds_mm(bodies[0])
    if not math.dist(bounds, (width_mm, height_mm, thickness_mm)) <= _TOL:
        raise RuntimeError(f"板件外廓不符，实际 {bounds} mm")

    pending = [(xy, group["diameter_mm"], thickness_mm)
               for group in groups for xy in group["centers_mm"]]
    count = len(pending)
    blind = bool(tap and tap["depth_mm"] is not None)
    modeled = bool(tap and tap["modeled"])
    bottom_area = width_mm * height_mm - sum(math.pi * (d / 2)**2 for _, d, _ in pending)
    if tap and not modeled:
        depth = tap["depth_mm"] if blind else thickness_mm
        pending.extend((xy, tap["drill_mm"], depth) for xy in tap["centers_mm"])
    bottom = None
    for face in read(bodies[0], "GetFaces") or ():
        surface = read(face, "GetSurface")
        if read(surface, "IsCylinder") and read(face, "FaceInSurfaceSense"):
            p = read(surface, "CylinderParams")
            xy, diameter = (p[0]*1000, p[1]*1000), p[6]*2000
            if not abs(abs(p[5]) - 1) <= 1e-7:
                raise RuntimeError("发现非垂直孔壁")
            # Thread cuts interrupt the pilot. Its full cylinder is checked
            # before cutting by sw_modeled_thread._bore, not after the sweep.
            if modeled and any(math.dist(xy, c) <= _TOL for c in tap["centers_mm"]):
                continue
            # For a complete cylindrical wall this measures the cylindrical
            # depth only. A drill-point cone contributes no area to this face.
            length = read(face, "GetArea") * 1e6 / (math.pi * diameter)
            match = next((item for item in pending if math.dist(item[0], xy) <= _TOL
                          and abs(item[1] - diameter) <= _TOL and abs(item[2] - length) <= _TOL), None)
            if match is None:
                raise RuntimeError(f"孔壁不符，实际 {xy} mm，Ø{diameter:g} 深 {length:g} mm")
            pending.remove(match)
        elif read(surface, "IsPlane") and read(face, "Normal")[2] < -0.999999:
            point = read(face, "GetClosestPointOn", 0., 0., 0.)
            if point and math.hypot(*point[:3]) * 1000 <= _TOL:
                bottom = face
    if pending:
        raise RuntimeError(f"未找到预期的完整孔壁，首个缺失孔位 {pending[0][0]} mm")
    if bottom is None:
        raise RuntimeError("未找到经过原点的板件底面")
    evidence = {"size_mm": [round(v, 6) for v in bounds], "through_hole_count": count}
    if blind:
        # TapDrillDepth excludes the point. A nominally blind drill can still
        # break through the back of a thin plate.
        area = read(bottom, "GetArea") * 1e6
        if not math.isclose(area, bottom_area, rel_tol=1e-9, abs_tol=1e-5):
            raise RuntimeError("底面面积异常，盲孔钻尖可能已穿透底面")
        evidence["blind_bottom_intact"] = True
    return evidence
