#!/usr/bin/env python3
"""Reproducible quality benchmark for wd-netlist over the example PDFs.

Runs the reconstruction on every PDF in ``examples/`` (or paths given on the
command line) and prints the metrics that matter for judging an improvement:
net count, largest net (over-merge signal — lower is better once decoration is
filtered), label match rate, and connection count from the normalized export.

This is *not* a pytest test (the unit suite must stay PDF-free); it is a manual
scoreboard for the improvement loop:

    uv run python scripts/bench.py                 # default (high-fidelity) mode
    uv run python scripts/bench.py --legacy        # old naive pass, for contrast
    uv run python scripts/bench.py examples/X.pdf  # specific files
"""
from __future__ import annotations

import glob
import os
import sys

from wd_netlist.export import build_normalized, merge_split_designators
from wd_netlist.extract import extract_junctions, extract_page
from wd_netlist.netlist import DEFAULT_MIN_SEG_LEN, build_netlist


def bench_one(pdf: str, legacy: bool) -> dict:
    segments, words = extract_page(pdf, 0)
    words = merge_split_designators(words)  # match CLI: fuse "CN" + "8" -> "CN8"
    if legacy:
        nl = build_netlist(segments, words)
    else:
        junctions = extract_junctions(pdf, 0)
        nl = build_netlist(segments, words, junctions=junctions,
                           decoration_density=0.012, min_seg_len=1.0)
    out = build_normalized(nl, words=words, segments=segments)
    st = nl.stats()
    conns = out.get("connections", [])
    # a "clean" connection names only real connectors (no unattributed "?.N")
    clean = sum(1 for c in conns
                if all(not t.startswith("?.") for t in c["terminals"]))
    return {
        "pdf": os.path.basename(pdf),
        "words": st["words"],
        "nets": st["nets"],
        "largest": st["largest_net_nodes"],
        "matched": st["labels_matched"],
        "unmatched": st["labels_unmatched"],
        "match_rate": st["labels_matched"] / max(st["words"], 1),
        "decoration": st["nets_decoration"],
        "terminals": len(out.get("terminals", [])),
        "connections": len(conns),
        "clean_conn": clean,
    }


def main(argv: list[str]) -> int:
    legacy = "--legacy" in argv
    paths = [a for a in argv if not a.startswith("--")]
    if not paths:
        paths = sorted(glob.glob("examples/*.pdf"))
    if not paths:
        print("No PDFs found (pass paths or put them in examples/).", file=sys.stderr)
        return 1

    mode = "legacy" if legacy else "default(high-fidelity)"
    print(f"wd-netlist bench — mode={mode} (min_seg_len="
          f"{DEFAULT_MIN_SEG_LEN if legacy else 1.0})\n")
    header = f"{'pdf':24} {'words':>6} {'nets':>7} {'largest':>8} {'matched':>8} {'rate':>6} {'deco':>5} {'term':>5} {'conn':>5} {'clean':>5}"
    print(header)
    print("-" * len(header))
    for pdf in paths:
        try:
            r = bench_one(pdf, legacy)
        except Exception as exc:  # keep going across the batch
            print(f"{os.path.basename(pdf):24} ERROR: {exc}")
            continue
        print(f"{r['pdf']:24} {r['words']:>6} {r['nets']:>7} {r['largest']:>8} "
              f"{r['matched']:>8} {r['match_rate']:>6.1%} {r['decoration']:>5} "
              f"{r['terminals']:>5} {r['connections']:>5} {r['clean_conn']:>5}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
