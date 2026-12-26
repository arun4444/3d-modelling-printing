"""Last check of the exact G-code the user sliced, before it goes to the printer.
Usage: uv run python tools/final_check.py SLICE.gcode PROJECT.3mf
SLICE is the user's own slice (orcaslicer MCP save_gcode); PROJECT is the checked project it was made from.
Exit 0 = passed, 1 = problems found, 2 = could not check. The result is saved for tools/gate.py ready.
Checks: same settings and amount of plastic as a fresh slice of the project; collisions, lines on air, bridges, bed limits and flow
(print_check); prime tower present when needed, on the bed and clear of the part; supports; infill, walls and skins; temperatures.
Does not see Orca's own warnings, heat, warping, sagging or the full shape of the print head."""
import re, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import numpy as np
from scipy import ndimage
import gate, print_check
CELL = 0.5            # mm, footprint resolution
TOWER_GAP = 2.0       # mm wanted between prime tower and part
MIN_INFILL, MIN_WALLS, MIN_TOP, MIN_BOTTOM = 10, 3, 3, 2     # %, loops, layers, layers
SAME = 0.01           # allowed difference in filament length against the fresh slice
# settings that name the computer, account or connection, not the print
IGNORE = re.compile(r'compatible|ams_count|different_settings|inherits|print_host|printhost|serial|^filament_(used|cost)|^total|time|thumbnail')

def settings(text): return dict(re.findall(r'^; ([a-z][a-z0-9_]*) = (.*)$', text, re.M))

def walk(text):
    """Extruded XY points per kind of line, the first-layer points, tools that print, and plastic length."""
    pts, first, tools, kind, tool = {}, [], set(), '', 0
    x = y = e = length = 0.0; rel = False; layer = 0
    for line in text.splitlines():
        if line.startswith(';'):
            if line.startswith(';TYPE:'): kind = line[6:].strip()
            elif line.startswith(';LAYER_CHANGE'): layer += 1
            continue
        c = line.split(';')[0].strip()
        if c.startswith('M83'): rel = True
        elif c.startswith('M82'): rel = False
        elif re.fullmatch(r'T\d+', c): tool = int(c[1:])
        elif c.startswith('G92'):
            m = re.search(r'E(-?[\d.]+)', c); e = float(m[1]) if m else e
        if not re.match(r'G[0-3]\s', c): continue
        w = {k: float(v) for k, v in re.findall(r'([XYE])(-?\d*\.?\d+)', c)}
        nx, ny = w.get('X', x), w.get('Y', y); de = 0 if 'E' not in w else w['E'] if rel else w['E'] - e; e = w.get('E', e)
        if de > 0 and (nx, ny) != (x, y) and layer and kind != 'Custom':
            n = max(2, int(np.hypot(nx-x, ny-y) / CELL * 2)); p = np.c_[np.linspace(x, nx, n), np.linspace(y, ny, n)]
            pts.setdefault(kind, []).append(p); tools.add(tool); length += de
            if layer == 1: first.append(p)
        x, y = nx, ny
    return {k: np.concatenate(v) for k, v in pts.items()}, np.concatenate(first) if first else np.zeros((0, 2)), tools, length, layer

def main(gcode, project):
    text = Path(gcode).read_text(errors='replace'); cfg = settings(text); bad, note, ok = [], [], []
    num = lambda k, d=0.0: float(re.sub(r'[^\d.].*', '', cfg.get(k, '')) or d)
    left = gate.missing(project)
    if left: bad.append('the project itself has unfinished checks: ' + ' | '.join(left))
    with ThreadPoolExecutor(1) as pool:
        job = pool.submit(print_check.trial_slice, project); failed = print_check.check(gcode); fresh = job.result()
    (bad if failed else ok).append('collisions, lines on air, bridges, bed limits, flow: ' + ('problems, listed above' if failed else 'none found'))
    pts, first, tools, length, layers = walk(text)
    if not pts: print_check.fail('no printed lines found in the G-code')

    best = None                                              # which plate of the project is this, and does it match?
    for f in fresh:
        t = f.read_text(errors='replace'); c = settings(t); _, _, _, l2, n2 = walk(t)
        diff = sorted(k for k in set(cfg) & set(c) if cfg[k] != c[k] and not IGNORE.search(k))
        score = (len(diff), abs(length - l2) / max(l2, 1), abs(layers - n2))
        if best is None or score < best[0]: best = (score, diff, l2, n2)
    (_, off, _), diff, l2, n2 = best
    if diff or off > SAME or layers != n2:
        bad.append(f'the slice does not match the checked project (settings: {", ".join(diff[:8]) or "same"}; layers {layers} against {n2}; filament {length:.0f} against {l2:.0f} mm)')
    else: ok.append(f'slice matches the checked project: {layers} layers, {length:.0f} mm of filament')
    ok.append(f'printer: {cfg.get("printer_settings_id")}, plate {cfg.get("curr_bed_type")}')

    part = np.concatenate([v for k, v in pts.items() if not re.search('prime|wipe tower|skirt|brim', k, re.I)])
    tower = [v for k, v in pts.items() if re.search('prime|wipe tower', k, re.I)]
    if tower:
        t = np.concatenate(tower); lo, hi = t.min(0), t.max(0); near = ((part > lo - TOWER_GAP) & (part < hi + TOWER_GAP)).all(1).any()
        area = np.array([[float(q) for q in p.split('x')] for p in cfg['printable_area'].split(',')])
        out = (lo < area.min(0)).any() or (hi > area.max(0)).any(); where = f'X {lo[0]:.0f}..{hi[0]:.0f} Y {lo[1]:.0f}..{hi[1]:.0f}'
        if near: bad.append(f'prime tower at {where} is under {TOWER_GAP:g} mm from the part')
        if out: bad.append(f'prime tower at {where} is off the bed')
        if not near and not out: ok.append(f'prime tower at {where}: on the bed and clear of the part')
    elif len(tools) > 1: bad.append(f'{len(tools)} filaments are used but there is no prime tower')
    else: ok.append('prime tower: none in this slice, and none needed with one filament')
    ok.append('filament slots used: ' + ', '.join(str(t+1) for t in sorted(tools)))
    if cfg.get('print_sequence') == 'by object': bad.append('prints one object at a time: the print head may hit finished objects, which this check cannot judge')

    need = gate.receipts(project).get('supports', {}); has = any('support' in k.lower() for k in pts)
    if need.get('code') == 1 and not need.get('waived') and not has: bad.append('supports are needed but the slice has none')
    elif has and need.get('code') == 0: note.append('the slice has supports although none are needed')
    else: ok.append('supports: ' + ('in the slice' if has else 'none in the slice, none needed' if need.get('code') == 0 else 'none; the user accepted that'))

    infill = num('sparse_infill_density'); n = [int(num(k)) for k in ('wall_loops', 'top_shell_layers', 'bottom_shell_layers')]
    weak = [w for w, b in ((f'infill {infill:g}% (at least {MIN_INFILL})', infill < MIN_INFILL), (f'{n[0]} walls (at least {MIN_WALLS})', n[0] < MIN_WALLS),
                           (f'{n[1]} top layers (at least {MIN_TOP})', n[1] < MIN_TOP), (f'{n[2]} bottom layers (at least {MIN_BOTTOM})', n[2] < MIN_BOTTOM)) if b]
    if weak: bad.append('thin settings: ' + ', '.join(weak))
    else: ok.append(f'infill {infill:g}% {cfg.get("sparse_infill_pattern")}, {n[0]} walls, {n[1]} top and {n[2]} bottom layers')
    if infill and cfg.get('sparse_infill_pattern') in ('grid', 'triangles', 'tri-hexagon', 'line'):
        note.append(f'{cfg["sparse_infill_pattern"]} infill crosses itself in each layer, so the nozzle can tick on it; gyroid does not')

    for k in ('nozzle_temperature', 'nozzle_temperature_initial_layer'):
        v, lo, hi = ([float(q) for q in cfg.get(j, '').split(',') if q] for j in (k, 'nozzle_temperature_range_low', 'nozzle_temperature_range_high'))
        for t in tools:
            if t < min(len(v), len(lo), len(hi)) and not lo[t] <= v[t] <= hi[t]: bad.append(f'slot {t+1}: {k} {v[t]:g} C is outside {lo[t]:g}-{hi[t]:g} C')
    if cfg.get('brim_type') == 'no_brim':
        g = np.zeros((np.ceil(first.max(0) / CELL) + 3).astype(int), bool); g[tuple((first / CELL).astype(int).T)] = True
        lab, _ = ndimage.label(ndimage.binary_dilation(g))
        for s in ndimage.find_objects(lab):
            d = sorted((q.stop - q.start - 2) * CELL for q in s)
            if d[1] > 80 and d[0] < 10: note.append(f'a piece {d[1]:.0f} mm long and {d[0]:.0f} mm wide has no brim: its ends may lift, so watch the first layers')
    for tag, rows in (('OK     ', ok), ('NOTE   ', note), ('PROBLEM', bad)):
        for r in rows: print(tag, r)
    print('RESULT:', 'problems found' if bad else 'slice passed'); return int(bool(bad))

if __name__ == '__main__':
    if len(sys.argv) != 3: sys.exit(__doc__)
    for p in sys.argv[1:]:
        if not Path(p).is_file(): print_check.fail(f'{p} not found')
    try: code = main(*sys.argv[1:])
    except SystemExit: raise
    except Exception as e: print(f'ERROR: could not check: {e!r}'); code = 2
    gate.record(sys.argv[1], 'final', code, {'project': str(Path(sys.argv[2]).resolve()), 'sha': gate.digest(sys.argv[2])}); sys.exit(code)
