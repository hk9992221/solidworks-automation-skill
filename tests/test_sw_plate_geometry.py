"""Verify grouped cutting and the single-pass plate geometry checks without CAD."""
from contextlib import contextmanager
import importlib
import sys
import json
import math
from types import SimpleNamespace as Obj

import pytest


@pytest.fixture
def geo(sw_connect, monkeypatch):
    monkeypatch.setitem(sys.modules, "scripts.sw_connect", sw_connect)
    monkeypatch.setattr("scripts.sw_preflight.import_com_dependencies", lambda: (object(), object(), object()))
    return importlib.import_module("scripts.sw_plate_geometry")



XY = [[5, 5], [35, 5], [35, 35], [5, 35]]
GROUPS = [{"centers_mm": XY, "diameter_mm": 4}]
TAP = {"centers_mm": [[20, 20]], "depth_mm": 3.7, "drill_mm": 3.3, "modeled": False}


@pytest.fixture
def calls(geo, monkeypatch):
    log = []

    @contextmanager
    def profile(model, plane, add_to_db):
        log.append((plane, add_to_db))
        yield "草图2"

    def circle(model, x, y, r):
        log.append((x, y, r))
        return Obj(GetCenterPoint2=Obj(X=x, Y=y), GetRadius=r)

    def solve(model):
        log.append("solve")
        return {"status": "pass", "driving_dimensions": ["D1", "D2", "D3"],
                "dimension_relation_types": {"D1": 15, "D2": 1, "D3": 1}}

    def cut(model, ref, depth, direction):
        log.append((ref, depth, direction))
        return Obj(Name="切除-拉伸1")

    monkeypatch.setattr(geo, "sketch", profile)
    monkeypatch.setattr(geo, "sketch_circle", circle)
    monkeypatch.setattr(geo, "fully_define_sketch", solve)
    monkeypatch.setattr(geo, "extrude_cut", cut)
    return log


@pytest.mark.parametrize("centers", [XY[:1], XY])
def test_single_cut_and_solve(geo, calls, centers):
    result = geo.cut_through_group(object(), centers, 4)
    assert result["feature_name"] == "切除-拉伸1"
    assert result["hole_count"] == len(centers)
    assert calls == [("Front Plane", True), *((x/1000, y/1000, .002) for x, y in centers),
                     "solve", ("草图2", 0., True)]
    json.dumps(result)


def test_profile_drift_stops_before_cut(geo, calls, monkeypatch):
    monkeypatch.setattr(geo, "sketch_circle", lambda *a: Obj(GetCenterPoint2=Obj(X=.005, Y=.005), GetRadius=.002))
    with pytest.raises(RuntimeError, match="孔位"):
        geo.cut_through_group(object(), XY, 4)
    assert calls[-1] == "solve"


def cylinder(x, y, d, h):
    surface = Obj(IsCylinder=True, CylinderParams=(x/1000, y/1000, 0, 0, 0, 1, d/2000))
    return Obj(GetSurface=surface, FaceInSurfaceSense=True, GetArea=math.pi*d*h/1e6)


@pytest.fixture
def plate(geo, monkeypatch):
    bottom = Obj(GetSurface=Obj(IsPlane=True, IsCylinder=False), Normal=(0., 0., -1.),
                 GetArea=(1600 - 16*math.pi)/1e6, GetClosestPointOn=lambda *xyz: (*xyz, 0., 0.))
    faces = [bottom, *(cylinder(x, y, 4, 5) for x, y in XY)]
    body = Obj(GetFaces=faces, bounds=[40, 40, 5])
    monkeypatch.setattr(geo, "exact_body_bounds_mm", lambda b: b.bounds)
    return Obj(body=body, GetBodies2=lambda *_: [body])


def test_blind_wall_excludes_point(geo, plate):
    plate.body.GetFaces.extend([cylinder(20, 20, 3.3, 3.7), Obj(GetSurface=Obj(IsPlane=False, IsCylinder=False))])
    result = geo.verify_plate_geometry(plate, 40, 40, 5, GROUPS, TAP)
    assert result == {"blind_bottom_intact": True, "size_mm": [40, 40, 5], "through_hole_count": 4}
    json.dumps(result)


@pytest.mark.parametrize("modeled", [True, False])
def test_drill_point_breakthrough(geo, plate, modeled):
    plate.body.GetFaces.append(cylinder(20, 20, 3.3, 1 if modeled else 3.7))
    plate.body.GetFaces[0].GetArea -= math.pi * .0001**2
    with pytest.raises(RuntimeError, match="底面"):
        geo.verify_plate_geometry(plate, 40, 40, 5, GROUPS, dict(TAP, modeled=modeled))


def test_through_tap(geo, plate):
    plate.body.GetFaces.append(cylinder(20, 20, 3.3, 5))
    plate.body.GetFaces[0].GetArea -= math.pi * .00165**2
    assert geo.verify_plate_geometry(plate, 40, 40, 5, GROUPS, dict(TAP, depth_mm=None))


@pytest.mark.parametrize("issue", ["solid_count", "width", "shift", "short_wall", "diameter", "missing", "duplicate"])
def test_reject_wrong_geometry(geo, plate, issue):
    faces = plate.body.GetFaces
    if issue == "solid_count":
        plate.GetBodies2 = lambda *_: [plate.body, plate.body]
    elif issue == "width":
        plate.body.bounds[0] = 41
    elif issue == "shift":
        faces[1] = cylinder(5, 5.1, 4, 5)
    elif issue == "short_wall":
        faces[1] = cylinder(5, 5, 4, 4.99)
    elif issue == "diameter":
        faces[1] = cylinder(5, 5, 4.5, 5)
    elif issue == "missing":
        faces.pop()
    elif issue == "duplicate":
        faces[2] = faces[1]
    with pytest.raises(RuntimeError):
        geo.verify_plate_geometry(plate, 40, 40, 5, GROUPS)
