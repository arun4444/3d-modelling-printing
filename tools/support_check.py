"""Recommend supports: where they are needed, which kind, and how easy they are to remove.

  uv run python tools/support_check.py FILE        # .step, .stl or .3mf, in print orientation

Every downward face flatter than 45 degrees is judged by how it is held: a bridge between two sides, or an overhang held on one side.
Rules of thumb for a 0.4 mm nozzle, not a simulation. Exit 0 = print without supports, 1 = supports recommended, 2 = could not check.
"""
import sys
from pathlib import Path
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from fit_check import lines, load

CELL = 0.4        # mm
BRIDGE_OK, BRIDGE_MAX, LEDGE_OK = 10.0, 25.0, 1.5     # mm

def runs(R, S, axis):
    """For each overhanging cell: length of its run along the axis, and whether both ends / one end rest on something."""
    A, B = (R, S) if axis == 0 else (R.T, S.T); L = np.full(A.shape, np.inf); ends = np.zeros(A.shape, int)
    for j in range(A.shape[1]):
        e = np.flatnonzero(np.diff(np.r_[0, A[:, j].astype(int), 0]))
        for a, b in zip(e[::2], e[1::2]):
            n = int(B[max(a-2, 0):a, j].any()) + int(B[b:b+2, j].any()); L[a:b, j] = (b-a)*CELL; ends[a:b, j] = n
    return (L, ends) if axis == 0 else (L.T, ends.T)

def study(tri):
    lo, hi = tri.min((0, 1)), tri.max((0, 1)); gx, gy = (np.arange(lo[k]-1, hi[k]+1, CELL) + (.0137, .0291)[k] for k in (0, 1))
    C = lines(tri, 2, (gx, gy)); n = np.cross(tri[:, 1]-tri[:, 0], tri[:, 2]-tri[:, 0]); n /= np.maximum(np.linalg.norm(n, axis=1), 1e-12)[:, None]
    flat = lines(tri[abs(n[:, 2]) > .985], 2, (gx, gy)); steep = lines(tri[abs(n[:, 2]) > .72], 2, (gx, gy)); found = []
    solid = lambda z: ((C[..., 0::2] < z) & (C[..., 1::2] > z)).any(2)
    under = C[..., 0::2]; near = lambda D, z: (abs(D - z[..., None]) < .01).any(2)
    # candidate cells: every underside met on the way up; neighbours within 0.5 mm of height form one region
    Z = under; ok = np.isfinite(Z) & (Z > lo[2] + .3)
    for q in range(Z.shape[2]): ok[..., q] &= near(steep, np.where(ok[..., q], Z[..., q], 1e9))
    under_top = np.concatenate([np.full(Z.shape[:2] + (1,), lo[2]), C[..., 1:-1:2]], 2)      # what lies below each underside
    ids = np.full(Z.shape, -1); ids[ok] = np.arange(ok.sum()); pairs = []
    for di, dj in ((1, 0), (0, 1), (1, 1), (1, -1)):
        s1 = np.s_[:Z.shape[0]-di, max(-dj, 0):Z.shape[1]-max(dj, 0)]; s2 = np.s_[di:, max(dj, 0):Z.shape[1]+min(dj, 0)]
        for a in range(Z.shape[2]):
            for b in range(Z.shape[2]):
                with np.errstate(invalid='ignore'): m = ok[s1][..., a] & ok[s2][..., b] & (abs(Z[s1][..., a] - Z[s2][..., b]) < .5)
                pairs.append(np.c_[ids[s1][..., a][m], ids[s2][..., b][m]])
    if not ok.any(): return found
    pairs = np.concatenate(pairs); n_ok = int(ok.sum()); k, lab = connected_components(coo_matrix((np.ones(len(pairs)), pairs.T), (n_ok, n_ok)), False)
    cells = np.argwhere(ok); zs, bl = Z[ok], under_top[ok]
    for r in range(k):
        pick = lab == r; R = np.zeros(Z.shape[:2], bool); z = np.full(R.shape, np.nan); below = z.copy()
        ci, cj = cells[pick][:, 0], cells[pick][:, 1]; R[ci, cj] = True; z[ci, cj] = zs[pick]; below[ci, cj] = bl[pick]; area = R.sum()*CELL**2
        if area < 2: continue
        z0 = np.median(z[R]); S = solid(z0 - .3) & ~R; Lx, ex = runs(R, S, 0); Ly, ey = runs(R, S, 1)
        bx, by = np.where(ex == 2, Lx, np.inf), np.where(ey == 2, Ly, np.inf); br = np.minimum(bx, by)
        led = np.minimum(np.where(ex >= 1, Lx, np.inf), np.where(ey >= 1, Ly, np.inf)); held = np.isfinite(br[R]).mean()
        i, j = np.nonzero(R); gap = z0 - np.median(below[R]); on_part = np.median(below[R]) > lo[2] + .3
        sloped = near(flat, np.where(R, z, 1e9))[R].mean() < .5
        # open sides decide how easily supports come out: look for solid just outside the area, halfway down
        mid = solid(z0 - gap/2); a, b, c, d = i.min(), i.max(), j.min(), j.max(); m = lambda q: mid[q].mean() < .5 if mid[q].size else True
        open_sides = sum((m(np.s_[max(a-3, 0):a, c:d+1]), m(np.s_[b+1:b+4, c:d+1]), m(np.s_[a:b+1, max(c-3, 0):c]), m(np.s_[a:b+1, d+1:d+4])))
        found.append(dict(z=z0, box=(gx[a], gy[c], gx[b], gy[d]), area=area, held=held, bridge=np.median(br[R][np.isfinite(br[R])]) if held else np.inf,
                          across='X' if np.median(np.minimum(bx, 1e3)[R]) <= np.median(np.minimum(by, 1e3)[R]) else 'Y',
                          ledge=np.median(np.minimum(led, 1e3)[R]), gap=gap, on_part=on_part, sloped=sloped, open=open_sides))
    return found

def advise(f):
    if f['held'] > .6 and f['bridge'] <= BRIDGE_OK: return 'none', f'{f["bridge"]:.1f} mm bridge along {f["across"]}; no support. Bridge lines must run along {f["across"]} (External bridge infill direction {180 if f["across"] == "X" else 90})'
    if f['held'] > .6 and f['bridge'] <= BRIDGE_MAX: return 'maybe', f'{f["bridge"]:.1f} mm bridge along {f["across"]}; will sag a little. Support it only if the underside matters'
    if f['sloped'] and f['ledge'] <= 5: return 'none', 'short slope; no support, but expect a slightly rough underside'
    if f['ledge'] <= LEDGE_OK: return 'none', f'{f["ledge"]:.1f} mm ledge; no support'
    kind = 'normal (snug)' if not f['sloped'] and f['area'] > 150 else 'tree (slim)'
    return 'support', f'needs {kind} support' + (', standing on the part itself, which marks that surface' if f['on_part'] else ', standing on the bed')

def main():
    if len(sys.argv) != 2 or not Path(sys.argv[1]).exists(): print(__doc__); return None
    v, t = load(sys.argv[1]); need = maybe = 0; on_part = False; groups = {}
    for f in study(v[t]):
        verdict, why = advise(f); groups.setdefault((round(f['z'], 1), verdict, why), []).append(f)
    for (z, verdict, why), F in sorted(groups.items()):
        access = min(f['open'] for f in F); boxes = '; '.join('X %.0f..%.0f Y %.0f..%.0f' % (f['box'][0], f['box'][2], f['box'][1], f['box'][3]) for f in F[:3]) + (f' and {len(F)-3} more' if len(F) > 3 else '')
        print(f'{verdict.upper():8}Z {z}, {len(F)} place(s), {sum(f["area"] for f in F):.0f} mm2: {why}. [{boxes}]')
        if verdict != 'none': print(f'         removal: {"easy, open on "+str(access)+" sides" if access >= 3 else "moderate, pull it out through the open ends" if access == 2 else "hard, one opening only" if access else "TRAPPED, cannot be removed: change the design or orientation"}, {min(f["gap"] for f in F):.1f} mm tall')
        need += verdict == 'support'; maybe += verdict == 'maybe'; on_part |= verdict == 'support' and any(f['on_part'] for f in F)
    if need or maybe:
        print('\nBefore adding supports, try: turning the part, a 45 degree chamfer instead of a flat underside, or splitting it.')
        print('Easy-to-remove Orca settings: enable_support 1, support_threshold_angle 30, support_on_build_plate_only ' + ('0' if on_part else '1') +
              ', support_top_z_distance 0.2, support_interface_top_layers 2, support_interface_spacing 0.2, support_object_xy_distance 0.35')
        print('Type: support_type "tree(auto)" with style "tree_slim" for small or scattered spots; "normal(auto)" with style "snug" for wide flat undersides.')
        print('Use manual types (tree(manual) / normal(manual)) and paint supports only on the places listed, if there are few.')
        print('Cleanest underside: PETG as the interface filament under a PLA part (or PLA under PETG) in another slot, with support_top_z_distance 0. Only if both are loaded.')
    print('RESULT:', 'supports recommended' if need else 'no supports needed' + (' (optional spots listed above)' if maybe else '')); return int(need > 0)

if __name__ == '__main__':
    code = main()
    if code is None: sys.exit(2)
    from gate import record
    record(sys.argv[1], 'supports', code); sys.exit(code)
