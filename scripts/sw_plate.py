"""One new parametric XY plate per job. Never modify or save a pre-existing document."""
from __future__ import annotations

import math
import os
from pathlib import Path

from .build_from_spec import _create_base
from .sw_connect import get_com_member as read
from .sw_hole_wizard import create_hole_wizard
from .sw_modeled_thread import resolve_metric
from .sw_plate_geometry import cut_through_group, verify_plate_geometry
from .sw_session import SolidWorksSession


def _plan(width, height, thickness, corners, through, tap):
    """Expand the validated MCP fields and check the whole layout before opening a part."""
    by_diameter = {}
    if corners:
        d, e = corners["diameter_mm"], corners["edge_distance_mm"]
        if 2 * e >= min(width, height):
            raise ValueError("四角孔边距应小于短边的一半")
        by_diameter[d] = [(e, e), (width-e, e), (width-e, height-e), (e, height-e)]
    for group in through:
        by_diameter.setdefault(group["diameter_mm"], []).extend(group["centers_mm"])
    groups = [dict(diameter_mm=d, centers_mm=xy) for d, xy in by_diameter.items()]
    layout = [(xy, d / 2) for d, centers in by_diameter.items() for xy in centers]
    wizard, note = None, None
    if tap:
        spec = resolve_metric(tap["size"])
        centers = tap.get("centers_mm") or [(width / 2, height / 2)]
        layout.extend((xy, spec["nominal_mm"] / 2) for xy in centers)
        depth, pilot = tap.get("thread_depth_mm"), tap.get("drill_depth_mm")
        if depth is None and pilot is not None:
            raise ValueError("指定底孔深度时请同时给出有效螺纹深度")
        if depth is not None:
            if pilot is None:
                pilot = round(depth + spec["pitch_mm"], 9)
                note = f"建模假设：底孔圆柱深度 {pilot:g} mm，较螺纹多一个螺距，未校核加工余量。"
            if not 0 < depth <= pilot < thickness:
                raise ValueError("盲孔需满足 0 < 螺纹深度 ≤ 底孔圆柱深度 < 板厚，请核对钻尖余量")
        wizard = dict(hole_type="tapped", size=tap["size"], standard=tap.get("standard", "ISO"),
                      positions_mm=[[x, y, thickness] for x, y in centers],
                      end_condition="blind" if depth is not None else "through_all",
                      depth_mm=pilot, thread_depth_mm=depth,
                      thread_representation=tap.get("thread_representation", "cosmetic"))
    if len(layout) > 100:
        raise ValueError("快速板件最多支持 100 个孔")
    for i, ((x, y), r) in enumerate(layout):
        if not 0 < r < min(x, width-x, y, height-y):
            raise ValueError(f"孔 {i+1} 超出板边或与边缘相切")
        if any(math.dist((x, y), other) <= r + radius for other, radius in layout[:i]):
            raise ValueError(f"孔 {i+1} 与其他孔相交或相切")
    return groups, wizard, note


def create_plate(*, width_mm, height_mm, thickness_mm, output_path, corner_holes=None,
                 through_holes=(), tap=None, check_host=None):
    """Run under the MCP lock. Use only the newly owned model, including at final save."""
    dimensions = width_mm, height_mm, thickness_mm
    result = {"status": "blocked", "stage": "plan", "retryable": False, "closed": False}
    try:
        path = Path(output_path)
        if (not path.is_absolute() or path.suffix.lower() != ".sldprt" or os.path.lexists(path)
                or os.path.expandvars(str(path)) != str(path)):
            raise ValueError("请给出不存在的绝对 .SLDPRT 文件路径")
        if not all(math.isfinite(v) and v > 0 for v in dimensions):
            raise ValueError("板件长宽厚必须为有限正数")
        groups, wizard, note = _plan(*dimensions, corner_holes, through_holes, tap)
        if note:
            result["assumptions"] = [note]
        result.update(output_path=str(path), stage="connect")
        session = SolidWorksSession(wait_seconds=1)
        if check_host:
            blocked = check_host(session.sw, "quick_plate")
            if blocked:
                return blocked
        result.update(stage="new_part", status="review_required")
        model = session.new_part()
        if read(model, "GetPathName") or not session._same_process():
            raise RuntimeError("新零件身份异常，停止建模")
        result["stage"] = "base"
        base = dict(type="rect_plate", width_mm=width_mm, height_mm=height_mm, thickness_mm=thickness_mm)
        feature, quality, errors = _create_base(model, base)
        if errors or feature is None or not read(feature, "Name"):
            raise RuntimeError(f"板件拉伸失败 {errors}")
        result["base_feature"] = read(feature, "Name")
        result["base_driving_dimensions"] = quality["driving_dimension_count"]
        result["through_groups"] = []
        for group in groups:
            result["stage"] = "through_holes"
            cut = cut_through_group(model, **group)
            result["through_groups"].append(dict(**group, feature_name=cut["feature_name"],
                driving_dimensions=cut["sketch_quality"]["driving_dimension_count"]))
        check_tap = None
        if wizard:
            result["stage"] = "tap"
            hole = create_hole_wizard(model, **wizard)
            if hole["status"] != "ok":
                result["tap"] = hole
                raise RuntimeError(hole.get("error") or "螺纹孔未通过验证")
            measured = hole["measurements"]
            drill = measured["TapDrillDiameter_mm" if wizard["depth_mm"] is not None else "ThruTapDrillDiameter_mm"]
            check_tap = dict(centers_mm=[p[:2] for p in wizard["positions_mm"]], depth_mm=wizard["depth_mm"],
                             drill_mm=drill, modeled=wizard["thread_representation"] == "modeled")
            result["tap"] = {**wizard, "measurements": measured, "feature_name": hole["feature_name"],
                             "thread_count": len(hole.get("modeled_threads") or hole.get("cosmetic_threads", ()))}

        def verify(report):
            result.update(model_audit=report, stage="geometry")
            if report["status"] != "pass":
                raise RuntimeError("缺少完整的草图和特征验收证据")
            result["geometry"] = verify_plate_geometry(model, *dimensions, groups, check_tap)
            result.update(stage="save_and_close", saved=None)

        result["stage"] = "audit"
        saved = session.finish_part(model, path, verify=verify)
        result.update(status="ok", stage="complete", output_path=saved, saved=True, closed=True)
        del result["retryable"]
    except Exception as exc:
        if hasattr(exc, "report"):
            result["model_audit"] = exc.report
        if result["stage"] != "save_and_close":
            result["save_skipped"] = True
        result.update(error=str(exc), message=str(exc), manual_review_required=True)
        result["suggestion"] = "Check the indicated stage and any open part before retrying. Do not replay the job."
    return result
