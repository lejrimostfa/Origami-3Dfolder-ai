"""Papercraft fold animation, Blender side: the sheet lies flat, folds up, the leaves grow. Runs INSIDE Blender.

    exec(open("scripts/bp_fold.py").read()); _PC_HERE = "scripts"; exec(open("scripts/bp_unfold.py").read())
    m = fold(layout, texture, keep_seams=True)            # seams stay open: a cut edge must part when unfolding
    add_leaves(m, spec, leaves, sheet)                    # trees only
    fold_anim(m)                                          # shape keys + action "Fold" on an NLA track
    export_glb(m, path, clips=["Fold"])                   # glTF morph targets, one clip

Poses come from unfold.py (pure Python). Each part folds in its own time window, parts in spec order, so a table
top folds before its legs. A placed part also turns and lifts from lying on the ground to its place. Leaves grow
from their stem at the end. The basis stays the folded mesh, so a viewer without the clip shows the object.
"""
import math
import sys

# unfold.py sits next to this file. exec() gives no __file__ of its own, so the caller sets _PC_HERE (run_fold does)
sys.path.insert(0, os.path.abspath(globals().get("_PC_HERE") or os.path.dirname(os.path.abspath(__file__))))
import unfold                                             # noqa: E402

from mathutils import Quaternion                          # noqa: E402


def _pc_smooth(x):
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def _pc_part_matrix(part, k, i):
    """Part matrix at progress k: from lying on the ground to its place. The sheet floats 3 mm per part above
    z=0, so it never flickers against a ground plane or another flat sheet. k above 1 goes past its place."""
    full = _pc_matrix(part)
    loc, rot, scl = full.decompose()
    start = Vector((loc.x, loc.y, 0.003 * (i + 1)))
    axis, ang = rot.to_axis_angle()
    return Matrix.LocRotScale(start + (loc - start) * k, Quaternion(axis, ang * k), scl)


def _pc_fill(kb, m, poses, only=None):
    """Writes the net vertices of shape key kb from poses {part: (matrix, face poses)}. only: a set of parts,
    the other vertices keep the folded position kb was created with."""
    for vi, sv in enumerate(m["sources"]):                 # per net vertex: (part, face, corner), from fold()
        pi = sv[1] if sv[0] == "w" else sv[0]
        if only is not None and pi not in only:
            continue
        mx, pose = poses[pi]
        if sv[0] == "w":                                   # a hole rim point: affine mix of 3 corners, then inward
            _, _, fi, w, depth = sv
            p = mx @ sum((Vector(pose[fi][k]) * w[k] for k in range(3)), Vector())
        else:
            fi = sv[1]
            p = mx @ Vector(pose[fi][sv[2]])
            depth = sv[3] if len(sv) == 4 else 0.0         # a back vertex of a thick face
        if depth:                                          # inward of its posed face, in metres after scale
            p -= (mx.to_3x3() @ Vector(unfold._normal(pose[fi]))).normalized() * depth
        kb.data[vi].co = p


def fold_anim(m, frames=72, hold=12, steps=16, nets_end=0.8, window=0.5, leaves_from=0.65,
              ring=1.0, ring_hz=3.0, damping=0.2, lag=0.3, ring_keys=6):
    """Adds steps-1 shape keys (flat ... almost folded) and the action m["clips"]["Fold"]. Returns the frame range.

    Elastic paper, on by default (ring=0 gives the old smooth fold, no extra key):
    - A part speeds up and stops dead at its place (k = x^2). Its speed at the stop starts a damped oscillation
      about the folded pose: amplitude speed / omega, frequency ring_hz, damping ratio `damping`. `ring` scales it.
    - A carried face trails the face that drives it: depth d of the hinge tree follows x^(1 + lag * d). It
      catches up at the stop, so it arrives faster and rings wider (the tip of the sheet whips).
    - The oscillation is one more shape key per group of parts that stop together (Ring00, ...), the group posed
      a little past folded. Its weight carries the damped sine, negative on the way back. At most ring_keys
      groups: with more parts, neighbours in spec order share a start time."""
    obj, lay = m["root"], m["layout"]
    me = obj.data
    parts = lay["parts"]
    n = len(parts)
    window = window if n > 1 else 1.0                      # one part takes the whole fold span
    span = window * nets_end                               # fold time of one part, in clip fractions
    ngroup = n if (not ring or n <= ring_keys) else ring_keys
    group = [i * ngroup // n for i in range(n)]
    start = [(nets_end - span) * (g / max(1, ngroup - 1)) for g in group]
    base = m.get("leaf_base", [])                          # per leaf vertex: its card stem, from add_leaves
    zs = [b[2] for b in base] or [0.0]
    z0, z1 = min(zs), max(zs) + 1e-6
    cards = [(Vector(b), leaves_from + 0.2 * (b[2] - z0) / (z1 - z0)) for b in base]    # low leaves first
    nsrc = len(m["sources"])
    if obj.data.shape_keys is None:
        obj.shape_key_add(name="Folded")

    def ease(x, d=0):                                      # fold amount of hinge depth d at part progress x
        x = min(1.0, max(0.0, x))
        return x ** (2 * (1 + lag * d)) if ring else _pc_smooth(x)

    keys = []
    for s in range(steps - 1):
        t = s / (steps - 1)
        poses = {}
        for i, part in enumerate(parts):
            x = (t - start[i]) / span
            poses[i] = (_pc_part_matrix(part, ease(x), i),
                        unfold.net_pose(lay, lay["nets"][part["net"]], lambda d, x=x: ease(x, d)))
        kb = obj.shape_key_add(name=f"Fold{s:02d}", from_mix=False)
        _pc_fill(kb, m, poses)
        for j, (base, g0) in enumerate(cards):
            vi = nsrc + j
            g = _pc_smooth((t - g0) / 0.15)
            kb.data[vi].co = base + (me.vertices[vi].co - base) * g
        keys.append(kb)
    # key s is 1 on its own frame and 0 on its neighbours: linear blends between neighbouring rigid poses
    fr = [hold + s * frames / (steps - 1) for s in range(steps)]
    end = int(fr[-1] + hold)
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
        fps = bpy.context.scene.render.fps / bpy.context.scene.render.fps_base
        sec = span * frames / fps                          # seconds one part takes to fold
        w0 = 2 * math.pi * ring_hz
        wd = w0 * math.sqrt(max(1e-6, 1 - damping * damping))
        amp = ring * (2 / sec) / wd                        # stop speed (slope 2 of x^2) over omega
        over = max(amp, 1e-3)                              # how far past folded the Ring key is posed
        for g in range(ngroup):
            mine = {i for i in range(n) if group[i] == g}
            i0 = min(mine)
            poses = {i: (_pc_part_matrix(parts[i], 1 + over, i),
                         unfold.net_pose(lay, lay["nets"][parts[i]["net"]], lambda d: 1 + over * (1 + lag * d)))
                     for i in mine}
            kb = obj.shape_key_add(name=f"Ring{g:02d}", from_mix=False)
            kb.slider_min, kb.slider_max = -3.0, 3.0
            _pc_fill(kb, m, poses, only=mine)
            stop = hold + (start[i0] + span) * frames      # the frame the group stops on
            first = max(s for s in range(steps) if fr[s] < stop - 1e-6)
            kb.value = 0.0
            kb.keyframe_insert("value", frame=fr[first])
            for f in range(int(fr[first]) + 1, end + 1):
                # the Fold keys blend straight from the last sample before the stop to the first after it. The
                # Ring weight is the wanted fold amount minus that blend, so the stop stays sharp between samples
                s = min(steps - 2, max(0, int((f - hold) * (steps - 1) / frames)))
                a, b = (ease((s2 / (steps - 1) - start[i0]) / span) for s2 in (s, s + 1))
                blend = a + (b - a) * min(1.0, max(0.0, (f - fr[s]) / (fr[s + 1] - fr[s])))
                if f < stop:
                    want = ease(((f - hold) / frames - start[i0]) / span)
                else:
                    tau = (f - stop) / fps
                    fade = _pc_smooth((end - f) / max(1.0, hold / 2))      # dead still on the last frame
                    want = 1 + amp * math.exp(-damping * w0 * tau) * math.sin(wd * tau) * fade
                kb.value = (want - blend) / over
                kb.keyframe_insert("value", frame=f)
            kb.value = 0.0
    for fc in getattr(act, "fcurves", []):
        for p in fc.keyframe_points:
            p.interpolation = "LINEAR"
    key.animation_data.action = None
    tr = key.animation_data.nla_tracks.new()
    tr.name = "Fold"
    tr.strips.new("Fold", 1, act)
    m["clips"]["Fold"] = act
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, end
    return 1, end


print("bp_unfold ready")
