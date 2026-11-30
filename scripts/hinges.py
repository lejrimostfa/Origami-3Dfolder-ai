"""Hinges of the one sheet fold: which face hangs from which, about what line, by what angle. Pure Python.

    faces = _faces(lay); parent = _tree(faces, _links(faces)); o, u, ang, lift = _hinge(faces, parent, i)

Hinges, best first. An edge two faces share on the painted net: a true crease. An edge two faces share once
folded: a cap on its cylinder, two stacked bands. A contact line: an edge of one face lying on another face (a
table leg under the top, a crate on the counter). A part that touches nothing hangs from the nearest face.
sheet.py builds the crease schedule and the poses on top of this tree.
"""
import math
from collections import defaultdict

from unfold import _angle_about, _apply, _centroid, _cross, _dot, _mul, _normal, _sub, _turn, _unit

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
