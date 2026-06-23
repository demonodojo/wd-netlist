---
name: wd-netlist
description: Project guide for the wd-netlist tool (extract electrical connectivity / a netlist from vector wiring-diagram PDFs). Use to understand the project layout, install/run/test, the CLI and library API, and how to get a sample PDF. Start here when working in this repo.
---

# wd-netlist — project guide

`wd-netlist` reconstructs **electrical connectivity (a netlist)** from **vector**
wiring-diagram PDFs (WD schematics): which terminals/labels are joined by which
wires. It is a standalone Python library + CLI, managed with `uv`.

For the algorithm internals, parameters and roadmap, read the
**`netlist-algorithm`** skill.

## Why this exists (domain background)

A WD PDF draws the circuit as **vector line segments**. That geometry *is* the
connectivity. Two common shortcuts lose it:

- **Rasterizing to PNG** (e.g. to feed an LLM vision model): fine lines, crossings
  and tiny text get downscaled/blurred; tracing wires becomes unreliable.
- **Plain PDF text extraction** (`pypdf`): returns only the labels (signal names,
  wire colors, part numbers) as a jumble, with **none** of the line geometry.

This project reads the **vector segments + positioned text** directly and rebuilds
connectivity deterministically, so an LLM can reason over a real netlist instead
of guessing from a picture.

## Project layout

```
wd-netlist/
├── pyproject.toml            # uv + hatchling; dep: pymupdf; console script: wd-netlist
├── README.md
├── src/wd_netlist/
│   ├── __init__.py           # public API: extract_page, build_netlist, models
│   ├── models.py             # Segment, Word, Net, Netlist (+ stats())
│   ├── geometry.py           # UnionFind, snap(), SpatialGrid
│   ├── extract.py            # PDF -> segments + words (PyMuPDF / fitz)
│   ├── netlist.py            # union-find grouping + label association
│   ├── export.py             # normalized JSON export + terminal graph
│   ├── standard.py           # IR + standard-format serializers
│   ├── subgraph.py           # component neighborhood BFS + DOT layout
│   └── cli.py                # argparse CLI (text / JSON output)
└── tests/test_netlist.py     # synthetic-geometry unit tests (no PDF, no network)
```

## Install / run / test

```bash
uv sync                       # create .venv and install deps (incl. dev: pytest)
uv run pytest                 # run the test suite
uv run wd-netlist DIAGRAM.pdf # process a local PDF
```

The CLI entry point is defined in `pyproject.toml` (`[project.scripts]`) and maps
to `wd_netlist.cli:main`.

## CLI

```bash
# the high-fidelity reconstruction (junction semantics + decoration filter +
# sub-pixel min-seg-len) is now the DEFAULT — no flags needed
uv run wd-netlist path/to/diagram.pdf
uv run wd-netlist path/to/diagram.pdf --json
uv run wd-netlist path/to/diagram.pdf --max-width 1.0 --min-labels 3 --top 30

# restore the old naive union-everything pass (over-merges; pre-0.2 behaviour)
uv run wd-netlist path/to/diagram.pdf --legacy

# render the page or a crop to an image (for visual validation)
uv run wd-netlist path/to/diagram.pdf --render page.png --render-dpi 150
uv run wd-netlist path/to/diagram.pdf --render crop.png --clip "x0,y0,x1,y1" --render-dpi 400

# export to standard interchange formats (all labeled nets)
uv run wd-netlist path/to/diagram.pdf --std all --std-out auto
uv run wd-netlist path/to/diagram.pdf --std wirelist,spice,kicad --std-out auto

# component neighborhood subgraph (connectors within N hops)
uv run wd-netlist path/to/diagram.pdf --subgraph X16 --hops 2 --subgraph-out auto
```

Options: `--page`, `--legacy`, `--snap-tol`, `--label-tol`, `--min-seg-len`,
`--max-width`, `--include-rects`, `--junctions`, `--decoration-density`,
`--min-labels`, `--top`, `--json`, `--render`, `--render-dpi`, `--clip`,
`--std`, `--std-out`, `--subgraph`, `--hops`, `--subgraph-out`. See the
`netlist-algorithm` skill for what each one does and how to tune them. The `netlist-validate` and
`netlist-fix-plan` skills automate validating a reconstruction against the diagram
image and planning fixes.

## Library API

```python
from wd_netlist import extract_page, build_netlist

segments, words = extract_page("diagram.pdf", page_number=0)
netlist = build_netlist(segments, words, snap_tol=1.5, label_tol=10.0)

print(netlist.stats())
for net in sorted(netlist.labeled_nets(), key=lambda n: len(n.labels), reverse=True)[:10]:
    print(net.id, net.node_count, net.labels)
```

## Getting a sample PDF

Test PDFs are **not** committed (`*.pdf` is git-ignored). The reference sample is
the wiring diagram `BBCC07249_WD.pdf` (document id 51 in the sibling `acsistant`
project, stored in S3). To fetch it locally, from the `acsistant` repo:

```bash
uv run python manage.py shell -c "
from agents.models import Document
d = Document.objects.get(id=51)
with d.file.open('rb') as f, open('/tmp/BBCC07249_WD.pdf','wb') as out:
    out.write(f.read())
print('saved /tmp/BBCC07249_WD.pdf')"
```

Then: `uv run wd-netlist /tmp/BBCC07249_WD.pdf --min-labels 6`.

Expected ballpark on that file (default high-fidelity mode): ~2.5k words, ~12k
nets, **largest net ~176 nodes** (vs 921 under `--legacy`), ~2.4k labels matched.
Several nets read as real connector/wire clusters. A second reference WD,
`ZW0000233.pdf`, is also in `examples/` (~1.1k words, largest net ~98 nodes).

## Output layout

Keep the input folder holding **only the source PDFs**. For `<dir>/<stem>.pdf`,
artifacts are organized into two sibling folders named after it:

- `<dir>/<stem>.work/` — **intermediate** files (raw `netlist.json`, full-page
  render, per-net crops, `scene.json`, regen images).
- `<dir>/<stem>.out/` — **final** results (normalized `netlist-normalized.json`,
  `validation.json`/`.md`, `fix-plan.md`, the `vision/` bundle, `standard/` exports,
  `subgraph/<REF>/` neighborhood graphs).

The CLI resolves these with the `auto` value: `--export auto`, `--vision-bundle
auto`, `--dump-scene auto`, `--render auto` (and `--regen-scene auto`),
`--std-out auto`, `--subgraph-out auto`. In code,
use `wd_netlist.paths.work_path/out_path/work_dir/out_dir`. Both folders are
git-ignored (`*.work/`, `*.out/`).

## Standard-format export

`--std` writes interchange files under `<stem>.out/standard/` (or `--std-out PATH`).
Formats (comma-separated or `all`):

| Format | File | Notes |
|--------|------|-------|
| `wirelist` | `netlist.csv` | from-to wire list with net/wire/signal |
| `jsongraph` | `netlist.jsongraph.json` | pin nodes + net edges |
| `graphml` | `netlist.graphml` | GraphML graph |
| `dot` | `netlist.dot` | Graphviz DOT (component-level graph) |
| `spice` | `netlist.cir` | connectivity only (0Ω resistors; not simulable) |
| `kicad` | `netlist.kicad_net` | KiCad S-expression netlist subset |
| `edif` | `netlist.edif` | EDIF 2 0 0 minimal netlist |
| `kbl` | `netlist.kbl.xml` | prostep iViP KBL subset |
| `vec` | `netlist.vec.xml` | prostep iViP VEC subset |

Exports **all labeled nets** (not only connector-resolved connections). Nets
without identified connectors get pseudo-terminals (`N<netid>.<pin>`). Library:

```python
from wd_netlist.standard import build_standard_netlist, to_wirelist_csv

std = build_standard_netlist(netlist, words, segments=segments)
csv_text = to_wirelist_csv(std)
```

## Component neighborhood subgraph

`--subgraph REF` extracts the sub-circuit of components linked to `REF` within
`--hops N` component-to-component steps (BFS on the standard netlist IR). Writes
`graphml`, `jsongraph`, `wirelist`, `dot`, and a PNG graph to
`<stem>.out/subgraph/<REF>/` when `--subgraph-out auto`. Library:

```python
from wd_netlist import neighborhood, layout_positions
from wd_netlist.standard import build_standard_netlist
from wd_netlist.extract import render_subgraph

std = build_standard_netlist(netlist, words, segments=segments)
sub, hop_dist = neighborhood(std, "X16", hops=2)
render_subgraph(layout_positions(sub), sub, "x16.png",
                hop_by_ref=hop_dist, start_ref="X16")
```

## Conventions

- Dependencies via `uv` (`pyproject.toml`); don't add a `requirements.txt`.
- New dependencies: `uv add <pkg>` (don't invent versions).
- Tests must not hit the network or read real PDFs — use synthetic
  `Segment`/`Word` objects (see `tests/test_netlist.py`).
- Keep `extract.py` (PyMuPDF-specific I/O) separate from `netlist.py` (pure logic)
  so the core stays testable without a PDF.
- PyMuPDF is imported lazily inside `extract.py` so importing the package never
  requires it.
