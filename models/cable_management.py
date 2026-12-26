"""Cable holder: downloaded mesh with roomier strap tunnels and straight end-post roofs.

Run: uv run python models/cable_management.py
Reads the downloaded STL and the first Orca project in parts/cable_management/ (neither is changed) and writes
out/cable_management_strong_v2.3mf (same Orca settings, new shape).
No STEP or STL: they cannot carry the 90 degree bridge direction the roofs need.
"""
import re
import zipfile
from pathlib import Path

from build123d import Align, Box, Compound, Pos, Solid, Mesher

ROOT = Path(__file__).resolve().parent.parent
PART = ROOT / "parts" / "cable_management"
STL = PART / "mesh" / "Cable Management-2.stl"
PROJECT = PART / "orca" / "Cable Management-2_strong.3mf"
OUT = ROOT / "out"

# --- parameters (mm); heights are above the bed, in the STL's own XY position ---
TUNNEL_FLOOR = 10.05     # was 10.6; on a layer boundary (0.25 + 49 x 0.2), so it prints at this height
TUNNEL_Y = (13.2, 20.2)  # existing tunnel walls, 7 mm apart
TUNNEL_ROOF = 12.1       # underside of the roofs, unchanged
END_TRIM = 0.65          # cut the round ends of the end roofs back to where the tunnel walls start
MESH_TOL = 0.05


def box(x, y, z):
    return Pos(x[0], y[0], z[0]) * Box(x[1] - x[0], y[1] - y[0], z[1] - z[0], align=(Align.MIN,) * 3)


def biggest(shape):
    return max(shape.solids(), key=lambda s: s.volume)


def build():
    base, strap = sorted((Solid(s) for s in Mesher().read(str(STL))[0].shells()), key=lambda s: -s.volume)
    b = base.bounding_box()
    floor = box((b.min.X - 1, b.max.X + 1), TUNNEL_Y, (TUNNEL_FLOOR, 11.0))
    new = base - floor
    for x in ((b.min.X - 1, b.min.X + END_TRIM), (b.max.X - END_TRIM, b.max.X + 1)):
        new -= box(x, (b.min.Y - 1, b.max.Y + 1), (TUNNEL_ROOF - 0.01, b.max.Z + 1))
    return base, biggest(new), strap


def mesh_xml(shape, centre):
    v, t = shape.tessellate(MESH_TOL, 0.2)
    ids = {}                 # join corners shared by neighbouring triangles, so the slicer sees one closed surface
    at = [ids.setdefault(tuple(round(q, 4) + 0.0 for q in (p.X-centre.X, p.Y-centre.Y, p.Z-centre.Z)), len(ids)) for p in v]
    t = [q for q in ([at[i] for i in tri] for tri in t) if len(set(q)) == 3]
    V = "\n".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in ids)
    T = "\n".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in t)
    return f"<mesh><vertices>{V}</vertices><triangles>{T}</triangles></mesh>"


if __name__ == "__main__":
    base, new, strap = build()
    both = Compound([new, strap])
    old_c = Compound([base, strap]).bounding_box().center()
    OUT.mkdir(exist_ok=True)
    with zipfile.ZipFile(PROJECT) as src, zipfile.ZipFile(OUT / "cable_management_strong_v2.3mf", "w", zipfile.ZIP_DEFLATED) as dst:
        for n in src.namelist():
            data = src.read(n)
            if n.startswith("3D/Objects/"):
                data = re.sub(r"<mesh>.*</mesh>", lambda _: mesh_xml(both, old_c), data.decode(), flags=re.S).encode()
            dst.writestr(src.getinfo(n), data, zipfile.ZIP_DEFLATED)   # keeps the dates, so reruns give the same file
    for name, s in (("base before", base), ("base after", new), ("strap", strap)):
        b = s.bounding_box()
        print(f"{name}: {b.size.X:.2f} x {b.size.Y:.2f} x {b.size.Z:.2f} mm, {s.volume:.0f} mm3, valid {s.is_valid}, solids {len(s.solids())}")
