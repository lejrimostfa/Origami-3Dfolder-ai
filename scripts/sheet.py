"""One sheet: every part of an object folds out of one connected sheet, one crease after another. Pure Python.

    p = sheet.plan(lay, leaves)        # hinge tree over every face of every part, and the crease schedule
    faces, leaves, dz = sheet.pose(p, t)   # world points per face corner and per leaf card at clip fraction t
    python3 sheet.py layout.json       # self check: t=1 is folded, edges keep length, one sheet

The hinge tree comes from hinges.py: every face hangs from a parent face by a crease or a contact line.
The flat sheet is the folded object with every hinge opened. So the painting is untouched and nothing stretches.
Schedule: parts in spec order. Parts placed from the same net fold together (4 legs at once). Inside a part a
crease starts when its parent crease is `lead` done. The part's contact crease comes last: the part forms while
it lies flat, then swings into place. The whole sheet rests on the ground. Leaf cards ride on the nearest face,
pressed flat against it, and unfold at the end.
"""
import json
import math
import sys
from collections import defaultdict

from hinges import GAP, TOUCH, _dist, _faces, _hinge, _links, _tree, part_matrix  # noqa: F401  part_matrix: API
from unfold import _apply, _centroid, _compose, _cross, _dot, _mul, _normal, _sub, _turn, _unit


def plan(lay, leaves=(), lead=0.35, unit_s=0.55, min_s=4.0, max_s=10.0, ring_groups=6, grows=()):
    """The fold plan. leaves: [{"base": xyz, "pts": [xyz, ...]}] in folded world coordinates.
    grows: pieces that are not paper (water), same form. They ride on the nearest face, shrunk to their base,
    and grow at the end."""
    faces = _faces(lay)
    adj = _links(faces)
    parent = _tree(faces, adj)
    turn, lift = {}, {}
    for i, link in parent.items():
        if link is None:                                         # the root lies down on the ground: it turns
            co, n = faces[i]["W"], faces[i]["n"]                 # about its lowest point, the shortest way
            o = min(co, key=lambda c: c[2])
            ax = _cross(n, [0, 0, 1 if n[2] >= 0 else -1])
            s = math.sqrt(_dot(ax, ax))
            u = _mul(ax, 1 / s) if s > 1e-6 else [1.0, 0.0, 0.0]
            ang = math.atan2(s, abs(n[2])) if s > 1e-6 else 0.0
            turn[i], lift[i] = (o, u, ang), [0.0, 0.0, 0.0]
        else:
            g, a, b, kind = link
            P = faces[g]
            if kind >= TOUCH:                                    # the contact point on the parent's plane
                pa, pb = (_sub(x, _mul(P["n"], _dot(_sub(x, P["W"][0]), P["n"]))) for x in (a, b))
                if math.dist(pa, pb) > 1e-6:
                    parent[i] = (g, pa, pb, kind)
            o, u, ang, lift[i] = _hinge(faces, parent, i)
            turn[i] = (o, u, ang)
    # schedule in crease units: groups of consecutive parts placed from the same net fold together
    parts = lay["parts"]
    groups = []
    for j, part in enumerate(parts):
        if groups and parts[groups[-1][-1]]["net"] == part["net"]:
            groups[-1].append(j)
        else:
            groups.append([j])
    start, swing, t0 = {}, set(), 0.0
    moves = lambda i: abs(turn[i][2]) > 1e-6 or _dot(lift[i], lift[i]) > 1e-12
    for grp in groups:
        mine = [i for i in parent if faces[i]["part"] in grp]
        depth = {}
        for i in mine:                                           # parents come first in `parent`
            link = parent[i]
            inner = link is not None and faces[link[0]]["part"] == faces[i]["part"]
            depth[i] = depth[link[0]] + 1 if inner else 0
        for i in mine:
            if depth[i]:
                start[i] = t0 + lead * (depth[i] - 1)
        formed = max([start[i] + 1 for i in mine if depth[i]] + [t0])
        for i in mine:
            if not depth[i] and moves(i):
                start[i] = formed                                # the contact crease: swing into place
                swing.add(i)
        end = max([start[i] + 1 for i in mine if i in start] + [t0])
        t0 = end - (1 - lead) if any(i in swing for i in mine) else end
    for i in parent:
        start.setdefault(i, 0.0)
        if i not in swing and not moves(i):
            start[i] = -1.0                                      # nothing to turn: done before the clip
    units = max(start[i] + 1 for i in parent)
    nets_s = min(max_s, max(min_s, units * unit_s))
    # rings: the swing creases of a group stop together. Ring the biggest groups.
    stops = defaultdict(set)
    for i in swing:
        stops[round(start[i] + 1, 6)].add(i)
    weight = lambda s: sum(faces[g]["area"] for i in s for g in parent if _carried(parent, g, i))
    rings = sorted(stops.items(), key=lambda kv: -weight(kv[1]))[:ring_groups]
    nets_end = 0.8 if (leaves or grows) else 1.0
    p = {"faces": faces, "parent": parent, "turn": turn, "lift": lift, "start": start, "swing": swing,
         "units": units, "seconds": nets_s / nets_end, "unit_s": nets_s / units, "nets_end": nets_end,
         "rings": sorted((s / units * nets_end, set(v)) for s, v in rings), "leaves": [], "grows": [],
         "index": {(f["part"], f["face"]): i for i, f in enumerate(faces)}}
    p["leaves"] = _leaves(p, leaves)
    p["grows"] = [{"face": _nearest(faces, g["base"]), "base": g["base"], "pts": g["pts"]} for g in grows]
    return p


def _carried(parent, g, i):
    while g is not None:
        if g == i:
            return True
        g = parent[g][0] if parent[g] else None
    return False


def _nearest(faces, x):
    return min(range(len(faces)), key=lambda k: _dist(x, faces[k])[0])


def _leaves(p, leaves):
    """Each leaf card rides on its nearest face, pressed flat on the side that faces up on the flat sheet, and
    unfolds from its base at the end: the shortest turn from the face's plane back to its own."""
    faces, out, stack = p["faces"], [], defaultdict(int)
    T0 = _transforms(p, 0.0)
    zs = [lf["base"][2] for lf in leaves] or [0.0]
    z0, z1 = min(zs), max(zs) + 1e-6
    for lf in leaves:
        base, pts = lf["base"], lf["pts"]
        g = _nearest(faces, base)
        nf, n = faces[g]["n"], _normal(pts)
        up = nf if _apply((T0[g][0], [0, 0, 0]), nf)[2] >= 0 else _mul(nf, -1)
        tgt = up if _dot(n, up) >= 0 else _mul(up, -1)               # cards are two sided: the nearer way
        ax = _cross(n, tgt)
        sn = math.sqrt(_dot(ax, ax))
        u = _mul(ax, 1 / sn) if sn > 1e-6 else _unit(_sub(pts[1], pts[0]))
        ang = math.atan2(sn, _dot(n, tgt)) if sn > 1e-6 else 0.0
        stack[g] += 1                                                # cards on one face stack, never fight
        h = _dot(_sub(_apply(_turn(base, u, ang), _centroid(pts)), faces[g]["W"][0]), up)
        lift = _mul(up, GAP * (1 + 0.5 * stack[g]) - h)
        out.append({"face": g, "base": base, "axis": u, "ang": ang, "lift": lift, "pts": pts,
                    "from": 0.8 + 0.12 * (base[2] - z0) / (z1 - z0)})
    return out


def _smooth(x):
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def amount(p, i, t, ring=True):
    """How far crease i is folded at clip fraction t: 0 open, 1 folded. A swing crease speeds up and stops dead
    (x^2) when it rings; the others ease in and out."""
    x = min(1.0, max(0.0, t * p["units"] / p["nets_end"] - p["start"][i]))
    return x * x if (ring and i in p["swing"]) else _smooth(x)


def _transforms(p, t, over=None, ring=True):
    """{face: rigid transform from its folded place to its place at clip fraction t}, parents first."""
    parent, turn, lift, T = p["parent"], p["turn"], p["lift"], {}
    for i, link in parent.items():
        s = (over or {}).get(i, amount(p, i, t, ring))
        o, u, ang = turn[i]
        R = _turn(o, u, ang * (1 - s))
        off = _mul(lift[i], max(0.0, 1 - s))
        R = (R[0], [R[1][k] + off[k] for k in range(3)])
        T[i] = R if link is None else _compose(T[link[0]], R)
    return T


def pose(p, t, over=None, ring=True, ground=None):
    """([corner points per face], [corner points per leaf card, then per grow piece], ground lift dz).
    over: {face: fold amount} overrides the schedule (a ring key folds a group past its place). ground: a dz to
    reuse instead of resting the lowest point on the ground."""
    faces = p["faces"]
    T = _transforms(p, t, over, ring)
    out = [[_apply(T[i], c) for c in f["W"]] for i, f in enumerate(faces)]
    lv = []
    for lf in p["leaves"]:
        g = _smooth((t - lf["from"]) / 0.08)
        R = _turn(lf["base"], lf["axis"], lf["ang"] * (1 - g))
        off = _mul(lf["lift"], 1 - g)
        lv.append([_apply(T[lf["face"]], [q[k] + off[k] for k in range(3)])
                   for q in (_apply(R, c) for c in lf["pts"])])
    for gr in p["grows"]:                                            # water: from its base, after the paper
        g = _smooth((t - p["nets_end"] - 0.02) / 0.15)
        b = gr["base"]
        lv.append([_apply(T[gr["face"]], [b[k] + g * (c[k] - b[k]) for k in range(3)]) for c in gr["pts"]])
    if ground is None:
        low = min(c[2] for f in faces for c in f["W"])
        now = min(c[2] for F in out + lv[:len(p["leaves"])] for c in F)   # a shrunk grow piece is a point
        ground = low - now
    out = [[[c[0], c[1], c[2] + ground] for c in F] for F in out]
    lv = [[[c[0], c[1], c[2] + ground] for c in F] for F in lv]
    return out, lv, ground


def ring_scale(p, t, group, amp, tol=3e-3):
    """How much of a ring key may play. The key folds the group amp past its place and plays at weights -1 to 1,
    so each corner moves both ways by its vertical delta. No corner may go below the ground (tol: hidden by it)."""
    at, la, dz = pose(p, t)
    ot, lo, _ = pose(p, t, over={i: 1 + amp for i in group}, ground=dz)
    low = min(c[2] for f in p["faces"] for c in f["W"])
    k = 1.0
    nl = len(p["leaves"])
    for A, B in zip(at + la[:nl], ot + lo[:nl]):
        for a, b in zip(A, B):
            d = abs(b[2] - a[2])
            if d > 1e-9:
                k = min(k, max(0.0, a[2] - low + tol) / d)
    return k


def check(lay):
    """t=1 gives the folded faces, every edge keeps its length mid fold, one sheet, each crease after its parent."""
    p = plan(lay)
    faces = p["faces"]
    fold, _, _ = pose(p, 1.0)
    mid, _, _ = pose(p, 0.5)
    e1 = max(math.dist(a, b) for f, F in zip(faces, fold) for a, b in zip(f["W"], F))
    e2 = max(abs(math.dist(M[j], M[j - 1]) - math.dist(f["W"][j], f["W"][j - 1]))
             for f, M in zip(faces, mid) for j in range(len(M)))
    # a part forms before its contact crease swings it: those children may start first
    late = [i for i, link in p["parent"].items() if link and p["start"][i] >= 0 and link[0] not in p["swing"]
            and p["start"][link[0]] >= 0 and p["start"][i] <= p["start"][link[0]]]
    kinds = defaultdict(int)
    for link in p["parent"].values():
        kinds[["shared", "folded", "touch", "near"][link[3]] if link else "root"] += 1
    return {"fold_err_m": round(e1, 7), "stretch_m": round(e2, 7), "roots": kinds["root"], "hinges": dict(kinds),
            "out_of_order": len(late), "seconds": round(p["seconds"], 2), "creases": len(p["start"])}


if __name__ == "__main__":
    print(json.dumps(check(json.load(open(sys.argv[1])))))
