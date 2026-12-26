"""Enforce the printed-part checks (standard library only; wired up in .claude/settings.json).

  python3 tools/gate.py intake PART --material PLA --use "holds desk cables" --strength no|yes [--load "30 N up on one post"] --fit no|"lid, snug"
                                                               # save the USER'S answers in parts/PART/part.json; never guess them
  python3 tools/gate.py status FILE                            # which checks FILE has
  python3 tools/gate.py waive FILE strength|fit|supports|print "reason"     # accept a failed/unclear/skipped check; ONLY with the user's OK
  python3 tools/gate.py hook                                   # used by Claude Code hooks (JSON on stdin)

The check tools save a receipt tied to the file's exact contents, so any change to the file needs new checks.
"""
import argparse, hashlib, json, os, re, shlex, subprocess, sys, time, zipfile
from pathlib import Path
from organize import organize, part_name

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / '.checks'
KINDS = {'strength': 'uv run python tools/strength_check.py {f} --load <box> --force <Fx,Fy,Fz>',
         'fit': 'uv run python tools/fit_check.py {f} --fixed N --moving N --move dx,dy,dz [--slide x-100] --fit <kind>',
         'supports': 'uv run python tools/support_check.py {f}',
         'print': 'uv run python tools/print_check.py {f}'}
PART = ('.step', '.stp', '.stl', '.3mf')
LIVE_SLICE = re.compile(r'mcp__orcaslicer__(slice|slice_and_wait|apply_and_slice|save_gcode)$')
LIVE_EDIT = re.compile(r'mcp__orcaslicer__(set_(?!plugin_config|filament_slot_mapping)|select_p|add_|remove_|delete_object|load_model|transform|'
                       r'cut_|mesh_|object_tool|auto_orient|duplicate|paint|texture|arrange|align|assign|open_|new_project)')

def digest(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def receipt_file(p): return STATE / (digest(p) + '.json')
def receipts(p):
    try: return json.loads(receipt_file(p).read_text())
    except (OSError, ValueError): return {}

def record(path, kind, code, detail=''):
    STATE.mkdir(exist_ok=True); r = receipts(path); r['file'] = str(Path(path).resolve())
    r[kind] = {'code': code, 'time': time.time(), 'detail': detail}; receipt_file(path).write_text(json.dumps(r, indent=1))

def supports_on(path):
    if not str(path).lower().endswith('.3mf'): return False
    with zipfile.ZipFile(path) as z: return json.loads(z.read('Metadata/project_settings.config')).get('enable_support') == '1'

def intake(path):
    try: return json.loads((ROOT / 'parts' / part_name(path) / 'part.json').read_text())
    except (OSError, ValueError): return None

def missing(path, since=0):
    info = intake(path); part = part_name(path)
    if not info or 'fit' not in info: return [f'the user has not been asked about "{part}" yet: ask them (material first, then use, then whether strength matters, then what it fits into; '
                         f'subagents hand the questions back), then run python3 tools/gate.py intake {part} --material .. --use ".." --strength yes|no --fit no|"strap slides through tunnel"']
    r = receipts(path); out = []
    for k, cmd in KINDS.items():
        if k in ('strength', 'fit') and not info.get(k): continue
        q = r.get(k)
        if not q or q['time'] < since: out.append(f'{k} check not run on this version: ' + cmd.format(f=shlex.quote(str(path))))
        elif k == 'supports' and q['code'] == 1 and supports_on(path): continue      # recommended, and switched on in the project
        elif q['code'] and not q.get('waived'):
            out.append(f'{k} check {"found a problem" if q["code"] == 1 else "could not judge the part"}: fix it and rerun, or ask the user to accept it and then run '
                       f'python3 tools/gate.py waive {shlex.quote(str(path))} {k} "reason"')
    made = r.get('print', {}).get('detail', '')
    if made and str(path).lower().endswith('.3mf') and made.upper() not in info['material'].upper():
        out.append(f'the project is sliced for {made} but the user chose {info["material"]}')
    return out

def deny(why):
    print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny', 'permissionDecisionReason':
          'Blocked by the project workflow (CLAUDE.md, Printed-part workflow). ' + why}})); sys.exit(0)

def pre_tool(d):
    tool, inp = d.get('tool_name', ''), d.get('tool_input') or {}
    if LIVE_SLICE.match(tool):
        t = STATE / 'live_changed'; since = max(t.stat().st_mtime if t.exists() else 0, time.time() - 3600)
        for p in {*(ROOT / 'parts').glob('*/orca/*.3mf'), *(Path(json.loads(f.read_text()).get('file', '')) for f in STATE.glob('*.json'))}:
            if p.suffix.lower() == '.3mf' and p.exists() and not missing(p, since): return
        deny('Save the open project as a .3mf, then run its required checks. They must be newer than the last live change and under an hour old.')
    if LIVE_EDIT.match(tool):
        STATE.mkdir(exist_ok=True); (STATE / 'live_changed').touch(); return
    if tool != 'Bash': return
    cmd = inp.get('command', '')
    if not re.search(r'orca-?slicer', cmd, re.I): return
    if re.search(r'orca-?slicer\S*["\']?\s[^;&|\n]*--(slice|export-?3mf)\b', cmd, re.I):
        deny('Do not run the slicer directly. Use: uv run python tools/print_check.py FILE (it slices, then checks the result).')
    for line in re.split(r'[;&|\n]+', cmd):
        if not re.search(r'(flatpak\s+run\b.*com\.orcaslicer\.OrcaSlicer|(^|[\s/])orca-slicer)(["\']?\s|$)', line, re.I): continue
        tail = re.split(r'com\.orcaslicer\.OrcaSlicer|orca-slicer', line, flags=re.I)[-1]
        if '$' in tail or '`' in tail or '*' in tail: deny('Write the full path of the file to open in Orca, without variables, so its checks can be verified.')
        try: words = shlex.split(tail)
        except ValueError: words = tail.split()
        for w in words:
            if w.lower().endswith(PART):
                p = Path(w) if os.path.isabs(w) else Path(d.get('cwd') or ROOT) / w
                m = missing(p) if p.exists() else ['file not found']
                if m: deny(f'{p.name} is not ready for Orca. ' + ' | '.join(m))

def changed():
    """Files under parts/, out/ and models/ that differ from the last commit."""
    q = subprocess.run(['git', '-C', str(ROOT), 'status', '--porcelain', '-z', '-uall', '--ignored', '--', 'parts', 'out', 'models'], capture_output=True, text=True).stdout
    return [ROOT / e[3:] for e in q.split('\0') if len(e) > 3 and e[2] == ' ' and (ROOT / e[3:]).is_file()]

def stop(d):
    organize(); todo, group, files = [], {}, changed(); rank = {'.3mf': 0, '.step': 1, '.stp': 1, '.stl': 2}
    for p in files:
        if p.suffix.lower() in rank and not p.name.lower().endswith('.gcode.3mf'): group.setdefault((part_name(p), p.stem), []).append(p)
    for v in group.values():      # one shape, several formats: check the Orca project, else the STEP, else the STL
        p = min(v, key=lambda q: rank[q.suffix.lower()]); m = missing(p)
        if m: todo.append(f'{p.relative_to(ROOT)}: ' + ' | '.join(m))
    for p in files:
        if p.parent == ROOT / 'models' and p.suffix == '.py':
            made = [q.stat().st_mtime for q in (ROOT / 'parts' / p.stem).rglob('*') if q.is_file() and q.name != 'part.json']
            if p.stat().st_mtime > max(made, default=0): todo.append(f'models/{p.name} changed but was not run to export the part')
    if not todo: return
    text = 'Printed-part checks are not finished:\n- ' + '\n- '.join(todo)
    if d.get('stop_hook_active'): print(json.dumps({'systemMessage': text}))   # already asked once: warn the user, do not loop
    else: print(json.dumps({'decision': 'block', 'reason': text + '\nFinish them (CLAUDE.md, Printed-part workflow). If you need the user to answer something, ask now.'}))

def main():
    a = sys.argv[1:]
    if a[:1] == ['hook']:
        d = json.load(sys.stdin); ev = d.get('hook_event_name')
        try: pre_tool(d) if ev == 'PreToolUse' else stop(d)
        except Exception as e:
            if ev == 'PreToolUse' and (LIVE_SLICE.match(d.get('tool_name', '')) or 'orca' in str(d.get('tool_input')).lower()): deny(f'The gate itself failed ({e!r}); fix tools/gate.py.')
            print(json.dumps({'systemMessage': f'tools/gate.py failed: {e!r}'}))
    elif len(a) == 2 and a[0] == 'status':
        m = missing(a[1]); print('\n'.join(m) or 'all checks done'); sys.exit(bool(m))
    elif len(a) == 4 and a[0] == 'waive' and a[2] in KINDS and a[3].strip():
        r = receipts(a[1]); r['file'] = str(Path(a[1]).resolve())
        r.setdefault(a[2], {'code': 2, 'detail': 'not run'}).update(waived=a[3], time=time.time())
        STATE.mkdir(exist_ok=True); receipt_file(a[1]).write_text(json.dumps(r, indent=1)); print('recorded')
    elif a[:1] == ['intake']:
        ap = argparse.ArgumentParser(); ap.add_argument('part'); ap.add_argument('--material', required=True); ap.add_argument('--use', required=True)
        ap.add_argument('--strength', required=True, choices=('yes', 'no')); ap.add_argument('--load', default='')
        ap.add_argument('--fit', required=True, help='no, or what must fit and how: loose, sliding, snug, press'); o = ap.parse_args(a[1:])
        if o.strength == 'yes' and not o.load: sys.exit('--strength yes needs --load: ask the user what it must hold')
        d = ROOT / 'parts' / part_name(o.part); d.mkdir(parents=True, exist_ok=True)
        (d / 'part.json').write_text(json.dumps({'material': o.material, 'use': o.use, 'strength': o.strength == 'yes', 'load': o.load, 'fit': '' if o.fit.lower() == 'no' else o.fit,
                                                 'asked': time.strftime('%Y-%m-%d')}, indent=1) + '\n'); print(f'saved {d.relative_to(ROOT)}/part.json')
    else: sys.exit(__doc__)

if __name__ == '__main__': main()
