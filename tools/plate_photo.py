"""Take a picture of the print plate with the printer's camera (Flashforge, port 8080, only reads).
Usage: uv run python tools/plate_photo.py SLICE.gcode [--host IP]
The address comes from --host or the print_host in Orca's printer profiles. Saves .checks/plate_<time>.jpg and ties it to SLICE.
Look at the picture, show it to the user, then: python3 tools/gate.py plate SLICE.gcode clear|dirty "what the picture shows, what the user said"
Exit 0 = picture taken, 2 = no usable picture. A dark or grainy picture shows leftovers, not grease or dust."""
import argparse, io, json, re, sys, time, urllib.request
from pathlib import Path
from PIL import Image, ImageStat
import gate
PROFILES = Path.home() / '.var/app/com.orcaslicer.OrcaSlicer/config/OrcaSlicer/user'
DARK = 40      # mean brightness 0-255

def host():
    found = set()
    for f in PROFILES.glob('*/machine/*.json'):
        try: found.add(json.loads(f.read_text()).get('print_host') or '')
        except (OSError, ValueError): pass
    found.discard('')
    if len(found) != 1: print(f'ERROR: {len(found)} printer addresses in the Orca profiles; give --host'); sys.exit(2)
    return re.sub(r'^https?://|[:/].*$', '', found.pop())

def frame(ip, skip=3):
    """The newest of a few frames, so that a buffered old one is not used."""
    with urllib.request.urlopen(f'http://{ip}:8080/?action=stream', timeout=8) as r:
        buf, end = b'', time.time() + 15
        while time.time() < end:
            buf += r.read(4096)
            shots = re.findall(rb'Content-Length: (\d+)\r\n.*?\r\n?\r\n(?=\xff\xd8)', buf, re.S)
            starts = [m.end() for m in re.finditer(rb'Content-Length: \d+\r\n.*?\r\n?\r\n(?=\xff\xd8)', buf, re.S)]
            if len(starts) > skip and len(buf) >= starts[skip] + int(shots[skip]): return buf[starts[skip]:starts[skip] + int(shots[skip])]
    raise TimeoutError('no full picture within 15 s')

if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('gcode'); ap.add_argument('--host'); o = ap.parse_args()
    if not Path(o.gcode).is_file(): print(f'ERROR: {o.gcode} not found'); sys.exit(2)
    try: data = frame(o.host or host()); im = Image.open(io.BytesIO(data)); im.load()
    except (OSError, ValueError) as e: print(f'ERROR: no picture from the printer: {e}. Is it on and connected?'); sys.exit(2)
    gate.STATE.mkdir(exist_ok=True); p = gate.STATE / time.strftime('plate_%Y%m%d_%H%M%S.jpg'); p.write_bytes(data)
    light = ImageStat.Stat(im.convert('L')).mean[0]; gate.record(o.gcode, 'photo', 0, str(p))
    print(f'saved {p} ({im.width}x{im.height}, brightness {light:.0f}/255{", DARK: turn on the printer light for a better look" if light < DARK else ""})')
