"""Simulate both the pre-cut cylindrical wall and native SweepThread readback."""
import importlib.util
import math
from pathlib import Path
import sys
from types import SimpleNamespace as Obj

import pytest


@pytest.fixture
def api(monkeypatch, sw_connect):
    monkeypatch.setitem(sys.modules, "scripts.sw_connect", sw_connect)
    spec = importlib.util.spec_from_file_location("scripts.sw_modeled_thread",
        Path(__file__).resolve().parents[1] / "scripts" / "sw_modeled_thread.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("size", ["M6", "M6x1.0", "m6×1"])
def test_metric(api, size):
    assert api.resolve_metric(size) == dict(size="M6x1.0", nominal_mm=6, pitch_mm=1, drill_mm=5)


@pytest.mark.parametrize("size", ["M6x0.75", "M14", "1/4", "M8x1", "M6x0", None])
def test_unsupported_does_not_guess(api, size):
    with pytest.raises(ValueError):
        api.resolve_metric(size)


def part(fault=""):
    events, features = [], {}
    def ring(x, y):
        return Obj(GetCurve=Obj(IsCircle=True, CircleParams=(x, y, .01, 0, 1, 0, .0025)),
                   Select2=lambda append, mark: events.append((append, mark)) or True)
    def wall(x):
        return Obj(GetSurface=Obj(IsCylinder=True, CylinderParams=(x, .02, .01, 0, -1, 0, .0025)),
                   FaceInSurfaceSense=True, GetEdges=[ring(x, .02), ring(x, .0035)],
                   GetArea=math.pi*.005*.0165)
    walls = [wall(.03), wall(.07)]
    if fault == "wrong_side":
        walls[0].FaceInSurfaceSense = False
    if fault == "duplicate":
        walls.append(wall(.03))
    if fault == "interrupted":
        walls[0].GetArea *= .75
    def mass(_):
        return (0, 0, 0, .0002 - (0 if fault == "volume" else len(features)*2e-8))
    body = Obj(GetFaces=walls, GetMassProperties=mass)
    def create(d):
        assert d.ThreadMethod == 0 and d.Type == "Metric Tap" and d.Size == "M6x1.0"
        assert d.PitchOverride and d.Pitch == .001 and not d.DiameterOverride and d.RightHanded
        d.Type = r"C:\SW\Thread Profiles\Metric Tap.SLDLFP"
        d.ReverseDirection = fault == "reverse"
        if fault == "pitch":
            d.Pitch = .0008
        if fault == "length":
            d.Revolutions = 16
        if fault == "profile":
            d.Type = "Metric Die"
        kind = "CosmeticThread" if fault == "cosmetic" else "SweepThread"
        side = Obj(GetSurface=Obj(IsPlane=False, IsCone=False, IsCylinder=fault=="cylinder"), GetArea=.0002)
        name = "Thread"+str(len(features)+1)
        feat = Obj(Name=name, GetDefinition=d, GetTypeName2="ICE", GetTypeName=kind, GetFaces=[side, side])
        features[name] = feat
        return feat
    return Obj(events=events, features=features, ClearSelection2=lambda _: True, GetBodies2=lambda *_: [body],
               ForceRebuild3=lambda _: True, FeatureByName=features.get,
               FeatureManager=Obj(CreateDefinition=lambda n: Obj(InitializeThreadData=lambda: None) if n==87 else None,
                                  CreateFeature=create))


def cut(api, model, length=None):
    return api.model_threads(model, points_mm=[[30,20,10], [70,20,10]], outward=[0,1,0],
                             spec=api.resolve_metric("M6"), depth_mm=length)


@pytest.mark.parametrize("length", [None, 10.5])
def test_cut_rebuild_and_reopen(api, length):
    model = part()
    records = cut(api, model, length)
    assert len(records) == 2 and model.events == [(False, 1)] * 2
    assert all(r["depth_mm"] == pytest.approx(length or 16.5) and
               r["volume_removed_mm3"] == pytest.approx(20) for r in records)
    model.features.pop("Thread1")
    with pytest.raises(RuntimeError):
        api.verify_threads(model, records)


@pytest.mark.parametrize("fault", ["wrong_side", "interrupted", "duplicate", "volume", "cosmetic",
                                  "pitch", "profile", "reverse", "cylinder", "length"])
def test_never_falls_back_or_retries(api, fault):
    model = part(fault)
    with pytest.raises(RuntimeError):
        cut(api, model)
    assert len(model.events) <= 1


def test_blind_does_not_overrun_wall(api):
    model = part()
    with pytest.raises(RuntimeError):
        cut(api, model, 17)
    assert not model.features
