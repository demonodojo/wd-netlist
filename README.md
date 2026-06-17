# wd-netlist

Reconstruct electrical connectivity (a **netlist**) from **vector** wiring-diagram
PDFs (WD schematics).

A wiring diagram drawn as vector graphics stores its real connectivity as line
segments — information that is lost when the page is rasterized to PNG and that
plain PDF text extraction ignores entirely. `wd-netlist` reads the vector
geometry and the positioned text, then groups connected segments into nets and
attaches the nearest labels (signal names, wire colors, connector/part numbers).

> Status: early prototype. It recovers connectivity groups and label
> associations well, but naive union-find still **over-merges** where component
> boxes, frames and buses touch many wires. See *Roadmap*.

## How it works

1. **Extract** line segments and words (with coordinates) from a page — PyMuPDF.
2. **Snap** segment endpoints to a tolerance grid and **union-find** them into
   connected groups (nets).
3. **Attach** each text label to the nearest net via a spatial grid index.
4. **Report** stats and per-net labels (text or JSON).

## Install

```bash
uv sync
```

## Usage

CLI:

```bash
uv run wd-netlist path/to/diagram.pdf
uv run wd-netlist path/to/diagram.pdf --json
uv run wd-netlist path/to/diagram.pdf --max-width 1.0 --min-labels 3 --top 30
```

Key options:

- `--snap-tol` endpoint merge tolerance (pt, default 1.5)
- `--label-tol` max label↔net distance (pt, default 10)
- `--min-seg-len` discard micro-segments (pt, default 0.3)
- `--max-width` keep only thin strokes (filter out thick outlines)
- `--include-rects` treat rectangle edges as wires (off by default)

Library:

```python
from wd_netlist import extract_page, build_netlist

segments, words = extract_page("diagram.pdf", page_number=0)
netlist = build_netlist(segments, words, snap_tol=1.5, label_tol=10.0)

print(netlist.stats())
for net in sorted(netlist.labeled_nets(), key=lambda n: len(n.labels), reverse=True)[:10]:
    print(net.id, net.node_count, net.labels)
```

## Tests

```bash
uv run pytest
```

Tests use synthetic geometry only — no PDF, no network access.

## Roadmap

The hard part of turning "connected groups" into a correct terminal→wire→terminal
netlist:

1. **Wire vs decoration** — filter strokes by width/color/layer so component
   outlines and the page frame don't fuse unrelated signals.
2. **Junction semantics** — two lines crossing **without a junction dot** are
   *not* connected; detect the dots.
3. **Terminal/pin model** — map labels to connector pins, not just nearest node.
4. **Hybrid vision** — combine the deterministic topology with LLM vision over
   image crops for symbols/annotations the geometry can't capture.
