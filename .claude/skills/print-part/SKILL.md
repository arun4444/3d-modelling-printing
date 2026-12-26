---
name: print-part
description: Start or resume the interactive workflow for a 3D-printed part. Use for any request to design, change, slice, check or print a part, or when printed pieces don't fit.
---
Follow "Printed-part workflow" in CLAUDE.md; it is the only copy of the steps.

1. Find the part in `models/`. Read its `part.json` and `notes.md`. Run `python3 tools/gate.py status FILE` to see what is left.
2. Ask only what is still unknown, in one AskUserQuestion call, in this order: material, typical use, strength (and load), fit. Put your recommended option first with the reason.
3. Save the answers, then work through the steps. Tell the user the result of each check in one plain sentence.
4. Stop for the user three times: to approve the shape, to approve the slice in Orca, and to confirm the plate is clean from the camera picture.
5. After the print, ask how it came out and add it to `notes.md`. If a fit was tight or loose, record the drawn gap, the as-printed gap and what happened.
