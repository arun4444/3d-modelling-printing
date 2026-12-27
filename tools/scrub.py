"""Keep printer details out of git. Orca saves the printer's serial number, address and keys inside every .3mf project.

  python3 tools/scrub.py FILE.3mf ...   # blank them in place; do it before the checks, because it changes the file
  python3 tools/scrub.py --staged       # used by .githooks/pre-commit: refuse a commit that contains them

Your own values belong in Orca's printer profile, or in .config/ (not committed). Turn the hook on once per clone:
  git config core.hooksPath .githooks
"""
import io, re, subprocess, sys, zipfile
from pathlib import Path

PRIVATE = re.compile(rb'("(flashforge_serial_number|print_host|print_host_webui|printhost_(?:apikey|user|password|cafile|port))"\s*:\s*")((?:[^"\\]|\\.)+)(")')

def found(data):
    """Names of the private settings that have a value in this .3mf."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return sorted({m[1].decode() for n in z.namelist() if n.endswith('.config') for m in PRIVATE.findall(z.read(n))})

def scrubbed(data):
    """The same .3mf with those values blank; everything else, including dates, stays as it was."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as dst:
        for i in src.infolist():
            d = src.read(i); dst.writestr(i, PRIVATE.sub(rb'\1\4', d) if i.filename.endswith('.config') else d, zipfile.ZIP_DEFLATED)
    return out.getvalue()

def git(*a): return subprocess.run(['git', *a], capture_output=True, check=True).stdout

def main(a):
    if not a: sys.exit(__doc__)
    if a == ['--staged']:
        names = [n for n in git('diff', '--cached', '--name-only', '--diff-filter=d', '-z').decode().split('\0') if n.lower().endswith('.3mf')]
        bad = [(n, keys) for n in names if (keys := found(git('show', ':' + n)))]
        for n, keys in bad: print(f'{n} contains your printer details ({", ".join(keys)}).\n  Run: python3 tools/scrub.py "{n}"   then rerun its checks and git add it again.', file=sys.stderr)
        return int(bool(bad))
    for f in map(Path, a):
        data = f.read_bytes(); keys = found(data)
        if keys: f.write_bytes(scrubbed(data))
        print(f'{f}: ' + (f'blanked {", ".join(keys)}' if keys else 'nothing private in it'))
    return 0

if __name__ == '__main__': sys.exit(main(sys.argv[1:]))
