"""
@file create_threaded_hole_template.py
@brief 生成带原生装饰螺纹线或实体内螺纹的 SolidWorks 样件。

默认创建 M6x1 盲孔及装饰螺纹线。两种模式均在创建或复验失败时停止，不互相替代。
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path, PureWindowsPath

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

THIS_FILE = Path(__file__).resolve()
PARENT_SKILL_DIR = THIS_FILE.parents[3]
PARENT_SCRIPT_DIR = PARENT_SKILL_DIR / "scripts"
sys.path.insert(0, str(PARENT_SCRIPT_DIR))

from sw_appearance import set_document_appearance  # noqa: E402
from sw_connect import create_empty_dispatch_variant, get_com_member, mm  # noqa: E402
from sw_export import export_to_step  # noqa: E402
from sw_hole_features import verify_circle_profile  # noqa: E402
from sw_part import extrude_boss, sketch, sketch_circle, sketch_rectangle  # noqa: E402
from sw_sketch_quality import fully_define_sketch  # noqa: E402
from sw_review import run_review, save_preview  # noqa: E402
from sw_session import SolidWorksSession  # noqa: E402

SW_SOLID_BODY = 0
SW_FM_SWEEP_THREAD = 87
SW_THREAD_METHOD_CUT = 0
SW_THREAD_END_BLIND = 0
SW_THREAD_END_REVOLUTIONS = 1
SW_END_COND_BLIND = 0
SW_END_COND_THROUGH_ALL = 1
SW_COSMETIC_STANDARD_NONE = -2  # swCosmeticStandardType_e.swStandardType_StandardNone
SW_COSMETIC_END_BLIND = 0
SW_COSMETIC_END_THROUGH = 2


THREAD_TABLE = {
    "M3X0.5": {"label": "M3x0.5", "nominal_mm": 3.0, "pitch_mm": 0.5, "tap_drill_mm": 2.5},
    "M4X0.7": {"label": "M4x0.7", "nominal_mm": 4.0, "pitch_mm": 0.7, "tap_drill_mm": 3.3},
    "M5X0.8": {"label": "M5x0.8", "nominal_mm": 5.0, "pitch_mm": 0.8, "tap_drill_mm": 4.2},
    "M6X1.0": {"label": "M6x1.0", "nominal_mm": 6.0, "pitch_mm": 1.0, "tap_drill_mm": 5.0},
    "M8X1.25": {"label": "M8x1.25", "nominal_mm": 8.0, "pitch_mm": 1.25, "tap_drill_mm": 6.8},
    "M10X1.5": {"label": "M10x1.5", "nominal_mm": 10.0, "pitch_mm": 1.5, "tap_drill_mm": 8.5},
    "M12X1.75": {"label": "M12x1.75", "nominal_mm": 12.0, "pitch_mm": 1.75, "tap_drill_mm": 10.2},
}

THREAD_ALIASES = {
    "M3": "M3X0.5",
    "M4": "M4X0.7",
    "M5": "M5X0.8",
    "M6": "M6X1.0",
    "M8": "M8X1.25",
    "M10": "M10X1.5",
    "M12": "M12X1.75",
}

FACE_CONFIGS = {
    "front": {"base_plane": "Front Plane", "axis": 2, "plane_axes": (0, 1)},
    "top": {"base_plane": "Top Plane", "axis": 1, "plane_axes": (0, 2)},
    "right": {"base_plane": "Right Plane", "axis": 0, "plane_axes": (1, 2)},
}


@dataclass
class ThreadedHoleParams:
    """@brief 螺纹孔样件参数，单位均为 mm。"""

    thread_label: str
    block_length_mm: float
    block_width_mm: float
    block_thickness_mm: float
    hole_x_mm: float
    hole_y_mm: float
    nominal_diameter_mm: float
    pitch_mm: float
    tap_drill_diameter_mm: float
    pilot_depth_mm: float
    thread_depth_mm: float
    mouth_chamfer_mm: float
    through_hole: bool
    hole_face: str
    thread_class: str
    right_handed: bool
    visible_thread_mode: str
    thread_representation: str = "cosmetic"


def normalize_thread_key(value: str) -> str:
    """@brief 将 M6、M6x1、M6x1.0 等写法归一到表键。"""
    raw = value.strip().upper().replace(" ", "").replace("*", "X")
    if raw in THREAD_ALIASES:
        return THREAD_ALIASES[raw]
    if "X" not in raw:
        raise ValueError(f"暂不支持的螺纹规格: {value}")
    major, pitch = raw.split("X", 1)
    try:
        pitch_value = float(pitch)
    except ValueError as exc:
        raise ValueError(f"螺距格式错误: {value}") from exc
    key = f"{major}X{pitch_value:g}"
    for known in THREAD_TABLE:
        known_major, known_pitch = known.split("X", 1)
        if known_major == major and abs(float(known_pitch) - pitch_value) < 1e-9:
            return known
    raise ValueError(f"暂不支持的螺纹规格: {value}，可选: {', '.join(sorted(THREAD_ALIASES))}")


def resolve_thread_spec(value: str, tap_drill_override: float | None = None) -> dict:
    """@brief 解析 ISO 公制螺纹；表外规格必须显式提供攻丝底孔。"""
    try:
        key = normalize_thread_key(value)
    except ValueError:
        raw = value.strip().upper().replace(" ", "").replace("*", "X")
        match = re.fullmatch(r"M(\d+(?:\.\d+)?)X(\d+(?:\.\d+)?)", raw)
        if match is None or tap_drill_override is None:
            raise
        nominal = float(match.group(1))
        pitch = float(match.group(2))
        return {
            "label": f"M{nominal:g}x{pitch:g}",
            "nominal_mm": nominal,
            "pitch_mm": pitch,
            "tap_drill_mm": float(tap_drill_override),
            "source": "user-specified",
        }
    spec = dict(THREAD_TABLE[key])
    if tap_drill_override is not None:
        spec["tap_drill_mm"] = float(tap_drill_override)
        spec["source"] = "user-override"
    else:
        spec["source"] = "verified-table"
    return spec


def finite_number(name: str, value: float) -> float:
    """@brief 校验有限数值。"""
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} 必须是有限数值")
    return number


def positive_number(name: str, value: float) -> float:
    """@brief 校验正有限数值。"""
    number = finite_number(name, value)
    if number <= 0.0:
        raise ValueError(f"{name} 必须大于 0")
    return number


def validate_basename(value: str) -> str:
    """@brief 防止输出文件名逃离指定目录。"""
    name = str(value).strip()
    if not name or name in {".", ".."} or Path(name).name != name or any(char in name for char in '<>:"/\\|?*'):
        raise ValueError("basename 必须是不含路径或 Windows 非法字符的文件名")
    return name


def face_config(face_name: str) -> dict:
    """@brief 获取打孔面的坐标配置。"""
    key = face_name.strip().lower()
    if key not in FACE_CONFIGS:
        raise ValueError(f"暂不支持的打孔面: {face_name}，可选: top/front/right")
    return FACE_CONFIGS[key]


def assert_feature(feature, label: str):
    """@brief 检查 SolidWorks 特征对象。"""
    if feature is None:
        raise RuntimeError(f"{label} 创建失败")
    print(f"OK {label}: {getattr(feature, 'Name', '<未命名>')}")
    return feature


def clear(model) -> None:
    """@brief 清空选择集。"""
    model.ClearSelection2(True)


def hide_reference_planes(model) -> None:
    """@brief 导出预览前隐藏参考平面，避免构造几何污染交付图。"""
    clear(model)
    try:
        if bool(get_com_member(model, "GetVisibilityOfConstructPlanes")):
            get_com_member(model, "ViewDispRefplanes")
    except Exception as exc:
        print(f"WARN 隐藏参考平面失败: {exc}")
    clear(model)


def hide_visible_thread_sketch(model, name: str) -> bool:
    """@brief 隐藏可见螺旋线草图，避免透过实体显示的虚线污染标准预览。"""
    clear(model)
    feature = model.FeatureByName(name)
    if feature is None or not bool(feature.Select2(False, 0)):
        clear(model)
        return False
    get_com_member(model, "BlankSketch")
    clear(model)
    return True


def select_plane(model, plane_name: str) -> str:
    """@brief 兼容中英文基准面名称并选择。"""
    clear(model)
    aliases = {
        "Front Plane": ("Front Plane", "前视基准面"),
        "Top Plane": ("Top Plane", "上视基准面"),
        "Right Plane": ("Right Plane", "右视基准面"),
    }[plane_name]
    for name in aliases:
        selected = model.Extension.SelectByID2(
            name,
            "PLANE",
            0,
            0,
            0,
            False,
            0,
            create_empty_dispatch_variant(),
            0,
        )
        if selected:
            return name
    raise RuntimeError(f"无法选择基准面: {plane_name}")


def _native_name(obj) -> str:
    """Never guess a localized feature name or write one back to the tree."""
    name = str(get_com_member(obj, "Name") or "")
    if not name.strip():
        raise RuntimeError("无法回读 SolidWorks 实际名称，停止建模")
    return name


def _feature_type(feature):
    kind = str(get_com_member(feature, "GetTypeName2") or "")
    if kind == "ICE":
        return str(get_com_member(feature, "GetTypeName", default=None) or kind)
    return kind


def _remember(feature_map, role, feature):
    name = _native_name(feature)
    kind = _feature_type(feature)
    if not kind:
        raise RuntimeError(f"无法回读特征类型: {name}")
    feature_map[role] = {"name": name, "type": kind}
    return name


def current_sketch_name(model) -> str:
    """@brief 获取当前草图的实际名称。"""
    active = get_com_member(model.SketchManager, "ActiveSketch")
    if active is None:
        raise RuntimeError("未进入草图编辑态")
    feature = get_com_member(active, "GetFeature", default=None)
    return _native_name(feature if feature is not None else active)


def create_offset_plane(model, base_plane: str, offset_mm: float) -> str:
    """@brief 创建偏置平面，后续选择使用原生名。"""
    select_plane(model, base_plane)
    feature = assert_feature(model.FeatureManager.InsertRefPlane(8, mm(offset_mm), 0, 0, 0, 0), "孔起始面")
    return _native_name(feature)


def select_sketch(model, name: str) -> None:
    """@brief 选择指定草图。"""
    clear(model)
    selected = model.Extension.SelectByID2(
        name,
        "SKETCH",
        0,
        0,
        0,
        False,
        0,
        create_empty_dispatch_variant(),
        0,
    )
    if not selected:
        raise RuntimeError(f"无法选择草图: {name}")


def cut_hole_from_sketch(model, sketch_name: str, depth_mm: float, label: str, through: bool = False,
                         *, taper_rad: float = 0.0):
    """@brief 按草图创建定深或完全贯穿的切除。"""
    select_sketch(model, sketch_name)
    end_condition = SW_END_COND_THROUGH_ALL if through else SW_END_COND_BLIND
    feature = model.FeatureManager.FeatureCut4(
        True, False, False, end_condition, SW_END_COND_BLIND, mm(depth_mm), 0,
        taper_rad > 0, False, False, False, taper_rad, 0.0,
        False, False, False, False, False,
        True, True, True, True,
        False, 0, 0, False, False,
    )
    return assert_feature(feature, label)


def circle_center_radius(edge):
    """@brief 读取圆边圆心和半径。"""
    try:
        curve = get_com_member(edge, "GetCurve")
        if not curve or not get_com_member(curve, "IsCircle"):
            return None
        values = get_com_member(curve, "CircleParams")
        return (float(values[0]), float(values[1]), float(values[2])), float(values[6])
    except Exception:
        return None


def all_edges(model):
    """@brief 枚举实体所有边线。"""
    model.ForceRebuild3(False)
    edges = []
    for body in get_com_member(model, "GetBodies2", SW_SOLID_BODY, False) or []:
        edges.extend(list(get_com_member(body, "GetEdges") or []))
    return edges


def model_point_from_local(params: ThreadedHoleParams, u_m: float, v_m: float, axis_m: float) -> tuple[float, float, float]:
    """@brief 将打孔面局部坐标转换为模型 XYZ 坐标。"""
    config = face_config(params.hole_face)
    coords = [0.0, 0.0, 0.0]
    coords[config["plane_axes"][0]] = u_m
    coords[config["plane_axes"][1]] = v_m
    coords[config["axis"]] = axis_m
    return tuple(coords)


def locate_hole_mouth_edge(model, params: ThreadedHoleParams, select: bool = True):
    """@brief 定位打孔起始面的孔口圆边和圆心。"""
    config = face_config(params.hole_face)
    axis_index = config["axis"]
    u_index, v_index = config["plane_axes"]
    face_offset = mm(params.block_thickness_mm)
    target_radius = mm(params.tap_drill_diameter_mm / 2.0)
    if select:
        clear(model)
    for edge in all_edges(model):
        data = circle_center_radius(edge)
        if not data:
            continue
        center, radius = data
        center_matches = (
            abs(center[u_index] - mm(params.hole_x_mm)) < mm(0.2)
            and abs(center[v_index] - mm(params.hole_y_mm)) < mm(0.2)
            and abs(abs(center[axis_index]) - face_offset) < mm(0.5)
        )
        radius_matches = abs(radius - target_radius) < mm(0.3)
        if center_matches and radius_matches:
            if not select or edge.Select2(False, 0):
                return edge, center
    raise RuntimeError("未找到打孔起始面的孔口圆边")


def select_hole_mouth_edge(model, params: ThreadedHoleParams):
    """@brief 选择打孔起始面的孔口圆边。"""
    edge, _center = locate_hole_mouth_edge(model, params, select=True)
    return edge


def add_hole_mouth_chamfer(model, params: ThreadedHoleParams):
    """@brief 给孔口添加 45 度小倒角。"""
    select_hole_mouth_edge(model, params)
    feature = model.FeatureManager.InsertFeatureChamfer(
        4, 1, mm(params.mouth_chamfer_mm), math.pi / 4.0, 0, 0, 0, 0
    )
    assert_feature(feature, "孔口倒角")
    clear(model)
    return feature


def cut_thread_mouth(model, params: ThreadedHoleParams, entry_plane: str):
    """Cut a 45° cone without relying on a continuous edge after SweepThread."""
    width = params.mouth_chamfer_mm
    radius = params.tap_drill_diameter_mm / 2.0
    center = mm(params.hole_x_mm), mm(params.hole_y_mm)
    before = _volume_mm3(model)
    with sketch(model, entry_plane, add_to_db=True):
        name = current_sketch_name(model)
        circle = sketch_circle(model, *center, mm(radius + width))
        if circle is None:
            raise RuntimeError("创建孔口倒角草图失败")
        quality = fully_define_sketch(model)
        quality["sketch_name"] = name
        verify_circle_profile(circle, center, mm(2 * (radius + width)), quality)
    feature = cut_hole_from_sketch(model, name, width, "螺纹孔口倒角", taper_rad=math.pi / 4)
    if not model.ForceRebuild3(False):
        raise RuntimeError("螺纹孔口倒角重建失败")
    removed = before - _volume_mm3(model)
    # Teeth can only decrease the material removed versus an unthreaded bore.
    maximum = math.pi * width**2 * (radius + width / 3)
    if not 0 < removed <= maximum + 1e-5:
        raise RuntimeError(f"螺纹孔口倒角的切削体积异常: {removed:g} mm³")
    for face in get_com_member(feature, "GetFaces") or ():
        surface = get_com_member(face, "GetSurface")
        if get_com_member(surface, "IsCone"):
            angle = abs(math.degrees(get_com_member(surface, "ConeParams2")[7]))
            if math.isclose(angle, 45, abs_tol=1e-5):
                quality.update(half_angle_deg=angle, removed_volume_mm3=removed)
                return feature, quality
    raise RuntimeError("螺纹孔口未找到 45° 倒角锥面")


def _cosmetic_end(params):
    # A through pilot can still be threaded to a shorter, specified depth.
    full = params.through_hole and math.isclose(params.thread_depth_mm, params.block_thickness_mm, abs_tol=1e-9)
    return SW_COSMETIC_END_THROUGH if full else SW_COSMETIC_END_BLIND


def add_cosmetic_thread_feature(model, params: ThreadedHoleParams):
    """Attach a native annotation to the tap drill. No Thread Profiles library is required."""
    note = f"{params.thread_label} - {params.thread_class} {'RH' if params.right_handed else 'LH'}"
    try:
        select_hole_mouth_edge(model, params)
        # The template specifies the major diameter and callout explicitly. It
        # does not choose a localized Toolbox standard or infer a thread pitch.
        feature = model.FeatureManager.InsertCosmeticThread3(
            SW_COSMETIC_STANDARD_NONE, "", "", mm(params.nominal_diameter_mm),
            _cosmetic_end(params), mm(params.thread_depth_mm), note,
        )
        return assert_feature(feature, f"{params.thread_label} 装饰螺纹线")
    finally:
        clear(model)


def add_real_thread_feature(model, params: ThreadedHoleParams):
    """@brief 创建 SolidWorks 原生 Thread 特征，必要参数设置失败时停止。"""
    edge, _center = locate_hole_mouth_edge(model, params, select=False)
    thread_data = model.FeatureManager.CreateDefinition(SW_FM_SWEEP_THREAD)
    if thread_data is None:
        raise RuntimeError("CreateDefinition(swFmSweepThread) 返回 None")

    thread_data.InitializeThreadData()

    clear(model)
    if not edge.Select2(False, 1):
        raise RuntimeError("选择孔口圆边失败，ThreadFeatureData 要求该引用的选择标记为 1")

    end_condition = SW_THREAD_END_REVOLUTIONS if params.through_hole else SW_THREAD_END_BLIND
    end_value = (
        ("Revolutions", params.thread_depth_mm / params.pitch_mm)
        if params.through_hole
        else ("BlindDepth", mm(params.thread_depth_mm))
    )
    for attr, value in (
        ("Edge", edge),
        ("Type", "Metric Tap"),
        ("ThreadMethod", SW_THREAD_METHOD_CUT),
        ("EndCondition", end_condition),
        end_value,
        ("Size", params.thread_label),
        ("PitchOverride", True),
        ("Pitch", mm(params.pitch_mm)),
        ("DiameterOverride", False),
        ("RightHanded", params.right_handed),
    ):
        try:
            setattr(thread_data, attr, value)
        except Exception as exc:
            raise RuntimeError(f"设置实体螺纹 {attr} 失败: {exc}") from exc

    feature = model.FeatureManager.CreateFeature(thread_data)
    if feature is None:
        raise RuntimeError("CreateFeature(ThreadFeatureData) 返回 None")
    return assert_feature(feature, f"{params.thread_label} 真实内螺纹")


def visible_helix_plan(params: ThreadedHoleParams) -> dict:
    """@brief 返回保持真实螺距且不越过孔底/出口的螺旋线采样计划。"""
    start_offset_mm = min(0.3, params.thread_depth_mm * 0.1)
    maximum_depth_mm = params.block_thickness_mm if params.through_hole else params.pilot_depth_mm
    end_depth_mm = min(params.thread_depth_mm, maximum_depth_mm)
    axial_depth_mm = end_depth_mm - start_offset_mm
    if axial_depth_mm <= 0.0:
        raise ValueError("可见螺旋线的有效轴向深度必须大于 0")
    turns = axial_depth_mm / params.pitch_mm
    segment_count = max(32, int(math.ceil(turns * 32.0)))
    return {
        "start_offset_mm": start_offset_mm,
        "axial_depth_mm": axial_depth_mm,
        "turns": turns,
        "segment_count": segment_count,
    }


def add_visible_thread_helix(model, params: ThreadedHoleParams, feature_map) -> int:
    """@brief 用 3D 草图短线段生成可见内螺纹螺旋线。"""
    _edge, mouth_center = locate_hole_mouth_edge(model, params, select=False)
    config = face_config(params.hole_face)
    axis_index = config["axis"]
    mouth_axis = mouth_center[axis_index]
    inward_sign = -1.0 if mouth_axis >= 0 else 1.0
    plan = visible_helix_plan(params)
    turns = plan["turns"]
    segment_count = plan["segment_count"]
    radius = mm(max(params.tap_drill_diameter_mm / 2.0 + 0.15, params.nominal_diameter_mm / 2.0 - 0.08))
    start_offset = mm(plan["start_offset_mm"])
    z_depth = mm(plan["axial_depth_mm"])
    winding_sign = 1.0 if params.right_handed else -1.0

    sketch_mgr = model.SketchManager
    sketch_mgr.Insert3DSketch(True)
    try:
        sketch_name = current_sketch_name(model)
        previous = None
        created = 0
        for index in range(segment_count + 1):
            angle = winding_sign * 2.0 * math.pi * turns * index / segment_count
            axis_value = mouth_axis + inward_sign * (start_offset + z_depth * index / segment_count)
            point = model_point_from_local(
                params,
                mm(params.hole_x_mm) + radius * math.cos(angle),
                mm(params.hole_y_mm) + radius * math.sin(angle),
                axis_value,
            )
            if previous is not None:
                segment = sketch_mgr.CreateLine(
                    previous[0],
                    previous[1],
                    previous[2],
                    point[0],
                    point[1],
                    point[2],
                )
                if segment:
                    created += 1
            previous = point
    finally:
        sketch_mgr.Insert3DSketch(True)

    _remember(feature_map, "helix", model.FeatureByName(sketch_name))
    print(f"OK 可见螺纹螺旋线: {created} 段, {turns:.3f} 圈")
    return created


def write_thread_properties(model, params: ThreadedHoleParams, thread_status: str, visible_segments: int) -> None:
    """@brief 写入模型自定义属性。"""
    manager = model.Extension.CustomPropertyManager("")
    manager.Add3("螺纹规格", 30, f"{params.thread_label} internal thread", 2)
    manager.Add3("攻丝底孔", 30, f"{params.tap_drill_diameter_mm} mm", 2)
    manager.Add3("螺纹深度", 30, f"{params.thread_depth_mm} mm", 2)
    manager.Add3("底孔深度", 30, f"{params.pilot_depth_mm} mm", 2)
    manager.Add3("螺纹公差等级", 30, params.thread_class, 2)
    manager.Add3("螺纹旋向", 30, "RH" if params.right_handed else "LH", 2)
    manager.Add3("孔终止条件", 30, "through" if params.through_hole else "blind", 2)
    manager.Add3("螺纹状态", 30, thread_status, 2)
    manager.Add3("可见螺纹螺旋线", 30, f"{visible_segments} segments", 2)
    description = ("使用原生装饰螺纹线，底孔内壁无实体牙型。"
                   if params.thread_representation == "cosmetic" else "使用 Metric Tap 实体切削内螺纹。")
    manager.Add3("螺纹建模说明", 30, description + "公差等级为标注属性。", 2)


def build_params(args) -> ThreadedHoleParams:
    """@brief 从命令行参数生成螺纹孔参数。"""
    block_length = positive_number("block_length", args.block_length)
    block_width = positive_number("block_width", args.block_width)
    block_thickness = positive_number("block_thickness", args.block_thickness)
    hole_x = finite_number("hole_x", args.hole_x)
    hole_y = finite_number("hole_y", args.hole_y)
    mouth_chamfer = positive_number("mouth_chamfer", args.mouth_chamfer)
    tap_drill_override = None if args.tap_drill is None else positive_number("tap_drill", args.tap_drill)
    spec = resolve_thread_spec(args.thread, tap_drill_override)
    nominal = positive_number("nominal_diameter", spec["nominal_mm"])
    pitch = positive_number("pitch", spec["pitch_mm"])
    tap_drill = positive_number("tap_drill", spec["tap_drill_mm"])
    if tap_drill >= nominal:
        raise ValueError("攻丝底孔直径必须小于螺纹公称直径")

    thread_depth = args.thread_depth
    if thread_depth is None:
        thread_depth = block_thickness if args.through else min(nominal * 2.0, block_thickness - 4.0)
    thread_depth = positive_number("thread_depth", thread_depth)
    pilot_depth = args.pilot_depth
    if args.through:
        if pilot_depth is not None and not math.isclose(float(pilot_depth), block_thickness, rel_tol=0.0, abs_tol=1e-9):
            raise ValueError("贯穿孔的 pilot_depth 由零件厚度决定，请删除 --pilot-depth")
        pilot_depth = block_thickness
        if thread_depth > block_thickness:
            raise ValueError("贯穿孔的螺纹深度不能大于零件厚度")
    else:
        if pilot_depth is None:
            pilot_depth = min(thread_depth + max(pitch, 1.0), block_thickness - 1.0)
        pilot_depth = positive_number("pilot_depth", pilot_depth)
        if pilot_depth >= block_thickness:
            raise ValueError("盲孔底孔深度不能大于等于零件厚度；需要贯穿孔请传 --through")
        if thread_depth > pilot_depth:
            raise ValueError("螺纹深度不能大于底孔深度")

    required_radius = max(nominal / 2.0, tap_drill / 2.0 + mouth_chamfer)
    if abs(hole_x) + required_radius >= block_length / 2.0:
        raise ValueError("孔位 X 超出基体可用范围，未保留螺纹大径/倒角边界")
    if abs(hole_y) + required_radius >= block_width / 2.0:
        raise ValueError("孔位 Y 超出基体可用范围，未保留螺纹大径/倒角边界")

    hole_face = args.hole_face.strip().lower()
    face_config(hole_face)
    thread_class = str(getattr(args, "thread_class", "6H")).strip()
    if not thread_class:
        raise ValueError("thread_class 不能为空")
    handedness = str(getattr(args, "handedness", "right")).strip().lower()
    if handedness not in {"right", "left"}:
        raise ValueError("handedness 必须为 right 或 left")
    visible_thread_mode = str(getattr(args, "visible_thread", "never")).strip().lower()
    if visible_thread_mode == "fallback":  # Historical CLI spelling, no fallback is performed.
        visible_thread_mode = "never"
    if visible_thread_mode not in {"always", "never"}:
        raise ValueError("visible_thread 必须为 always 或 never")
    representation = getattr(args, "thread_representation", "cosmetic")
    if representation not in ("cosmetic", "modeled"):
        raise ValueError("thread_representation 必须为 cosmetic 或 modeled")
    if representation == "modeled" and mouth_chamfer >= min(pilot_depth, thread_depth):
        raise ValueError("mouth_chamfer 必须小于底孔和螺纹深度")
    if representation == "cosmetic" and visible_thread_mode == "always":
        raise ValueError("--visible-thread always 仅支持 --thread-representation modeled")
    return ThreadedHoleParams(
        thread_label=spec["label"],
        block_length_mm=block_length,
        block_width_mm=block_width,
        block_thickness_mm=block_thickness,
        hole_x_mm=hole_x,
        hole_y_mm=hole_y,
        nominal_diameter_mm=nominal,
        pitch_mm=pitch,
        tap_drill_diameter_mm=tap_drill,
        pilot_depth_mm=pilot_depth,
        thread_depth_mm=thread_depth,
        mouth_chamfer_mm=mouth_chamfer,
        through_hole=bool(args.through),
        hole_face=hole_face,
        thread_class=thread_class,
        right_handed=handedness == "right",
        visible_thread_mode=visible_thread_mode,
        thread_representation=representation,
    )


def collect_thread_feature_evidence(model, feature_map, visible_segments: int) -> dict:
    """@brief 重建后回读特征树，不把 COM 返回对象等同于持久化成功。"""
    features = []
    guard = 0

    def traverse(feature, next_member: str, parent: str | None = None) -> None:
        """@brief 遍历同级特征及其子特征；CosmeticThread 通常挂在切除特征下。"""
        nonlocal guard
        while feature is not None and guard < 10000:
            name = str(get_com_member(feature, "Name") or "")
            item = {
                "name": name,
                "type": _feature_type(feature),
            }
            if parent:
                item["parent"] = parent
            features.append(item)
            guard += 1
            subfeature = get_com_member(feature, "GetFirstSubFeature")
            if subfeature is not None:
                traverse(subfeature, "GetNextSubFeature", parent=name)
            feature = get_com_member(feature, next_member)

    traverse(get_com_member(model, "FirstFeature"), "GetNextFeature")
    def present(role):
        expected = feature_map.get(role)
        return bool(expected and any(
            item["name"] == expected["name"] and item["type"] == expected["type"] for item in features
        ))

    has_real = present("thread") and feature_map["thread"]["type"] in {"SweepThread", "Thread"}
    has_cosmetic = present("cosmetic") and feature_map["cosmetic"]["type"] == "CosmeticThread"
    has_visible = visible_segments > 0 and present("helix")
    representation = "real-thread" if has_real else "cosmetic-thread" if has_cosmetic else "visible-helix" if has_visible else "metadata-only"
    return {
        "representation": representation,
        "feature_map": dict(feature_map),
        "has_tap_drill_cut": present("tap_drill"),
        "has_mouth_chamfer": present("mouth_chamfer"),
        "has_real_thread": has_real,
        "has_cosmetic_thread": has_cosmetic,
        "has_visible_helix": has_visible,
        "features": features,
    }


def require_thread_representation(evidence: dict, requested: str) -> str:
    """@brief 严格区分原生装饰螺纹线和实体切削，任何情况下都不自动换模式。"""
    removed = evidence.get("removed_volume_mm3")
    if requested == "cosmetic":
        if evidence.get("representation") != "cosmetic-thread" or not evidence.get("has_cosmetic_thread"):
            raise RuntimeError("重建后未找到原生装饰螺纹线，停止交付")
        if removed is None or not math.isclose(removed, 0, abs_tol=1e-6):
            raise RuntimeError("创建装饰螺纹线后实体体积发生变化，停止交付")
        return "cosmetic-thread-verified"
    if requested != "modeled":
        raise ValueError("无法识别螺纹表达方式")
    if evidence.get("representation") != "real-thread" or not evidence.get("has_real_thread"):
        raise RuntimeError("重建后未找到实体 Thread 特征，停止交付")
    if removed is None or not math.isfinite(removed) or removed <= 0:
        raise RuntimeError("缺少实体螺纹切削体积证据，停止交付")
    return "real-thread-verified"


def _volume_mm3(model):
    """Measure a single solid before the cut and again before any chamfer."""
    bodies = list(get_com_member(model, "GetBodies2", SW_SOLID_BODY, False) or ())
    if len(bodies) != 1:
        raise RuntimeError("螺纹样件必须只有一个实体")
    volume = float(get_com_member(bodies[0], "GetMassProperties", 1.0)[3]) * 1e9
    if not math.isfinite(volume) or volume <= 0:
        raise RuntimeError("无法核对螺纹样件的实体体积")
    return volume


def _verify_cosmetic_thread(model, params, feature_map, feature, removed_volume_mm3):
    """Confirm the native child feature survived the rebuild and the cut bore did not change."""
    evidence = collect_thread_feature_evidence(model, feature_map, 0)
    evidence["removed_volume_mm3"] = removed_volume_mm3
    require_thread_representation(evidence, "cosmetic")
    if (_native_name(feature) != feature_map["cosmetic"]["name"] or _feature_type(feature) != "CosmeticThread"
            or get_com_member(feature, "IsSuppressed")):
        raise RuntimeError("装饰螺纹线身份不符或已压缩")
    data = get_com_member(feature, "GetDefinition")
    if data is None:
        raise RuntimeError("无法回读装饰螺纹线定义")
    end = int(get_com_member(data, "EndCondition"))
    diameter = float(get_com_member(data, "Diameter")) * 1000
    depth = (params.block_thickness_mm if end == SW_COSMETIC_END_THROUGH
             else float(get_com_member(data, "BlindDepth")) * 1000)
    if (end != _cosmetic_end(params)
            or not math.isclose(diameter, params.nominal_diameter_mm, abs_tol=1e-6)
            or not math.isclose(depth, params.thread_depth_mm, abs_tol=1e-6)):
        raise RuntimeError("装饰螺纹线的直径、深度或终止条件不符")
    evidence.update(diameter_mm=diameter, thread_depth_mm=depth, end_condition=end)
    return evidence


def _verify_thread(model, params, feature_map, removed_volume_mm3, visible_segments=0):
    evidence = collect_thread_feature_evidence(model, feature_map, visible_segments)
    evidence["removed_volume_mm3"] = removed_volume_mm3
    require_thread_representation(evidence, "modeled")
    feature = model.FeatureByName(feature_map["thread"]["name"])
    if (feature is None or _feature_type(feature) != feature_map["thread"]["type"]
            or get_com_member(feature, "IsSuppressed")):
        raise RuntimeError("未找到原始实体螺纹特征")
    data = get_com_member(feature, "GetDefinition")
    if data is None:
        raise RuntimeError("无法回读实体螺纹定义")
    profile, size = str(data.Type), str(data.Size)
    profile_name = PureWindowsPath(profile).name.casefold().removesuffix(".sldlfp")
    spec = resolve_thread_spec(size, params.tap_drill_diameter_mm)
    pitch = float(data.Pitch) * 1000
    depth = float(data.Revolutions) * pitch if params.through_hole else float(data.BlindDepth) * 1000
    right_handed = bool(data.RightHanded)
    end = SW_THREAD_END_REVOLUTIONS if params.through_hole else SW_THREAD_END_BLIND
    if (profile_name != "metric tap" or int(data.ThreadMethod) != SW_THREAD_METHOD_CUT
            or int(data.EndCondition) != end or right_handed != params.right_handed
            or not math.isclose(spec["nominal_mm"], params.nominal_diameter_mm, abs_tol=1e-6)
            or not math.isclose(spec["pitch_mm"], params.pitch_mm, abs_tol=1e-6)
            or not math.isclose(pitch, params.pitch_mm, abs_tol=1e-6)
            or not math.isclose(depth, params.thread_depth_mm, abs_tol=1e-6)):
        raise RuntimeError("实体螺纹规格、旋向、螺距或深度不符，停止交付")
    evidence.update(profile=profile, size=size, pitch_mm=pitch, thread_depth_mm=depth, right_handed=right_handed)
    return evidence


def create_threaded_hole_block(params: ThreadedHoleParams, output_dir: Path, basename: str):
    """@brief 创建螺纹孔样件并保存导出审查。"""
    if params.thread_representation not in ("cosmetic", "modeled"):
        raise ValueError("thread_representation 必须为 cosmetic 或 modeled")
    basename = validate_basename(basename)
    output_dir.mkdir(parents=True, exist_ok=True)
    part_path = output_dir / f"{basename}.SLDPRT"
    step_path = output_dir / f"{basename}.step"
    param_path = output_dir / f"{basename}_parameters.json"

    session = SolidWorksSession(visible=True, max_documents=1)
    for doc in get_com_member(session.sw, "GetDocuments") or []:
        title = str(get_com_member(doc, "GetTitle") or "").rstrip(" *").casefold()
        if title in {part_path.name.casefold(), part_path.stem.casefold()}:
            raise RuntimeError(f"同名文档已打开，请更换输出基名: {part_path.name}")
    model = session.new_part()
    config = face_config(params.hole_face)

    feature_map = {}
    with sketch(model, config["base_plane"]) as base_sketch:
        if sketch_rectangle(model, 0, 0, mm(params.block_length_mm), mm(params.block_width_mm)) is None:
            raise RuntimeError("样件基体矩形创建失败")
        base_quality = fully_define_sketch(model)
        base_quality["sketch_name"] = current_sketch_name(model)
    base_feature = extrude_boss(model, base_sketch, mm(params.block_thickness_mm), direction=False)
    _remember(feature_map, "base", assert_feature(base_feature, "基体"))

    top_plane = create_offset_plane(model, config["base_plane"], params.block_thickness_mm)
    with sketch(model, top_plane):
        hole_sketch = current_sketch_name(model)
        center = mm(params.hole_x_mm), mm(params.hole_y_mm)
        diameter = mm(params.tap_drill_diameter_mm)
        circle = sketch_circle(model, *center, diameter / 2)
        if circle is None:
            raise RuntimeError("攻丝底孔草图创建失败")
        pilot_quality = fully_define_sketch(model)
        pilot_quality["sketch_name"] = hole_sketch
        verify_circle_profile(circle, center, diameter, pilot_quality)
    cut_feature = cut_hole_from_sketch(
        model,
        hole_sketch,
        params.pilot_depth_mm,
        f"{params.thread_label} 攻丝底孔 {params.tap_drill_diameter_mm}mm",
        through=params.through_hole,
    )
    _remember(feature_map, "tap_drill", cut_feature)

    if not model.ForceRebuild3(False):
        raise RuntimeError("攻丝底孔重建失败")
    before = _volume_mm3(model)
    modeled = params.thread_representation == "modeled"
    if modeled:
        _remember(feature_map, "thread", add_real_thread_feature(model, params))
    else:
        cosmetic = add_cosmetic_thread_feature(model, params)
        _remember(feature_map, "cosmetic", cosmetic)
    if not model.ForceRebuild3(False):
        raise RuntimeError("螺纹创建后重建失败")
    removed_volume_mm3 = before - _volume_mm3(model)
    def verify(segments=0):
        if modeled:
            return _verify_thread(model, params, feature_map, removed_volume_mm3, segments)
        return _verify_cosmetic_thread(model, params, feature_map, cosmetic, removed_volume_mm3)

    verify()
    method = "ThreadFeatureData" if modeled else "InsertCosmeticThread3"
    thread_attempts = [{"method": method, "result": "created"}]
    should_add_visible = modeled and params.visible_thread_mode == "always"
    visible_segments = add_visible_thread_helix(model, params, feature_map) if should_add_visible else 0
    sketches = {"base": base_quality, "tap_drill": pilot_quality}
    if modeled:
        chamfer, sketches["mouth_chamfer"] = cut_thread_mouth(model, params, top_plane)
    else:
        chamfer = add_hole_mouth_chamfer(model, params)
    _remember(feature_map, "mouth_chamfer", chamfer)

    set_document_appearance(model, "silver")
    if not model.ForceRebuild3(False):
        raise RuntimeError("孔口倒角后重建失败")
    thread_evidence = verify(visible_segments)
    if not thread_evidence["has_tap_drill_cut"] or not thread_evidence["has_mouth_chamfer"]:
        raise RuntimeError("重建后未找到攻丝底孔切除或孔口倒角，停止交付")
    thread_status = require_thread_representation(thread_evidence, params.thread_representation)
    write_thread_properties(model, params, thread_status, visible_segments)
    hide_reference_planes(model)
    model.ViewZoomtofit2()

    thread_evidence_preview_path = None
    if visible_segments > 0:
        thread_evidence_preview_path = output_dir / f"{basename}_thread_evidence.bmp"
        save_preview(model, thread_evidence_preview_path, "isometric")
        if not hide_visible_thread_sketch(model, feature_map["helix"]["name"]):
            print("WARN 可见螺旋线草图隐藏失败，标准预览可能出现穿透实体的草图线")

    param_path.write_text(
        json.dumps(
            {
                "units": "mm",
                "params": asdict(params),
                "thread_representation": params.thread_representation,
                "thread_status": thread_status,
                "thread_attempts": thread_attempts,
                "thread_evidence": thread_evidence,
                "sketch_quality": sketches,
                "thread_evidence_preview": str(thread_evidence_preview_path) if thread_evidence_preview_path else None,
                "visible_thread_helix_segments": visible_segments,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    if not session.save(model, str(part_path)):
        raise RuntimeError(f"保存失败: {part_path}")
    if not export_to_step(model, str(step_path)):
        raise RuntimeError(f"STEP 导出失败: {step_path}")

    expected_outputs = [str(part_path), str(step_path), str(param_path)]
    if thread_evidence_preview_path is not None:
        expected_outputs.append(str(thread_evidence_preview_path))
    report, report_path = run_review(
        model,
        output_dir,
        basename=basename,
        expected_outputs=expected_outputs,
    )
    print(f"审查报告: {report_path}")
    print(f"审查状态: {report['evaluation']['status']} / {report['evaluation']['score']}")
    print(f"螺纹状态: {thread_status}")
    if report["evaluation"]["status"] == "pass":
        session.finish_part(model, str(part_path))
    return {
        "part_path": str(part_path),
        "step_path": str(step_path),
        "param_path": str(param_path),
        "review_path": str(report_path),
        "review": report["evaluation"],
        "thread_representation": params.thread_representation,
        "thread_status": thread_status,
        "thread_evidence_preview": str(thread_evidence_preview_path) if thread_evidence_preview_path else None,
    }


def parse_args():
    """@brief 解析命令行参数。"""
    parser = argparse.ArgumentParser(description="生成 SolidWorks 内螺纹孔样件。")
    parser.add_argument("--thread", default="M6", help="螺纹规格，默认 M6；支持 M3/M4/M5/M6/M8/M10/M12 或 M6x1.0。")
    parser.add_argument("--thread-representation", choices=("cosmetic", "modeled"), default="cosmetic",
                        help="cosmetic 为默认装饰螺纹线，modeled 切削实体螺旋牙型。")
    parser.add_argument("--block-length", type=float, default=40.0, help="基体长度 mm。")
    parser.add_argument("--block-width", type=float, default=30.0, help="基体宽度 mm。")
    parser.add_argument("--block-thickness", type=float, default=16.0, help="基体厚度 mm。")
    parser.add_argument("--hole-x", type=float, default=0.0, help="孔中心 X 坐标 mm。")
    parser.add_argument("--hole-y", type=float, default=0.0, help="孔中心 Y 坐标 mm。")
    parser.add_argument("--tap-drill", type=float, help="覆盖默认攻丝底孔直径 mm。")
    parser.add_argument("--pilot-depth", type=float, help="底孔深度 mm；不传则按螺纹深度和厚度估算。")
    parser.add_argument("--thread-depth", type=float, help="螺纹深度 mm；不传默认约 2D。")
    parser.add_argument("--mouth-chamfer", type=float, default=0.6, help="孔口 45 度倒角距离 mm。")
    parser.add_argument("--through", action="store_true", help="生成贯穿底孔，默认螺纹深度为整个板厚。")
    parser.add_argument("--hole-face", choices=sorted(FACE_CONFIGS), default="top", help="打孔面，默认 top；也可选 front/right。")
    parser.add_argument("--thread-class", default="6H", help="内螺纹公差等级，默认 6H。")
    parser.add_argument("--handedness", choices=("right", "left"), default="right", help="螺纹旋向，默认右旋。")
    parser.add_argument(
        "--visible-thread",
        choices=("fallback", "always", "never"),
        default="never",
        help="实体螺纹验证通过后可用 always 附加调试草图。旧值 fallback 等同于 never。",
    )
    parser.add_argument("--basename", help="输出文件名前缀；不传则按螺纹规格生成。")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path.cwd() / "solidworks_threaded_hole_output",
        help="输出目录。",
    )
    return parser.parse_args()


def main() -> int:
    """@brief 命令行入口。"""
    args = parse_args()
    params = build_params(args)
    basename = validate_basename(args.basename or f"{params.thread_label.replace('.', '_')}_Internal_Threaded_Hole_Block")
    result = create_threaded_hole_block(params, args.output_dir, basename)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
