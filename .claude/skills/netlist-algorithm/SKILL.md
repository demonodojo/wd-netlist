---
name: netlist-algorithm
description: Technical reference for the netlist reconstruction algorithm in wd-netlist (extraction, endpoint snapping, union-find grouping, label association, parameters, known over-merging limitation, and roadmap). Use when modifying the pipeline, tuning parameters, or implementing wire-vs-decoration / junction-dot detection.
---

# Netlist reconstruction — algorithm reference

How `wd-netlist` turns a vector PDF page into connectivity groups (nets) with
attached labels. For project setup/usage, read the **`wd-netlist`** skill first.

## Pipeline

```
PDF page
  └─ extract.py  : get_drawings() -> line Segments (+ width/color)
  │                get_text("words") -> Words (text + bbox)
  └─ netlist.py  : 1) filter segments (min length, optional max width)
  │                2) snap endpoints to a grid (snap_tol)
  │                3) union-find: union both endpoints of each segment
  │                4) group segments by root -> Net (nodes, segment_count)
  │                5) index all nodes in a SpatialGrid (cell = label_tol)
  │                6) attach each Word to the nearest net within label_tol
  └─ Netlist     : nets + unmatched_labels + stats()
```

### Key data structures (`models.py`)

- `Segment(p1, p2, width, color)` — one straight line; `length_sq()` helper.
- `Word(text, x0, y0, x1, y1)` — token with bbox; `center` property.
- `Net(id, nodes, segment_count, labels, representative)`.
- `Netlist(nets, unmatched_labels, segment_count, word_count)` — `stats()`,
  `labeled_nets()`.

### Geometry (`geometry.py`)

- `UnionFind` — disjoint-set with path compression.
- `snap(pt, tol)` — quantize a point to a `tol` grid so near-touching endpoints
  collapse to the same node (the heart of connectivity detection).
- `SpatialGrid(cell)` — bucket points into cells; `nearest_within(pt, radius)`
  checks the 3×3 neighbouring cells. Keeps label association near O(n) instead of
  O(words × nodes).

## Parameters (and how to tune)

| Param | Default | Effect |
|---|---|---|
| `snap_tol` | 1.5 pt | Larger merges more endpoints (fewer, bigger nets); too large fuses unrelated wires. |
| `label_tol` | 10 pt | Max label↔node distance to attach a label; raise if labels sit far from wires. |
| `min_seg_len` | 0.3 pt | Drops micro-segments (noise / rendering artifacts). |
| `max_width` | None | Keep only strokes ≤ width (filter thick symbol outlines / frame). |
| `include_rects` | False | Add rectangle edges as wires; usually off (boxes are decoration). |
| `junctions` | None | List of junction-dot points (`extract_junctions`). When set, enables **junction semantics** (see below): crossings without a dot don't merge. |
| `decoration_density` | None | Nodes/pt² threshold; nets ≥ `DECORATION_MIN_NODES` (100) and ≥ this density are flagged `is_decoration` and dropped from `labeled_nets()`. |

Start tuning with `snap_tol` (connectivity granularity); enable `junctions` to
stop crossing over-merge and `decoration_density` to drop illustrations, measuring
the net-size distribution from `stats()`. With `junctions` on, raise `min_seg_len`
(e.g. 1.0–1.5) to drop sub-pixel noise stubs that no longer get absorbed into
neighbouring nets (on the reference WD this collapses ~4.6k single-node nets to ~9
while losing almost no labels).

## Over-merging — mitigated (roadmap #1 + #2, opt-in)

Naive union-find unions everything that geometrically touches, so **component
boxes and shared buses collapse distinct signals into a few huge nets** (legacy
default on the reference WD: largest net ~921 nodes / 69 labels). Two opt-in
mechanisms address this; both default off so legacy behaviour is preserved.

- **Junction semantics** (`junctions=`, CLI `--junctions`): builds union-find over
  *segment indices* and gates cross-segment merges at each shared node — merge on
  a junction dot, a T-joint (degree 3), a continuation/corner (degree 2), or a
  collinear-opposite pair (degree ≥4); a plain 4-way crossing without a dot does
  **not** merge. A second pass merges *dotted* T-taps where a wire ends on the
  interior of another (no shared node). On the reference WD this drops the largest
  net 921 → 195 with no false mega-merge. See `_union_with_junctions` /
  `_union_tee_taps` in `netlist.py` and `extract_junctions` in `extract.py`.
- **Decoration filter** (`decoration_density=`, CLI `--decoration-density`): flags
  dense illustration blobs (`Net.node_density`) and excludes them from labeled
  output.

**Caveat:** the T-tap pass is intentionally **dot-gated** — on the reference WD
there are ~3.9k endpoints lying on a segment interior but only ~413 junction dots,
so most "taps" are incidental touches (connector outlines, symbols) that would
re-create the over-merge if merged. Dot-less interior T-taps therefore stay split
(conservative). Junction-dot detection (`extract_junctions`) keys on small filled
blobs; documents that draw dots differently may need its `max_size` tuned.

## Roadmap (priority order)

1. ~~**Wire vs decoration.**~~ *Done (opt-in).* `decoration_density` flags dense
   illustration nets via node density. Note: this PDF has **no OCG layers** and
   stroke width does not separate wires from illustration, so density (not
   width/color/layer) is the working signal here. A width/color histogram helper
   is still worth adding for documents where width *does* separate.
2. ~~**Junction semantics.**~~ *Done (opt-in).* See above. Remaining work:
   point-on-interior T-taps without a dot, and tuning dot detection per document.
3. **Terminal/pin model.** Associate labels to connector pins (ordered along a
   connector body), not just the nearest node, to emit `connector.pin — wire — connector.pin`.
4. **Netlist export.** Emit a normalized graph (nodes = terminals/pins,
   edges = wires with color/gauge) as JSON; this is what an LLM should consume.
5. **Hybrid vision.** Combine the deterministic topology with LLM vision over
   image crops for symbols/annotations the geometry can't capture.

## Testing approach

Tests live in `tests/test_netlist.py` and use **synthetic** `Segment`/`Word`
objects — no PDF, no network. When adding pipeline features:

- Add unit tests with hand-built geometry that assert net counts, merges and label
  attachment (e.g. "two crossing wires without a dot stay as two nets").
- Keep PDF-specific code in `extract.py` out of the core tests; if you must test
  extraction, mock `fitz`.

## PyMuPDF notes (`get_drawings`)

Each drawing dict has `items` (e.g. `("l", Point, Point)`, `("re", Rect)`,
`("c", p1, p2, p3, p4)` beziers), plus `width`, `color`, `fill`. We currently
consume `"l"` (and optionally `"re"`); **beziers/curves are ignored** — revisit if
a diagram routes wires as curves. `get_text("words")` returns
`[x0, y0, x1, y1, word, block, line, word_no]`.
