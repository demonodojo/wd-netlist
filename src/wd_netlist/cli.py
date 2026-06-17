"""Command-line interface for the netlist extractor."""
from __future__ import annotations

import argparse
import json
import sys

from .extract import extract_junctions, extract_page, render_page
from .netlist import (
    DEFAULT_LABEL_TOL,
    DEFAULT_MIN_SEG_LEN,
    DEFAULT_SNAP_TOL,
    build_netlist,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wd-netlist",
        description="Reconstruct connectivity (netlist) from a vector wiring-diagram PDF.",
    )
    parser.add_argument("pdf", help="Path to a local PDF file")
    parser.add_argument("--page", type=int, default=0, help="Page number (0-based)")
    parser.add_argument("--snap-tol", type=float, default=DEFAULT_SNAP_TOL,
                        help="Endpoint snapping tolerance in pt")
    parser.add_argument("--label-tol", type=float, default=DEFAULT_LABEL_TOL,
                        help="Max distance to attach a label to a net, in pt")
    parser.add_argument("--min-seg-len", type=float, default=DEFAULT_MIN_SEG_LEN,
                        help="Discard segments shorter than this, in pt")
    parser.add_argument("--max-width", type=float, default=None,
                        help="Keep only strokes up to this width (filter out thick outlines)")
    parser.add_argument("--include-rects", action="store_true",
                        help="Treat rectangle edges as wires (off by default)")
    parser.add_argument("--junctions", action="store_true",
                        help="Use junction semantics: only merge wires at junction "
                             "dots / T-joints, not at plain crossings")
    parser.add_argument("--decoration-density", type=float, default=None,
                        help="Flag dense nets (nodes/pt^2 at/above this, with many "
                             "nodes) as component illustrations and drop them")
    parser.add_argument("--min-labels", type=int, default=1,
                        help="Only show nets with at least this many labels")
    parser.add_argument("--top", type=int, default=20,
                        help="How many nets to show in text mode")
    parser.add_argument("--json", action="store_true", help="Emit JSON instead of text")
    parser.add_argument("--render", metavar="PATH",
                        help="Render the page to an image at PATH and exit "
                             "(skips netlist reconstruction)")
    parser.add_argument("--render-dpi", type=float, default=200.0,
                        help="Resolution for --render, in dpi (72 = 1:1 with PDF points)")
    parser.add_argument("--clip", metavar="x0,y0,x1,y1",
                        help="Crop box in PDF points for --render (e.g. a net's bbox)")
    return parser


def _parse_clip(spec: str | None) -> tuple[float, float, float, float] | None:
    if not spec:
        return None
    parts = spec.split(",")
    if len(parts) != 4:
        raise ValueError(f"--clip needs 4 comma-separated numbers, got: {spec!r}")
    return tuple(float(p) for p in parts)  # type: ignore[return-value]


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    if args.render:
        try:
            clip = _parse_clip(args.clip)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        try:
            width, height = render_page(args.pdf, args.page, out_path=args.render,
                                        dpi=args.render_dpi, clip=clip)
        except FileNotFoundError:
            print(f"File not found: {args.pdf}", file=sys.stderr)
            return 1
        print(f"Rendered {args.pdf} (page {args.page}) -> {args.render} "
              f"[{width}x{height} px @ {args.render_dpi:g} dpi]")
        return 0

    try:
        segments, words = extract_page(args.pdf, args.page, include_rects=args.include_rects)
        junctions = extract_junctions(args.pdf, args.page) if args.junctions else None
    except FileNotFoundError:
        print(f"File not found: {args.pdf}", file=sys.stderr)
        return 1

    netlist = build_netlist(
        segments,
        words,
        snap_tol=args.snap_tol,
        label_tol=args.label_tol,
        min_seg_len=args.min_seg_len,
        max_width=args.max_width,
        junctions=junctions,
        decoration_density=args.decoration_density,
    )

    labeled = [n for n in netlist.labeled_nets() if len(n.labels) >= args.min_labels]
    labeled.sort(key=lambda n: len(n.labels), reverse=True)

    if args.json:
        payload = {
            "stats": netlist.stats(),
            "nets": [
                {
                    "id": n.id,
                    "nodes": n.node_count,
                    "segments": n.segment_count,
                    "representative": n.representative,
                    "bbox": n.bbox,
                    "labels": n.labels,
                }
                for n in labeled
            ],
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0

    stats = netlist.stats()
    print(f"PDF: {args.pdf} (page {args.page})")
    print(f"Segments: {stats['segments']} | words: {stats['words']}")
    print(f"Nets: {stats['nets']} | largest: {stats['largest_net_nodes']} nodes")
    print(f"  1 node: {stats['nets_single_node']} | "
          f"2-5: {stats['nets_2_5_nodes']} | >5: {stats['nets_over_5_nodes']} | "
          f"decoration: {stats['nets_decoration']}")
    print(f"Labels matched: {stats['labels_matched']} | "
          f"unmatched: {stats['labels_unmatched']}")
    print(f"\nTop {args.top} nets by label count (>= {args.min_labels} labels):")
    for net in labeled[: args.top]:
        shown = " | ".join(net.labels[:12])
        more = "" if len(net.labels) <= 12 else f" (+{len(net.labels) - 12} more)"
        rep = net.representative
        print(f"- net {net.id} @ ({rep[0]:.0f},{rep[1]:.0f}) "
              f"[{net.node_count} nodes, {len(net.labels)} labels]: {shown}{more}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
