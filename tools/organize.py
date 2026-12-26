"""File everything from out/ (and part files dropped in the project root) into parts/<part>/<kind>/.

  python3 tools/organize.py            # runs by itself when an agent finishes; safe to run any time

A file belongs to the part whose name (a script in models/ or a folder in parts/) starts its file name.
Unknown names start a new part. Orca projects, and files no script can regenerate, are never overwritten: a _v2 is made.
"""
import filecmp, re, shutil, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KINDS = {'cad': '.step .stp .fcstd', 'mesh': '.stl .obj', 'orca': '.3mf', 'gcode': '.gcode .gcode.3mf',
         'laser': '.dxf .svg .lbrn .lbrn2', 'images': '.png .jpg .jpeg', 'source': '.zip'}

def norm(s): return re.sub(r'[^a-z0-9]+', '_', s.lower()).strip('_')

def kind(p):
    n = p.name.lower()
    if n.endswith('.gcode.3mf'): return 'gcode'
    return next((k for k, v in KINDS.items() if p.suffix.lower() in v.split()), None)

def part_name(p):
    p = Path(p).resolve()
    if p.is_relative_to(ROOT / 'parts') and len(p.relative_to(ROOT / 'parts').parts) > 1: return p.relative_to(ROOT / 'parts').parts[0]
    s = norm(p.name.split('.')[0])
    known = [q.stem for q in (ROOT / 'models').glob('*.py')] + [q.name for q in (ROOT / 'parts').glob('*') if q.is_dir()]
    hits = [k for k in known if s == norm(k) or s.startswith(norm(k) + '_')]
    return max(hits, key=len) if hits else s

def organize(min_age=5):
    moved = []
    for p in sorted([*(ROOT / 'out').glob('*'), *ROOT.glob('*')]):
        if not p.is_file() or not kind(p) or time.time() - p.stat().st_mtime < min_age: continue   # may still be being written
        part = part_name(p); d = ROOT / 'parts' / part / kind(p); d.mkdir(parents=True, exist_ok=True); to = d / p.name
        generated = (ROOT / 'models' / f'{part}.py').exists() and kind(p) != 'orca'
        if to.exists() and not generated and not filecmp.cmp(p, to, False):
            stem, ext = p.name.split('.', 1); n = 2
            while (d / f'{stem}_v{n}.{ext}').exists(): n += 1
            to = d / f'{stem}_v{n}.{ext}'
        shutil.move(p, to); moved.append(f'{p.relative_to(ROOT)} -> {to.relative_to(ROOT)}')
    return moved

if __name__ == '__main__': print('\n'.join(organize(0)) or 'nothing to file')
