"""One sheet fold (sheet.py) on every shipped example: exact at t=1, rigid in between, one connected sheet,
flat at t=0, every crease after its parent, rings above the ground, leaves and water flat until the end."""
import math

import numpy as np
import pytest

import sheet
from test_examples import EXAMPLES, load


@pytest.fixture(scope="module", params=EXAMPLES)
def plan(request):
    return sheet.plan(load(request.param))


def test_folded_and_rigid(plan):
    fold, _, _ = sheet.pose(plan, 1.0)
    assert max(math.dist(a, b) for f, F in zip(plan["faces"], fold) for a, b in zip(f["W"], F)) < 1e-6
    for t in (0.0, 0.3, 0.6):
        mid, _, _ = sheet.pose(plan, t)
        worst = max(abs(math.dist(M[j], M[j - 1]) - math.dist(f["W"][j], f["W"][j - 1]))
                    for f, M in zip(plan["faces"], mid) for j in range(len(M)))
        assert worst < 1e-6                                   # every face turns as a rigid piece of paper


def test_one_sheet(plan):
    assert sum(link is None for link in plan["parent"].values()) == 1
    assert len(plan["parent"]) == len(plan["faces"])


def test_flat_at_start(plan):
    """At t=0 the whole sheet lies in one plane on the ground. Flaps stack 1.5 mm apart."""
    flat, _, _ = sheet.pose(plan, 0.0)
    z = np.array([c[2] for F in flat for c in F])
    assert z.max() - z.min() < 0.03, (z.min(), z.max())


def test_crease_order(plan):
    """A crease starts after its parent crease. Only a part's contact crease waits for the part to form."""
    for i, link in plan["parent"].items():
        if not link or plan["start"][i] < 0 or plan["start"][link[0]] < 0 or link[0] in plan["swing"]:
            continue
        assert plan["start"][i] > plan["start"][link[0]]


def test_rings_stay_above_ground(plan):
    """A ring key plays at weights -1 to 1 times its scale: no corner goes more than 3 mm below the ground."""
    low = min(c[2] for f in plan["faces"] for c in f["W"])
    for t, group in plan["rings"]:
        at, _, dz = sheet.pose(plan, t)
        ot, _, _ = sheet.pose(plan, t, over={i: 1.12 for i in group}, ground=dz)
        k = sheet.ring_scale(plan, t, group, 0.12)
        z = [a[2] - k * abs(b[2] - a[2]) for A, B in zip(at, ot) for a, b in zip(A, B)]
        assert min(z) > low - 3.1e-3


LEAF = {"base": [0.05, 0.0, 2.0], "pts": [[-0.05, 0.03, 2.0], [0.15, 0.05, 2.02], [0.17, 0.12, 2.2],
                                          [-0.03, 0.1, 2.18]]}
WATER = {"base": [0.0, 0.0, 1.0], "pts": [[0.3, 0, 1.0], [0, 0.3, 1.0], [-0.3, 0, 1.0], [0, -0.3, 1.0]]}


def test_leaves_ride_their_face():
    p = sheet.plan(load("tree"), [LEAF], grows=[WATER])
    _, lv, _ = sheet.pose(p, 1.0)
    assert max(math.dist(a, b) for a, b in zip(lv[0] + lv[1], LEAF["pts"] + WATER["pts"])) < 1e-6
    flat, lv0, _ = sheet.pose(p, 0.0)
    sizes = [math.dist(lv0[0][j], lv0[0][j - 1]) for j in range(4)]
    want = [math.dist(LEAF["pts"][j], LEAF["pts"][j - 1]) for j in range(4)]
    assert max(abs(a - b) for a, b in zip(sizes, want)) < 1e-6        # unfolded, never scaled
    z = [c[2] for F in flat for c in F]
    lz = [c[2] for c in lv0[0]]
    assert max(lz) - min(lz) < 0.02 and min(lz) > min(z) - 1e-6   # pressed flat on the sheet, above the ground
    assert max(math.dist(c, lv0[1][0]) for c in lv0[1]) < 1e-9     # water: shrunk to one point until the end
