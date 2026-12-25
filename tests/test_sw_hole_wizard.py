"""Exercise the native Wizard path without a CAD process or any COM writes."""
import importlib.util
import math
import sys
from pathlib import Path
from types import SimpleNamespace as Obj

import pytest


@pytest.fixture
def wizard(monkeypatch, sw_connect):
    """Load the production checks with the suite's isolated COM adapter."""
    monkeypatch.setitem(sys.modules, "scripts.sw_connect", sw_connect)
    for name in ("sw_sketch_quality", "sw_hole_wizard"):
        module = "scripts." + name
        path = Path(__file__).resolve().parents[1] / "scripts" / (name + ".py")
        spec = importlib.util.spec_from_file_location(module, path)
        mod = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, module, mod)
        spec.loader.exec_module(mod)
        monkeypatch.setattr(mod, "create_empty_dispatch_variant", lambda: None)
    return mod


@pytest.fixture
def part(monkeypatch, wizard):
    monkeypatch.setattr(wizard, "_feature_id", lambda: 4321)
    # Local U = model Y, local V = -model X, Z = 10 mm top plane.
    transform = (0, -1, 0, 1, 0, 0, 0, 0, 1, 0, 0, -0.01, 1, 0, 0, 0)
    points = [Obj(X=0.015, Y=-0.02, Z=0)]
    display = Obj(GetNameForSelection="D1@草图2", GetDimension2=lambda _: Obj(DrivenState=2))
    relation = Obj(GetRelationType=1, GetDisplayDimension=display)
    sketch = Obj(ModelToSketchTransform=Obj(ArrayData=transform), GetConstrainedStatus=3,
                 RelationManager=Obj(GetRelations=lambda _: [relation]))
    location = Obj(Name="草图2", GetSpecificFeature2=sketch, Select2=lambda *a: True,
                   GetTypeName2="ProfileFeature")
    data = Obj(Standard2=8, FastenerSize="M6", EndCondition=1, Type=14, FastenerType2=139,
               ThruHoleDiameter=0.0066, CounterBoreDiameter=0.011, CounterBoreDepth=0.006,
               GetSketchPointCount=lambda: len(points), GetSketchPoints=lambda: list(reversed(points)))
    calls = []
    data.InitializeHole = lambda *a: calls.append(("initialize", a))
    feature = Obj(Name="原生孔1", GetTypeName2="HoleWzd", GetDefinition=data, GetFirstSubFeature=location)
    feature.GetFaces = [Obj(GetSurface=Obj(IsCone=True,
        ConeParams2=(x, .015, .01, 0, 0, -1, .00672, math.pi / 4, 1, 0, 0))) for x in (.020, .060)]
    manager = Obj(CreateDefinition=lambda n: data if n == 4321 else None,
                  CreateFeature=lambda d: calls.append(("create", d)) or feature)
    sm = Obj(ActiveSketch=None, AddToDB=False, FullyDefineSketch=lambda *a: calls.append(("solve", a)))
    sm.InsertSketch = lambda flag: setattr(sm, "ActiveSketch", None)
    sm.CreatePoint = lambda x, y, z: points.append(Obj(X=x, Y=y, Z=z)) or points[-1]
    face = Obj(GetSurface=Obj(IsPlane=True), Normal=(0, 0, 1), GetClosestPointOn=lambda x, y, z: (x, y, 0.01, 0, 0))
    return Obj(FeatureManager=manager, SketchManager=sm, GetType=1, GetBodies2=lambda *a: [object()],
               ClearSelection2=lambda *a: True, EditSketch=lambda: setattr(sm, "ActiveSketch", sketch),
               Extension=Obj(SelectByID2=lambda *a: True), ForceRebuild3=lambda _: True,
               SelectionManager=Obj(GetSelectedObject6=lambda *a: face), calls=calls,
               feature=feature, data=data, sketch=sketch, points=points)


def run(wizard, part, **kwargs):
    req = dict(hole_type="counterbore", size="M6", positions_mm=[[20, 15, 10], [60, 15, 10]])
    req.update(kwargs)
    return wizard.create_hole_wizard(part, **req)


def test_actual_native_name_group_count_and_rotated_coordinates(wizard, part):
    result = run(wizard, part)
    assert result["status"] == "ok", result
    assert result["feature_name"] == "原生孔1"
    assert result["sketch_name"] == "草图2"
    assert result["hole_count"] == 2
    assert result["sketch_positions_mm"] == [[15, -60, 0], [15, -20, 0]]
    assert result["sketch_quality"]["driving_dimension_count"] == 1
    assert part.calls[0] == ("initialize", (0, 8, 139, "M6", 1))
    assert [item[0] for item in part.calls] == ["initialize", "create", "solve"]
    assert part.SketchManager.ActiveSketch is None and not part.SketchManager.AddToDB


@pytest.mark.parametrize("params", [
    {"standard": "UNKNOWN"}, {"thread_representation": "sketch"}, {"hole_type": "slot"}, {"size": ""}, {"positions_mm": []},
    {"positions_mm": [[1, 3, 10]] * 2}, {"positions_mm": [[1, float("nan"), 10]]},
    {"positions_mm": [[1, 2]]}, {"positions_mm": [[20, 15, 10], [50, 15, 11]]},
    {"size": "M8"}, {"depth_mm": 3}, {"end_condition": "blind"},
    {"thread_depth_mm": 9}, {"hole_type": "tapped", "end_condition": "blind", "depth_mm": 10},
    {"hole_type": "tapped", "end_condition": "blind", "depth_mm": 5, "thread_depth_mm": 10},
])
def test_bad_request_or_database_substitution_never_creates(wizard, part, params):
    result = run(wizard, part, **params)
    assert result["status"] == "blocked" and result["feature_created"] is False
    assert "create" not in [item[0] for item in part.calls]


@pytest.mark.parametrize("kind,expected", [("HoleWzd", "ok"), ("Cut", "review_required")])
def test_instant3d_must_reveal_the_real_type(wizard, part, kind, expected):
    part.feature.GetTypeName2 = "ICE"
    part.feature.GetTypeName = lambda: kind
    assert run(wizard, part)["status"] == expected


@pytest.mark.parametrize("through", [True, False])
@pytest.mark.parametrize("fault", [None, "catalog", "drill", "wall", "thread", "missing"])
def test_tap_requires_real_cuts_after_native_tap_drill(wizard, part, monkeypatch, through, fault):
    data = part.data
    data.Type, data.FastenerType2, data.EndCondition = (25 if through else 22), 145, int(through)
    data.FastenerType = "" if fault == "catalog" else "螺纹钻孔"
    data.ThruHoleDiameter = data.HoleDiameter = .006 if fault == "drill" else .005
    radius = .003 if fault == "wall" else .0025
    part.feature.GetFaces = [Obj(GetSurface=Obj(IsCylinder=True,
        CylinderParams=(x, .015, 0, 0, 0, -1, radius))) for x in (.020, .060)]

    def cut(model, *, points_mm, outward, spec, depth_mm):
        assert model is part and outward == [0, 0, 1] and spec["drill_mm"] == 5
        assert depth_mm == (None if through else 11)
        if fault == "thread":
            raise RuntimeError("切削失败")
        if fault == "missing":
            return []
        return [dict(feature_name=f"螺纹线{i}", depth_mm=depth_mm or 20) for i in range(len(points_mm))]

    api = Obj(resolve_metric=lambda _: dict(drill_mm=5, nominal_mm=6), model_threads=cut)
    monkeypatch.setattr(wizard, "_thread_api", lambda: api)
    kwargs = {} if through else dict(end_condition="blind", depth_mm=15, thread_depth_mm=11)
    result = run(wizard, part, hole_type="tapped", thread_representation="modeled", **kwargs)
    if fault == "catalog":
        assert result["status"] == "blocked" and len(part.calls) == 1
        return
    assert part.calls[0] == ("initialize", (2, 8, 145, "M6", int(through)))
    assert [event for event, _ in part.calls] == ["initialize", "create", "solve"]
    if fault:
        assert result["status"] == "review_required" and result["feature_created"]
        assert not result["fully_defined"]
    else:
        assert result["status"] == "ok" and result["thread_representation"] == "modeled"
        assert len(result["modeled_threads"]) == 2
        if not through:
            assert data.HoleDepth == .015 and result["measurements"]["ThreadDepth_mm"] == 11


@pytest.mark.parametrize("failure", ["reference", "missing_point", "displacement", "unsolved", "rebuild", "type", "size"])
def test_partial_failures_do_not_report_ok_or_retry(wizard, part, failure):
    if failure == "unsolved":
        part.sketch.GetConstrainedStatus = 2
    if failure == "reference":
        part.sketch.RelationManager.GetRelations(0)[0].GetDisplayDimension.GetDimension2 = lambda _: Obj(DrivenState=1)
    if failure == "missing_point":
        part.SketchManager.CreatePoint = lambda *a: None
    if failure == "type":
        part.feature.GetTypeName2 = "Cut"
    if failure == "displacement":
        part.ForceRebuild3 = lambda _: setattr(part.points[0], "X", 0.2) or True
    if failure == "rebuild":
        part.ForceRebuild3 = lambda _: False
    if failure == "size":
        part.ForceRebuild3 = lambda _: setattr(part.data, "FastenerSize", "M4") or True
    result = run(wizard, part)
    assert result["status"] == "review_required" and result["feature_created"] is True, result
    assert not result["fully_defined"]
    assert sum(item[0] == "create" for item in part.calls) == 1
    assert part.SketchManager.ActiveSketch is None and not part.SketchManager.AddToDB


@pytest.mark.parametrize("kind,generic,fastener,concrete", [
    ("countersink", 1, 140, 29), ("clearance", 2, 144, 25),
])
def test_catalog_through_types(wizard, part, kind, generic, fastener, concrete):
    part.data.FastenerType2, part.data.Type = fastener, concrete
    part.data.CounterSinkDiameter, part.data.CounterSinkAngle = 0.012, 1.5707963267948966
    part.data.ThruTapDrillDiameter, part.data.ThreadDiameter = 0.005, 0.006
    result = run(wizard, part, hole_type=kind)
    assert result["status"] == "ok", result
    assert part.calls[0] == ("initialize", (generic, 8, fastener, "M6", 1))
    if kind == "countersink":
        assert result["measurements"]["CounterSinkAngle_deg"] == 90


def test_sw2024_catalog_angle_must_be_converted_before_cutting(wizard, part):
    part.data.FastenerType2, part.data.Type = 140, 29
    part.data.CounterSinkDiameter, part.data.CounterSinkAngle = .01344, 90.0
    assert run(wizard, part, hole_type="countersink")["measurements"]["CounterSinkAngle_deg"] == 90
    assert part.data.CounterSinkAngle == pytest.approx(math.pi / 2)
    part.feature.GetFaces[1].GetSurface.ConeParams2 = (.060, .015, .01, 0, 0, -1, .00672, 1.01770285, 1, 0, 0)
    assert run(wizard, part, hole_type="countersink")["status"] == "review_required"
    part.data.CounterSinkAngle = 360
    assert run(wizard, part, hole_type="countersink")["status"] == "blocked"


def test_ambiguous_com_failure_reports_unknown_creation_state(wizard, part):
    def failure(_):
        raise RuntimeError("COM interruption during create")

    part.FeatureManager.CreateFeature = failure
    result = run(wizard, part)
    assert result["status"] == "review_required"
    assert result["feature_created"] is None and result["stage"] == "create"
    assert result["suggestion"]


def test_local_enum_lookup_and_missing_library(monkeypatch, wizard, sw_connect):
    # Resolve the native enum from TYPEATTR / VARDESC, never a guessed numeric ID.
    probe = Obj(_find_typelib=lambda _: "swconst.tlb")
    monkeypatch.setitem(sys.modules, "scripts.sw_capability_probe", probe)
    monkeypatch.setitem(sys.modules, "scripts.sw_connect", sw_connect)
    info = Obj(GetTypeAttr=lambda: [0] * 7 + [2], GetVarDesc=lambda n: (n, 123 + n),
               GetNames=lambda n: [("other", "swFmHoleWzd")[n]])
    library = Obj(GetTypeInfoCount=lambda: 1, GetDocumentation=lambda _: ("swFeatureNameID_e",),
                  GetTypeInfo=lambda _: info)
    monkeypatch.setattr(sw_connect, "pythoncom", Obj(LoadTypeLib=lambda _: library))
    assert wizard._feature_id() == 124
    probe._find_typelib = lambda _: None
    with pytest.raises(RuntimeError, match="swconst.tlb"):
        wizard._feature_id()


@pytest.fixture
def live_script(monkeypatch):
    monkeypatch.setattr(sys, "path", sys.path.copy())
    path = Path(__file__).with_name("manual_sw_hole_wizard.py")
    spec = importlib.util.spec_from_file_location("manual_sw_hole_wizard", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_live_script_rejects_nonowned_document(live_script, get_com_member, tmp_path):
    test = Obj(GetTitle="Part1", GetType=1, GetPathName="")
    sw = Obj(GetDocuments=[test], ActiveDoc=test)
    assert live_script._owned(sw, test, get_com_member) == "Part1"
    other = Obj(GetTitle="Part1", GetType=1, GetPathName=str(tmp_path / "existing.SLDPRT"))
    sw.ActiveDoc = other
    with pytest.raises(RuntimeError):
        live_script._owned(sw, test, get_com_member)
    sw.GetDocuments = [test, other]
    with pytest.raises(RuntimeError):
        live_script._owned(sw, test, get_com_member)
    sw.GetDocuments = [other]
    with pytest.raises(RuntimeError):
        live_script._owned(sw, other, get_com_member, path=tmp_path / "wizard_plate.SLDPRT")


def test_live_script_refuses_existing_output_before_connecting(live_script, monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "argv", ["manual", "--output-dir", str(tmp_path)])
    monkeypatch.setattr(live_script, "run", lambda *_: pytest.fail("must not connect"))
    with pytest.raises(FileExistsError):
        live_script.main()


def test_live_script_detects_missing_counterbore_wall(live_script, get_com_member):
    faces = [Obj(GetSurface=Obj(IsCylinder=True,
                                CylinderParams=(x/1000, y/1000, 0, 0, 0, 1, diameter/2000)))
             for x, y in live_script.CENTERS for diameter in (6.6, 11)]
    model = Obj(GetBodies2=lambda *args: [Obj(GetFaces=faces)])
    sizes = {"ThruHoleDiameter_mm": 6.6, "CounterBoreDiameter_mm": 11}
    assert len(live_script._check_walls(model, get_com_member, sizes)) == 8
    faces.pop()
    with pytest.raises(RuntimeError):
        live_script._check_walls(model, get_com_member, sizes)


@pytest.mark.parametrize("mode", ["adjust", "rejected", "did_not_move", "ambiguous", "gross_error"])
def test_only_the_new_wizard_seed_is_corrected_in_local_coordinates(wizard, part, mode):
    point = part.points[0]
    point.X += .002 if mode == "gross_error" else .000082778
    part.sketch.GetSketchPoints2 = lambda: [point, point] if mode == "ambiguous" else [point]
    edits = []

    def set_coords(x, y, z):
        edits.append((x, y, z))
        if mode == "adjust":
            point.X, point.Y, point.Z = x, y, z
        return mode != "rejected"

    point.SetCoords = set_coords
    result = run(wizard, part)
    if mode == "adjust":
        assert result["status"] == "ok" and result["seed_adjusted"]
        assert result["initial_pick_error_mm"] == pytest.approx(.082778)
        assert edits == [(.015, -.02, 0)]
    else:
        assert result["status"] == "review_required" and not result["fully_defined"]
        assert len(part.points) == 1
        if mode in ("ambiguous", "gross_error"):
            assert not edits
    assert not part.SketchManager.AddToDB and part.SketchManager.ActiveSketch is None
    assert [x[0] for x in part.calls].count("create") == 1


@pytest.mark.parametrize("change", ["unknown_enum", "label", "empty", "enum", "geometry", "type", "catalog"])
def test_2024_enum_fallback_requires_exact_catalog_and_dimensions(wizard, part, change):
    part.data.FastenerType = "六角凹头 ISO 4762"
    if change == "catalog":
        part.data.FastenerType2 = -1

    def rebuild(_):
        part.data.FastenerType2 = 140 if change == "enum" else -1
        if change == "label":
            part.data.FastenerType = "其他规格"
        elif change == "empty":
            part.data.FastenerType = ""
        elif change == "type":
            part.data.Type = 15
        elif change == "geometry":
            part.data.CounterBoreDepth += 0.0001
        return True

    part.ForceRebuild3 = rebuild
    result = run(wizard, part)
    if change == "unknown_enum":
        assert result["status"] == "ok"
        assert result["catalog"]["FastenerType2"] == 139
        assert result["specification"]["FastenerType2"] == -1
    elif change == "catalog":
        assert result["status"] == "blocked" and not result["feature_created"]
    else:
        assert result["status"] == "review_required" and not result["fully_defined"]


@pytest.mark.parametrize("code,sid,fastener", [
    ("ISO", 8, 147), ("GB", 13, 359), ("DIN", 4, 76), ("JIS", 9, 164),
    ("ANSI_METRIC", 1, 43), ("KS", 14, 455),
])
@pytest.mark.parametrize("through", [True, False])
def test_default_tap_uses_native_cosmetic_not_thread_cut(wizard, part, monkeypatch, code, sid, fastener, through):
    data = part.data
    part.feature.GetFirstSubFeature.GetNextSubFeature = Obj(
        GetTypeName2="CosmeticThread", Name="C1", IsSuppressed=False,
        GetNextSubFeature=Obj(GetTypeName2="CosmeticThread", Name="C2", IsSuppressed=False, GetNextSubFeature=None))
    size = "M6x1.0" if code in ("JIS", "ANSI_METRIC") else "M6"
    data.Standard2, data.FastenerType2, data.FastenerSize = sid, fastener, size
    data.Type, data.FastenerType = (33 if through else 31), "螺纹孔"
    data.EndCondition = data.ThreadEndCondition = int(through)
    data.ThreadDiameter, data.TapDrillDiameter, data.ThruTapDrillDiameter = .006, .005, .005
    data.TapDrillDepth, data.ThreadDepth = .014, .010
    part.feature.GetFaces = [Obj(GetSurface=Obj(IsCylinder=True,
        CylinderParams=(x, .015, 0, 0, 0, -1, .0025))) for x in (.020, .060)]
    monkeypatch.setattr(wizard, "_thread_api", lambda: pytest.fail("unexpected modeled thread"))

    def native(*args):
        assert args[:5] == (4, sid, fastener, size, int(through))
        assert args[6] == (-1 if through else .014)
        assert args[8] == (-1 if through else .010)
        assert args[14:16] == (1, int(through))
        data.Type = 48 if through else 46
        part.calls.append(("cosmetic", args))
        return part.feature

    part.FeatureManager.HoleWizard5 = native
    depth = {} if through else dict(end_condition="blind", depth_mm=14, thread_depth_mm=10)
    result = run(wizard, part, hole_type="tapped", standard=code, size=size, **depth)
    assert result["status"] == "ok", result
    assert result["standard"] == code and result["thread_representation"] == "cosmetic"
    assert result["cosmetic_threads"] == ["C1", "C2"]
    assert "modeled_threads" not in result and result["measurements"]["ThreadDiameter_mm"] == 6
    if not through:
        assert result["measurements"]["ThreadDepth_mm"] == 10
    assert [k for k, _ in part.calls] == ["initialize", "cosmetic", "solve"]


@pytest.mark.parametrize("field,value", [("Type", 33), ("Type", 52), ("Standard2", 8),
    ("FastenerType2", 147), ("FastenerSize", "M8"), ("ThreadEndCondition", 0), ("ThreadDiameter", .005), ("ThreadDiameter", .008)])
def test_wrong_or_missing_cosmetic_evidence_never_retries(wizard, part, field, value):
    data = part.data
    data.Standard2, data.FastenerType2, data.FastenerType, data.Type = 13, 359, "螺纹孔", 33
    data.ThruTapDrillDiameter, data.ThreadDiameter, data.ThreadEndCondition = .005, .006, 1
    part.feature.GetFaces = [Obj(GetSurface=Obj(IsCylinder=True,
        CylinderParams=(x, .015, 0, 0, 0, -1, .0025))) for x in (.020, .060)]

    def native(*args):
        data.Type = 48
        setattr(data, field, value)
        part.calls.append(("cosmetic", args))
        return part.feature

    part.FeatureManager.HoleWizard5 = native
    result = run(wizard, part, hole_type="tapped", standard="GB")
    assert result["status"] == "review_required" and result["feature_created"]
    assert [k for k, _ in part.calls] == ["initialize", "cosmetic", "solve"]


def test_wrong_standard_blocks_before_creation(wizard, part):
    result = run(wizard, part, standard="GB")
    assert result["status"] == "blocked" and not result["feature_created"]
    assert part.calls == [("initialize", (0, 13, 361, "M6", 1))]


def test_cosmetic_tap_spacing_respects_nominal_diameter(wizard, part):
    result = run(wizard, part, hole_type="tapped", size="M6x1.0",
                 positions_mm=[[20, 15, 10], [25.5, 15, 10]])
    assert result["status"] == "blocked" and not part.calls and "孔距" in result["error"]


@pytest.mark.parametrize("suppressed,count", [(True, 1), (False, 2)])
def test_cosmetic_thread_must_be_present_and_active(wizard, suppressed, count):
    child = Obj(GetTypeName2="CosmeticThread", Name="C1", IsSuppressed=suppressed, GetNextSubFeature=None)
    with pytest.raises(RuntimeError, match="装饰螺纹线"):
        wizard._cosmetic_threads(Obj(GetFirstSubFeature=child), count)
