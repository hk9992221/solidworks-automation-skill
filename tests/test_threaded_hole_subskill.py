"""@brief solidworks-threaded-holes 子技能的离线工程逻辑回归测试。"""

from __future__ import annotations

import argparse
import importlib.util
import math
import sys
from pathlib import Path
from contextlib import nullcontext
from types import SimpleNamespace

import pytest


SCRIPT_PATH = (
    Path(__file__).resolve().parents[1]
    / "subskills"
    / "solidworks-threaded-holes"
    / "scripts"
    / "create_threaded_hole_template.py"
)
# 某些旧测试在模块收集期把简化对象留在 sys.modules，
# 动态加载子技能前必须清理该污染，否则全量测试存在顺序依赖。
for module_name in ("sw_connect", "sw_preflight"):
    if module_name in sys.modules and not getattr(sys.modules[module_name], "__file__", None):
        del sys.modules[module_name]
SPEC = importlib.util.spec_from_file_location("solidworks_threaded_hole_template", SCRIPT_PATH)
threaded = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = threaded
SPEC.loader.exec_module(threaded)


def make_args(**overrides) -> argparse.Namespace:
    """@brief 生成可覆盖的默认 CLI 参数。"""
    values = {
        "thread": "M6",
        "block_length": 40.0,
        "block_width": 30.0,
        "block_thickness": 16.0,
        "hole_x": 0.0,
        "hole_y": 0.0,
        "tap_drill": None,
        "pilot_depth": None,
        "thread_depth": None,
        "mouth_chamfer": 0.6,
        "through": False,
        "hole_face": "top",
        "thread_class": "6H",
        "handedness": "right",
        "visible_thread": "never",
    }
    values.update(overrides)
    return argparse.Namespace(**values)


class FakeFeature:
    """@brief 模拟只读原生名称。"""

    @property
    def Name(self):
        return "螺纹线1"


class FakeFeatureManager:
    """@brief 记录 FeatureCut4 的终止条件。"""

    def __init__(self):
        self.cut_calls = []

    def FeatureCut4(self, *args):
        self.cut_calls.append(args)
        return FakeFeature()


class FakeCutModel:
    """@brief 提供切除函数需要的最小模型接口。"""

    def __init__(self):
        self.FeatureManager = FakeFeatureManager()


class FakeThreadEdge:
    """@brief 记录 ThreadFeatureData 引用圆边的选择标记。"""

    def __init__(self):
        self.select_calls = []

    def Select2(self, append, mark):
        self.select_calls.append((append, mark))
        return True


class FakeThreadData:
    """@brief 模拟可动态赋值的 IThreadFeatureData。"""

    def InitializeThreadData(self):
        return None


class FakeThreadFeatureManager:
    """@brief 模拟 ThreadFeatureData 创建链。"""

    def __init__(self):
        self.data = FakeThreadData()

    def CreateDefinition(self, feature_id):
        assert feature_id == threaded.SW_FM_SWEEP_THREAD
        return self.data

    def CreateFeature(self, data):
        assert data is self.data
        return FakeFeature()


class FakeThreadModel:
    """@brief 提供真实 Thread 创建函数所需的最小模型接口。"""

    def __init__(self):
        self.FeatureManager = FakeThreadFeatureManager()

    def ClearSelection2(self, _clear_all):
        return True


class FakeTreeFeature:
    """@brief 模拟顶层特征和子特征链。"""

    def __init__(self, name, feature_type, next_feature=None, next_subfeature=None, first_subfeature=None):
        self.Name = name
        self._feature_type = feature_type
        self._next_feature = next_feature
        self._next_subfeature = next_subfeature
        self._first_subfeature = first_subfeature

    def GetTypeName2(self):
        return self._feature_type

    def GetNextFeature(self):
        return self._next_feature

    def GetNextSubFeature(self):
        return self._next_subfeature

    def GetFirstSubFeature(self):
        return self._first_subfeature


class FakeTreeModel:
    """@brief 提供 FirstFeature 的特征树模型。"""

    def __init__(self, first_feature):
        self._first_feature = first_feature

    def FirstFeature(self):
        return self._first_feature


def test_through_hole_uses_through_all_end_condition(monkeypatch) -> None:
    """@brief --through 必须创建真正的 Through All，不能用超深盲孔伪装。"""
    model = FakeCutModel()
    monkeypatch.setattr(threaded, "select_sketch", lambda *_args: None)

    threaded.cut_hole_from_sketch(model, "Sketch1", 16.0, "贯穿攻丝底孔", through=True)

    assert model.FeatureManager.cut_calls[0][3] == threaded.SW_END_COND_THROUGH_ALL
    assert model.FeatureManager.cut_calls[0][7:13] == (False, False, False, False, 0., 0.)


@pytest.mark.parametrize("removed,half_angle,expected_error", [
    (1.5, 45., None), (0., 45., "体积"), (5., 45., "体积"), (1.5, 30., "锥面"),
])
def test_modeled_chamfer_uses_inward_draft_on_original_entry_plane(
        monkeypatch, removed, half_angle, expected_error):
    params = threaded.build_params(make_args(thread_representation="modeled", hole_x=5, hole_y=-4))
    model = FakeCutModel()
    feature = FakeTreeFeature("切除-拉伸2", "Cut")
    surface = SimpleNamespace(IsCone=True, ConeParams2=(0.,)*7 + (math.radians(half_angle),))
    feature.GetFaces = lambda: [SimpleNamespace(GetSurface=surface)]
    model.ForceRebuild3 = lambda _: True
    cuts = []
    model.FeatureManager.FeatureCut4 = lambda *args: cuts.append(args) or feature
    volumes = iter([1000., 1000.-removed])
    monkeypatch.setattr(threaded, "_volume_mm3", lambda _: next(volumes))
    monkeypatch.setattr(threaded, "select_hole_mouth_edge", lambda *a: pytest.fail("threaded edge is split"))
    monkeypatch.setattr(threaded, "select_sketch", lambda *a: None)
    monkeypatch.setattr(threaded, "current_sketch_name", lambda _: "草图5")
    monkeypatch.setattr(threaded, "fully_define_sketch", lambda _: {"status": "pass"})
    profiles = []
    monkeypatch.setattr(threaded, "sketch_circle", lambda m, *args: profiles.append(args) or object())
    monkeypatch.setattr(threaded, "verify_circle_profile", lambda *a: None)

    def entry(m, plane, **kwargs):
        assert plane == "基准面1"
        return nullcontext("草图5")

    monkeypatch.setattr(threaded, "sketch", entry)
    if expected_error:
        with pytest.raises(RuntimeError, match=expected_error):
            threaded.cut_thread_mouth(model, params, "基准面1")
    else:
        chamfer, quality = threaded.cut_thread_mouth(model, params, "基准面1")
        assert chamfer is feature and quality["status"] == "pass"
        assert quality["sketch_name"] == "草图5" and quality["removed_volume_mm3"] == removed
        assert quality["half_angle_deg"] == 45.
    assert profiles[0] == pytest.approx((.005, -.004, .0031))
    assert len(cuts) == 1 and cuts[0][3] == threaded.SW_END_COND_BLIND
    assert cuts[0][5] == pytest.approx(.0006)
    assert cuts[0][7:13] == (True, False, False, False, math.pi / 4, 0.)


def test_chamfer_cannot_consume_entire_thread():
    with pytest.raises(ValueError, match="mouth_chamfer"):
        threaded.build_params(make_args(thread_representation="modeled", thread_depth=.6, mouth_chamfer=.6))


def test_real_thread_uses_official_edge_mark_without_start_entity(monkeypatch) -> None:
    """@brief 平面圆边必须使用选择标记 1，不应再伪造 StartEntity。"""
    model = FakeThreadModel()
    edge = FakeThreadEdge()
    params = threaded.build_params(make_args())
    monkeypatch.setattr(threaded, "locate_hole_mouth_edge", lambda *_args, **_kwargs: (edge, (0.0, 0.0, 0.0)))

    threaded.add_real_thread_feature(model, params)

    assert edge.select_calls == [(False, 1)]
    assert model.FeatureManager.data.Edge is edge
    assert model.FeatureManager.data.Type == "Metric Tap"
    assert not hasattr(model.FeatureManager.data, "StartEntity")
    assert model.FeatureManager.data.DiameterOverride is False


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"thread_depth": 12.0, "pilot_depth": 5.0}, "螺纹深度"),
        ({"hole_x": 100.0}, "孔位 X"),
        ({"tap_drill": 8.0}, "底孔直径"),
        ({"mouth_chamfer": -1.0}, "mouth_chamfer"),
        ({"block_length": -40.0}, "block_length"),
        ({"hole_x": float("nan")}, "hole_x"),
    ],
)
def test_invalid_engineering_parameters_fail_before_com(overrides, message) -> None:
    """@brief 无效几何和加工参数必须在调用 COM 之前失败。"""
    with pytest.raises(ValueError, match=message):
        threaded.build_params(make_args(**overrides))


def test_through_hole_keeps_physical_depth_and_allows_partial_thread() -> None:
    """@brief 贯穿底孔证据应等于板厚，同时允许部分螺纹深度。"""
    params = threaded.build_params(make_args(through=True, thread_depth=10.0))

    assert params.pilot_depth_mm == 16.0
    assert params.thread_depth_mm == 10.0
    assert params.through_hole is True


def test_custom_metric_pitch_requires_explicit_tap_drill() -> None:
    """@brief 表外公制螺距不得猜测底孔，但可使用用户明确值。"""
    with pytest.raises(ValueError):
        threaded.build_params(make_args(thread="M8x1.0"))

    params = threaded.build_params(make_args(thread="M8x1.0", tap_drill=7.0))
    assert params.thread_label == "M8x1"
    assert params.pitch_mm == 1.0
    assert params.tap_drill_diameter_mm == 7.0


def test_visible_helix_preserves_pitch_and_stays_inside_hole() -> None:
    """@brief 螺旋线圈数可以是小数，轴向深度除以圈数必须等于指定螺距。"""
    params = threaded.build_params(
        make_args(thread="M8", block_thickness=20.0, thread_depth=16.0, pilot_depth=18.0)
    )
    plan = threaded.visible_helix_plan(params)

    assert plan["axial_depth_mm"] / plan["turns"] == pytest.approx(params.pitch_mm)
    assert plan["start_offset_mm"] + plan["axial_depth_mm"] <= params.pilot_depth_mm
    assert plan["segment_count"] == math.ceil(plan["turns"] * 32.0)


@pytest.mark.parametrize("representation", ["metadata-only", "visible-helix", "cosmetic-thread", "real-thread"])
def test_unverified_representations_cannot_pass(representation):
    for requested in ("cosmetic", "modeled"):
        with pytest.raises(RuntimeError):
            threaded.require_thread_representation({"representation": representation}, requested)


def test_default_skips_debug_sketch_and_legacy_fallback_does_not_enable_it(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["script"])
    params = threaded.build_params(threaded.parse_args())
    assert params.thread_representation == "cosmetic" and params.visible_thread_mode == "never"
    assert threaded.build_params(make_args(visible_thread="fallback")).visible_thread_mode == "never"
    monkeypatch.setattr(sys, "argv", ["script", "--thread-representation", "modeled"])
    assert threaded.build_params(threaded.parse_args()).thread_representation == "modeled"
    with pytest.raises(ValueError, match="visible-thread"):
        threaded.build_params(make_args(visible_thread="always"))
    with pytest.raises(ValueError, match="thread_representation"):
        threaded.build_params(make_args(thread_representation="any"))


def test_required_thread_setting_failure_stops_before_creation(monkeypatch):
    class NoPitch(FakeThreadData):
        @property
        def Pitch(self):
            return .001

    model = FakeThreadModel()
    model.FeatureManager.data = NoPitch()
    model.FeatureManager.CreateFeature = lambda *_: pytest.fail("invalid thread settings must stop the write")
    monkeypatch.setattr(threaded, "locate_hole_mouth_edge", lambda *_a, **_kw: (FakeThreadEdge(), (0, 0, 0)))
    with pytest.raises(RuntimeError, match="Pitch"):
        threaded.add_real_thread_feature(model, threaded.build_params(make_args()))


@pytest.mark.parametrize("through", [False, True])
def test_rebuilt_thread_definition_and_volume_are_required(through):
    params = threaded.build_params(make_args(through=through, thread_representation="modeled"))
    data = SimpleNamespace(Type="Metric Tap", Size="M6x1.0", Pitch=.001, ThreadMethod=0,
                           RightHanded=True, BlindDepth=.012, EndCondition=int(through), Revolutions=16)
    feature = FakeTreeFeature("螺纹线1", "SweepThread")
    feature.GetDefinition = lambda: data
    feature.IsSuppressed = lambda: False
    model = FakeTreeModel(feature)
    model.FeatureByName = lambda name: feature if name == "螺纹线1" else None
    refs = {}
    threaded._remember(refs, "thread", feature)
    for removed in [0, -1, math.inf, math.nan]:
        with pytest.raises(RuntimeError, match="体积"):
            threaded._verify_thread(model, params, refs, removed)
    evidence = threaded._verify_thread(model, params, refs, 18.0)
    assert threaded.require_thread_representation(evidence, "modeled") == "real-thread-verified"
    with pytest.raises(RuntimeError, match="装饰"):
        threaded.require_thread_representation(evidence, "cosmetic")
    assert evidence["thread_depth_mm"] == params.thread_depth_mm
    data.Type = r"C:\Thread Profiles\Metric Tap.SLDLFP"
    assert threaded._verify_thread(model, params, refs, 18.0)["pitch_mm"] == 1.0
    for attr, wrong in [("Pitch", .002), ("Size", "M8x1.25"), ("RightHanded", False),
                        ("EndCondition", 1 - int(through)), ("ThreadMethod", 1),
                        ("Revolutions" if through else "BlindDepth", 1)]:
        old = getattr(data, attr)
        setattr(data, attr, wrong)
        with pytest.raises(RuntimeError, match="规格"):
            threaded._verify_thread(model, params, refs, 18.0)
        setattr(data, attr, old)
    feature.IsSuppressed = lambda: True
    with pytest.raises(RuntimeError, match="特征"):
        threaded._verify_thread(model, params, refs, 18.0)


def test_template_cannot_accept_cosmetic_even_if_mapped_as_thread():
    feature = FakeTreeFeature("装饰螺纹线1", "CosmeticThread")
    refs = {}
    threaded._remember(refs, "thread", feature)
    item = threaded.collect_thread_feature_evidence(FakeTreeModel(feature), refs, 0)
    assert not item["has_real_thread"]
    with pytest.raises(RuntimeError, match="实体"):
        threaded.require_thread_representation(item, "modeled")


@pytest.mark.parametrize("mode,visible_mode", [
    ("modeled", "fallback"), ("modeled", "always"), ("modeled", "never"),
    ("cosmetic", "never"), ("cosmetic", "fallback"),
])
def test_no_fallback_or_output_on_failed_native_thread(monkeypatch, tmp_path, mode, visible_mode):
    model = SimpleNamespace(SketchManager=SimpleNamespace(ActiveSketch=SimpleNamespace(Name="草图2")),
                            ForceRebuild3=lambda _: True)
    session = SimpleNamespace(sw=SimpleNamespace(GetDocuments=lambda: []), new_part=lambda: model)
    monkeypatch.setattr(threaded, "SolidWorksSession", lambda **kw: session)
    monkeypatch.setattr(threaded, "sketch", lambda *args: nullcontext("草图1"))
    monkeypatch.setattr(threaded, "sketch_rectangle", lambda *args: object())
    monkeypatch.setattr(threaded, "sketch_circle", lambda *args: object())
    monkeypatch.setattr(threaded, "fully_define_sketch", lambda *args: {"status": "pass"})
    monkeypatch.setattr(threaded, "verify_circle_profile", lambda *args: None)
    monkeypatch.setattr(threaded, "extrude_boss", lambda *a, **kw: FakeTreeFeature("凸台1", "Boss"))
    monkeypatch.setattr(threaded, "create_offset_plane", lambda *args: "基准面1")
    monkeypatch.setattr(threaded, "cut_hole_from_sketch", lambda *a, **kw: FakeTreeFeature("切除1", "Cut"))
    monkeypatch.setattr(threaded, "_volume_mm3", lambda *a: 1000.0)
    monkeypatch.setattr(threaded, "add_visible_thread_helix", lambda *a: pytest.fail("no fallback"))

    def fail(*args):
        raise RuntimeError("missing profile")

    def unexpected(*args):
        pytest.fail("must not change the thread representation")

    monkeypatch.setattr(threaded, "add_real_thread_feature", fail if mode == "modeled" else unexpected)
    monkeypatch.setattr(threaded, "add_cosmetic_thread_feature", fail if mode == "cosmetic" else unexpected)
    with pytest.raises(RuntimeError, match="missing profile"):
        params = threaded.build_params(make_args(visible_thread=visible_mode, thread_representation=mode))
        threaded.create_threaded_hole_block(params, tmp_path, "demo")
    assert not list(tmp_path.iterdir())


def test_cosmetic_thread_is_detected_as_cut_subfeature() -> None:
    """@brief CosmeticThread 是孔/切除的子特征，不能只遍历顶层特征。"""
    cosmetic = FakeTreeFeature("装饰螺纹线1", "CosmeticThread")
    chamfer = FakeTreeFeature("倒角1", "Chamfer")
    cut = FakeTreeFeature(
        "切除-拉伸1",
        "ICE",
        next_feature=chamfer,
        first_subfeature=cosmetic,
    )

    feature_map = {}
    threaded._remember(feature_map, "cosmetic", cosmetic)
    threaded._remember(feature_map, "tap_drill", cut)
    threaded._remember(feature_map, "mouth_chamfer", chamfer)
    evidence = threaded.collect_thread_feature_evidence(FakeTreeModel(cut), feature_map, visible_segments=0)
    assert evidence["has_tap_drill_cut"]
    assert evidence["has_mouth_chamfer"]

    assert evidence["representation"] == "cosmetic-thread"
    assert evidence["has_cosmetic_thread"] is True
    cosmetic_item = next(item for item in evidence["features"] if item["type"] == "CosmeticThread")
    assert cosmetic_item["parent"] == "切除-拉伸1"


@pytest.mark.parametrize("through,requested_depth,expected_depth,end", [
    (False, None, 12., 0), (True, None, 16., 2), (True, 10., 10., 0),
])
def test_cosmetic_creation_and_verification(monkeypatch, through, requested_depth, expected_depth, end):
    params = threaded.build_params(make_args(through=through, thread_depth=requested_depth))
    data = SimpleNamespace(EndCondition=end, Diameter=.006, BlindDepth=expected_depth/1000)
    feature = FakeTreeFeature("装饰螺纹线1", "CosmeticThread")
    feature.GetDefinition = lambda: data
    feature.IsSuppressed = lambda: False
    model = FakeTreeModel(FakeTreeFeature("切除1", "Cut", first_subfeature=feature))
    events = []
    model.ClearSelection2 = lambda _: events.append("clear")
    model.FeatureManager = SimpleNamespace(InsertCosmeticThread3=lambda *args: events.append(args) or feature)
    monkeypatch.setattr(threaded, "select_hole_mouth_edge", lambda *_: events.append("edge"))
    created = threaded.add_cosmetic_thread_feature(model, params)
    assert events == ["edge", (-2, "", "", .006, end, expected_depth/1000, "M6x1.0 - 6H RH"), "clear"]
    refs = {}
    threaded._remember(refs, "cosmetic", created)

    def check(removed=0.):
        return threaded._verify_cosmetic_thread(model, params, refs, created, removed)

    evidence = check()
    assert threaded.require_thread_representation(evidence, "cosmetic") == "cosmetic-thread-verified"
    assert evidence["thread_depth_mm"] == expected_depth and not evidence["has_real_thread"]
    for bad in (math.inf, math.nan, -1., 1.):
        with pytest.raises(RuntimeError, match="体积"):
            check(bad)
    for attr, wrong in [("Diameter", .005), ("EndCondition", 2-end)]:
        old = getattr(data, attr)
        setattr(data, attr, wrong)
        with pytest.raises(RuntimeError, match="直径"):
            check()
        setattr(data, attr, old)
    if not end:
        data.BlindDepth += .001
        with pytest.raises(RuntimeError, match="深度"):
            check()
    feature.IsSuppressed = lambda: True
    with pytest.raises(RuntimeError, match="已压缩"):
        check()


@pytest.mark.parametrize("basename", ["../escape", "folder/name", "bad:name", ".."])
def test_basename_cannot_escape_output_directory(basename) -> None:
    """@brief 输出基名不能携带路径或 Windows 非法字符。"""
    with pytest.raises(ValueError):
        threaded.validate_basename(basename)


def test_feature_map_cannot_validate_an_old_name_or_mismatched_type():
    feature = FakeTreeFeature("Thread_M6x1.0_Internal_Blind_RH", "ICE")
    feature_map = {"thread": {"name": feature.Name, "type": "SweepThread"}}
    result = threaded.collect_thread_feature_evidence(FakeTreeModel(feature), feature_map, 0)
    assert result["representation"] == "metadata-only"
    with pytest.raises(RuntimeError, match="实际名称"):
        threaded._remember({}, "thread", FakeTreeFeature("", "SweepThread"))


def test_native_helix_name_is_recorded_and_used_for_hiding(monkeypatch):
    params = threaded.build_params(make_args())
    helix = FakeTreeFeature("3D草图7", "3DProfileFeature")
    helix.Select2 = lambda append, mark: True
    monkeypatch.setattr(threaded, "locate_hole_mouth_edge", lambda *_a, **_kw: (None, (0, .016, 0)))
    entered = []
    hidden = []
    model = SimpleNamespace(
        ClearSelection2=lambda flag: None, BlankSketch=lambda: hidden.append(True),
        FeatureByName=lambda name: helix if name == "3D草图7" else None,
        SketchManager=SimpleNamespace(ActiveSketch=SimpleNamespace(GetFeature=lambda: helix),
                                      Insert3DSketch=lambda flag: entered.append(flag),
                                      CreateLine=lambda *args: object()),
    )
    refs = {}
    count = threaded.add_visible_thread_helix(model, params, refs)
    assert count == threaded.visible_helix_plan(params)["segment_count"]
    assert entered == [True, True]
    assert refs["helix"]["name"] == "3D草图7"
    assert threaded.collect_thread_feature_evidence(FakeTreeModel(helix), refs, count)["has_visible_helix"]
    assert threaded.hide_visible_thread_sketch(model, refs["helix"]["name"])
    assert hidden == [True]


def test_open_part_is_never_closed_or_overwritten(monkeypatch, tmp_path):
    doc = SimpleNamespace(GetTitle=lambda: "Sample.SLDPRT *")
    session = SimpleNamespace(sw=SimpleNamespace(GetDocuments=lambda: [doc]))
    monkeypatch.setattr(threaded, "SolidWorksSession", lambda **kw: session)
    with pytest.raises(RuntimeError, match="同名文档已打开"):
        threaded.create_threaded_hole_block(threaded.build_params(make_args()), tmp_path, "sample")


@pytest.mark.parametrize("blocked", ["base", "pilot"])
def test_template_definition_errors_stop_before_feature(monkeypatch, tmp_path, blocked):
    model = SimpleNamespace(SketchManager=SimpleNamespace(ActiveSketch=SimpleNamespace(Name="草图2")))
    session = SimpleNamespace(sw=SimpleNamespace(GetDocuments=lambda: []), new_part=lambda: model)
    monkeypatch.setattr(threaded, "SolidWorksSession", lambda **kw: session)
    monkeypatch.setattr(threaded, "sketch", lambda *args: nullcontext("草图1"))
    monkeypatch.setattr(threaded, "sketch_rectangle", lambda *args: object())
    monkeypatch.setattr(threaded, "sketch_circle", lambda *args: object())
    monkeypatch.setattr(threaded, "create_offset_plane", lambda *args: "基准面1")
    monkeypatch.setattr(threaded, "cut_hole_from_sketch", lambda *_a, **_kw: pytest.fail("unexpected cut"))
    bosses = []

    def boss(*args, **kwargs):
        bosses.append(True)
        return FakeTreeFeature("凸台-拉伸1", "Boss")

    def define(*args):
        if blocked == "base" or bosses:
            raise RuntimeError("underdefined")
        return {"status": "pass"}

    monkeypatch.setattr(threaded, "extrude_boss", boss)
    monkeypatch.setattr(threaded, "fully_define_sketch", define)
    with pytest.raises(RuntimeError, match="underdefined"):
        threaded.create_threaded_hole_block(threaded.build_params(make_args()), tmp_path, "sample")
    assert len(bosses) == int(blocked == "pilot")
