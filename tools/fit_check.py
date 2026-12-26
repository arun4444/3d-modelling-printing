"""Check that two pieces fit together AS PRINTED, by sliding one through the other.

  uv run python tools/fit_check.py FILE                                  # list the bodies and their boxes
  uv run python tools/fit_check.py FILE [FILE2] --fixed 0 --moving 1 --move dx,dy,dz [--turn x180] \\
      [--slide x-129] [--fit sliding] [--clearance 0.25]

--move : shift that brings the moving body from where it lies in the file to its assembled position (mm).
--turn : rotate the moving body first, about its own centre, e.g. x180 or z90 (repeatable).
--slide: insertion path, axis and signed distance: x-129 means it starts 129 mm toward -X and slides home.
--fit  : loose 0.4, sliding 0.25, snug 0.1, press 0 mm per side; --clearance overrides it.
With one file, both bodies come from it; with two, bodies are numbered on from the first file.

Heights are rounded to whole layers, as the slicer does. That alone can take 0.2 mm from a gap. Bridge sag, blobs, first-layer
squish and warping are NOT modelled; the per-side clearance is the allowance for them, so measure a test print and adjust it.
Exit 0 = fits, 1 = too tight or colliding, 2 = could not check.
"""
import argparse, json, sys, zipfile
from pathlib import Path
import numpy as np
from strength_check import bodies, die, read_3mf, read_stl

FITS = {'loose': 0.4, 'sliding': 0.25, 'snug': 0.1, 'press': 0.0}
STEP = 0.2      # mm between probe lines
REACH = 3.0     # mm, ignore surfaces further apart than this

def load(path):
    p = Path(path)
    if p.suffix.lower() == '.3mf': return read_3mf(p)
    if p.suffix.lower() in ('.step', '.stp'):
        import tempfile
        from build123d import export_stl, import_step
        q = Path(tempfile.mkdtemp()) / 'p.stl'; export_stl(import_step(str(p)), str(q), tolerance=0.01); p = q
    return read_stl(p)

def layers(path):
    raw = zipfile.ZipFile(path).read('Metadata/project_settings.config') if str(path).lower().endswith('.3mf') else Path(__file__).with_name('print_profile.json').read_bytes()
    c = json.loads(raw); return float(c['initial_layer_print_height']), float(c['layer_height'])

def as_printed(tri, first, h):
    """Move flat horizontal faces to the layer boundary where the slicer will really put them."""
    tri = tri.copy(); base = tri[..., 2].min(); z = tri[..., 2] - base
    flat = np.ptp(z, axis=1) < 1e-3; levels = np.unique(z[flat].round(3))
    edge = np.r_[0, first + h*np.arange(int(z.max()/h) + 3)]; mid = (edge[1:] + edge[:-1])/2
    for q in levels: tri[..., 2][abs(z - q) < 2e-3] = base + edge[np.searchsorted(mid, q)]
    return tri

def lines(tri, k, grid):
    """Where probe lines along axis k enter and leave the body: array [n0, n1, crossings], padded with inf."""
    i, j = [q for q in range(3) if q != k]; A, B = grid; hit = []
    for a, b, c in tri:
        det = (b[i]-a[i])*(c[j]-a[j]) - (c[i]-a[i])*(b[j]-a[j])
        if abs(det) < 1e-12: continue
        s = slice(*np.searchsorted(A, (min(a[i], b[i], c[i]), max(a[i], b[i], c[i])))); t = slice(*np.searchsorted(B, (min(a[j], b[j], c[j]), max(a[j], b[j], c[j]))))
        x, y = A[s][:, None]-a[i], B[t][None]-a[j]
        if not x.size or not y.size: continue
        u = (x*(c[j]-a[j]) - y*(c[i]-a[i]))/det; w = (y*(b[i]-a[i]) - x*(b[j]-a[j]))/det
        m, n = np.nonzero((u >= 0) & (w >= 0) & (u+w <= 1))
        if len(m): hit.append(np.c_[m+s.start, n+t.start, a[k] + u[m, n]*(b[k]-a[k]) + w[m, n]*(c[k]-a[k])])
    if not hit: return np.full((len(A), len(B), 2), np.inf)
    H = np.concatenate(hit); H = H[np.lexsort((H[:, 2], H[:, 1], H[:, 0]))]; col = (H[:, 0]*len(B) + H[:, 1]).astype(int)
    first = np.r_[True, col[1:] != col[:-1]]; pos = np.arange(len(col)) - np.maximum.accumulate(np.where(first, np.arange(len(col)), 0))
    out = np.full((len(A)*len(B), (pos.max()//2 + 1)*2), np.inf); out[col, pos] = H[:, 2]
    return out.reshape(len(A), len(B), -1)

def gaps(F, M):
    """Smallest gap below and above the moving body, and deepest overlap, over all probe lines."""
    lo = hi = np.inf; bad = 0.0; at = {}
    for p in range(0, F.shape[2], 2):
        for q in range(0, M.shape[2], 2):
            f0, f1, m0, m1 = F[..., p], F[..., p+1], M[..., q], M[..., q+1]; ok = np.isfinite(f1) & np.isfinite(m1)
            if not ok.any(): continue
            with np.errstate(invalid='ignore'):
                over = np.where(ok, np.minimum(f1-m0, m1-f0), -np.inf); up = np.where(ok & (over <= 1e-4), f0-m1, np.inf); dn = np.where(ok & (over <= 1e-4), m0-f1, np.inf)
            up[up < -1e-3] = np.inf; dn[dn < -1e-3] = np.inf
            for key, arr in (('up', up), ('dn', dn)):
                if arr.min() < (hi if key == 'up' else lo): at[key] = np.unravel_index(arr.argmin(), arr.shape)
            hi, lo = min(hi, up.min()), min(lo, dn.min())
            if over.max() > max(bad, 1e-3): bad = over.max(); at['bad'] = np.unravel_index(over.argmax(), over.shape)
    return lo, hi, bad, at

def probe(fixed, moving, slide):
    """Per axis: the tightest gaps along the insertion path."""
    ax, dist = slide; res = {}
    for k in range(3):
        if k == ax: continue
        i, j = [q for q in range(3) if q != k]; lo = moving.min((0, 1)); hi = moving.max((0, 1)); grid = []
        for q in (i, j):
            a, b = min(lo[q], lo[q] + (dist if q == ax else 0)) - .4, max(hi[q], hi[q] + (dist if q == ax else 0)) + .4
            grid.append(np.arange(a, b, STEP) + (0.0137, 0.0291)[len(grid)])   # uneven offsets: never run along a mesh edge
        F, M = lines(fixed, k, grid), lines(moving, k, grid); n = int(round(abs(dist)/STEP)) if ax in (i, j) else 0
        best = [np.inf, np.inf, 0.0, None]
        for s in sorted({int(q) for q in np.linspace(0, n, min(n, 60) + 1)}):
            mv = np.full_like(M, np.inf); axis = 0 if ax == i else 1; f, t = [slice(None)]*2, [slice(None)]*2
            if s:
                f[axis], t[axis] = (slice(None, -s), slice(s, None)) if dist > 0 else (slice(s, None), slice(None, -s))
            mv[tuple(t)] = M[tuple(f)]; g = gaps(F, mv)
            if g[2] > best[2]: c = g[3]['bad']; best[3] = (s*STEP, grid[0][c[0]], grid[1][c[1]])
            elif not best[2] and min(g[0], g[1]) < min(best[0], best[1]): c = g[3]['up' if g[1] < g[0] else 'dn']; best[3] = (s*STEP, grid[0][c[0]], grid[1][c[1]])
            best[:3] = min(best[0], g[0]), min(best[1], g[1]), max(best[2], g[2])
        res[k] = (*best, i, j)
    return res

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('files', nargs='+'); ap.add_argument('--fixed', type=int); ap.add_argument('--moving', type=int); ap.add_argument('--move', default='0,0,0')
    ap.add_argument('--turn', action='append', default=[]); ap.add_argument('--slide'); ap.add_argument('--fit', choices=FITS, default='sliding'); ap.add_argument('--clearance', type=float)
    argv = []
    for q in sys.argv[1:]:
        if argv and argv[-1] == '--move': argv[-1] += '=' + q
        else: argv.append(q)
    o = ap.parse_args(argv); parts = []
    for f in o.files:
        if not Path(f).exists(): die(f'{f} not found')
        v, t = load(f); parts += [(v[b], f) for b in bodies(v, t)]
    for n, (tri, f) in enumerate(parts): print(f'body {n}: {Path(f).name} box', tri.min((0, 1)).round(2).tolist(), tri.max((0, 1)).round(2).tolist())
    if o.fixed is None or o.moving is None: print('Give --fixed and --moving to test a fit.'); return None
    if max(o.fixed, o.moving) >= len(parts): die('no such body')
    slide = ('xyz'.index(o.slide[0]), float(o.slide[1:])) if o.slide else (3, 0.0)
    need = o.clearance if o.clearance is not None else FITS[o.fit]; move = np.array([float(q) for q in o.move.split(',')]); out = {}
    for name in ('drawn', 'printed'):
        two = []
        for n in (o.fixed, o.moving):
            tri, f = parts[n]; two.append(as_printed(tri, *layers(f)) if name == 'printed' else tri.copy())
        mv = two[1]; c = (mv.min((0, 1)) + mv.max((0, 1)))/2
        for q in o.turn:
            a = np.radians(float(q[1:])); k = 'xyz'.index(q[0]); i, j = (k+1) % 3, (k+2) % 3; p = mv - c; r = p.copy()
            r[..., i], r[..., j] = p[..., i]*np.cos(a) - p[..., j]*np.sin(a), p[..., i]*np.sin(a) + p[..., j]*np.cos(a); mv = r + c
        out[name] = probe(two[0], mv + move, slide)
    fail = False; seen = False
    for k, (lo, hi, bad, at, i, j) in out['printed'].items():
        d = out['drawn'][k]; ax = 'XYZ'[k]; where = f'(insertion {at[0]:.0f} mm from home, near {"XYZ"[i]} {at[1]:.1f} {"XYZ"[j]} {at[2]:.1f})' if at else ''
        two_sided = lo < REACH and hi < REACH
        if bad: seen = fail = True; print(f'{ax}: COLLIDES by {bad:.2f} mm as printed {where}'); continue
        if not two_sided: print(f'{ax}: not enclosed on both sides, nothing to judge'); continue
        seen = True; tight = lo + hi < 2*need - 1e-3; fail |= tight
        print(f'{ax}: total gap {d[0]+d[1]:.2f} mm as drawn, {lo+hi:.2f} mm as printed; a {o.fit if o.clearance is None else "custom"} fit needs {2*need:.2f} -> {"TOO TIGHT" if tight else "ok"} {where if tight else ""}')
    if not seen: die('the bodies never face each other; check --move and --slide')
    size = max(np.ptp(parts[o.moving][0], axis=(0, 1)))
    if size > 80 and o.slide: print(f'NOTE: the moving piece is {size:.0f} mm long; slight warping adds up, so consider --fit loose.')
    print('RESULT:', 'does not fit as required' if fail else 'fits'); return int(fail)

if __name__ == '__main__':
    code = main()
    if code is None: sys.exit(2)
    from gate import record
    for f in {q for q in sys.argv[1:] if Path(q).suffix.lower() in ('.3mf', '.step', '.stp', '.stl') and Path(q).exists()}: record(f, 'fit', code, ' '.join(sys.argv[1:]))
    sys.exit(code)
