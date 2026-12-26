"""Fit calibration: printed clearance gauge + laser kerf / slot-fit sheet.

Run: uv run python models/fit_test/fit_test.py

PRINT (out/fit_test_plate.*, out/fit_test_peg.*)
  A plate with a row of round holes and a row of square holes, each sized
  nominal + 2*clearance, plus one peg that is round on one end and square on the
  other. Clearance is the gap PER SIDE (what CLAUDE.md's "fit clearance" means).
  Labels are clearance in hundredths of a mm ("25" = 0.25 mm per side).
  Try the peg in each hole: note the smallest label that slides freely (slip fit)
  and the smallest that goes in with force (press fit). Print plate flat, peg
  standing on its square end, at your normal settings.

LASER (out/fit_test_laser.svg / .dxf)  red = cut, blue = engrave
  * Kerf frame: a window holding 10 strips. Push the strips hard to one side and
    measure the gap left at the other side: kerf = gap / 11.
  * Slot comb: slots of width SHEET_T + offset (label = offset in hundredths).
    Push one of the loose squares into each slot to find the snug one.
  * Two 30 mm squares: also a kerf cross-check, kerf = 30 - measured width.
"""
import warnings
from pathlib import Path

from build123d import (
    Align, Axis, Box, BuildPart, BuildSketch, ColorIndex, Compound, Cylinder, ExportDXF,
    ExportSVG, Line, Locations, Mode, Polyline, Pos, Rectangle, Text, Unit,
    chamfer, export_step, export_stl, extrude, fillet,
)

# --- print gauge parameters (mm) ---
PEG_D = 10.0                 # nominal peg size (diameter and square side)
CLEARANCES = [0.0, 0.10, 0.15, 0.20, 0.25, 0.30, 0.40]   # per side
PLATE_T = 5.0
PITCH = 16.0                 # hole centre spacing
MARGIN = 6.0                 # plate edge to hole edge
ROW_GAP = 9.0                # vertical space between the rows (room for labels)
LABEL_SIZE = 4.5
LABEL_DEPTH = 0.6            # debossed into the top face
EF_CHAMFER = 0.4             # elephant-foot relief on bed-side hole edges and peg ends
PEG_END_H = 7.0              # length of each end (round / square)
PLATE_CORNER_R = 3.0

# --- laser parameters (mm) ---
SHEET_T = 3.0                # nominal sheet thickness (measure yours and set it)
SLOT_OFFSETS = [-0.20, -0.15, -0.10, -0.05, 0.0, 0.05, 0.10]
SLOT_DEPTH = 12.0
SLOT_PITCH = 12.0
COMB_H = 22.0
STRIPS = 10
STRIP_W = 5.0
STRIP_L = 20.0
FRAME_BORDER = 6.0
SQUARE = 30.0
ENGRAVE_SIZE = 3.0
GAP = 4.0                    # spacing between laser parts

OUT = Path(__file__).resolve().parents[2] / "out"


# ---------------------------------------------------------------- print gauge
def _label(c: float) -> str:
    return f"{round(c * 100):d}"


def make_plate():
    n = len(CLEARANCES)
    xs = [(i - (n - 1) / 2) * PITCH for i in range(n)]
    hole_max = PEG_D + 2 * max(CLEARANCES)
    length = (n - 1) * PITCH + hole_max + 2 * MARGIN
    width = 2 * hole_max + ROW_GAP + 2 * MARGIN
    y_round = (hole_max + ROW_GAP) / 2
    y_square = -y_round

    with BuildPart() as plate:
        Box(length, width, PLATE_T, align=(Align.CENTER, Align.CENTER, Align.MIN))
        fillet(plate.edges().filter_by(Axis.Z), radius=PLATE_CORNER_R)
        for x, c in zip(xs, CLEARANCES):
            with Locations((x, y_round, 0)):
                Cylinder(PEG_D / 2 + c, PLATE_T, align=(Align.CENTER, Align.CENTER, Align.MIN),
                         mode=Mode.SUBTRACT)
            with Locations((x, y_square, 0)):
                Box(PEG_D + 2 * c, PEG_D + 2 * c, PLATE_T,
                    align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)
        # elephant-foot relief: chamfer every edge on the bed (holes and outline)
        chamfer(plate.edges().filter_by_position(Axis.Z, 0, 0), EF_CHAMFER)
        # labels between the rows, debossed into the top
        with BuildSketch(Pos(0, 0, PLATE_T)):
            for x, c in zip(xs, CLEARANCES):
                with Locations((x, 0)):
                    Text(_label(c), LABEL_SIZE)
        extrude(amount=-LABEL_DEPTH, mode=Mode.SUBTRACT)
    return plate.part


def make_peg():
    with BuildPart() as peg:
        Box(PEG_D, PEG_D, PEG_END_H, align=(Align.CENTER, Align.CENTER, Align.MIN))
        with Locations((0, 0, PEG_END_H)):
            Cylinder(PEG_D / 2, PEG_END_H, align=(Align.CENTER, Align.CENTER, Align.MIN))
        bottom = peg.edges().filter_by_position(Axis.Z, 0, 0)
        top = peg.edges().filter_by_position(Axis.Z, 2 * PEG_END_H, 2 * PEG_END_H)
        chamfer(bottom + top, EF_CHAMFER)
    return peg.part


# ---------------------------------------------------------------- laser sheet
def _rect_wire(x0, y0, w, h):
    return Polyline((x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h), close=True)


def _text(s, x, y, size=ENGRAVE_SIZE):
    """Engrave text centred on (x, y), as faces."""
    with BuildSketch() as sk:
        with Locations((x, y)):
            Text(s, size)
    return sk.sketch.faces()


def make_laser():
    cut, engrave = [], []

    # kerf frame: outer rect, window, and STRIPS-1 internal cut lines
    win_w, win_h = STRIPS * STRIP_W, STRIP_L
    fw, fh = win_w + 2 * FRAME_BORDER, win_h + 2 * FRAME_BORDER + 6
    cut.append(_rect_wire(0, 0, fw, fh))
    wx, wy = FRAME_BORDER, FRAME_BORDER + 6
    cut.append(_rect_wire(wx, wy, win_w, win_h))
    for i in range(1, STRIPS):
        x = wx + i * STRIP_W
        cut.append(Line((x, wy), (x, wy + win_h)))
    engrave += _text(f"KERF = GAP / {STRIPS + 1}   T={SHEET_T:g}", fw / 2, FRAME_BORDER / 2 + 3)

    # slot comb, to the right of the frame
    n = len(SLOT_OFFSETS)
    cx0 = fw + GAP
    cw = (n + 1) * SLOT_PITCH
    pts = [(cx0, 0), (cx0 + cw, 0), (cx0 + cw, COMB_H)]
    for i in reversed(range(n)):
        sx = cx0 + (i + 1) * SLOT_PITCH
        hw = (SHEET_T + SLOT_OFFSETS[i]) / 2
        pts += [(sx + hw, COMB_H), (sx + hw, COMB_H - SLOT_DEPTH),
                (sx - hw, COMB_H - SLOT_DEPTH), (sx - hw, COMB_H)]
    pts.append((cx0, COMB_H))
    cut.append(Polyline(*pts, close=True))
    for i, off in enumerate(SLOT_OFFSETS):
        sx = cx0 + (i + 1) * SLOT_PITCH
        engrave += _text(f"{round(off * 100):+d}" if off else "0", sx, (COMB_H - SLOT_DEPTH) / 2)

    # two loose squares, also the tabs for the slot comb
    sy = max(fh, COMB_H) + GAP
    for k in range(2):
        x0 = k * (SQUARE + GAP)
        cut.append(_rect_wire(x0, sy, SQUARE, SQUARE))
        engrave += _text(f"{SQUARE:g}", x0 + SQUARE / 2, sy + SQUARE / 2)
    return cut, engrave


def export_laser(cut, engrave, stem):
    svg = ExportSVG(unit=Unit.MM, line_weight=0.1)
    svg.add_layer("cut", line_color="red", fill_color=None)
    svg.add_layer("engrave", line_color=None, fill_color="blue")
    svg.add_shape(cut, layer="cut")
    svg.add_shape(engrave, layer="engrave")
    svg.write(str(OUT / f"{stem}.svg"))

    dxf = ExportDXF(unit=Unit.MM)
    # ACI colours: LightBurn maps DXF layers by AutoCAD colour index
    warnings.filterwarnings("ignore", "ExportDXF ColorIndex", DeprecationWarning)
    dxf.add_layer("cut", color=ColorIndex.RED)
    dxf.add_layer("engrave", color=ColorIndex.BLUE)
    dxf.add_shape(cut, layer="cut")
    dxf.add_shape(engrave, layer="engrave")
    dxf.write(str(OUT / f"{stem}.dxf"))


# ---------------------------------------------------------------- main
def _report(name, shape):
    bb = shape.bounding_box()
    print(f"{name}: {bb.size.X:.2f} x {bb.size.Y:.2f} x {bb.size.Z:.2f} mm, "
          f"z={bb.min.Z:.2f}..{bb.max.Z:.2f}, volume {shape.volume / 1000:.2f} cm^3, "
          f"valid {shape.is_valid}")


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    plate, peg = make_plate(), make_peg()
    _report("plate", plate)
    _report("peg", peg)
    for name, part in (("fit_test_plate", plate), ("fit_test_peg", peg)):
        export_step(part, str(OUT / f"{name}.step"))
        export_stl(part, str(OUT / f"{name}.stl"))

    cut, engrave = make_laser()
    bb = Compound(cut).bounding_box()
    print(f"laser sheet: {bb.size.X:.1f} x {bb.size.Y:.1f} mm, "
          f"{len(cut)} cut paths, {len(engrave)} engrave faces")
    export_laser(cut, engrave, "fit_test_laser")
    print(f"exported to {OUT}")

    import socket
    with socket.socket() as sk:  # only push to OCP CAD Viewer if it's running
        if sk.connect_ex(("127.0.0.1", 3939)) == 0:
            from ocp_vscode import show
            show(plate, peg.translate((0, -60, 0)))
