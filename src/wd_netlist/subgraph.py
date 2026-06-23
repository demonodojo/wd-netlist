"""Component-level neighborhood subgraph extraction from a StandardNetlist.

Builds a graph whose nodes are components (connectors, relays, fuses, pseudo) and
whose edges are labeled nets (cables).  A BFS from a start component, limited to
``hops``, yields the sub-circuit reachable within that many component-to-component
steps.  Pure (no PyMuPDF) except :func:`render_subgraph` lives in ``extract.py``.
"""
from __future__ import annotations

import math
import re
from collections import defaultdict, deque

from .standard import Component, StandardNetlist, StdNet

_DOT_ESCAPE = re.compile(r'["\\]')


def build_component_graph(std: StandardNetlist
                          ) -> tuple[dict[str, set[str]], dict[int, StdNet]]:
    """Return ``(adjacency, net_by_id)`` at component level.

    Two components are adjacent when they share a net with at least two distinct
    component terminals.  Nets with fewer than two terminals are ignored.
    """
    adj: dict[str, set[str]] = defaultdict(set)
    net_by_id: dict[int, StdNet] = {}
    for net in std.nets:
        if len(net.terminals) < 2:
            continue
        refs = list(dict.fromkeys(comp for comp, _ in net.terminals))
        if len(refs) < 2:
            continue
        net_by_id[net.id] = net
        for i, a in enumerate(refs):
            for b in refs[i + 1:]:
                adj[a].add(b)
                adj[b].add(a)
    return dict(adj), net_by_id


def _available_refs(std: StandardNetlist) -> list[str]:
    return sorted(c.ref for c in std.components)


def neighborhood(std: StandardNetlist, start_ref: str, hops: int = 1
                 ) -> tuple[StandardNetlist, dict[str, int]]:
    """BFS-limited component neighborhood from ``start_ref``.

    Returns a filtered :class:`StandardNetlist` and ``{ref: hop_distance}`` for
    every reached component (distance 0 = start).  Raises :class:`KeyError` when
    ``start_ref`` is not a known component.
    """
    if hops < 0:
        raise ValueError(f"hops must be >= 0, got {hops}")

    refs = _available_refs(std)
    if start_ref not in refs:
        sample = ", ".join(refs[:12])
        more = f" (+{len(refs) - 12} more)" if len(refs) > 12 else ""
        raise KeyError(
            f"Unknown component {start_ref!r}. "
            f"Available: {sample}{more}" if refs else
            f"Unknown component {start_ref!r}; netlist has no components."
        )

    adj, _ = build_component_graph(std)
    dist: dict[str, int] = {start_ref: 0}
    queue: deque[str] = deque([start_ref])
    while queue:
        cur = queue.popleft()
        if dist[cur] >= hops:
            continue
        for nb in adj.get(cur, ()):
            if nb not in dist:
                dist[nb] = dist[cur] + 1
                queue.append(nb)

    reached = set(dist.keys())
    comp_by_ref = std.component_by_ref()

    components: list[Component] = []
    for ref in sorted(reached):
        comp = comp_by_ref.get(ref)
        if comp is not None:
            components.append(comp)

    filtered_nets: list[StdNet] = []
    for net in std.nets:
        terms = [(c, p) for c, p in net.terminals if c in reached]
        if len(terms) >= 2:
            filtered_nets.append(StdNet(
                id=net.id, name=net.name, wire=net.wire, signal=net.signal,
                terminals=terms,
            ))
    filtered_nets.sort(key=lambda n: n.id)

    return StandardNetlist(
        components=components, nets=filtered_nets, source=std.source,
    ), dist


def layout_positions(sub_std: StandardNetlist,
                     ) -> dict[str, tuple[float, float]]:
    """Map each component ref to a diagram position (PDF points).

    Uses the centroid of attributed pin positions when available; components
    without geometry are placed on a deterministic circle around the centroid of
    the positioned ones (or the origin when none have positions).
    """
    comp_by_ref = sub_std.component_by_ref()
    positioned: dict[str, tuple[float, float]] = {}
    unpositioned: list[str] = []

    for ref in sorted(comp_by_ref.keys()):
        comp = comp_by_ref[ref]
        pts = [p.pos for p in comp.pins if p.pos is not None]
        if pts:
            positioned[ref] = (
                sum(x for x, _ in pts) / len(pts),
                sum(y for _, y in pts) / len(pts),
            )
        else:
            unpositioned.append(ref)

    if not unpositioned:
        return positioned

    if positioned:
        cx = sum(x for x, _ in positioned.values()) / len(positioned)
        cy = sum(y for _, y in positioned.values()) / len(positioned)
        radius = max(
            math.hypot(x - cx, y - cy) for x, y in positioned.values()
        ) + 40.0
    else:
        cx, cy, radius = 0.0, 0.0, 50.0

    n = len(unpositioned)
    for i, ref in enumerate(unpositioned):
        angle = 2.0 * math.pi * i / max(n, 1)
        positioned[ref] = (
            cx + radius * math.cos(angle),
            cy + radius * math.sin(angle),
        )
    return positioned


def _dot_escape(s: str) -> str:
    return _DOT_ESCAPE.sub(lambda m: "\\" + m.group(0), s)


def _dot_node_shape(kind: str) -> str:
    if kind == "relay":
        return "diamond"
    if kind == "fuse":
        return "triangle"
    if kind == "pseudo":
        return "ellipse"
    return "box"


def _dot_node_color(ref: str, hop_by_ref: dict[str, int] | None,
                    start_ref: str | None) -> str | None:
    if hop_by_ref is None:
        return None
    if start_ref and ref == start_ref:
        return "lightblue"
    dist = hop_by_ref.get(ref)
    if dist is None:
        return None
    if dist == 0:
        return "lightblue"
    if dist == 1:
        return "lightyellow"
    return "white"


def to_dot(sub_std: StandardNetlist,
           hop_by_ref: dict[str, int] | None = None,
           start_ref: str | None = None) -> str:
    """Graphviz DOT text for a component-level subgraph."""
    comp_by_ref = sub_std.component_by_ref()
    lines = [
        "graph subgraph {",
        "  graph [rankdir=LR];",
    ]

    for comp in sub_std.components:
        label = comp.ref
        if hop_by_ref is not None and comp.ref in hop_by_ref:
            label = f"{comp.ref}\\n(hop {hop_by_ref[comp.ref]})"
        attrs = [
            f'label="{_dot_escape(label)}"',
            f'shape={_dot_node_shape(comp.kind)}',
        ]
        color = _dot_node_color(comp.ref, hop_by_ref, start_ref)
        if color:
            attrs.append(f'fillcolor="{color}" style=filled')
        lines.append(f'  "{_dot_escape(comp.ref)}" [{", ".join(attrs)}];')

    seen_edges: set[tuple[str, str, int]] = set()
    for net in sub_std.nets:
        refs = list(dict.fromkeys(c for c, _ in net.terminals))
        if len(refs) < 2:
            continue
        parts = []
        if net.wire:
            parts.append(net.wire)
        if net.signal and net.signal != net.name:
            parts.append(net.signal)
        elif net.name and not net.wire:
            parts.append(net.name)
        elabel = " / ".join(parts) if parts else f"net{net.id}"
        for i, a in enumerate(refs):
            for b in refs[i + 1:]:
                key = (min(a, b), max(a, b), net.id)
                if key in seen_edges:
                    continue
                seen_edges.add(key)
                lines.append(
                    f'  "{_dot_escape(a)}" -- "{_dot_escape(b)}" '
                    f'[label="{_dot_escape(elabel)}"];'
                )

    lines.append("}")
    return "\n".join(lines) + "\n"
