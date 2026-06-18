---
name: netlist-validate
description: Validate a reconstructed netlist against the actual wiring diagram by rendering the PDF (full page + per-net crops), visually comparing it to the wd-netlist JSON output, and emitting a structured list of connectivity failures. Use when you want to know whether wd-netlist got a given PDF right, or to produce the failure report that the netlist-fix-plan skill consumes.
---

# netlist-validate — visual validation pipeline

Cross-checks `wd-netlist`'s **deterministic** netlist against the **rendered
diagram** and produces a structured **list of failures**. Read the `wd-netlist`
and `netlist-algorithm` skills first for the tool and the algorithm.

The point: the union-find reconstruction over-merges (component boxes, the page
frame and shared buses fuse distinct signals). Only the image reveals it. This
skill renders the page, renders crops around suspicious nets, and asks *you* (the
vision-capable agent) to judge each one, then writes the verdict to disk.

## Inputs / outputs

- **Input**: a vector WD PDF (e.g. `examples/BBCC07249_WD.pdf`), page number.
- **Output convention** (keep the input folder holding only the PDFs): for
  `<dir>/<stem>.pdf`, write **intermediate** artifacts under `<dir>/<stem>.work/`
  and **final** results under `<dir>/<stem>.out/`. The CLI resolves these for you
  with the `auto` value (e.g. `--render auto`); otherwise build the paths
  yourself (or via `wd_netlist.paths.work_path/out_path`).
  - `<stem>.work/netlist.json` — raw tool output (includes per-net `bbox`).
  - `<stem>.work/full.png` — full-page render.
  - `<stem>.work/net<ID>.png` — one crop per inspected net.
  - `<stem>.out/validation.json` — the failure report (schema below).
  - `<stem>.out/validation.md` — human-readable summary.

## Procedure

### 1. Reconstruct the netlist (JSON)
```bash
uv run wd-netlist <pdf> --page <N> --json > <stem>.work/netlist.json
```
Each net carries `id`, `nodes`, `segments`, `representative`, `bbox`
(`[x0,y0,x1,y1]` in PDF points), and `labels`.

### 2. Render the full page
```bash
uv run wd-netlist <pdf> --page <N> --render auto --render-dpi 150   # -> <stem>.work/full.png
```
Use ~150 dpi for an overview; large pages get big, that's fine. Open it (Read the
PNG) to understand the drawing's structure and the wiring conventions used
(junction dots, harness/legend, connector symbols).

### 3. Pick suspicious nets
From `<stem>.work/netlist.json`, flag nets that show **over-merge signatures**:
- unusually high `nodes` (e.g. the top few by node count, or `nodes` >> median),
- an implausibly large or heterogeneous `labels` set (many unrelated signal
  names / several distinct connector part-numbers in one net),
- a `bbox` that spans a large fraction of the page (a real net is usually local).

Take the top ~5–10 such nets. Also spot-check a couple of small, "clean-looking"
nets as negative controls.

### 4. Render a crop per suspicious net
Use the net's `bbox` as `--clip` (coordinates are in the same space the tool
reports; rotation is handled internally). Add a small margin so context is
visible. High dpi because crops are small:
```bash
uv run wd-netlist <pdf> --page <N> --render <stem>.work/net<ID>.png \
    --clip "x0,y0,x1,y1" --render-dpi 400
```
Read each crop image.

### 5. Judge each net and classify failures
For every inspected net, compare what the image shows against what the netlist
claims, and record any failure using these categories:

| category | meaning |
|---|---|
| `over-merge` | one net actually contains several electrically distinct signals |
| `false-merge-at-crossing` | two wires that merely cross (no junction dot) are unioned |
| `decoration-as-wire` | the page frame / a component box / hatching is treated as wiring |
| `mislabel` | a label is attached to the wrong net (or a net's label set is wrong) |
| `missing-net` / `split` | a real connection is absent, or one signal is split into several nets |

Be concrete: cite what in the image proves it (e.g. "two separate connectors
X12 and X16 with no wire between them are in net 183").

### 6. Write the report
Write `<stem>.out/validation.json` with this schema (the **contract** consumed by
the `netlist-fix-plan` skill):
```json
{
  "pdf": "<path>",
  "page": 0,
  "stats": { "...": "copy of netlist stats" },
  "inspected_net_ids": [183, 231, 120],
  "failures": [
    {
      "category": "over-merge",
      "net_ids": [183],
      "bbox": [x0, y0, x1, y1],
      "crop": "<stem>.work/net183.png",
      "evidence": "Image shows connectors X12 and X16 with no wire joining them, yet both sit in net 183 (804 nodes, 69 labels).",
      "expected": "At least 2 distinct nets",
      "actual": "1 net (id 183)"
    }
  ]
}
```
Also write `<stem>.out/validation.md`: a short prose summary grouped by category
with the failure count and the worst offenders, linking each crop image.

### 7. Report back
Summarise to the user: how many nets inspected, failures per category, and the
top offenders. Point them at `<stem>.out/validation.json`/`.md` and note they can
run `netlist-fix-plan` on it to get a code-change plan.

## Notes
- Coordinates from `--json` are unrotated page (mediabox) points; pass them
  verbatim as `--clip`, the renderer maps rotation for you.
- Keep artifacts beside the PDF (e.g. under `examples/`); they are git-ignored.
- This skill only *reports* failures. It does not change code — that is
  `netlist-fix-plan`'s job.
