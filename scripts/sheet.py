"""One sheet: every part of an object folds out of one connected sheet, one crease after another. Pure Python.

    p = sheet.plan(lay, leaves)        # hinge tree over every face of every part, and the crease schedule
    faces, leaves, dz = sheet.pose(p, t)   # world points per face corner and per leaf card at clip fraction t
    python3 sheet.py layout.json       # self check: t=1 is folded, edges keep length, one sheet

Hinges, best first. An edge two faces share on the painted net: a true crease. An edge two faces share once
folded: a cap on its cylinder, two stacked bands. A contact line: an edge of one face lying on another face (a
table leg under the top, a crate on the counter). A part that touches nothing hangs from the nearest face.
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

from unfold import _angle_about, _apply, _centroid, _compose, _cross, _dot, _mul, _normal, _sub, _turn, _unit

SAME = 2e-3          # metres: two corners closer than this are one point
CONTACT = 6e-3       # an edge this close to a face's plane lies on it
GAP = 1.5e-3         # a flap that lies on another face floats this far above it while flat
SHARED, FOLDED, TOUCH, NEAR = 0, 1, 2, 3


def part_matrix(part):
    """Blender's Matrix.LocRotScale(at, Euler(rot, 'XYZ'), scale) as (3x3, translation)."""
    a, b, c = (math.radians(x) for x in part.get("rot", (0, 0, 0)))
    s = part.get("scale", 1.0)
    s = list(s) if isinstance(s, (list, tuple)) else [s] * 3
    X = [[1, 0, 0], [0, math.cos(a), -math.sin(a)], [0, math.sin(a), math.cos(a)]]
    Y = [[math.cos(b), 0, math.sin(b)], [0, 1, 0], [-math.sin(b), 0, math.cos(b)]]
    Z = [[math.cos(c), -math.sin(c), 0], [math.sin(c), math.cos(c), 0], [0, 0, 1]]
    mm = lambda A, B: [[sum(A[i][k] * B[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
    R = mm(Z, mm(Y, X))
    return [[R[i][j] * s[j] for j in range(3)] for i in range(3)], list(part.get("at", (0, 0, 0)))


def _area(W):
    n = [0.0, 0.0, 0.0]
    for i in range(len(W)):
        n = [n[k] + _cross(W[i], W[(i + 1) % len(W)])[k] for k in range(3)]
    return math.sqrt(_dot(n, n)) / 2


def _faces(lay):
    out = []
    for pi, part in enumerate(lay["parts"]):
        T = part_matrix(part)
        for fi, f in enumerate(lay["nets"][part["net"]]["faces"]):
            W = [_apply(T, c) for c in f["co"]]
            out.append({"part": pi, "face": fi, "W": W, "n": _normal(W), "c": _centroid(W), "uv": f["uv"],
                        "area": _area(W)})
    return out


def _links(faces):
    """{face: [(kind, other face, hinge a, hinge b)]} for SHARED (net) and FOLDED (world) edges."""
    q = lambda p: (round(p[0], 6), round(p[1], 6))
    adj, net, cells = defaultdict(list), defaultdict(list), defaultdict(list)
    for i, f in enumerate(faces):
        W = f["W"]
        for j in range(len(W)):
            k = (j + 1) % len(W)
            net[(f["part"], frozenset((q(f["uv"][j]), q(f["uv"][k]))))].append((i, W[j], W[k]))
            mid = _mul([W[j][x] + W[k][x] for x in range(3)], 0.5)
            cells[tuple(round(x / 0.01) for x in mid)].append((i, W[j], W[k]))
    for users in net.values():
        if len(users) == 2 and users[0][0] != users[1][0]:
            (i, a, b), (g, _, _) = users
            adj[i].append((SHARED, g, a, b))
            adj[g].append((SHARED, i, a, b))
    linked = {(i, e[1]) for i in adj for e in adj[i]}
    close = lambda p, r: math.dist(p, r) < SAME
    for cell, es in cells.items():
        near = [e for dx in (-1, 0, 1) for dy in (-1, 0, 1) for dz in (-1, 0, 1)
                for e in cells.get((cell[0] + dx, cell[1] + dy, cell[2] + dz), ())]
        for i, a, b in es:
            for g, c, d in near:
                if g <= i or (i, g) in linked:
                    continue
                if (close(a, c) and close(b, d)) or (close(a, d) and close(b, c)):
                    adj[i].append((FOLDED, g, a, b))
                    adj[g].append((FOLDED, i, a, b))
                    linked |= {(i, g), (g, i)}
    return adj


def _frame(f):
    W, n = f["W"], f["n"]
    e1 = _unit(_sub(W[1], W[0]))
    return W[0], e1, _cross(n, e1)


def _seg2(p, a, b):
    d = (b[0] - a[0], b[1] - a[1])
    L = d[0] * d[0] + d[1] * d[1] or 1e-12
    t = min(1, max(0, ((p[0] - a[0]) * d[0] + (p[1] - a[1]) * d[1]) / L))
    return math.hypot(p[0] - a[0] - t * d[0], p[1] - a[1] - t * d[1])


def _dist(p, f):
    """Distance from point p to the polygon of face f (plane distance and distance outside the outline)."""
    o, e1, e2 = _frame(f)
    v = _sub(p, o)
    h = _dot(v, f["n"])
    P = (_dot(v, e1), _dot(v, e2))
    Q = [(_dot(_sub(w, o), e1), _dot(_sub(w, o), e2)) for w in f["W"]]
    inside = False
    for i in range(len(Q)):
        a, b = Q[i], Q[i - 1]
        if (a[1] > P[1]) != (b[1] > P[1]) and P[0] < a[0] + (P[1] - a[1]) * (b[0] - a[0]) / (b[1] - a[1]):
            inside = not inside
    out = 0.0 if inside else min(_seg2(P, Q[i], Q[i - 1]) for i in range(len(Q)))
    return math.hypot(h, out), abs(h), out


def _depth(parent, g):
    d = 0
    while parent.get(g):
        g, d = parent[g][0], d + 1
    return d


def _attach(cands, targets, faces, adj, parent):
    """The best hinge from one of cands to one of targets: (kind, cand, target, a, b). Contact hinges prefer a
    face near the root: it moves least, so the flap never sweeps under the ground (posts on the counter's floor,
    not on its walls)."""
    tset = set(targets)
    best = [(kind, -math.dist(a, b), i, g, a, b) for i in cands for kind, g, a, b in adj[i]
            if g in tset and kind in (SHARED, FOLDED)]
    if best:
        k = min(best, key=lambda x: x[:2])
        return k[0], k[2], k[3], k[4], k[5]
    touch, near = [], []
    for i in cands:
        for g in targets:
            fi, fg = faces[i], faces[g]
            flat = abs(_dot(fi["n"], fg["n"])) > 0.95            # coplanar faces make a poor hinge
            dg = _depth(parent, g)
            for own, other, who in ((fi, fg, (i, g)), (fg, fi, (i, g))):
                W = own["W"]
                for j in range(len(W)):
                    a, b = W[j], W[(j + 1) % len(W)]
                    da, db = _dist(a, other), _dist(b, other)
                    L = math.dist(a, b)
                    if da[1] < CONTACT and db[1] < CONTACT and da[2] < CONTACT and db[2] < CONTACT:
                        touch.append((flat, dg, -L, who, a, b))
                    elif own is fi:
                        near.append((round(max(da[0], db[0]), 2), dg, -L, who, a, b))
    pick, kind = (min(touch, key=lambda x: x[:3]), TOUCH) if touch else (min(near, key=lambda x: x[:3]), NEAR)
    return kind, pick[3][0], pick[3][1], pick[4], pick[5]


def _tree(faces, adj):
    """{face: None for the root, or (parent, a, b, kind)}, parents first. Parts join in spec order."""
    parent = {}
    nparts = 1 + max(f["part"] for f in faces)
    for j in range(nparts):
        mine = [i for i, f in enumerate(faces) if f["part"] == j]
        if j == 0:
            root = min(mine, key=lambda i: (round(faces[i]["n"][2], 3), -faces[i]["area"]))
            parent[root] = None
        else:
            kind, i, g, a, b = _attach(mine, list(parent), faces, adj, parent)
            parent[i] = (g, a, b, kind)
        while True:
            todo = [i for i in mine if i in parent]
            while todo:                                          # the painted net first: its true creases
                i = todo.pop(0)
                for kind, g, a, b in adj[i]:
                    if kind == SHARED and g not in parent:
                        parent[g] = (i, a, b, SHARED)
                        todo.append(g)
            left = [i for i in mine if i not in parent]
            if not left:
                break
            own = [i for i in mine if i in parent]
            kind, i, g, a, b = _attach(left, own or list(parent), faces, adj, parent)
            if kind == NEAR and own:                             # a loose piece may touch an earlier part
                k2 = _attach(left, list(parent), faces, adj, parent)
                kind, i, g, a, b = k2 if k2[0] < NEAR else (kind, i, g, a, b)
            parent[i] = (g, a, b, kind)
    return parent


def _hinge(faces, parent, i):
    """(hinge point, axis, turn angle folded to flat, lift) for face i.
    An edge hinge turns the flap across the edge from its parent. A contact hinge turns about the line where the
    flap's plane meets its parent's plane, through the contact point, so the flap lies exactly on that plane.
    Of the two ways down it keeps the part's body on the side it sits on once folded."""
    g, a, b, kind = parent[i]
    f, p = faces[i], faces[g]
    if kind in (SHARED, FOLDED):
        u = _unit(_sub(b, a))
        cand = [_angle_about(f["n"], p["n"], u), _angle_about(f["n"], _mul(p["n"], -1), u)]
        w = _cross(p["n"], u)
        side = _dot(_sub(p["c"], a), w)
        far = [x for x in cand if _dot(_sub(_apply(_turn(a, u, x), f["c"]), a), w) * side < 0]
        return a, u, (far or cand)[0], [0.0, 0.0, 0.0]
    edge = _unit(_sub(b, a))
    cand = []
    for nt in (p["n"], _mul(p["n"], -1)):
        ax = _cross(f["n"], nt)
        s = math.sqrt(_dot(ax, ax))
        if s < 1e-6:                                            # already parallel: stay, or flip over the edge
            cand.append((edge, 0.0 if _dot(f["n"], nt) > 0 else math.pi))
        else:
            cand.append((_mul(ax, 1 / s), math.atan2(s, _dot(f["n"], nt))))
    body = _centroid([c for h in faces if h["part"] == f["part"] for c in h["W"]])
    want = _dot(_sub(body, a), p["n"])
    if abs(want) < 1e-4:
        want = _dot(_sub(f["c"], a), p["n"])
    keep = [c for c in cand if _dot(_sub(_apply(_turn(a, c[0], c[1]), body), a), p["n"]) * want > 0]
    u, ang = min(keep or cand, key=lambda c: abs(c[1]))
    c = _apply(_turn(a, u, ang), f["c"])                        # a flap off the plane slides onto it
    lift = _sub(_mul(p["n"], GAP if want > 0 else -GAP), _mul(p["n"], _dot(_sub(c, p["W"][0]), p["n"])))
    return a, u, ang, lift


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
