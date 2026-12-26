"""Parametric open-top storage bin with optional dividers.

Run: uv run python models/storage_bin/storage_bin.py
"""
from pathlib import Path

from build123d import (
    Axis, Box, BuildPart, Locations, Mode, export_step, export_stl, fillet, offset,
)

# --- parameters (mm) ---
LENGTH = 120.0
WIDTH = 80.0
HEIGHT = 50.0
WALL = 1.6           # walls and floor (uniform shell)
CORNER_R = 4.0       # outer vertical corner radius
DIVIDERS_X = 2       # dividers across the length (0 = none)
DIVIDER_T = 1.2

OUT = Path(__file__).resolve().parents[2] / "out"


def make_bin():
    with BuildPart() as part:
        Box(LENGTH, WIDTH, HEIGHT)  # centred on origin
        fillet(part.edges().filter_by(Axis.Z), radius=CORNER_R)
        # hollow it out, leaving the top open
        top = part.faces().sort_by(Axis.Z)[-1]
        offset(amount=-WALL, openings=top)
        # dividers
        if DIVIDERS_X:
            pitch = (LENGTH - 2 * WALL) / (DIVIDERS_X + 1)
            xs = [-(LENGTH / 2 - WALL) + pitch * (i + 1) for i in range(DIVIDERS_X)]
            with Locations(*[(x, 0, -0.5) for x in xs]):  # sit on floor, 1 mm below rim
                Box(DIVIDER_T, WIDTH - WALL, HEIGHT - 1.0, mode=Mode.ADD)
    # put it on the bed
    return part.part.translate((0, 0, HEIGHT / 2))


if __name__ == "__main__":
    b = make_bin()
    bb = b.bounding_box()
    print(f"size: {bb.size.X:.2f} x {bb.size.Y:.2f} x {bb.size.Z:.2f} mm, z={bb.min.Z:.2f}..{bb.max.Z:.2f}")
    print(f"volume: {b.volume / 1000:.1f} cm^3, valid: {b.is_valid}")
    OUT.mkdir(exist_ok=True)
    export_step(b, str(OUT / "storage_bin.step"))
    export_stl(b, str(OUT / "storage_bin.stl"))
    print(f"exported to {OUT}")
    import socket
    with socket.socket() as sk:  # only push to OCP CAD Viewer if it's running
        if sk.connect_ex(("127.0.0.1", 3939)) == 0:
            from ocp_vscode import show
            show(b)
