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
  │                5) index all segment *bodies* in a SegmentGrid (cell = label_tol)
  │                6) attach each Word to the net of the nearest segment body
  │                   within label_tol (point-to-segment, not point-to-endpoint)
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
  checks the 3×3 neighbouring cells. Keeps point queries near O(n).
- `SegmentGrid(cell)` — same idea but over line **segments** (registered in every
  cell their length crosses); `nearest_within(pt, radius)` returns the payload of
  the nearest *segment body* via point-to-segment distance. Used for label
  association: labels sit mid-wire, far from endpoints, so attaching to the
  nearest endpoint node drops most of them (on the reference WDs this roughly
  halved the unmatched-label count). Distance-to-segment ≤ distance-to-endpoint,
  so body association is strictly more correct than node association.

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
boxes and shared buses collapse distinct signals into a few huge nets** (the
`--legacy` pass on the reference WD: largest net ~921 nodes / 69 labels). Two
mechanisms address this. In the **library**, `build_netlist` still defaults them
off (`junctions=None`, `decoration_density=None`) for backward compatibility; the
**CLI enables both by default** (largest net drops to ~176), and `--legacy`
restores the naive pass.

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
3. ~~**Terminal/pin model.**~~ *Done.* `export.build_terminal_graph` attributes
   each pin to its nearest connector designator and emits connections joining the
   terminals a net touches (one pin per connector), with wire colour from segment
   geometry. Two refinements landed here:
   - **Split designators** (`export.merge_split_designators`): the text layer often
     splits a connector label into a prefix token + number (`CN` + `8`). Left
     split, the prefix is unclassifiable and the number looks like a pin, so the
     connector is never attributed. The merge pairs each prefix in
     `CONNECTOR_PREFIXES` with its nearest axis-aligned numeric token (≤ ~9pt) into
     one `CN8` token before attribution. On ZW this took fully-attributed
     connections 0 → 15.
   - **No `?` cliques**: connection naming now drops terminals with no connector
     (`?.N`); a net grazing many unattributed pin labels otherwise emitted a
     spurious n-way clique. The bench `clean` column counts connections free of
     `?.N` — prefer it to raw `conn`.

   Remaining: pin ordering along the body for connectors that sit close.

   **Measured negative results (don't re-explore blindly):**
   - *Wire colour `null` is mostly inherent, not a bug.* On BBCC all 39 colourless
     connections have **no** wire word within 25pt of any net node (short fuse/relay
     bus links are simply uncoloured). 20/59 with colour is ~correct.
   - *Terminal attribution tie-break is document-dependent.* A pin attaches to the
     **nearest** net node within `label_tol`. Preferring the *largest* nearby net
     instead helps BBCC (real wires > pin stubs: 58→66 connections) but wrecks ZW
     (15→7: there connectors are drawn as line-segment outlines forming big nets,
     so "largest" grabs the whole connector outline and collapses its pins). There
     is **no universal winner** — keep `nearest`.
   - *Body (segment) attribution* instead of node attribution gives ZW +1 but
     collapses BBCC (59→18). Not a win.

   The real recall ceiling is **net fragmentation**: on ZW 153 of 185
   single-connector nets are 2–3-node pin stubs; the routing wire that reaches the
   second connector is a *separate* net, so the terminal lands on the stub and no
   connection forms. *Measured:* the stub→nearest-other-net gaps do **not** cleanly
   separate "should connect" from "incidental proximity" — they range from ~1.5pt
   (snap-boundary) to 13–15pt, and the neighbours are themselves 2-node stubs in
   the dense connector-outline zones that junction semantics keeps split *on
   purpose*. A geometric fragment-bridge therefore re-creates the very over-merge
   junctions prevent. **Conclusion: closing this recall gap is a job for the
   hybrid-vision step (#5), not more geometry** — the safe geometric wins are
   already taken.
4. ~~**Netlist export.**~~ *Done.* `export.build_normalized` + CLI `--export`:
   labels classified (pins/wires/connectors/signals/...), nodes + terminals +
   connections (net → set of terminals + wire colour/gauge) as JSON for an LLM.
5. ~~**Hybrid vision.**~~ *Done.* CLI `--vision-bundle DIR`: normalized netlist +
   one crop PNG per connector + `index.json` (`export.build_vision_index`,
   `extract.render_clips`). An LLM reads each crop to resolve component type,
   pin→signal, unlabeled wire colour, annotations. The crop bbox is widened by
   `connector_label_points` to frame the signal/wire **annotations** around the
   connector (not just the pin row) — otherwise the crop cut off the very text
   (e.g. CN9: "WATER VALVE (+) (-) A" beside pin 4) the LLM needs. This is the
   route to the remaining recall gap (see roadmap #3's measured negative results):
   combine a geometric connection (`CN36.2 — CN9.4`) with the crop-resolved signal
   to get a semantic edge. Each index entry also carries a cheap `type`
   (`relay`/`fuse`/`connector`) from `infer_component_type`: DIN-72552 relay coil
   pins **85 & 86** co-occurring is a robust relay signature; an `F`-prefixed
   designator is a fuse. This survives name-attribution noise — verified on ZW
   where the relays are split designators `RL`+`1`; before `RL` joined
   `CONNECTOR_PREFIXES` their coil pins were mis-grabbed by a nearby `CN3`, and
   adding it both recognised RL1–RL3 *and* pulled the coil pins off CN3 (a rare
   case where the pin→connector fix is geometric and safe — generally it is not;
   designators sit offset from their interleaved pin rows, so euclidean
   nearest-designator mis-ranks and the disambiguation is a vision job).

## Semantic resolution (hybrid vision, end-to-end)

The geometry emits edges as bare terminals (`CN9.4`). `--vision-bundle` writes
`prompts.json` — one `build_resolution_prompt` question per connector ("read the
signal beside each pin"). A vision model answers them into a resolution map
`{connector: {pin: signal}}`; `--resolve map.json` runs `apply_resolution` to merge
it into the **semantic netlist**: each edge gains its terminals' resolved signals
and a derived `name` (the shared signal, or the distinct ones joined). Both
functions are **pure / unit-tested** (no model call) — the model is the only
non-deterministic piece, kept entirely outside the library.

Demonstrated on ZW (resolving CN9 + CN36 from their crops): 8/15 edges named, and
crucially `CN36.12[VCC+30] — CN9.5[VCC+30]` and `CN36.10[GND] — CN9.7[GND]` resolve
to the **same** signal at both ends — a cross-check that *corroborates* the
geometric connection. A mismatch (different signal each end) flags the pin→connector
mis-attribution that geometry can't fix (see roadmap #3/#5). This is the lever for
the remaining recall/correctness gap: stop adding geometry, resolve + audit with
vision.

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
