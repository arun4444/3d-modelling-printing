"""Estimate whether a printed part survives a load (linear FEA, CalculiX and gmsh from the FreeCAD Flatpak).

  uv run python tools/strength_check.py out/part.step|.stl|.3mf            # print size and bodies only
  uv run python tools/strength_check.py out/part.step --force 0,0,100 \\
      --load x0,y0,z0,x1,y1,z1 [--fix bottom|x0,y0,z0,x1,y1,z1] [--material PLA] [--min-safety 2]

--load / --fix: a box, in the file's coordinates (mm); surface faces entirely inside it are loaded / held.
--force: total newtons (10 N is about 1 kg). The part must be in PRINT orientation (layers stacked along Z).
Solves two mesh sizes. Exit 0 = PASS, 1 = FAIL, 2 = could not judge (peak depends on mesh size, or an error).
Assumes solid plastic, typical (not measured) strengths, static load; no creep, fatigue, impact, heat or buckling.
"""
import argparse, subprocess, sys, tempfile
from pathlib import Path
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

# MPa, typical values: stiffness along / across layers, strength along layers, layer tension, layer shear
MATERIALS = {'PLA': (3000, 2300, 45, 25, 20), 'PETG': (2000, 1600, 40, 22, 18), 'ABS': (2000, 1600, 32, 16, 14)}
TETS = 25000        # target size of the fine mesh (STEP)
BLOCKS = 30000      # same for STL/3MF
FACES = ((0, 1, 2, 4, 5, 6), (0, 1, 3, 4, 8, 7), (1, 2, 3, 5, 9, 8), (0, 2, 3, 6, 9, 7))

def die(msg): print('ERROR:', msg); sys.exit(2)   # no receipt: an error never counts as a check

def read_stl(path):
    raw = Path(path).read_bytes(); n = int.from_bytes(raw[80:84], 'little')
    if len(raw) == 84 + 50*n:
        a = np.frombuffer(raw, np.dtype([('n', '<f4', 3), ('v', '<f4', (3, 3)), ('a', '<u2')]), n, 84)['v'].astype(float)
    else:
        a = np.array([l.split()[1:4] for l in raw.decode(errors='replace').splitlines() if l.strip().startswith('vertex')], float).reshape(-1, 3, 3)
    v, i = np.unique(a.reshape(-1, 3).round(5), axis=0, return_inverse=True); t = i.reshape(-1, 3)
    return v, t[(t[:, 0] != t[:, 1]) & (t[:, 1] != t[:, 2]) & (t[:, 0] != t[:, 2])]

def read_3mf(path):
    """Mesh of everything on the plate, placed and rotated as in the project."""
    import zipfile, xml.etree.ElementTree as ET
    z = zipfile.ZipFile(path); docs = {}
    tag = lambda e: e.tag.split('}')[-1]
    def attr(e, k): return next((q for n, q in e.attrib.items() if n.split('}')[-1] == k), None)
    def doc(f):
        if f not in docs: docs[f] = ET.fromstring(z.read(f.lstrip('/')))
        return docs[f]
    def place(v, m):
        if not m: return v
        m = np.array(m.split(), float).reshape(4, 3); return v @ m[:3] + m[3]
    def obj(f, i):
        o = next(e for e in doc(f).iter() if tag(e) == 'object' and e.get('id') == i); V, T, n = [], [], 0
        for e in o.iter():
            if tag(e) == 'mesh':
                v = np.array([[float(q.get(k)) for k in 'xyz'] for q in e.iter() if tag(q) == 'vertex'])
                t = np.array([[int(q.get(k)) for k in ('v1', 'v2', 'v3')] for q in e.iter() if tag(q) == 'triangle'])
            elif tag(e) == 'component': v, t = obj(attr(e, 'path') or f, e.get('objectid')); v = place(v, e.get('transform'))
            else: continue
            V.append(v); T.append(t + n); n += len(v)
        return np.concatenate(V), np.concatenate(T)
    V, T, n = [], [], 0; main = '3D/3dmodel.model'
    for e in doc(main).iter():
        if tag(e) == 'item' and e.get('printable') != '0':
            v, t = obj(attr(e, 'path') or main, e.get('objectid')); v = place(v, e.get('transform')); V.append(v); T.append(t + n); n += len(v)
    v, i = np.unique(np.concatenate(V).round(4), axis=0, return_inverse=True); t = i.reshape(-1)[np.concatenate(T)]
    return v, t[(t[:, 0] != t[:, 1]) & (t[:, 1] != t[:, 2]) & (t[:, 0] != t[:, 2])]

def grid_mesh(v, t, h, box):
    """Fill a triangle mesh with blocks: size h around the load, growing to 4h away from it. Copes with messy STLs."""
    lo, hi = v[t].min((0, 1)), v[t].max((0, 1)); lines = []
    for k in range(3):
        cuts = np.unique(np.clip([lo[k], hi[k], box[0][k], box[1][k]], lo[k], hi[k]).round(4)); g = [cuts[0]]
        for a, b in zip(cuts, cuts[1:]):
            q = [a]
            while q[-1] < b: q.append(q[-1] + min(4*h, h + 0.3*max(box[0][k]-3-q[-1], q[-1]-box[1][k]-3, 0)))
            q = np.array(q); g += list(a + (q[1:]-a)*(b-a)/(q[-1]-a))
        lines.append(np.array(g))
    X, Y, Z = lines; cx, cy, cz = ((g[1:]+g[:-1])/2 for g in lines); cx, cy = cx + 1.37e-5, cy + 2.11e-5
    solid = np.zeros((len(cx), len(cy), len(cz)), bool)
    for a, b, c in v[t]:                      # count surface crossings below each block centre
        det = (b[0]-a[0])*(c[1]-a[1]) - (c[0]-a[0])*(b[1]-a[1])
        if abs(det) < 1e-12: continue
        i = np.arange(*np.searchsorted(cx, (min(a[0], b[0], c[0]), max(a[0], b[0], c[0]))))
        j = np.arange(*np.searchsorted(cy, (min(a[1], b[1], c[1]), max(a[1], b[1], c[1]))))
        if not len(i) or not len(j): continue
        x, y = cx[i][:, None]-a[0], cy[j][None]-a[1]
        s = (x*(c[1]-a[1]) - y*(c[0]-a[0]))/det; u = (y*(b[0]-a[0]) - x*(b[1]-a[1]))/det
        m, n = np.nonzero((s >= 0) & (u >= 0) & (s+u <= 1))
        if len(m): solid[i[m], j[n]] ^= cz > (a[2] + s[m, n]*(b[2]-a[2]) + u[m, n]*(c[2]-a[2]))[:, None]
    from scipy.ndimage import label
    lab, n = label(solid); solid = lab == 1 + np.bincount(lab.ravel())[1:].argmax()
    I = np.argwhere(solid); ny, nz = len(Y), len(Z)
    c = np.array([(0,0,0), (1,0,0), (1,1,0), (0,1,0), (0,0,1), (1,0,1), (1,1,1), (0,1,1)])
    N = ((I[:, None] + c) @ np.array([ny*nz, nz, 1])); used, E = np.unique(N, return_inverse=True); E = E.reshape(N.shape)
    P = np.c_[X[used//(ny*nz)], Y[used//nz % ny], Z[used % nz]]
    F = np.concatenate([E[:, f] for f in ((0,1,2,3), (4,5,6,7), (0,1,5,4), (1,2,6,5), (2,3,7,6), (3,0,4,7))])
    _, idx, cnt = np.unique(np.sort(F, 1), axis=0, return_index=True, return_counts=True)
    return P, E, F[idx[cnt == 1]]

def bodies(v, t):
    g = coo_matrix((np.ones(2*len(t)), (np.r_[t[:, 0], t[:, 1]], np.r_[t[:, 1], t[:, 2]])), (len(v), len(v)))
    lab = connected_components(g, False)[1][t[:, 0]]
    parts = [t[lab == k] for k in np.unique(lab)]
    return sorted(parts, key=lambda q: -abs(np.einsum('ij,ij->i', v[q[:, 0]], np.cross(v[q[:, 1]], v[q[:, 2]])).sum()))

def write_stl(path, v, t):
    d = np.zeros(len(t), np.dtype([('n', '<f4', 3), ('v', '<f4', (3, 3)), ('a', '<u2')])); d['v'] = v[t]
    path.write_bytes(bytes(80) + len(t).to_bytes(4, 'little') + d.tobytes())

def sandbox(work, cmd, timeout=240):
    return subprocess.run(['flatpak', 'run', f'--filesystem={work}', '--command=sh', 'org.freecad.FreeCAD', '-c',
                           f'cd "{work}"; {cmd}'], capture_output=True, text=True, timeout=timeout)

def read_mesh(path):
    N, E, mode = {}, [], None
    for L in open(path):
        if L[0] == '*':
            u = L.upper(); mode = 'N' if u.startswith('*NODE') else 'E' if 'C3D10' in u else None; continue
        if mode:
            w = [q for q in L.replace(' ', '').strip().split(',') if q]
            if mode == 'N': N[int(w[0])] = [float(q) for q in w[1:4]]
            else: E.append([int(q) for q in w[1:]])
    if not E: die('meshing produced no solid elements; is the model a closed solid?')
    E = np.array(E); used = np.unique(E); return np.array([N[i] for i in used]), np.searchsorted(used, E)

def outer_faces(P, E):
    F = np.concatenate([E[:, f] for f in FACES]); key = np.sort(F[:, :3], axis=1)
    _, idx, cnt = np.unique(key, axis=0, return_index=True, return_counts=True); return F[idx[cnt == 1]]

def pick(P, F, box):
    lo, hi = np.minimum(box[:3], box[3:]) - 1e-3, np.maximum(box[:3], box[3:]) + 1e-3
    C = P[F if F.shape[1] == 4 else F[:, :3]]; return F[((C >= lo) & (C <= hi)).all((1, 2))]

def write_job(path, P, E, fixed, load, force, mat):
    a = np.linalg.norm(np.cross(P[load[:, 1]]-P[load[:, 0]], P[load[:, 2]]-P[load[:, 0]]), axis=1)/2
    quad = load.shape[1] == 4; w = np.zeros(len(P))
    if quad: a = 2*a; np.add.at(w, load.ravel(), np.repeat(a/4, 4))
    else: np.add.at(w, load[:, 3:].ravel(), np.repeat(a/3, 3))
    w /= a.sum()
    ex, ez = mat[:2]; g, gz = ex/2.7, ez/2.7
    with open(path, 'w') as f:
        f.write('*NODE,NSET=NALL\n' + ''.join(f'{i+1},{p[0]:.6f},{p[1]:.6f},{p[2]:.6f}\n' for i, p in enumerate(P)))
        f.write(f'*ELEMENT,TYPE={"C3D8I" if quad else "C3D10"},ELSET=EALL\n' + ''.join(f'{i+1},' + ','.join(map(str, e+1)) + '\n' for i, e in enumerate(E)))
        f.write('*NSET,NSET=NFIX\n' + ''.join(f'{i+1}\n' for i in np.unique(fixed)))
        f.write(f'*MATERIAL,NAME=M\n*ELASTIC,TYPE=ENGINEERING CONSTANTS\n{ex},{ex},{ez},0.35,0.35,0.35,{g:.1f},{gz:.1f}\n{gz:.1f},\n'
                '*SOLID SECTION,ELSET=EALL,MATERIAL=M\n*STEP\n*STATIC\n*BOUNDARY\nNFIX,1,3\n*CLOAD\n')
        for i in np.flatnonzero(w):
            for k in range(3):
                if force[k]: f.write(f'{i+1},{k+1},{w[i]*force[k]:.8g}\n')
        f.write('*NODE PRINT,NSET=NFIX,TOTALS=ONLY\nRF\n*NODE FILE\nU\n*EL FILE\nS\n*END STEP\n')
    return a.sum()

def read_result(work, name, n, force):
    out = {'DISP': np.zeros((n, 3)), 'STRESS': np.zeros((n, 6))}; mode = None; seen = 0
    for L in open(work/f'{name}.frd'):
        if L.startswith(' -4'): mode = L.split()[1]
        elif L.startswith(' -3'): mode = None
        elif L.startswith(' -1') and mode in out:
            k = out[mode].shape[1]; out[mode][int(L[3:13])-1] = [float(L[13+12*i:25+12*i]) for i in range(k)]; seen += 1
    if seen < 2*n: die(f'the solver gave no complete result; see {work}/{name}.log')
    r = np.array([float(q) for q in (work/f'{name}.dat').read_text().split()[-3:]])
    if np.linalg.norm(r + force) > 0.01*np.linalg.norm(force): die(f'supports do not balance the load ({r} vs {force})')
    return out['DISP'], out['STRESS']

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('part'); ap.add_argument('--load'); ap.add_argument('--force'); ap.add_argument('--fix', default='bottom')
    ap.add_argument('--material', default='PLA', choices=MATERIALS); ap.add_argument('--min-safety', type=float, default=2)
    ap.add_argument('--body', type=int, help='body number for a multi-body STL')
    # allow values that start with a minus sign, such as --force -5,0,0
    argv = []
    for q in sys.argv[1:]:
        if argv and argv[-1] in ('--load', '--force', '--fix'): argv[-1] += '=' + q
        else: argv.append(q)
    o = ap.parse_args(argv); src = Path(o.part); stl = src.suffix.lower() in ('.stl', '.3mf')
    if not src.exists(): die(f'{src} not found')
    work = Path(tempfile.mkdtemp(prefix='strength_')); mat = MATERIALS[o.material]
    if stl:
        v, t = (read_3mf if src.suffix.lower() == '.3mf' else read_stl)(src); B = bodies(v, t)
        for k, q in enumerate(B): print(f'body {k}: box', v[q].min((0, 1)).round(2).tolist(), v[q].max((0, 1)).round(2).tolist())
        if len(B) > 1 and o.body is None and o.load: die('several bodies: choose one with --body')
        geo = ''
    else:
        (work/'p.step').write_bytes(src.read_bytes()); geo = 'SetFactory("OpenCASCADE"); Merge "p.step";\n'
    geo += 'Physical Volume("S") = Volume{:}; Mesh.ElementOrder=2; Mesh.SecondOrderLinear=1; Mesh.MeshSizeExtendFromBoundary=0; Mesh.MeshSizeFromPoints=0;\n'
    vec = lambda s, n, what: np.array([float(q) for q in s.split(',')]) if s.count(',') == n-1 else die(f'{what} needs {n} numbers')

    def mesh(jobs):
        for name, lc in jobs:
            extra = ''
            if o.load:
                b = vec(o.load, 6, '--load'); lo, hi = np.minimum(b[:3], b[3:])-3, np.maximum(b[:3], b[3:])+3
                extra += (f'Field[1]=Box; Field[1].VIn={lc/2:.4g}; Field[1].VOut={lc:.4g}; Field[1].Thickness={4*lc:.4g};' +
                         ''.join(f'Field[1].{a}Min={l:.5g}; Field[1].{a}Max={h:.5g};' for a, l, h in zip('XYZ', lo, hi)) + 'Background Field=1;\n')
            (work/f'{name}.geo').write_text(geo + extra)
        r = sandbox(work, ' '.join(f'timeout 60 gmsh -3 -clmax {lc:.4g} -format inp -o {n}.inp {n}.geo >{n}.log 2>&1 &' for n, lc in jobs) + ' wait')
        for n, _ in jobs:
            if not (work/f'{n}.inp').exists(): die(f'meshing failed; see {work}/{n}.log {r.stderr[-300:]}')
        return [(P, E, outer_faces(P, E)) for P, E in (read_mesh(work/f'{n}.inp') for n, _ in jobs)]

    if stl: ext = v[B[o.body or 0]].reshape(-1, 3); size = np.ptp(ext, axis=0)
    else:
        keep, o.load = o.load, None; P = mesh([('probe0', 1e3)])[0][0]; o.load = keep
        size = np.ptp(P, axis=0); print('box', P.min(0).round(2).tolist(), P.max(0).round(2).tolist())
    if not o.load or not o.force: print('No --load/--force given: nothing simulated.'); return 2
    force = vec(o.force, 3, '--force'); probe = float(np.prod(size)**(1/3)/8)
    names = ['coarse', 'fine']
    if stl:
        b = vec(o.load, 6, '--load'); box = np.minimum(b[:3], b[3:]), np.maximum(b[:3], b[3:]); q = B[o.body or 0]; h = probe/2
        for _ in range(4): h *= (len(grid_mesh(v, q, h, box)[1])/BLOCKS)**(1/3)
        M = [grid_mesh(v, q, k*h, box) for k in (1.35, 1)]; print(f'block size near the load {h:.2f} mm (walls thinner than about {3*h:.1f} mm are only roughly modelled)')
    else:
        lc = probe * (len(mesh([('probe', probe)])[0][1])/TETS)**(1/3); M = mesh([('coarse', lc*1.35), ('fine', lc)])
    for name, (P, E, F) in zip(names, M):
        g = coo_matrix((np.ones((E.shape[1]-1)*len(E)), (np.repeat(E[:, 0], E.shape[1]-1), E[:, 1:].ravel())), (len(P), len(P)))
        k, lab = connected_components(g, False)
        fx = pick(P, F, np.r_[P.min(0), P[:, :2].max(0), P[:, 2].min()]) if o.fix == 'bottom' else pick(P, F, vec(o.fix, 6, '--fix'))
        ld = pick(P, F, vec(o.load, 6, '--load'))
        if not len(fx): die('no surface lies inside the --fix box')
        if not len(ld): die('no surface lies inside the --load box')
        if k > len(np.unique(lab[fx])): die('some solids are not connected to the held surface; fuse them first')
        area = write_job(work/f'j{name}.inp', P, E, fx, ld, force, mat)
    print(f'{o.material}, load {np.linalg.norm(force):g} N over {area:.1f} mm2, fine mesh {len(E)} elements')
    sandbox(work, 'export OMP_NUM_THREADS=4; ' + ' '.join(f'ccx j{n} >{n}.log 2>&1 &' for n in names) + ' wait')
    use = []
    for name, (P, E, F) in zip(names, M):
        U, s = read_result(work, f'j{name}', len(P), force); x, y, z, xy, yz, zx = s.T
        vm = np.sqrt(((x-y)**2 + (y-z)**2 + (z-x)**2)/2 + 3*(xy**2 + yz**2 + zx**2))
        layer = np.hypot(np.maximum(z, 0)/mat[3], np.hypot(yz, zx)/mat[4]); plane = vm/mat[2]
        q = np.maximum(layer, plane); i = int(q.argmax()); use.append(q[i])
    print(f'moves {np.linalg.norm(U, axis=1).max():.3f} mm')
    if np.linalg.norm(U, axis=1).max() > 0.1*np.ptp(P, axis=0).max(): print('NOTE: it bends so far that these numbers are only rough; treat it as too flexible.')
    print(f'layer splitting: peak tension {z.max():.1f} MPa (assumed limit {mat[3]}); overall stress: peak {vm.max():.1f} MPa (assumed limit {mat[2]})')
    sf = 1/use[1]; drift = use[1]/use[0] - 1
    print(f'weakest spot {P[i].round(1).tolist()}, by {"layers splitting" if layer[i] > plane[i] else "material breaking"}; safety factor {sf:.2f} (coarse mesh {1/use[0]:.2f}, wanted {o.min_safety:g})')
    if sf >= o.min_safety and drift < .5: print('RESULT: PASS'); return 0
    if abs(drift) > .15:
        print('RESULT: UNCLEAR. The peak changes with mesh size, typical of a sharp inside corner or the edge of a held face. Add a fillet there or check by hand.'); return 2
    print('RESULT: FAIL'); return 1

if __name__ == '__main__':
    code = main()
    if any(q.startswith('--load') for q in sys.argv):
        from gate import record
        record(sys.argv[1], 'strength', code, ' '.join(sys.argv[2:]))
    sys.exit(code)
