"""Replay sliced G-code against a growing height map and flag print problems.
Usage: uv run python tools/print_check.py file.gcode|project.3mf|part.step|part.stl
Exit 0 = no problems, 1 = problems found, 2 = could not check.
A .3mf is trial-sliced (all plates) with the OrcaSlicer Flatpak first; the project is not modified.
A .step/.stl is sliced as it lies with tools/print_profile.json (Creator 5 Pro, PLA PRO, 4 walls, 30% infill, no supports).
Checks: lines printed on air, long bridges, nozzle hitting printed material, moves off the bed, excess flow.
Does not model heat, warping, sagging, acceleration or the shape of the print head."""
import math, re, subprocess, sys, tempfile, zipfile
from pathlib import Path
import numpy as np
CELL = 0.2          # mm, height-map resolution
MAX_BRIDGE = 10.0   # mm
MIN_AIR = 2.0       # mm, ignore shorter unsupported lines
# a line rests on another if their centres are within one line width (about 0.4 mm)
NEAR = [(a, b) for a in range(-2, 3) for b in range(-2, 3) if math.hypot(a, b) <= 2]
WORD = re.compile(r'([XYZEFIJ])(-?\d*\.?\d+)')

def fail(msg): print('ERROR:', msg); sys.exit(2)

def check(path):
    text = open(path, errors='replace').read()
    if ';LAYER_CHANGE' not in text or '; printable_area' not in text: fail(f'{path} is not OrcaSlicer G-code')
    def cfg(k, d=''):
        m = re.search(rf'^; {k} = (.*)$', text, re.M); return m[1] if m else d
    area = [tuple(map(float, p.split('x'))) for p in cfg('printable_area', '0x0,256x256').split(',')]
    bx, by = max(a for a, _ in area), max(b for _, b in area)
    maxflow = [float(v) for v in cfg('filament_max_volumetric_speed', '0').split(',')]
    N = lambda v: int(v / CELL) + 3
    top = np.zeros((N(bx), N(by)))     # printed height so far
    below = top.copy()                 # same, before this layer
    x = y = z = e = 0.0; f = 0.0; rel = False; kind = ''; lz = 0.0; h = 0.2; tool = 0; started = False
    air, bridge, hits, off, flow = {}, {}, [], [], {}
    chain = []
    def flush():
        if not chain: return
        P = np.concatenate(chain); chain.clear()
        i, j = (P / CELL).astype(int).T
        ok = np.zeros(len(P), bool)
        for a, b in NEAR:
            ok |= below[np.clip(i+a, 0, top.shape[0]-1), np.clip(j+b, 0, top.shape[1]-1)] >= lz - h - 0.06
        d = np.r_[0, np.hypot(*np.diff(P, axis=0).T)]
        edges = np.flatnonzero(np.diff(np.r_[False, ~ok, False].astype(int)))
        for s, t in zip(edges[::2], edges[1::2]):
            L = d[s:t].sum()
            if s > 0 and t < len(P):
                if L > MAX_BRIDGE: bridge.setdefault((lz, kind), []).append(L)
            elif L > MIN_AIR: air.setdefault((lz, kind), []).append(L)
    for n, line in enumerate(text.splitlines(), 1):
        if line.startswith(';'):
            if line.startswith(';TYPE:'): flush(); kind = line[6:].strip()
            elif line.startswith(';LAYER_CHANGE'): flush(); below = top.copy(); started = True
            elif line.startswith(';Z:'): lz = float(line[3:])
            elif line.startswith(';HEIGHT:'): h = float(line[8:])
            continue
        c = line.split(';')[0].strip()
        if c.startswith('M83'): rel = True
        elif c.startswith('M82'): rel = False
        elif c.startswith('G92'):
            m = re.search(r'E(-?[\d.]+)', c); e = float(m[1]) if m else e
        elif re.fullmatch(r'T\d+', c): tool = int(c[1:])
        g = re.match(r'G([0-3])\s', c)
        if not g: continue
        w = {k: float(v) for k, v in WORD.findall(c)}
        nx, ny, nz = w.get('X', x), w.get('Y', y), w.get('Z', z); f = w.get('F', f)
        de = w['E'] if rel and 'E' in w else (w['E'] - e if 'E' in w else 0); e = w.get('E', e)
        moved = nx != x or ny != y
        if moved:
            if g[1] in '23':
                cx, cy = x + w.get('I', 0), y + w.get('J', 0); r = math.hypot(x-cx, y-cy)
                a0, a1 = math.atan2(y-cy, x-cx), math.atan2(ny-cy, nx-cx)
                if g[1] == '2' and a1 >= a0: a1 -= 2*math.pi
                if g[1] == '3' and a1 <= a0: a1 += 2*math.pi
                L = abs(a1-a0)*r; t = np.linspace(a0, a1, max(2, int(L/CELL*2)))
                P = np.c_[cx + r*np.cos(t), cy + r*np.sin(t)]
            else:
                L = math.hypot(nx-x, ny-y); t = np.linspace(0, 1, max(2, int(L/CELL*2)))
                P = np.c_[x + (nx-x)*t, y + (ny-y)*t]
            if started and kind != 'Custom':
                if (P < -0.01).any() or (P[:, 0] > bx+.01).any() or (P[:, 1] > by+.01).any(): off.append(n)
                i, j = np.clip((P/CELL).astype(int), 0, np.array(top.shape)-1).T
                if (top[i, j] > max(z, nz) + 0.05).any(): hits.append((n, round(max(z, nz), 2)))
                if de > 0:
                    chain.append(P); top[i, j] = np.maximum(top[i, j], lz)
                    lim = maxflow[min(tool, len(maxflow)-1)]
                    q = de * math.pi * 0.875**2 / L * f / 60
                    if L > 1 and lim and q > lim * 1.05: flow[kind] = max(flow.get(kind, 0), q)
                else: flush()
        elif de < 0: flush()
        x, y, z = nx, ny, nz
    flush()
    bad = False
    for name, D in (('PRINTED ON AIR (not anchored at both ends)', air), (f'BRIDGE LONGER THAN {MAX_BRIDGE:g} mm', bridge)):
        for (q, k), v in sorted(D.items()):
            bad = True; print(f'{name}: Z {q:g} {k}: {len(v)} lines, longest {max(v):.1f} mm')
    for name, v in (('NOZZLE HITS PRINTED PART', hits), ('OFF THE BED', off)):
        if v: bad = True; print(f'{name}: {len(v)} moves, first at G-code line {v[0]}')
    for k, q in flow.items(): bad = True; print(f'TOO MUCH FLOW: {k} peaks at {q:.1f} mm3/s')
    print(f'checked {Path(path).name}: {text.count(";LAYER_CHANGE")} layers')
    print('RESULT:', 'problems found' if bad else 'no problems found')
    return bad
def make_project(part):
    """Wrap a STEP/STL in a project that uses the saved printer settings, centred on the bed."""
    from strength_check import read_stl
    out = Path(tempfile.mkdtemp(prefix='print_check_')); part = Path(part)
    if part.suffix.lower() != '.stl':
        from build123d import export_stl, import_step
        export_stl(import_step(str(part)), str(out / 'part.stl'), tolerance=0.02); part = out / 'part.stl'
    v, t = read_stl(part); v = v - np.r_[(v.min(0) + v.max(0))[:2] / 2, v[:, 2].min()]
    mesh = ''.join(f'<vertex x="{a:.5f}" y="{b:.5f}" z="{c:.5f}"/>' for a, b, c in v)
    tris = ''.join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in t)
    head = '<?xml version="1.0" encoding="UTF-8"?>'; oxml = 'http://schemas.openxmlformats.org/package/2006'
    ms = 'http://schemas.microsoft.com/3dmanufacturing'
    with zipfile.ZipFile(out / 'part.3mf', 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml', f'{head}<Types xmlns="{oxml}/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
        z.writestr('_rels/.rels', f'{head}<Relationships xmlns="{oxml}/relationships"><Relationship Target="/3D/3dmodel.model" Id="rel-1" Type="{ms}/2013/01/3dmodel"/></Relationships>')
        z.writestr('3D/3dmodel.model', f'{head}<model unit="millimeter" xmlns="{ms}/core/2015/02" xmlns:BambuStudio="http://schemas.bambulab.com/package/2021"><metadata name="Application">BambuStudio-02.08.01.55</metadata><metadata name="OrcaSlicer">2.5.4</metadata><metadata name="BambuStudio:3mfVersion">1</metadata><resources><object id="1" type="model"><mesh><vertices>{mesh}</vertices><triangles>{tris}</triangles></mesh></object></resources><build><item objectid="1" transform="1 0 0 0 1 0 0 0 1 128 128 0" printable="1"/></build></model>')
        z.writestr('Metadata/model_settings.config', f'{head}<config><object id="1"><metadata key="name" value="part"/><metadata key="extruder" value="3"/></object></config>')
        z.write(Path(__file__).with_name('print_profile.json'), 'Metadata/project_settings.config')
    return out / 'part.3mf'

def trial_slice(project):
    """Slice in a throwaway folder with throwaway Orca settings; return the G-code files."""
    out = Path(tempfile.mkdtemp(prefix='print_check_')); src = Path(project).resolve()
    run = subprocess.run(['flatpak', 'run', f'--filesystem={out}', f'--filesystem={src.parent}:ro',
                    '--command=/app/bin/orca-slicer', 'com.orcaslicer.OrcaSlicer', '--datadir', str(out / 'cfg'),
                    '--slice', '0', '--outputdir', str(out), str(src)], timeout=300, cwd=out, capture_output=True, text=True)
    if run.returncode: fail(f'trial slice failed: {(run.stdout + run.stderr)[-400:]}')
    files = sorted(out.glob('*.gcode'))
    if not files: fail(f'slicing produced no G-code, see {out}')
    return files

if __name__ == '__main__':
    if len(sys.argv) != 2: sys.exit(__doc__)
    src = Path(sys.argv[1]); ext = src.suffix.lower()
    if not src.exists(): fail(f'{src} not found')
    if ext in ('.stl', '.step', '.stp'): src = make_project(src); ext = '.3mf'
    files = trial_slice(src) if ext == '.3mf' else [src]
    bad = [check(p) for p in files]
    from gate import record
    text = open(files[0], errors='replace').read(); get = lambda k: re.search(rf'^; {k} = (.*)$', text, re.M)
    kinds, used = get('filament_type'), get(r'filament used \[g\]')
    mat = {a for a, g in zip(kinds[1].split(';'), used[1].split(',')) if float(g) > 0} if kinds and used else set()
    record(sys.argv[1], 'print', int(any(bad)), mat.pop() if len(mat) == 1 else '')
    sys.exit(any(bad))
