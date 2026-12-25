"""Offline integration tests of the native AdvancedHole2 call and readback."""
from __future__ import annotations

import importlib.util
import math
from pathlib import Path
import sys
from types import SimpleNamespace as Obj

import pytest


@pytest.fixture
def advanced(monkeypatch, sw_connect):
    monkeypatch.setitem(sys.modules, "scripts.sw_connect", sw_connect)
    for name in ("sw_sketch_quality", "sw_hole_wizard", "sw_advanced_hole"):
        module = "scripts." + name
        path = Path(__file__).resolve().parents[1] / "scripts" / (name + ".py")
        spec = importlib.util.spec_from_file_location(module, path)
        mod = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, module, mod)
        spec.loader.exec_module(mod)
        monkeypatch.setattr(mod, "create_empty_dispatch_variant", lambda: None)
    mod.pythoncom = Obj(VT_DISPATCH=9, VT_VARIANT=12, VT_BYREF=16384, VT_ARRAY=8192)
    mod.VARIANT = lambda vt, value: Obj(vt=vt, value=value)
    return mod


def request(both=True):
    near = [dict(kind="counterbore", size="M6", diameter_mm=11, depth_mm=6),
            dict(kind="straight", size="M6", diameter_mm=6.6,
                 end_condition="up_to_next" if both else "through_all")]
    far = [dict(kind="counterbore", size="M6", diameter_mm=10, depth_mm=3)] if both else []
    return dict(near_side=near, far_side=far, positions_mm=[[30, 18, 20], [-30, 18, 20]], thickness_mm=20)


def edge(x, z, diameter):
    circle = (x, 0.018, z / 1000, 0, 0, -1, diameter / 2000)
    return Obj(GetCurve=Obj(IsCircle=True, CircleParams=circle))


@pytest.fixture
def part():
    selected, calls, releases, rays = {}, [], [], []
    pts = [Obj(X=.018, Y=-.03, Z=0)]  # rotated local sketch
    transform = (0, -1, 0, 1, 0, 0, 0, 0, 1, 0, 0, -.02, 1, 0, 0, 0)
    dim = Obj(GetNameForSelection="D1@草图2", GetDimension2=lambda _: Obj(DrivenState=2))
    relations = [Obj(GetRelationType=1, GetDisplayDimension=dim)]
    sketch = Obj(ModelToSketchTransform=Obj(ArrayData=transform), GetConstrainedStatus=3,
                 GetSketchPoints2=lambda: list(reversed(pts)), RelationManager=Obj(GetRelations=lambda _: relations))
    sm = Obj(ActiveSketch=None, AddToDB=False, FullyDefineSketch=lambda *a: 0)
    sm.CreatePoint = lambda x, y, z: pts.append(Obj(X=x, Y=y, Z=z)) or pts[-1]
    sm.InsertSketch = lambda _: setattr(sm, "ActiveSketch", None)
    location = Obj(GetTypeName2="ProfileFeature", GetSpecificFeature2=sketch, Select2=lambda *_: True, Name="草图2")
    location.GetNextSubFeature = Obj(
        GetTypeName2="CosmeticThread", Name="C1", IsSuppressed=False,
        GetNextSubFeature=Obj(GetTypeName2="CosmeticThread", Name="C2", IsSuppressed=False, GetNextSubFeature=None))
    data = Obj(UseBaselineDimensions=False, AccessSelections=lambda *_: True,
               ReleaseSelectionAccess=lambda: releases.append(1))
    feature = Obj(GetTypeName2="AdvHoleWzd", Name="高级孔1", GetFirstSubFeature=location, GetDefinition=data)
    model = Obj(GetType=1, GetBodies2=lambda *_: [object()], SketchManager=sm,
                ClearSelection2=lambda _: selected.clear(), EditSketch=lambda: setattr(sm, "ActiveSketch", sketch),
                ForceRebuild3=lambda _: True, calls=calls, feature=feature, points=pts, sketch=sketch, releases=releases,
                faces=[], selected=selected, rays=rays, data=data, codes=None)
    feature.GetFaces = lambda: model.faces

    def ray(x, y, z, dx, dy, dz, radius, entity, append, mark, options):
        rays.append((x, y, z, dx, dy, dz, radius, entity, append, mark, options))
        if not append:
            selected.clear()
        plane = 0.02 if mark == 256 else 0
        selected[mark] = Obj(GetSurface=Obj(IsPlane=True), Normal=(0, 0, 1 if mark == 256 else -1),
                             GetClosestPointOn=lambda u, v, w: (u, v, plane, 0, 0))
        return True

    model.SelectionManager = Obj(GetSelectedObjectCount2=lambda mark: len(selected) if mark == -1 else int(mark in selected),
                                 GetSelectedObject6=lambda i, mark: selected[mark])
    model.Extension = Obj(SelectByRay=ray, SelectByID2=lambda *a: True,
                          CreateAdvancedHoleElementData=lambda n: Obj(ElementType=n))

    def create(near, far, baseline, custom, tip, out):
        calls.append((near, far, baseline, custom, tip, out))
        data.GetNearSideElements = near.value
        data.GetFarSideElements = far.value
        data.NearSideElementsCount = len(near.value)
        data.FarSideElementsCount = len(far.value)
        out.value = model.codes if model.codes is not None else [0] * (len(near.value) + len(far.value))
        d1, d2 = (element.Diameter * 1000 for element in near.value)
        for x in (.03, -.03):
            edges = [edge(x, 20, d1), edge(x, 14, d1), edge(x, 14, d2), edge(x, 3 if far.value else 0, d2)]
            if far.value:
                d3 = far.value[0].Diameter * 1000
                edges += [edge(x, 3, d3), edge(x, 0, d3)]
            model.faces.append(Obj(GetEdges=edges))
        return model.feature

    model.FeatureManager = Obj(AdvancedHole2=create)
    return model


@pytest.mark.parametrize("both", [True, False])
def test_single_native_feature_rotated_positions_and_reopen(advanced, part, both):
    spec = request(both)
    r = advanced.create_advanced_hole(part, **spec)
    assert r["status"] == "ok", r
    assert r["feature_type"] == "AdvHoleWzd" and r["feature_name"] == "高级孔1"
    assert "thread_representation" not in r and "modeled_threads" not in r
    assert r["sketch_name"] == "草图2" and r["fully_defined"] and r["hole_count"] == 2
    assert r["sketch_positions_mm"] == [[18, 30, 0], [18, -30, 0]]
    assert len(part.calls) == 1 and part.releases == [1] and not part.selected
    near, far, baseline, custom, tip, out = part.calls[0]
    assert near.vt == far.vt == 8192 | 9 and out.vt == 16384 | 12
    assert not any([baseline, custom, tip])
    assert [v.ElementType for v in near.value] == [0, 2]
    assert [v.FastenerType for v in near.value] == [139, 144]
    assert near.value[0].BlindDepth == .006 and near.value[0].Diameter == .011
    assert near.value[1].EndCondition == (11 if both else 1)
    assert [v.Orientation for v in far.value] == ([1] if both else [])
    assert part.rays[0][0:6] == pytest.approx((.03, .018, .0201, 0, 0, -1))
    assert part.rays[0][7:] == (2, False, 256, 0)
    if both:
        assert part.rays[1][0:6] == pytest.approx((.03, .018, -.0001, 0, 0, 1))
        assert part.rays[1][7:] == (2, True, 512, 0)
    again = advanced.inspect_advanced_hole(part, part.feature, **spec)
    assert again["geometry"] == r["geometry"] and len(part.calls) == 1 and len(part.releases) == 2


@pytest.mark.parametrize("failure", ["multi_body", "busy_sketch", "miss", "mark", "normal", "thickness",
                                     "catalog", "spec", "far_missing", "multiple_bodies_after"])
def test_bad_input_or_wrong_faces_are_not_silently_accepted(advanced, part, failure):
    spec = request()
    if failure == "multi_body":
        part.GetBodies2 = lambda *_: [object(), object()]
    elif failure == "busy_sketch":
        part.SketchManager.ActiveSketch = object()
    elif failure == "miss":
        part.Extension.SelectByRay = lambda *_: False
    elif failure == "mark":
        part.SelectionManager.GetSelectedObjectCount2 = lambda *_: 0
    elif failure == "normal":
        spec["near_normal"] = (0, 0, -1)
    elif failure == "thickness":
        spec["thickness_mm"] = 19
    elif failure == "catalog":
        part.Extension.CreateAdvancedHoleElementData = lambda n: Obj(ElementType=4)
    elif failure == "spec":
        spec["near_side"][0]["depth_mm"] = -1
    elif failure == "far_missing":
        part.Extension.SelectByRay = lambda *a, ray=part.Extension.SelectByRay: a[-2] != 512 and ray(*a)
    elif failure == "multiple_bodies_after":
        part.GetBodies2 = lambda *_: [object()] * (2 if part.calls else 1)
    r = advanced.create_advanced_hole(part, **spec)
    if failure == "multiple_bodies_after":
        assert r["status"] == "review_required" and len(part.calls) == 1
    else:
        assert r["status"] == "blocked" and not part.calls, r
    assert not part.selected and not r["retryable"] and not r["fully_defined"]


@pytest.mark.parametrize("codes", [[], [0], [0, 0, 1], [0, 0, 0, 0]])
def test_checks_all_result_codes(advanced, part, codes):
    part.codes = codes
    r = advanced.create_advanced_hole(part, **request())
    assert r["status"] == "review_required" and r["stage"] == "create" and r["element_results"] == codes
    assert not r["retryable"] and len(part.calls) == 1


@pytest.mark.parametrize("bad", ["empty", "interrupt", "type", "first", "add", "rebuild", "reference",
                                 "drift", "size", "depth", "count", "access", "wall", "wrong_diameter", "name"])
def test_partial_execution_stops_and_rolls_out_of_access_selections(advanced, part, bad):
    if bad == "empty":
        part.feature = None  # API may return all zero codes without a feature
    if bad == "interrupt":
        def interrupt(*a):
            part.calls.append(a)
            raise RuntimeError("COM interrupted")
        part.FeatureManager.AdvancedHole2 = interrupt
    if bad == "type":
        part.feature.GetTypeName2 = "HoleWzd"
    if bad == "first":
        part.points[0].Y += 0.003
    if bad == "add":
        part.SketchManager.CreatePoint = lambda *_: None
    if bad == "reference":
        part.sketch.RelationManager.GetRelations(0)[0].GetDisplayDimension.GetDimension2 = lambda _: Obj(DrivenState=1)
    if bad == "access":
        part.data.AccessSelections = lambda *_: False

    def rebuild(_):
        if bad == "drift":
            part.points[-1].Y -= .002
        elif bad == "size":
            part.data.GetFarSideElements[0].Size = "M8"
        elif bad == "depth":
            part.data.GetNearSideElements[0].BlindDepth = 0.005
        elif bad == "count":
            part.data.NearSideElementsCount = 1
        elif bad == "wall":
            part.faces.pop()
        elif bad == "wrong_diameter":
            part.faces[0].GetEdges[2] = edge(.03, 14, 6.5)
        elif bad == "name":
            part.feature.Name = "changed"
        return bad != "rebuild"

    part.ForceRebuild3 = rebuild
    r = advanced.create_advanced_hole(part, **request())
    assert r["status"] == "review_required" and r["manual_review_required"] and r["suggestion"], r
    assert len(part.calls) == 1 and not r["retryable"] and not r["fully_defined"]
    assert not part.selected and not part.SketchManager.AddToDB and part.SketchManager.ActiveSketch is None
    if bad in {"size", "depth", "count", "drift", "wall", "wrong_diameter"}:
        assert part.releases == [1]
    if bad in {"empty", "interrupt"}:
        assert r["feature_created"] is None


def test_countersink_interface_and_units(advanced, part):
    spec = request(False)
    spec["near_side"][0].update(kind="countersink", angle_deg=90)
    result = advanced.create_advanced_hole(part, **spec)
    assert result["status"] == "ok", result
    element = part.calls[0][0].value[0]
    assert (element.ElementType, element.FastenerType, element.Standard) == (1, 140, 8)
    assert element.Angle == pytest.approx(math.pi / 2) and element.AngleOverride


@pytest.mark.parametrize("standard,code,bore,sink,straight,tap", [
    ("GB", 13, 361, 362, 356, 359), ("DIN", 4, 67, 68, 73, 76),
])
@pytest.mark.parametrize("tapped", [True, False])
def test_native_standard_and_fastener_ids_round_trip(advanced, part, standard, code, bore, sink,
                                                      straight, tap, tapped):
    spec = request()
    spec["standard"] = standard
    if tapped:
        spec["near_side"][0].update(kind="countersink", angle_deg=90)
        spec["near_side"][-1].update(kind="tapped", diameter_mm=5)
    result = advanced.create_advanced_hole(part, **spec)
    assert result["status"] == "ok", result
    assert result["standard"] == standard
    expected = [sink, tap, bore] if tapped else [bore, straight, bore]
    elements = part.data.GetNearSideElements + part.data.GetFarSideElements
    assert [e.FastenerType for e in elements] == expected
    assert all(e.Standard == code for e in elements)
    checked = advanced.inspect_advanced_hole(part, part.feature, **spec)
    assert checked["standard"] == standard
    evidence = checked["near_side"] + checked["far_side"]
    assert [e["fastener_type"] for e in evidence] == expected
    assert all(e["standard_id"] == code for e in evidence)


@pytest.mark.parametrize("field,wrong", [("Standard", 8), ("FastenerType", 139)])
def test_catalog_switch_on_rebuild_rejects_implicit_iso(advanced, part, field, wrong):
    def rebuild(_):
        setattr(part.data.GetFarSideElements[0], field, wrong)
        return True

    part.ForceRebuild3 = rebuild
    result = advanced.create_advanced_hole(part, standard="GB", **request())
    assert result["stage"] == "verify" and result["status"] == "review_required"
    assert field in result["error"] and not result["retryable"]
    assert len(part.calls) == 1 and part.releases == [1]


@pytest.fixture
def threads(advanced, monkeypatch):
    jobs = []

    def resolve(size):
        if size != "M6":
            raise ValueError("unsupported thread")
        return dict(size="M6x1.0", pitch_mm=1, nominal_mm=6, drill_mm=5)

    def model_threads(model, **job):
        assert model.releases == [1] and model.SketchManager.ActiveSketch is None
        jobs.append(job)
        return [dict(feature_name=f"螺纹{len(jobs)}-{i}", volume_removed_mm3=8.2)
                for i, _ in enumerate(job["points_mm"])]

    api = Obj(resolve_metric=resolve, model_threads=model_threads, jobs=jobs)
    monkeypatch.setattr(advanced, "_thread_api", lambda: api)
    return api


@pytest.mark.parametrize("side", ["near", "far", "through"])
def test_cosmetic_taps_use_catalog_and_recheck_native_option_without_thread_profiles(
        advanced, part, monkeypatch, side):
    spec = request(side != "through")
    if side == "far":
        spec["thread_representation"] = "cosmetic"
    key = "far_side" if side == "far" else "near_side"
    spec[key][-1].update(kind="tapped", diameter_mm=5)
    monkeypatch.setattr(advanced, "_thread_api", lambda: pytest.fail("cosmetic taps do not need SweepThread"))
    result = advanced.create_advanced_hole(part, **spec)
    assert result["status"] == "ok", result
    assert result["thread_representation"] == "cosmetic" and "modeled_threads" not in result
    element = part.calls[0][int(side == "far")].value[-1]
    assert (element.ElementType, element.FastenerType, element.CustomSizing) == (3, 147, 1)
    assert result[key][-1]["custom_sizing"] == 1
    reopened = advanced.inspect_advanced_hole(part, part.feature, **spec)
    assert reopened["thread_representation"] == "cosmetic" and reopened[key][-1]["custom_sizing"] == 1
    assert reopened["cosmetic_threads"] == result["cosmetic_threads"] == ["C1", "C2"]
    element.CustomSizing = 0
    with pytest.raises(RuntimeError, match="CustomSizing"):
        advanced.inspect_advanced_hole(part, part.feature, **spec)
    assert len(part.calls) == 1 and part.releases == [1, 1, 1]


def test_cosmetic_option_lost_on_rebuild_requires_review_without_retry(advanced, part, threads):
    spec = request(False)
    spec["near_side"][-1].update(kind="tapped", diameter_mm=5)

    def rebuild(_):
        part.data.GetNearSideElements[-1].CustomSizing = 0
        return True

    part.ForceRebuild3 = rebuild
    result = advanced.create_advanced_hole(part, **spec)
    assert result["stage"] == "verify" and result["status"] == "review_required"
    assert "CustomSizing" in result["error"] and not result["retryable"]
    assert not threads.jobs and len(part.calls) == 1 and part.releases == [1]


@pytest.mark.parametrize("side", ["near", "far", "through", "unmeasured"])
def test_thread_mouth_and_depth_are_local_to_each_section(advanced, part, threads, side):
    spec = request(side in ("near", "far"))
    if side == "unmeasured":
        del spec["thickness_mm"]
    key = "far_side" if side == "far" else "near_side"
    spec[key][-1].update(kind="tapped", diameter_mm=5)
    result = advanced.create_advanced_hole(part, **spec, thread_representation="modeled")
    assert result["status"] == "ok", result
    assert result["thread_representation"] == "modeled" and result[key][-1]["custom_sizing"] == 0
    assert len(result["modeled_threads"]) == 2
    element = part.calls[0][int(side == "far")].value[-1]
    assert (element.ElementType, element.FastenerType, element.CustomSizing) == (3, 147, 0)
    job, = threads.jobs
    if side == "far":
        assert element.Equation == 3 and job["outward"] == [0, 0, -1]
        assert job["points_mm"] == [[30, 18, 0], [-30, 18, 0]]
    else:
        assert job["outward"] == [0, 0, 1]
        assert job["points_mm"] == [[30, 18, 14], [-30, 18, 14]]
    assert job["depth_mm"] == {"near": 11, "far": 3, "through": 14, "unmeasured": None}[side]


def test_oblique_multiple_starts_use_model_coordinates(advanced, threads):
    spec = request()
    spec["near_normal"] = (0, 3, 4)
    spec["near_side"][0].update(kind="tapped", diameter_mm=5)
    spec["far_side"].append(dict(kind="tapped", size="M6", diameter_mm=5, depth_mm=2))
    first, last = advanced._thread_plan(advanced.validate_advanced_hole(**spec, thread_representation="modeled"))
    assert first["outward"] == [0, .6, .8]
    assert first["points_mm"] == spec["positions_mm"] and first["depth_mm"] == 6
    assert last["outward"] == [0, -.6, -.8]
    assert last["points_mm"][0] == pytest.approx([30, 7.8, 6.4])


@pytest.mark.parametrize("failure", ["tapered_tap", "unsupported", "wrong_minor", "no_edge", "overlap",
                                     "invalid_mode", "cosmetic_taper"])
def test_unsupported_taps_stop_before_selections(advanced, part, threads, failure):
    spec = request(False)
    section = spec["near_side"][-1]
    section.update(kind="tapped", diameter_mm=5)
    if failure in ("tapered_tap", "cosmetic_taper"):
        section["kind"] = "tapered_tap"
    if failure == "unsupported":
        section["size"] = "X"
    if failure == "wrong_minor":
        section["diameter_mm"] = 6
    if failure == "no_edge":
        spec["near_side"][0]["diameter_mm"] = 5
    if failure == "overlap":
        spec["near_side"][0]["diameter_mm"] = 5.1
        spec["positions_mm"][1][0] = 24.5
    mode = {"invalid_mode": "physical", "cosmetic_taper": "cosmetic"}.get(failure, "modeled")
    r = advanced.create_advanced_hole(part, **spec, thread_representation=mode)
    assert r["status"] == "blocked" and r["stage"] == "preflight"
    assert not part.calls and not part.rays and not threads.jobs


@pytest.mark.parametrize("failure", ["cosmetic", "raise", "missing", "duplicate", "zero_volume"])
def test_advanced_taps_cannot_succeed_with_just_a_drill(advanced, part, threads, failure):
    spec = request(False)
    spec["near_side"][-1].update(kind="tapped", diameter_mm=5)
    if failure == "cosmetic":
        def rebuild(_):
            part.data.GetNearSideElements[-1].CustomSizing = 1
            return True
        part.ForceRebuild3 = rebuild

    def fail(model, **job):
        if failure == "raise":
            raise RuntimeError("thread failed")
        if failure == "missing":
            return []
        return [dict(feature_name="same" if failure == "duplicate" else str(i),
                     volume_removed_mm3=0 if failure == "zero_volume" else 1) for i in (1, 2)]

    threads.model_threads = fail
    r = advanced.create_advanced_hole(part, **spec, thread_representation="modeled")
    assert r["status"] == "review_required" and r["feature_created"] and not r["fully_defined"]
    assert r["stage"] == ("verify" if failure == "cosmetic" else "model_threads")
    assert len(part.calls) == 1 and not part.selected and not r["retryable"]


def test_near_only_without_thickness_has_one_pick_and_an_empty_dispatch_array(advanced, part):
    spec = request(False)
    del spec["thickness_mm"]
    r = advanced.create_advanced_hole(part, **spec)
    assert r["status"] == "ok", r
    assert [ray[-2] for ray in part.rays] == [256]
    assert not part.calls[0][1].value


def test_one_sided_blind_with_wrong_plate_thickness_fails_before_create(advanced, part):
    spec = request(False)
    spec.update(thickness_mm=24)
    spec["near_side"][-1].update(end_condition="blind", depth_mm=4)
    r = advanced.create_advanced_hole(part, **spec)
    assert r["status"] == "blocked" and r["stage"] == "faces" and not part.calls


def test_real_dispatch_branch_binds_six_argument_method_once(advanced, part):
    cast_names, events = [], []
    manager = part.FeatureManager
    manager._oleobj_ = object()
    manager._FlagAsMethod = lambda name: events.append(name)
    part.Extension.CreateAdvancedHoleElementData = lambda n: Obj(ElementType=n, _oleobj_=object())

    def cast(item, name):
        cast_names.append(name)
        return item

    def bind(ole, name):
        assert ole is manager._oleobj_
        events.append(name)
        return manager

    advanced.win32com_client = Obj(CastTo=cast, dynamic=Obj(DumbDispatch=bind))
    r = advanced.create_advanced_hole(part, **request())
    assert r["status"] == "ok" and len(part.calls) == 1, r
    assert events == ["SldWorks.FeatureManager", "AdvancedHole2"]
    assert cast_names[:3] == ["ICounterboreElementData", "IStraightElementData", "ICounterboreElementData"]
    assert cast_names.count("IAdvancedHoleElementData") == 3


def test_2024_dispatch_without_type_info_uses_local_interface_ids(advanced, part, monkeypatch):
    ids = {"IAdvancedHoleElementData": "base", "ICounterboreElementData": "bore", "IStraightElementData": "straight"}
    names = list(ids)
    lib = Obj(GetTypeInfoCount=lambda: len(names), GetDocumentation=lambda i: (names[i],),
              GetTypeInfo=lambda i: Obj(GetTypeAttr=lambda: (ids[names[i]],)))
    loads = []
    probe = Obj(TYPELIB_PATTERNS={"solidworks_core": ["sldworks.tlb"]}, _find_typelib=lambda _: "sldworks.tlb")
    monkeypatch.setitem(sys.modules, "scripts.sw_capability_probe", probe)
    advanced.pythoncom.LoadTypeLib = lambda path: loads.append(path) or lib
    advanced.pythoncom.IID_IDispatch = "dispatch"
    advanced.win32com_client = Obj(dynamic=Obj(Dispatch=lambda item: item),
                                  CastTo=lambda *_: pytest.fail("unexpected makepy"))
    queries = []

    def item(n):
        data = Obj(ElementType=n)
        data._oleobj_ = Obj(QueryInterface=lambda iid, mode: queries.append((iid, mode)) or data)
        return data

    part.Extension.CreateAdvancedHoleElementData = item
    r = advanced.create_advanced_hole(part, **request())
    assert r["status"] == "ok", r
    assert loads == ["sldworks.tlb"]
    assert queries[:3] == [("bore", "dispatch"), ("straight", "dispatch"), ("bore", "dispatch")]
    assert queries.count(("base", "dispatch")) == 3
