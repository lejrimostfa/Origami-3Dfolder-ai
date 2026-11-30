"""Papercraft fold animation, Blender side: one sheet folds up crease after crease. Runs INSIDE Blender.

    exec(open("scripts/bp_fold.py").read()); _PC_HERE = "scripts"; exec(open("scripts/bp_unfold.py").read())
    m = fold(layout, texture, keep_seams=True)            # seams stay open: a cut edge must part when unfolding
    add_leaves(m, spec, leaves, sheet)                    # trees only
    fold_anim(m)                                          # shape keys + action "Fold" on an NLA track
    export_glb(m, path, clips=["Fold"])                   # glTF morph targets, one clip

Poses come from sheet.py (pure Python): every part hangs from the sheet by a hinge, every crease waits for its
parent crease, the sheet rests on the ground, leaves unfold from the face they ride on, water grows last.
The basis stays the folded mesh, so a viewer without the clip shows the object.
"""
import math
import sys

# sheet.py sits next to this file. exec() gives no __file__ of its own, so the caller sets _PC_HERE (run_fold does)
sys.path.insert(0, os.path.abspath(globals().get("_PC_HERE") or os.path.dirname(os.path.abspath(__file__))))
import sheet                                              # noqa: E402
import unfold                                             # noqa: E402


def _pc_smooth(x):
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def _pc_cards(m, obj):
    """Leaf cards and grow pieces as sheet.plan wants them: base and folded corners. Leaf cards come from
    add_leaves' records. The leaf_base entries after them are water (add_water): one piece per run of one base."""
    cards, grows, vi = [], [], len(m["sources"])
    base = m.get("leaf_base", [])
    co = lambda k: list(obj.data.vertices[k].co)
    for n in m.get("leaf_cards", []):
        cards.append({"base": list(base[vi - len(m["sources"])]), "pts": [co(vi + k) for k in range(n)]})
        vi += n
    for k in range(vi - len(m["sources"]), len(base)):
        if not grows or list(base[k]) != grows[-1]["base"]:
            grows.append({"base": list(base[k]), "pts": []})
        grows[-1]["pts"].append(co(len(m["sources"]) + k))
    return cards, grows


def _pc_positions(m, p, faces, leaves):
    """Vertex positions for one pose: net vertices from their face corners, thick backs and hole rims inward of
    their posed face, then the leaf corners in add_leaves order, then the water vertices."""
    out = []
    for sv in m["sources"]:                                # per net vertex: (part, face, corner), from fold()
        if sv[0] == "w":                                   # a hole rim point: affine mix of 3 corners, then inward
            _, pi, fi, w, depth = sv
            F = faces[p["index"][(pi, fi)]]
            q = sum((Vector(F[k]) * w[k] for k in range(3)), Vector())
        else:
            F = faces[p["index"][(sv[0], sv[1])]]
            q = Vector(F[sv[2]])
            depth = sv[3] if len(sv) == 4 else 0.0         # a back vertex of a thick face
        if depth:
            q -= Vector(unfold._normal(F)) * depth
        out.append(q)
    for L in leaves:
        out += [Vector(c) for c in L]
    return out


def fold_anim(m, hold=12, per_s=8, min_keys=32, max_keys=64, ring=1.0, ring_hz=3.0, damping=0.2, max_amp=0.12,
              ring_keys=6):
    """Shape keys for the one sheet fold and the action m["clips"]["Fold"]. Returns the frame range.

    The clip lasts sheet.plan's seconds (4 to 10 s of folding, plus the leaves and water). Keys are sampled per_s per
    second (min_keys to max_keys) plus one key on every frame a ring group stops, so the stop stays sharp.
    Elastic paper (ring=0 turns it off): a part's contact crease speeds up and stops dead, then the part rings
    about its place (damped sine, ring_hz, damping ratio). One Ring key per group of parts that stop together,
    the biggest ring_keys groups. Its weight carries the sine, negative on the way back."""
    obj = m["root"]
    me = obj.data
    cards, grows = _pc_cards(m, obj)
    p = sheet.plan(m["layout"], cards, ring_groups=ring_keys if ring else 0, grows=grows)
    fps = bpy.context.scene.render.fps / bpy.context.scene.render.fps_base
    frames = max(24, round(p["seconds"] * fps))
    if me.shape_keys is None:
        obj.shape_key_add(name="Folded")
    n = min(max_keys, max(min_keys, round(per_s * p["seconds"])))
    ts = sorted({round(s / (n - 1), 6) for s in range(n)} | {round(t, 6) for t, _ in p["rings"]})
    ts = [t for k, t in enumerate(ts) if k == 0 or (t - ts[k - 1]) * frames > 0.3 or t == 1.0]
    keys = []
    for s, t in enumerate(ts[:-1]):
        faces, leaves, _ = sheet.pose(p, t, ring=bool(ring))
        kb = obj.shape_key_add(name=f"Fold{s:02d}", from_mix=False)
        for vi, q in enumerate(_pc_positions(m, p, faces, leaves)):
            kb.data[vi].co = q
        keys.append(kb)
    # key s is 1 on its own frame and 0 on its neighbours: linear blends between neighbouring rigid poses
    fr = [hold + t * frames for t in ts]
    end = int(round(fr[-1] + hold))
    key = me.shape_keys
    key.animation_data_create()
    act = bpy.data.actions.new(f"{m['name']}_Fold")
    key.animation_data.action = act
    for s, kb in enumerate(keys):
        pts = ([(1, 1.0)] if s == 0 else [(fr[s - 1], 0.0)]) + [(fr[s], 1.0), (fr[s + 1], 0.0)]
        for f, v in pts:
            kb.value = v
            kb.keyframe_insert("value", frame=f)
    if ring:
        w0 = 2 * math.pi * ring_hz
        wd = w0 * math.sqrt(max(1e-6, 1 - damping * damping))
        amp = min(max_amp, ring * (2 / p["unit_s"]) / wd)  # stop speed (slope 2 of x^2) over omega
        basis = [v.co.copy() for v in me.vertices]
        for g, (t, group) in enumerate(p["rings"]):
            # the group posed past its place, everything else as it is on the stop frame, same ground
            at, lv, dz = sheet.pose(p, t)
            past = {i: 1 + amp for i in group}
            ot, olv, _ = sheet.pose(p, t, over=past, ground=dz)
            a = _pc_positions(m, p, at, lv)
            b = _pc_positions(m, p, ot, olv)
            k = sheet.ring_scale(p, t, group, amp)          # never below the ground, on either swing
            kb = obj.shape_key_add(name=f"Ring{g:02d}", from_mix=False)
            kb.slider_min, kb.slider_max = -3.0, 3.0
            for vi in range(len(a)):                       # expression variants stay collapsed (bp_expr)
                kb.data[vi].co = basis[vi] + (b[vi] - a[vi]) * k
            stop = hold + t * frames
            kb.value = 0.0
            kb.keyframe_insert("value", frame=stop)
            for f in range(int(stop) + 1, end + 1):
                tau = (f - stop) / fps
                fade = _pc_smooth((end - f) / max(1.0, hold / 2))          # dead still on the last frame
                kb.value = math.exp(-damping * w0 * tau) * math.sin(wd * tau) * fade
                kb.keyframe_insert("value", frame=f)
            kb.value = 0.0
    for fc in getattr(act, "fcurves", []):
        for kp in fc.keyframe_points:
            kp.interpolation = "LINEAR"
    key.animation_data.action = None
    tr = key.animation_data.nla_tracks.new()
    tr.name = "Fold"
    tr.strips.new("Fold", 1, act)
    m["clips"]["Fold"] = act
    m["fold_plan"] = p
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, end
    return 1, end


print("bp_unfold ready")
