# 3D modeling workspace (3D printing + laser cutting)

## Tooling
- **build123d** (Python CAD, OpenCascade kernel) is the primary modeling tool. Env managed by `uv`: run scripts with `uv run python models/<part>/<part>.py`.
- **build123d MCP** (`build123d` in `.mcp.json`): use for iterating and rendering previews. Once a design works, save it as `models/<part>/<part>.py`; the MCP session is scratch space.
- **FreeCAD** (Flatpak, `flatpak run org.freecad.FreeCAD`) + **freecad MCP** (`freecad` in `.mcp.json`): for manual inspection/touch-ups and drawings. Requires FreeCAD open, "MCP Addon" workbench selected, "Start RPC Server" clicked.
- **Inkscape** (Flatpak, `flatpak run org.inkscape.Inkscape`): 2D vector work for laser art/engraving/text. CLI export works headless.
- **OrcaSlicer** (Flatpak, `com.orcaslicer.OrcaSlicer`): slicer for printing. Hand it the 3MF or STEP from `models/<part>/`.
- **LightBurn** runs under Wine: laser control. Hand it SVG or DXF from `models/<part>/laser/`. Keep cut lines and engrave fills on separate layers/colours.
- Live viewer: OCP CAD Viewer VS Code extension (`ocp_vscode` is installed in the venv); scripts call `show()` when it's running.

## Conventions
- Units: millimetres. Origin: part sits on Z=0, centred in XY.
- Every model is a parametric script, `models/<part>/<part>.py`, with dimensions as named constants at the top.
- Scripts export to `out/`: STEP + 3MF/STL for printing, DXF/SVG for laser. They are then filed under `models/<part>/` (see Files).
- Verify each model by printing its bounding box (and volume where useful), and by looking at a render.

## Printed-part workflow (required, interactive)
Applies to every request to design, change, slice or open a printed part, by any agent. Hooks in `.claude/settings.json` block slicing, opening a part in Orca, and finishing with a changed part until this is done. Don't work around a block; do the missing step or ask the user. Skip it for laser-only parts and questions.

1. **Ask first**, before modelling or slicing, with AskUserQuestion. Skip anything the user already answered or that is in `models/<part>/part.json`; confirm the saved answers if the use has changed.
   1. **Material:** which one they have or want to use. This comes first because it affects walls, clearances and settings.
   2. **Typical use:** where it lives, what it holds, heat, sun, water, flexing, knocks.
   3. **Strength:** whether they want it checked and optimised. Many parts don't need it. If yes, ask what it must hold and how it is mounted.
   4. **Fit:** whether any piece slides, clips, screws or presses into another piece or a real object, and how: loose, sliding, snug or press. For real objects, ask for caliper measurements.
   Never guess these answers. A subagent can't ask, so it returns the questions to the main agent.
2. **Recommend a material** for that use, with the reason, and say so if their choice is a poor fit. The user decides.
   - PLA: stiff, easy, indoor; softens around 55-60 C and creeps under constant load. PETG: tougher, handles warmth (about 70-75 C), clips and damp places. ABS: heat (about 95 C), needs an enclosure. ASA: like ABS, for sun and outdoors. TPU: flexible, grips and bumpers. These are typical values; check the spool.
3. **Save the answers:** `python3 tools/gate.py intake <part> --material PETG --use "..." --strength yes|no [--load "30 N up on one post"] --fit no|"strap, sliding"`
4. **Design**, then show a render and get the user's OK on the shape.
5. **Strength, only if they said yes:** `uv run python tools/strength_check.py FILE --load <box> --force <Fx,Fy,Fz> [--fix <box>] [--material PLA]`. Run it with only the file to get the bounding box; `--help` explains the boxes. 10 N is about 1 kg. Limits are typical, not measured on this printer, so report estimates. Prefer STEP: STL/3MF models use blocks and are rough on thin walls.
6. **Fit, only if pieces must fit:** `uv run python tools/fit_check.py FILE [FILE2] --fixed 0 --moving 1 --move dx,dy,dz [--slide x-129] --fit loose|sliding|snug|press`. Run it with only the file to list the bodies. It slides one piece through the other with heights rounded to whole layers, and needs 0.4 / 0.25 / 0.1 / 0 mm per side. Use loose for sliding pieces over 80 mm. It does not model bridge sag, blobs or warping, so for a tight or long fit, offer a short test piece first.
7. **Supports, always:** `uv run python tools/support_check.py FILE`. It lists each overhang, whether it needs support, the type, where, and how hard removal is. Tell the user in plain words, then:
   - First avoid them: turn the part, use a 45 degree chamfer, or split it. Weigh this against layer direction if strength matters.
   - Bridges up to 10 mm need none, but their lines must run across the gap. Up to 25 mm, support only if the underside matters; ask.
   - Tree (slim) for small or scattered spots; normal (snug) for wide flat undersides. Build plate only, unless a spot can only be reached from the part.
   - Easy removal: 0.2 mm top gap, 2 interface layers, 0.2 mm interface spacing, about 0.35 mm side gap. If PLA and PETG are both loaded, offer the other one as interface with a 0 mm gap.
   - Never put supports in sliding gaps, threads or trapped cavities; change the design instead.
8. **Print simulation, always:** `uv run python tools/print_check.py FILE`. Use the Orca `.3mf` if there is one. Before running any check on a project saved from Orca, run `python3 tools/scrub.py FILE.3mf`: Orca stores the printer's serial number in it, and blanking it later voids the checks. It finds lines printed on air, long bridges, nozzle collisions, moves off the bed and excess flow; not warping, heat, sagging or the head's full shape.
   - **Brim, only where the shape needs it:** 5 mm on pieces that are long and thin (over 80 mm long, under 10 mm wide), tall on a small foot (over 25 mm high and over 3 times its narrow side), ABS or ASA, or over 150 mm long with square corners. Not on other wide, flat PLA or PETG pieces. Set it per piece, so export pieces with different needs as separate objects. If pieces must fit, use an outer brim with a 0.1 mm gap and tell the user to trim it smooth. Set it before opening the project in Orca, and list changed settings in `different_settings_to_system`, or Orca ignores them. `final_check.py` fails a slice without a needed brim; skip it only if the user says so: `python3 tools/gate.py waive PROJECT.3mf brim "reason"`.
9. **Fix and repeat.** Exit codes: 0 passed, 1 problem, 2 could not judge (never a pass). Explain a remaining problem and ask; only if the user accepts it: `python3 tools/gate.py waive FILE print|strength|fit|supports "reason"`.
10. **Show it in Orca:** open the checked `.3mf` for the user. They click Slice plate and look at the preview, including any warnings Orca shows, which the tools can't see.
11. **Final check of the real slice, always:** save their slice with the `orcaslicer` MCP (`save_gcode`), then run `uv run python tools/final_check.py SLICE.gcode PROJECT.3mf`. It confirms that the slice matches the checked project and printer, and checks collisions, prime tower position, missing supports, needed brims, infill, walls and temperatures. Slice one file at a time: Orca trial slices fail when run together. Tell the user its notes too. Any new slice needs a new check. A pass copies the project and G-code to `print_ready/`.
12. **Clean plate, always, just before printing:** `uv run python tools/plate_photo.py SLICE.gcode` takes a picture with the printer's camera. Look at it, open it for the user, and ask them with AskUserQuestion whether the plate is empty and clean. The picture shows leftovers, not grease or dust, so never decide for them. Save their answer: `python3 tools/gate.py plate SLICE.gcode clear|dirty "..."`. It lasts 30 minutes. If the camera can't be reached, say so; it is not a pass.
13. **Final summary, always, in the chat:** a short table with the printer and nozzle, filament and slot, plate, time and grams, layers, supports, brim, prime tower, infill, and the result of each check (fit, strength, supports, print simulation, real slice, plate photo), or "not needed". Say what the checks can't predict for this part. Then, only if `python3 tools/gate.py ready SLICE.gcode` says READY, end with this line in bold: **Ready to send to printer. All checks pass.** Otherwise say in bold what is outstanding. A hook blocks that line, and any command that sends a file to the printer, until the slice is ready. It can't block the Print button in Orca, so ask the user to wait for that line.
14. **The user approves the final print.** Never send a job to the printer without their explicit OK for that slice.
15. **Afterwards, ask how it came out** (fit, strength, defects) and add it to `models/<part>/notes.md`. Read those notes before changing the part.

## Files
Everything for a part lives in its own folder, `models/<part>/`. Never put part files anywhere else, and never make a separate `parts/` folder. Scripts export to `out/`, an inbox that `tools/organize.py` empties into the part's folder when an agent finishes; it also files anything left loose in the project root or in `models/`. The root holds only project files.
```
models/<part>/<part>.py   parametric source
models/<part>/part.json   the user's answers: material, use, strength, fit
models/<part>/notes.md    print results and lessons
models/<part>/source/     downloads as received (zip, STL); never changed or printed directly
models/<part>/cad/        STEP          models/<part>/mesh/    STL
models/<part>/orca/       Orca 3MF      models/<part>/gcode/   sliced files
models/<part>/laser/      SVG, DXF      models/<part>/images/  previews
print_ready/              vetted files only: the Orca project and G-code of the latest version that passed every check
tools/                    checks, gate, organiser, scrub.py (blanks printer details)
.config/                  the user's printer serial number; never commit it or copy it into other files
```
`print_ready/` is filled only by `tools/final_check.py`, when a slice passes with nothing waived; never copy, edit or save files there by hand. A new version replaces the part's old one. It does not replace the clean-plate photo, which every print still needs. G-code is not committed.
Name files `<part>_<piece>.<ext>` so they are filed correctly. Use lower case and underscores. This repo is shared: `.githooks/pre-commit` refuses Orca projects that contain printer details (enable once per clone with `git config core.hooksPath .githooks`). Credit downloaded models in `THIRD_PARTY.md`, with the link, author and licence; ask the user for them. Commit after a part is finished or changed; Orca projects are versioned as `_v2`, never overwritten.

## Installed for modelling
| Tool | Version | Use |
|---|---|---|
| build123d (+ OCP 8.0) | 0.14.0 | parametric CAD in Python (in `.venv`, run with `uv run`) |
| ocp-vscode | 4.4.0 | live 3D viewer in VS Code |
| ezdxf, svgpathtools, svgelements, svgwrite, ocpsvg | - | DXF/SVG for the laser |
| lib3mf, numpy, scipy | - | 3MF files, maths |
| FreeCAD | 26.3.0 | manual edits, drawings; its Flatpak also has gmsh 4.15 (meshing), CalculiX 2.23 and Elmer (simulation) |
| OrcaSlicer | 2.5.4 | slicing |
| Inkscape | 1.4.4 | laser artwork |
| LightBurn (Wine) | - | laser control |

| MCP server | Use it for | Needs |
|---|---|---|
| `build123d` | building, measuring, rendering and repairing CAD; first choice for modelling | nothing |
| `freecad` | touch-ups, drawings, FEM in the FreeCAD window | FreeCAD open, RPC server started |
| `orcaslicer` | reading and changing live slicer settings, reading the user's slice | Orca open, OrcaSlicer MCP plugin active; it cannot slice or load models |

Skills: `/print-part` (starts the workflow above), `b123d-modeling` (new parts), `b123d-edit` (changes), `b123d-repair` (broken solids).

## Shop settings (fill in / correct these)
- Printer: Flashforge Creator 5 Pro, 0.4 mm nozzle, 256 x 256 mm bed (from the Orca profile). `tools/print_profile.json` holds the settings used for trial slices; update it when the usual settings change.
- Fit clearance between mating printed parts: 0.25 mm per side (default until tested; `tools/fit_check.py` uses it for sliding fits)
- Min wall: 1.2 mm (3 perimeters at 0.4 mm)
- Laser: TODO (model, bed size)
- Laser kerf: TODO (measure; typical 0.1–0.2 mm on plywood/acrylic)
- Sheet stock: TODO (e.g. 3 mm plywood, actual measured thickness)
