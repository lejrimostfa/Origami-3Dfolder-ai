"""One sheet fold (sheet.py) on every shipped example: exact at t=1, rigid in between, one connected sheet,
flat at t=0 and every crease after its parent."""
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


def test_leaves_ride_their_face():
    lay = load("tree")
    leaf = {"base": [0.0, 0.0, 2.0], "pts": [[-0.1, 0, 2.0], [0.1, 0, 2.0], [0.1, 0, 2.2], [-0.1, 0, 2.2]]}
    p = sheet.plan(lay, [leaf])
    _, lv, _ = sheet.pose(p, 1.0)
    assert max(math.dist(a, b) for a, b in zip(lv[0], leaf["pts"])) < 1e-6
    _, lv0, _ = sheet.pose(p, 0.0)
    sizes = [math.dist(lv0[0][j], lv0[0][j - 1]) for j in range(4)]
    assert min(sizes) > 0.19                                  # unfolded, never scaled
