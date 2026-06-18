---
name: netlist-fix-plan
description: Turn a netlist validation failure report (from the netlist-validate skill) plus the diagram crops into a prioritized plan of code changes to the wd-netlist pipeline that would prevent those failures. Use after netlist-validate has produced a <stem>.out/validation.json, when you want a concrete remediation plan (it analyzes and plans — it does not apply edits).
---

# netlist-fix-plan — failures → code-change plan

Reads a validation failure report and the diagram crops, maps each failure to its
**root cause in the pipeline**, and produces a **prioritized plan of code
changes** that would prevent it. It analyzes and plans; it does **not** edit code
(hand the plan to the user / to plan mode to implement).

Read the `netlist-algorithm` skill first — its **Roadmap** is the menu of fixes
this plan should draw from.

## Inputs

- `<stem>.out/validation.json` — the failure report from the `netlist-validate`
  skill (see that skill for the schema).
- `<stem>.work/net<ID>.png` crops referenced by the report (Read them — the image
  is the ground truth for judging a proposed fix).
- The pipeline source:
  [src/wd_netlist/netlist.py](src/wd_netlist/netlist.py) (filter → union-find →
  group → label association),
  [src/wd_netlist/extract.py](src/wd_netlist/extract.py) (segments/words + stroke
  width/color),
  [src/wd_netlist/geometry.py](src/wd_netlist/geometry.py) (UnionFind, snap,
  SpatialGrid).

## Procedure

### 1. Load and group the failures
Read `<stem>.out/validation.json`. Group `failures` by `category` and count them.
Read the crop image for each distinct failure so the plan is grounded in what the
diagram actually shows.

### 2. Map each category to a root cause and a fix
Use this mapping as the starting point (refine against the actual code):

| failure category | root cause in pipeline | candidate fix (roadmap item) |
|---|---|---|
| `over-merge`, `false-merge-at-crossing` | union-find unions *any* snapped shared endpoint, including plain crossings | **Junction semantics** (roadmap #2): only union at detected junction dots / T-joints, not at 4-way crossings |
| `decoration-as-wire` | no wire-vs-decoration filter; frame/boxes/hatching enter as segments | **Wire vs decoration** (roadmap #1): filter by stroke `width`/`color` (already on `Segment`), exclude the frame; add a width/color histogram helper to pick thresholds |
| `mislabel` | nearest-node association ignores connector pin structure | **Terminal/pin model** (roadmap #3): associate labels to ordered connector pins, not just nearest node |
| `missing-net` / `split` | curves (`"c"`) ignored; snap_tol too small for a real gap | revisit bezier handling in `extract.py`; reconsider `snap_tol` |

### 3. Write the change plan
Produce `<stem>.out/fix-plan.md` with:
- **Summary**: failure counts per category, and which root causes dominate.
- **Prioritized changes**: ordered by (failures addressed × confidence ÷ effort).
  For each: the root cause, the concrete edit (file + function + what changes),
  the roadmap item it implements, and the risk of regressing currently-correct
  nets.
- **Verification per change**: the **synthetic** unit test to add in
  `tests/test_netlist.py` that would have caught the failure (e.g. "two crossing
  wires with no junction dot stay as two nets"). Tests must not read PDFs or hit
  the network — hand-built `Segment`/`Word` geometry only.
- **Re-validation**: rerun `netlist-validate` on the same PDF after the change
  and confirm the corresponding failures disappear without new ones.

### 4. Report back
Summarise the plan to the user: dominant root cause, the top 1–3 recommended
changes, and the path to `<stem>.out/fix-plan.md`. Do not edit source files.

## Notes
- Prefer changes that reuse what's already captured (`Segment.width`/`color`,
  `Net.bbox`, the `SpatialGrid`) over new infrastructure.
- Keep `extract.py` (PyMuPDF I/O) separate from `netlist.py` (pure logic) so the
  fixes stay unit-testable without a PDF — call this out if a proposed change
  would blur that boundary.
