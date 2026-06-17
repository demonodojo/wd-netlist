# Fix plan — BBCC07249_WD

From [BBCC07249_WD.validation.json](BBCC07249_WD.validation.json): 6 failures over
5 inspected nets, 1 clean control.

## Summary

| category | failures | nets | dominant root cause |
|---|---|---|---|
| over-merge | 3 | 183, 231, 250 | union-find merges through every shared snapped node |
| false-merge-at-crossing | 1 (covers 183/231/250) | 183, 231, 250 | 4-way crossings unioned like junctions |
| decoration-as-wire | 2 | 120, 166 | component illustrations enter as wire segments |

**Two independent root causes**, both confirmed against the PDF:

1. **No junction semantics.** Wires in the buses are split into segment-per-span,
   so each crossing point is a *shared endpoint* and `build_netlist` unions it
   ([netlist.py:34-36](../src/wd_netlist/netlist.py#L34-L36) builds the UF, the
   implicit merge happens because `snap()` collapses both segments' endpoints to
   the same key at the crossing). A plain 4-way crossing is treated identically
   to a dotted junction. → nets 183, 231, 250.
2. **No wire-vs-decoration filter.** `build_netlist` keeps every segment that
   passes the length/`max_width` test ([netlist.py:27-32](../src/wd_netlist/netlist.py#L27-L32));
   component illustrations (the RTU drawing, the red KN0046143 part) are thousands
   of short strokes that union into one blob. → nets 120, 166.

### What the PDF rules out
- **No OCG layers** (`doc.get_ocgs()` == `{}`) → cannot use PDF layers to split
  illustration from wiring (roadmap #1's preferred signal is absent here).
- **Width does not separate**: 0.5pt dominates (95k of ~127k lines) and mixes
  wires with illustration outlines → `--max-width` is a weak lever, do **not**
  rely on it for decoration.
- **Junction dots exist and are detectable**: 715 filled drawings + 734 `"c"`
  curves — small filled circles are the junction-dot signal for fix #2.
- Beziers are negligible (734) → the `missing-net`-via-curves concern does not
  apply to this document; leave bezier handling as-is.

---

## Prioritized changes
Ordered by (failures addressed × confidence ÷ effort).

### Change A — Decoration filter by net density  *(quick win; do first)*
**Addresses:** decoration-as-wire (nets 120, 166). **Effort:** low.
**Confidence:** high. **Risk:** low.

Real wire nets are sparse and linear (few nodes spread over distance); component
illustrations are a dense blob of many short segments in a small bbox. Classify
post-grouping using data we already have (`Net.bbox` — just added — and
`segment_count`).

- **Where:** [netlist.py](../src/wd_netlist/netlist.py), after nets are built
  (around line 56), before label association.
- **What:** add a `Net.is_decoration` flag (models.py) and a helper in netlist.py
  that sets it when a net's segment density is implausibly high for wiring, e.g.
  `segment_count / max(bbox_area, eps) > density_thresh` **and**
  `segment_count >= min_seg_for_decoration`. Expose `decoration_thresh` as a
  `build_netlist` parameter (default off / conservative) and a `--max-net-density`
  CLI flag. Keep decoration nets in the result but flag them so they are excluded
  from `labeled_nets()` output (and reported separately in stats).
- **Why this over width/color:** width does not separate (see above) and there
  are no layers. Density reuses existing fields, needs no new extraction, and
  cannot break a correct sparse wire net.
- **Keeps the boundary:** pure logic in netlist.py; no PyMuPDF involved.

**Synthetic test** (`tests/test_netlist.py`):
- *decoration blob is flagged*: build ~40 tiny segments packed in a 5×5 box →
  one net, `is_decoration is True`; assert it is excluded from `labeled_nets()`.
- *sparse wire is not flagged*: a 3-segment line spanning 200pt → `is_decoration
  is False`.

### Change B — Junction semantics  *(strategic core; do second)*
**Addresses:** over-merge + false-merge-at-crossing (nets 183, 231, 250 — the
three biggest, ~150 labels). **Effort:** high. **Confidence:** medium-high.
**Risk:** medium (under-merging if dot detection misses a junction).
Implements **roadmap #2**.

Stop merging two segments at a shared node unless that node is a *real* junction:
either a junction dot sits there, or it is a T-joint (degree-3), as opposed to a
4-way crossing (degree-4 of two straight pass-through wires).

- **Extraction** ([extract.py](../src/wd_netlist/extract.py)): add
  `extract_junction_dots(page)` (or extend `extract_page`) that collects small
  filled shapes — `get_drawings()` entries with `fill` set and `"c"`/`"re"` items
  whose bbox is tiny (≈ dot-sized) — and returns their centers as a
  `list[Point]`. Keep this in extract.py (PyMuPDF I/O); return plain points so
  netlist.py stays PDF-free.
- **Grouping** ([netlist.py](../src/wd_netlist/netlist.py:34-45)): replace the
  "union both endpoints of each segment, merge by shared snapped key" rule with:
  1. union the two endpoints of the *same* segment (a segment is internally one
     node-pair — unchanged);
  2. build a `node → incident segment directions` map at each snapped node;
  3. union two segments meeting at a shared node **only if** a junction dot is
     within `snap_tol` of that node, **or** the node is a T-joint (3 incident
     ends / an endpoint landing on another segment's run). A node where exactly
     two near-collinear pairs pass through (a 4-way crossing) does **not** union
     the crossing pair.
- **API:** thread `junction_dots` and a `require_junction: bool = False` (or
  `junctions: list[Point] | None`) into `build_netlist`; default off so current
  behaviour is preserved until callers opt in. Add a `--no-junctions`/`--junctions`
  CLI toggle.
- **Tuning:** dot-size threshold and crossing-vs-T angle tolerance will need
  tuning on this document; log how many dots were detected.

**Synthetic tests** (`tests/test_netlist.py`):
- *crossing without a dot stays two nets*: a horizontal pair `(0,0)-(10,0)` /
  `(10,0)-(20,0)` and a vertical pair `(10,-10)-(10,0)` / `(10,0)-(10,10)` sharing
  node `(10,0)` with **no** dot → with junctions required, 2 nets.
- *crossing with a dot merges*: same geometry + a junction-dot point at `(10,0)`
  → 1 net.
- *T-joint merges without a dot*: three segment-ends meeting at a node → 1 net.

---

## Recommended sequencing
1. **Change A** first — cheap, removes the two decoration blobs (120, 166) and
   shrinks the largest-net noise immediately.
2. **Change B** second — the real correctness fix for the bus over-merges
   (183, 231, 250). Bigger, needs dot-detection tuning, so isolate it.

Both default **off** (new opt-in params) so existing behaviour and tests are
unchanged until enabled; the boundary between extract.py (I/O) and netlist.py
(pure logic) is preserved — Change B's only new PyMuPDF code is dot extraction,
which returns plain points.

## Re-validation
After each change, rerun the validation pipeline on the same PDF and confirm the
targeted failures disappear without new ones:
```bash
uv run pytest                                  # new synthetic tests pass
# re-run netlist-validate on examples/BBCC07249_WD.pdf
```
Expected after **A**: nets 120 and 166 no longer appear as giant labeled nets;
`largest_net_nodes` drops. After **B**: nets 183/231/250 split into many
per-connector nets; the per-connector label sets (A1/A2/A3, X7/X8/X9...) separate.
Confirm the control (net 254, RD-35,0) stays a single correct net throughout.
