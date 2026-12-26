"""Keep every part in its own folder: models/<part>/<kind>/.

  python3 tools/organize.py            # runs by itself when an agent finishes; safe to run any time

Files part files found in out/, the project root, models/ itself, the top of a part's folder, or an old parts/ folder.
A file belongs to the part whose folder name in models/ starts its file name; unknown names start a new part.
Orca projects, and files no script can regenerate, are never overwritten: a _v2 is made. source/ is never touched.
"""
import filecmp, re, shutil, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODELS = ROOT / 'models'
KINDS = {'cad': '.step .stp .fcstd', 'mesh': '.stl .obj', 'orca': '.3mf', 'gcode': '.gcode .gcode.3mf',
         'laser': '.dxf .svg .lbrn .lbrn2', 'images': '.png .jpg .jpeg', 'source': '.zip'}

def norm(s): return re.sub(r'[^a-z0-9]+', '_', s.lower()).strip('_')

def kind(p):
    n = p.name.lower()
    if n.endswith('.gcode.3mf'): return 'gcode'
    return next((k for k, v in KINDS.items() if p.suffix.lower() in v.split()), None)

def part_name(p):
    p = Path(p).resolve()
    for top in (MODELS, ROOT / 'parts'):
        if p.is_relative_to(top) and len(p.relative_to(top).parts) > 1: return p.relative_to(top).parts[0]
    s = norm(p.name.split('.')[0])
    hits = [q.name for q in MODELS.glob('*') if q.is_dir() and (s == norm(q.name) or s.startswith(norm(q.name) + '_'))]
    return max(hits, key=len) if hits else s

def organize(min_age=5):
    moved = []; old = ROOT / 'parts'
    for p in sorted([*(ROOT / 'out').glob('*'), *ROOT.glob('*'), *MODELS.glob('*'), *MODELS.glob('*/*'), *old.rglob('*')]):
        if not p.is_file() or not kind(p) or time.time() - p.stat().st_mtime < min_age: continue   # may still be being written
        part = part_name(p); d = MODELS / part / kind(p); d.mkdir(parents=True, exist_ok=True); to = d / p.name
        generated = (MODELS / part / f'{part}.py').exists() and kind(p) != 'orca'
        if to.exists() and not generated and not filecmp.cmp(p, to, False):
            stem, ext = p.name.split('.', 1); n = 2
            while (d / f'{stem}_v{n}.{ext}').exists(): n += 1
            to = d / f'{stem}_v{n}.{ext}'
        shutil.move(p, to); moved.append(f'{p.relative_to(ROOT)} -> {to.relative_to(ROOT)}')
    for q in sorted([old, *old.rglob('*')], reverse=True):
        if q.is_dir() and not any(q.iterdir()): q.rmdir()
    return moved

if __name__ == '__main__': print('\n'.join(organize(0)) or 'nothing to file')
