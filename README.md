# 3D modelling and printing workspace

Design parts in Python, then make them prove they will print. Models are parametric [build123d](https://github.com/gumyr/build123d) scripts, and [Claude Code](https://claude.com/claude-code) works on them with you: it asks what the part is for, designs it, and runs the checks below.

**The idea:** an AI agent can say a part is fine without checking. Here, [hooks](.claude/settings.json) block it from opening an unchecked part in the slicer, or calling a slice ready, until the checks have passed. Each result is tied to the file's SHA-256 hash, so changing the file voids it. You still approve the shape, confirm the plate is clean and press Print.

| Check | Question it answers |
|---|---|
| `fit_check.py` | Do the pieces still slide together once heights are rounded to whole layers? |
| `strength_check.py` | Does it survive the load, including layers splitting apart? (finite elements) |
| `support_check.py` | Which overhangs need support, and can it be removed? |
| `print_check.py` | Is any line printed on air? Does the nozzle hit the part? (replays the G-code) |
| `final_check.py` | Is the slice you made really the project that was checked? |
| `plate_photo.py` | Is the bed empty? (takes a picture with the printer's camera) |

These are estimates: they don't model warping, heat or sagging, and material strengths are typical values, not measured.

## What you need
Built and tested on Linux only; the tools call OrcaSlicer and FreeCAD through Flatpak.

| Tool | Needed for | Tested with |
|---|---|---|
| git, Python 3, [uv](https://docs.astral.sh/uv/getting-started/installation/) | everything; uv installs the Python packages | Python 3.12, uv 0.13 |
| [Flatpak](https://flatpak.org/setup/) + OrcaSlicer | slicing, print and final checks | 2.5.4 |
| FreeCAD (Flatpak) | strength check (uses its gmsh and CalculiX), manual edits | 26.3.0 |
| [Claude Code](https://claude.com/claude-code) | the guided workflow; the scripts also run without it | |
| [OrcaSlicer MCP plugin](https://github.com/MaxEllis/orcaslicer-mcp#get-started) | letting Claude read your slice | 0.1.33, for Orca 2.5 |
| *Optional:* [FreeCAD MCP addon](https://github.com/neka-nat/freecad-mcp#quick-start) | letting Claude work in FreeCAD | |
| *Optional:* Inkscape, [LightBurn](https://lightburnsoftware.com) (paid) | laser artwork and cutting | 1.4.4 |
| *Optional:* VS Code + OCP CAD Viewer extension | live 3D preview | |

## Set up
```bash
git clone https://github.com/arun4444/3d-modelling-printing.git
cd 3d-modelling-printing
uv sync
git config core.hooksPath .githooks    # stops printer details from being committed
flatpak remote-add --user --if-not-exists flathub https://flathub.org/repo/flathub.flatpakrepo
flatpak install --user flathub com.orcaslicer.OrcaSlicer org.freecad.FreeCAD
```
Try it without Claude or a printer:
```bash
uv run python models/storage_bin/storage_bin.py          # builds STEP and STL in out/
uv run python tools/support_check.py out/storage_bin.step
uv run python tools/print_check.py out/storage_bin.step  # trial slice, needs OrcaSlicer
```
Then run `claude` in this folder, approve the MCP servers from [.mcp.json](.mcp.json), and type `/print-part a wall hook for headphones`.

## Use your own printer
The defaults are for a Flashforge Creator 5 Pro with a 0.4 mm nozzle. For another printer, change:
- `tools/print_profile.json`: the Orca settings for trial slices. Take `Metadata/project_settings.config` out of a `.3mf` you saved (it is a zip file) and blank your serial number, address and keys.
- `make_project()` in `tools/print_check.py`: places the part at X 128, Y 128 and prints with filament slot 3.
- `tools/plate_photo.py`: expects a Flashforge camera on port 8080.
- "Shop settings" in [CLAUDE.md](CLAUDE.md): clearances and wall thickness. Print `models/fit_test` to measure yours.

**Before sharing an Orca project:** Orca saves your printer's serial number inside every `.3mf`. `python3 tools/scrub.py FILE.3mf` blanks it, and the git hook refuses the commit if you forget. Keep your own values in `.config/`, which git ignores.

## What is where
```
models/<part>/   script, notes and exported files of each part
  storage_bin        open bin with dividers; the simplest example
  fit_test           gauge for print clearance and laser kerf
  cable_management   downloaded cable holder, reworked so its strap fits
tools/           the checks, the gate behind the hooks, and the file organiser
print_ready/     only files that passed every check (G-code is not committed)
CLAUDE.md        the full workflow, step by step
```

## Licence
[GPL 3.0](LICENSE) for this repo's own work. The cable holder is based on a download whose licence is **unknown**, and the `b123d-*` skills are Apache 2.0: see [THIRD_PARTY.md](THIRD_PARTY.md).
