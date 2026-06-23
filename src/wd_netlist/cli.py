"""Command-line interface for the netlist extractor."""
from __future__ import annotations

import argparse
import json
import sys

from .extract import (
    extract_junctions,
    extract_page,
    extract_scene,
    render_clips,
    render_page,
    render_scene,
    roundtrip,
)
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
                        help="(Default behaviour) Use junction semantics: only merge "
                             "wires at junction dots / T-joints, not at plain crossings")
    parser.add_argument("--decoration-density", type=float, default=None,
                        help="Flag dense nets (nodes/pt^2 at/above this, with many "
                             "nodes) as component illustrations and drop them "
                             "(default 0.012 unless --legacy)")
    parser.add_argument("--accurate", action="store_true",
                        help="Deprecated no-op: the higher-fidelity reconstruction is "
                             "now the default. Kept for backward compatibility.")
    parser.add_argument("--legacy", action="store_true",
                        help="Restore the old naive reconstruction: union every shared "
                             "endpoint (no junction semantics), no decoration filter, "
                             "min-seg-len 0.3. Over-merges dense areas; use only to "
                             "reproduce pre-0.2 output.")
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
    parser.add_argument("--dump-scene", metavar="PATH",
                        help="Write the full positional/style scene as JSON and exit")
    parser.add_argument("--regen", metavar="PATH",
                        help="Regenerate the page image directly from the PDF "
                             "(extract the styled scene — vectors, text, raster "
                             "images — and redraw it) to PATH, then exit. Use 'auto' "
                             "to write <stem>.work/regen.png. --render-dpi sets the "
                             "resolution; --clip crops a region.")
    parser.add_argument("--regen-scene", metavar="PATH",
                        help="With --dump-scene: also regenerate an image "
                             "from the scene to this path")
    parser.add_argument("--roundtrip", action="store_true",
                        help="Run the round-trip harness (original vs regenerated) "
                             "and report the image diff + idempotence, then exit")
    parser.add_argument("--export", metavar="PATH",
                        help="Write the normalized, LLM-friendly netlist JSON "
                             "(labels classified into pins/wires/connectors) to PATH")
    parser.add_argument("--vision-bundle", metavar="DIR",
                        help="Write a hybrid-vision bundle to DIR: normalized "
                             "netlist + one crop PNG per connector + index.json "
                             "+ prompts.json (per-connector resolution prompts)")
    parser.add_argument("--resolve", metavar="RESOLUTION_JSON",
                        help="Merge a vision resolution map {connector:{pin:signal}} "
                             "into the netlist and write the semantic netlist "
                             "(named, signal-annotated edges) to --export / stdout")
    parser.add_argument("--std", metavar="FORMATS",
                        help="Export to standard format(s): comma-separated list "
                             "(wirelist,graphml,jsongraph,spice,kicad,edif,kbl,vec) "
                             "or 'all'. Writes under --std-out.")
    parser.add_argument("--std-out", metavar="PATH",
                        help="Output directory for --std exports; use 'auto' for "
                             "<stem>.out/standard/")
    parser.add_argument("--subgraph", metavar="REF",
                        help="Export the component neighborhood subgraph around "
                             "connector/component REF")
    parser.add_argument("--hops", type=int, default=1,
                        help="Max component-to-component hops for --subgraph "
                             "(default 1)")
    parser.add_argument("--subgraph-out", metavar="PATH",
                        help="Output directory for --subgraph; use 'auto' for "
                             "<stem>.out/subgraph/<REF>/")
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

    # "auto" resolves output paths into the organized folders next to the PDF:
    # intermediates -> <stem>.work/, final results -> <stem>.out/  (keeps the
    # input folder holding only the example PDFs).
    from . import paths
    if args.dump_scene == "auto":
        args.dump_scene = paths.work_path(args.pdf, "scene.json")
    if args.regen == "auto":
        args.regen = paths.work_path(args.pdf, "regen.png")
    if args.regen_scene == "auto":
        args.regen_scene = paths.work_path(args.pdf, "regen.png")
    if args.render == "auto":
        args.render = paths.work_path(args.pdf, "crop.png" if args.clip else "full.png")
    if args.export == "auto":
        args.export = paths.out_path(args.pdf, "netlist-normalized.json")
    if args.vision_bundle == "auto":
        args.vision_bundle = paths.out_path(args.pdf, "vision")
    if args.std_out == "auto":
        args.std_out = paths.out_path(args.pdf, "standard")

    if args.roundtrip:
        try:
            report = roundtrip(args.pdf, args.page)
        except FileNotFoundError:
            print(f"File not found: {args.pdf}", file=sys.stderr)
            return 1
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0

    if args.regen:
        try:
            clip = _parse_clip(args.clip)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        try:
            scene = extract_scene(args.pdf, args.page)
        except FileNotFoundError:
            print(f"File not found: {args.pdf}", file=sys.stderr)
            return 1
        w, h = render_scene(scene, args.regen, dpi=args.render_dpi, clip=clip)
        st = scene.stats()
        print(f"Regenerated {args.pdf} (page {args.page}) -> {args.regen} "
              f"[{w}x{h} px @ {args.render_dpi:g} dpi] | "
              f"{st['drawings']} drawings, {st['texts']} texts, {st['images']} images")
        return 0

    if args.dump_scene:
        try:
            scene = extract_scene(args.pdf, args.page)
        except FileNotFoundError:
            print(f"File not found: {args.pdf}", file=sys.stderr)
            return 1
        with open(args.dump_scene, "w", encoding="utf-8") as fh:
            json.dump(scene.to_dict(), fh, ensure_ascii=False)
        print(f"Scene -> {args.dump_scene} | {scene.stats()}")
        if args.regen_scene:
            w, h = render_scene(scene, args.regen_scene, dpi=args.render_dpi)
            print(f"Regenerated -> {args.regen_scene} [{w}x{h} px @ {args.render_dpi:g} dpi]")
        return 0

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

    # The higher-fidelity reconstruction (junction semantics + decoration filter +
    # sub-pixel-noise min-seg-len) is the default: it gives far better connectivity
    # (e.g. largest net 921 -> 176 on the reference WD) at the same label recall.
    # --legacy restores the old union-everything behaviour; explicit flags win.
    decoration_density = args.decoration_density
    min_seg_len = args.min_seg_len
    if args.legacy:
        use_junctions = args.junctions  # off unless explicitly requested
    else:
        use_junctions = True
        if decoration_density is None:
            decoration_density = 0.012
        if min_seg_len == DEFAULT_MIN_SEG_LEN:
            min_seg_len = 1.0

    try:
        segments, words = extract_page(args.pdf, args.page, include_rects=args.include_rects)
        junctions = extract_junctions(args.pdf, args.page) if use_junctions else None
    except FileNotFoundError:
        print(f"File not found: {args.pdf}", file=sys.stderr)
        return 1

    # Fuse split connector designators ("CN" + "8" -> "CN8") once, up front, so
    # both the net-label association and the terminal/connection export see the
    # connector as one token (otherwise nodes never expose it and its pins look
    # like a pin "8"). No-op when the text layer doesn't split designators.
    from .export import merge_split_designators
    words = merge_split_designators(words)

    netlist = build_netlist(
        segments,
        words,
        snap_tol=args.snap_tol,
        label_tol=args.label_tol,
        min_seg_len=min_seg_len,
        max_width=args.max_width,
        junctions=junctions,
        decoration_density=decoration_density,
    )

    if args.vision_bundle:
        import os
        from .export import (build_normalized, build_terminal_graph,
                             build_vision_index, connector_label_points)
        os.makedirs(args.vision_bundle, exist_ok=True)
        terminals, connections = build_terminal_graph(
            netlist, words, label_tol=args.label_tol,
            segments=segments, snap_tol=args.snap_tol)
        from .export import build_resolution_prompt
        index = build_vision_index(
            terminals, connections,
            extra_points=connector_label_points(words))
        with open(os.path.join(args.vision_bundle, "prompts.json"), "w",
                  encoding="utf-8") as fh:
            json.dump({e["connector"]: build_resolution_prompt(e) for e in index},
                      fh, indent=2, ensure_ascii=False)
        with open(os.path.join(args.vision_bundle, "netlist.json"), "w",
                  encoding="utf-8") as fh:
            json.dump(build_normalized(netlist, words=words, label_tol=args.label_tol,
                                       segments=segments, snap_tol=args.snap_tol),
                      fh, indent=2, ensure_ascii=False)
        clips = [(os.path.join(args.vision_bundle, e["crop"]), tuple(e["bbox"]))
                 for e in index]
        sizes = render_clips(args.pdf, args.page, clips, dpi=args.render_dpi)
        for e, sz in zip(index, sizes):
            if sz is None:
                e["crop"] = None
        with open(os.path.join(args.vision_bundle, "index.json"), "w",
                  encoding="utf-8") as fh:
            json.dump({"pdf": args.pdf, "page": args.page,
                       "connectors": index}, fh, indent=2, ensure_ascii=False)
        ok = sum(1 for s in sizes if s is not None)
        print(f"Vision bundle -> {args.vision_bundle} | {len(index)} connectors, "
              f"{ok} crops rendered, netlist.json + index.json")
        return 0

    if args.resolve:
        from .export import apply_resolution, build_normalized
        with open(args.resolve, encoding="utf-8") as fh:
            resolution = json.load(fh)
        normalized = build_normalized(netlist, words=words, label_tol=args.label_tol,
                                      segments=segments, snap_tol=args.snap_tol)
        semantic = apply_resolution(normalized, resolution)
        if args.export:
            with open(args.export, "w", encoding="utf-8") as fh:
                json.dump(semantic, fh, indent=2, ensure_ascii=False)
            st = semantic["stats"]
            print(f"Semantic netlist -> {args.export} | {st['edges']} edges, "
                  f"{st['edges_named']} named, {st['pins_resolved']} pins resolved")
        else:
            print(json.dumps(semantic, indent=2, ensure_ascii=False))
        return 0

    if args.export:
        from .export import build_normalized
        payload = build_normalized(netlist, words=words, label_tol=args.label_tol,
                                   segments=segments, snap_tol=args.snap_tol)
        with open(args.export, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False)
        st = netlist.stats()
        print(f"Normalized netlist -> {args.export} | "
              f"{len(netlist.labeled_nets())} labeled nodes, {st['nets']} nets, "
              f"{len(payload.get('terminals', []))} terminals, "
              f"{len(payload.get('connections', []))} connections")

    if args.std:
        from .standard import (build_standard_netlist, parse_std_formats,
                               write_standard_exports)
        try:
            formats = parse_std_formats(args.std)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        if not args.std_out:
            print("--std requires --std-out PATH (or auto)", file=sys.stderr)
            return 2
        std = build_standard_netlist(
            netlist, words, label_tol=args.label_tol,
            segments=segments, snap_tol=args.snap_tol, source=args.pdf)
        written = write_standard_exports(std, args.std_out, formats)
        fmts = ", ".join(f for f, _ in written)
        print(f"Standard export -> {args.std_out} | {len(std.nets)} nets, "
              f"{len(std.components)} components | {fmts}")
        if args.export:
            return 0

    if args.subgraph:
        import os
        from .export import _safe_name
        from .extract import render_subgraph
        from .standard import build_standard_netlist, write_standard_exports
        from .subgraph import layout_positions, neighborhood, to_dot

        if not args.subgraph_out:
            print("--subgraph requires --subgraph-out PATH (or auto)", file=sys.stderr)
            return 2
        out_dir = args.subgraph_out
        if out_dir == "auto":
            out_dir = paths.out_path(args.pdf, f"subgraph/{_safe_name(args.subgraph)}")

        std = build_standard_netlist(
            netlist, words, label_tol=args.label_tol,
            segments=segments, snap_tol=args.snap_tol, source=args.pdf)
        try:
            sub_std, hops_map = neighborhood(std, args.subgraph, hops=args.hops)
        except (KeyError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 2

        os.makedirs(out_dir, exist_ok=True)
        written = write_standard_exports(
            sub_std, out_dir, ["graphml", "jsongraph", "wirelist", "dot"])
        dot_path = os.path.join(out_dir, "netlist.dot")
        with open(dot_path, "w", encoding="utf-8") as fh:
            fh.write(to_dot(sub_std, hop_by_ref=hops_map, start_ref=args.subgraph))

        positions = layout_positions(sub_std)
        img_path = os.path.join(out_dir, f"{_safe_name(args.subgraph)}.png")
        w, h = render_subgraph(
            positions, sub_std, img_path,
            hop_by_ref=hops_map, start_ref=args.subgraph, dpi=args.render_dpi)

        fmts = ", ".join(f for f, _ in written)
        print(f"Subgraph {args.subgraph!r} (hops={args.hops}) -> {out_dir} | "
              f"{len(sub_std.components)} components, {len(sub_std.nets)} nets | "
              f"{fmts} + {os.path.basename(img_path)} [{w}x{h} px]")
        return 0

    if args.export or args.std:
        return 0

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
