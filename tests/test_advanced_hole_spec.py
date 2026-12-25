"""Pure preflight tests, without pywin32 or a local hole database."""
import math

import pytest

from scripts.advanced_hole_spec import validate_advanced_hole


BORE = dict(kind="counterbore", size="M6", diameter_mm=11, depth_mm=6)
STRAIGHT = dict(kind="straight", size="6.6", diameter_mm=6.6, end_condition="through_all")
NEXT = dict(STRAIGHT, end_condition="up_to_next")
FAR = dict(BORE, diameter_mm=10, depth_mm=3)


def validate(**kwargs):
    spec = dict(positions_mm=[(15, -5, 20)], near_side=[BORE, STRAIGHT])
    return validate_advanced_hole(**{**spec, **kwargs})


def test_single_side_defaults_and_independent_result():
    original = dict(BORE, size="  M6  ")
    spec = validate(near_side=(original, STRAIGHT))
    assert spec == dict(
        positions_mm=[[15., -5., 20.]], standard="ISO", near_normal=[0., 0., 1.],
        near_side=[dict(BORE, end_condition="blind", angle_deg=None),
                   dict(STRAIGHT, depth_mm=None, angle_deg=None)],
        far_side=[], thickness_mm=None, thread_representation="cosmetic",
    )
    assert original == dict(BORE, size="  M6  ")
    assert validate_advanced_hole(**spec) == spec


def test_thread_representation_is_a_group_option():
    spec = validate(near_side=[BORE, dict(STRAIGHT, kind="tapped", size="M6", diameter_mm=5)],
                    thread_representation="modeled")
    assert spec["thread_representation"] == "modeled"
    assert validate_advanced_hole(**spec) == spec
    with pytest.raises(ValueError, match="thread_representation"):
        validate(near_side=[dict(BORE, thread_representation="modeled"), STRAIGHT])


@pytest.mark.parametrize("standard", ["ISO", "GB", "DIN", "JIS", "ANSI_METRIC", "KS"])
def test_standard_round_trips_without_substitution(standard):
    spec = validate(standard=standard)
    assert spec["standard"] == standard
    assert validate_advanced_hole(**spec) == spec


def test_two_sides_on_oblique_face_with_different_inner_diameters():
    spec = validate(near_side=[BORE, NEXT], far_side=[FAR], thickness_mm=20,
                    near_normal=(0, -3, 4), positions_mm=[[5, 2, 1], [5, 14, 10]])
    assert spec["near_normal"] == pytest.approx([0., -0.6, 0.8])
    assert spec["positions_mm"] == [[5, 2, 1], [5, 14, 10]]
    assert spec["near_side"][-1]["diameter_mm"] == 6.6
    assert spec["far_side"][0]["diameter_mm"] == 10
    assert spec["thickness_mm"] == 20


def test_allowed_kinds_and_single_side_ends():
    cone = dict(BORE, kind="countersink", angle_deg=90)
    tap = dict(BORE, kind="tapped", size="M6x1.0", diameter_mm=5)
    taper = dict(tap, kind="tapered_tap", size="Rc 1/8")
    assert validate(near_side=[cone, tap])["near_side"][0]["angle_deg"] == 90
    assert validate(near_side=[taper, NEXT])["near_side"][-1]["depth_mm"] is None
    cone.pop("angle_deg")
    assert validate(near_side=[cone, tap])["near_side"][0]["angle_deg"] is None


def test_group_limits_and_touching_without_overlap():
    spec = validate(near_side=[BORE] * 15 + [NEXT], far_side=[FAR] * 16, thickness_mm=150,
                    positions_mm=[(11 * i, 0, 0) for i in range(100)])
    assert len(spec["positions_mm"]) == 100
    assert len(spec["near_side"]) == len(spec["far_side"]) == 16
    assert validate(near_side=[NEXT], far_side=[FAR], thickness_mm=4)["near_side"] == [
        dict(NEXT, depth_mm=None, angle_deg=None)]


@pytest.mark.parametrize("params", [
    dict(thread_representation="physical"), dict(thread_representation=None), dict(thread_representation=True),
    dict(standard="unknown"), dict(standard=[]), dict(near_side=[]), dict(near_side=[BORE]), dict(far_side=None),
    dict(near_side=[BORE] * 17), dict(near_side=[NEXT], far_side=[FAR] * 17, thickness_mm=80),
    dict(near_side=[NEXT, BORE]), dict(near_side=[STRAIGHT, STRAIGHT]),
    dict(far_side=[FAR], thickness_mm=20), dict(near_side=[BORE], far_side=[FAR], thickness_mm=20),
    dict(near_side=[NEXT], far_side=[STRAIGHT], thickness_mm=20),
    dict(near_side=[NEXT], far_side=[NEXT], thickness_mm=20),
    dict(near_side=[NEXT], far_side=[FAR]),
    dict(near_side=[BORE, NEXT], far_side=[FAR], thickness_mm=9),
    dict(near_side=[BORE, NEXT], far_side=[FAR], thickness_mm=8.99),
    dict(near_side=[BORE, BORE], thickness_mm=12), dict(thickness_mm=6),
    dict(thickness_mm=0), dict(thickness_mm=True), dict(thickness_mm=math.inf),
    dict(near_normal=(0, 0, 0)), dict(near_normal=[1, 2]), dict(near_normal=[1, 2, math.nan]),
    dict(positions_mm=[]), dict(positions_mm=[(12 * i, 0, 0) for i in range(101)]),
    dict(positions_mm=[(0, 1)]), dict(positions_mm=[(0, True, 0)]),
    dict(positions_mm=[(0, 0, math.inf)]), dict(positions_mm=[(0, 0, 10**500)]),
    dict(positions_mm=[(0, 0, 0), (12, 0, 1)]),
    dict(near_normal=[1, 1, 0], positions_mm=[(0, 0, 0), (12, 0, 0)]),
    dict(positions_mm=[(1, 0, 0), (20, 0, 0), (1, 0, 0)]),
    dict(positions_mm=[(1, 0, 0), (20, 0, 0), (30.99, 0, 0)]),
    dict(near_side=[NEXT], far_side=[FAR], thickness_mm=20, positions_mm=[(0, 0, 0), (9, 0, 0)]),
])
def test_reject_invalid_group(params):
    with pytest.raises(ValueError):
        validate(**params)


@pytest.mark.parametrize("item", [
    None, [], {}, dict(BORE, kind="slot"), dict(BORE, kind=[]), dict(BORE, unknown=1),
    dict(BORE, size="  "), dict(BORE, size=6), dict(BORE, size="M6\x00"),
    dict(BORE, diameter_mm=True), dict(BORE, diameter_mm="6.6"), dict(BORE, diameter_mm=-1),
    dict(BORE, diameter_mm=math.nan), dict(BORE, end_condition="invalid"),
    dict(BORE, depth_mm=None), dict(BORE, depth_mm=0), dict(BORE, depth_mm=math.inf),
    dict(STRAIGHT, depth_mm=1), dict(NEXT, depth_mm=0), dict(BORE, angle_deg=90),
    dict(BORE, kind="countersink", angle_deg=0), dict(BORE, kind="countersink", angle_deg=180),
    dict(BORE, kind="countersink", angle_deg=math.nan),
])
def test_reject_invalid_element(item):
    with pytest.raises(ValueError, match=r"near_side\[1\]"):
        validate(near_side=[BORE, item])


def test_tap_nominal_limits_apply_before_writes_even_without_cutting_teeth():
    tap = dict(STRAIGHT, kind="tapped", size="M6x1.0")
    with pytest.raises(ValueError, match="底径"):
        validate(near_side=[BORE, tap])
    with pytest.raises(ValueError, match="重叠"):
        validate(near_side=[dict(BORE, diameter_mm=5.2), dict(tap, diameter_mm=5)],
                 positions_mm=[[0, 0, 20], [5.5, 0, 20]])
