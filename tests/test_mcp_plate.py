"""Contract tests for a single-call build, including failure before and after mutation."""
from pathlib import Path
import importlib
import sys
from types import SimpleNamespace as Obj

import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp-server"))
import server


@pytest.fixture
def params(tmp_path):
    return dict(width_mm=40, height_mm=40, thickness_mm=5,
                corner_holes=dict(diameter_mm=4, edge_distance_mm=5),
                tap=dict(size="M4", thread_depth_mm=3), output_path=str(tmp_path / "plate.SLDPRT"))


@pytest.fixture
def backend(sw_connect, monkeypatch):
    monkeypatch.setitem(sys.modules, "scripts.sw_connect", sw_connect)
    monkeypatch.setattr("scripts.sw_preflight.import_com_dependencies", lambda: (object(), object(), object()))
    # Isolate COM-heavy modules. This test only exercises planning and orchestration.
    monkeypatch.setitem(sys.modules, "scripts.sw_session", Obj(SolidWorksSession=None))
    monkeypatch.setitem(sys.modules, "scripts.build_from_spec", Obj(_create_base=None))
    monkeypatch.setitem(sys.modules, "scripts.sw_plate", None)
    del sys.modules["scripts.sw_plate"]
    p = importlib.import_module("scripts.sw_plate")
    calls = []
    model = Obj(GetPathName="")
    quality = {"driving_dimension_count": 5}
    report = {"status": "pass", "sketch_count": 4, "fully_defined_count": 4}

    class Session:
        sw = object()

        def __init__(self, **kw):
            calls.append("connect")

        def _same_process(self):
            return True

        def new_part(self):
            calls.append("new")
            return model

        def finish_part(self, m, path, verify):
            assert m is model
            calls.append("audit")
            verify(report)
            calls.extend(["save", "close"])
            return str(path)

    def wizard(m, **kw):
        calls.append("tap")
        return dict(status="ok", feature_name="M4 螺纹孔1", cosmetic_threads=["C1"],
                    measurements={"TapDrillDiameter_mm": 3.3, "ThruTapDrillDiameter_mm": 3.3})

    monkeypatch.setattr(p, "SolidWorksSession", Session)
    monkeypatch.setattr(p, "_create_base", lambda *_: calls.append("base") or (Obj(Name="Boss1"), quality, []))
    monkeypatch.setattr(p, "cut_through_group", lambda *a, **kw: calls.append("cut") or
                        dict(feature_name="Cut1", sketch_quality=quality))
    monkeypatch.setattr(p, "create_hole_wizard", wizard)
    monkeypatch.setattr(p, "verify_plate_geometry", lambda *_: calls.append("geometry") or {"ok": True})
    monkeypatch.setattr(server, "_run_locked", lambda op, fmt: op())
    monkeypatch.setattr(server, "_host_version_blocked", lambda *_: None)
    return p, calls


def build(params):
    return server.solidworks_create_plate(server.SolidWorksPlateInput(**params))


def test_one_call_one_cut_one_audit(params, backend):
    _, calls = backend
    result = build(params)
    assert result["status"] == "ok" and result["closed"] and result["saved"]
    assert calls == ["connect", "new", "base", "cut", "tap", "audit", "geometry", "save", "close"]
    assert result["model_audit"]["fully_defined_count"] == 4
    assert result["through_groups"][0]["centers_mm"] == [(5, 5), (35, 5), (35, 35), (5, 35)]
    assert result["tap"]["positions_mm"] == [[20, 20, 5]]
    assert result["tap"]["thread_representation"] == "cosmetic"
    assert result["tap"]["thread_depth_mm"] == 3 and result["tap"]["depth_mm"] == 3.7
    assert "3.7" in result["assumptions"][0]


def test_non_square_groups_and_explicit_tap(params, backend):
    params.update(width_mm=60, through_holes=[dict(diameter_mm=4, centers_mm=[[30, 5]]),
                                             dict(diameter_mm=3, centers_mm=[[10, 20]])])
    params["tap"].update(standard="GB", drill_depth_mm=4, thread_representation="modeled")
    r = build(params)
    assert r["status"] == "ok" and len(r["through_groups"]) == 2
    assert len(r["through_groups"][0]["centers_mm"]) == 5
    assert r["tap"]["depth_mm"] == 4 and "assumptions" not in r
    assert r["tap"]["standard"] == "GB" and r["tap"]["thread_representation"] == "modeled"
    assert r["tap"]["positions_mm"] == [[30, 20, 5]]


@pytest.mark.parametrize("change", [
    {"corner_holes": dict(diameter_mm=10, edge_distance_mm=5)},
    {"corner_holes": dict(diameter_mm=2, edge_distance_mm=25)},
    {"through_holes": [dict(centers_mm=[[20, 20]], diameter_mm=1)]},
    {"through_holes": [dict(centers_mm=[[9, 5]], diameter_mm=4)]},
    {"tap": dict(size="M4", thread_depth_mm=4.5)},
    {"tap": dict(size="M4", thread_depth_mm=3, drill_depth_mm=2)},
    {"tap": dict(size="M4", drill_depth_mm=3)}, {"tap": dict(size="M4x0.5")},
    {"output_path": "relative.SLDPRT"},
])
def test_reject_before_connect(params, backend, change):
    r = build({**params, **change})
    assert r["status"] == "blocked" and not backend[1]


def test_no_overwrite_or_unverified_host(params, backend, monkeypatch):
    target = Path(params["output_path"])
    target.write_bytes(b"existing")
    assert build(params)["status"] == "blocked" and not backend[1]
    assert target.read_bytes() == b"existing"
    params["output_path"] = str(target.with_name("fresh.SLDPRT"))
    monkeypatch.setattr(server, "_host_version_blocked", lambda *_: {"status": "blocked"})
    assert build(params)["status"] == "blocked" and backend[1] == ["connect"]


@pytest.mark.parametrize("failure", ["tap", "geometry"])
def test_partial_model_never_saved_or_retried(params, backend, monkeypatch, failure):
    p, calls = backend
    if failure == "tap":
        monkeypatch.setattr(p, "create_hole_wizard", lambda *a, **kw: {"status": "blocked", "error": "catalog"})
    else:
        def fail(*args):
            raise RuntimeError("geometry mismatch")
        monkeypatch.setattr(p, "verify_plate_geometry", fail)
    r = build(params)
    assert r["stage"] == failure and not r["retryable"] and r["status"] == "review_required"
    assert calls.count("new") == 1 and not {"save", "close"}.intersection(calls)


@pytest.mark.parametrize("value", [True, float("nan"), 0, -3, "40"])
def test_strict_dimensions(params, value):
    with pytest.raises(ValidationError):
        server.SolidWorksPlateInput(**{**params, "width_mm": value})
