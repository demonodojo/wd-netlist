---
name: netlist-bench
description: Run the reproducible wd-netlist quality benchmark over the example PDFs (net count, largest net / over-merge signal, label match rate, terminals, connections) to verify an improvement didn't regress. Use before and after a pipeline change, or to compare default (high-fidelity) vs --legacy.
---

# netlist-bench — quality scoreboard for the improvement loop

A standalone benchmark (NOT part of the pytest suite, which must stay PDF-free)
that runs the reconstruction over every PDF in `examples/` and prints the metrics
that judge a change. Read the `wd-netlist` and `netlist-algorithm` skills first.

## Run it

```bash
uv run python scripts/bench.py            # default high-fidelity mode
uv run python scripts/bench.py --legacy   # old naive pass, for contrast
uv run python scripts/bench.py examples/ZW0000233.pdf   # specific file(s)
```

## Columns

| column | meaning | better |
|---|---|---|
| `words` | text tokens on the page | — (input size) |
| `nets` | connectivity groups | — (context) |
| `largest` | nodes in the biggest net — the **over-merge signal** | lower (once decoration is filtered) |
| `matched` / `rate` | labels attached to a net / fraction of words | higher |
| `deco` | nets flagged as decoration and dropped | — |
| `term` / `conn` | terminals and pin-to-pin connections in the export | higher real connections; beware spurious ones from over-merge |

## How to use in the loop

1. Run it **before** a change and note the numbers.
2. Make the change; run `uv run pytest` (must stay green) then re-run the bench.
3. A good change **raises match rate and/or lowers `largest`** without collapsing
   `nets` (a sudden drop in `nets` + spike in `largest` = a new over-merge).
4. Watch for regressions: more `conn` is not automatically better — `--legacy`
   shows *more* connections than the default because its over-merges fuse
   unrelated connectors into spurious multi-terminal nets.

## Reference numbers (current default mode)

| pdf | words | nets | largest | match rate | conn |
|---|---|---|---|---|---|
| BBCC07249_WD | 2544 | ~11.9k | 176 | 93.9% | 59 |
| ZW0000233 | 1138 | ~3.5k | 98 | 82.3% | 19 |

Under `--legacy` the largest net balloons to 921 / 154 (the over-merge this
project exists to fix). Significant deviation from these numbers after an
unrelated change is a regression to investigate.
