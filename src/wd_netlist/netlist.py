"""Reconstruct a netlist (connectivity groups + labels) from segments and words."""
from __future__ import annotations

import math
from collections import defaultdict

from .geometry import SegmentGrid, SpatialGrid, UnionFind, point_segment, snap
from .models import Net, Netlist, Point, Segment, Word

DEFAULT_SNAP_TOL = 1.5      # pt: endpoints closer than this are the same node
DEFAULT_LABEL_TOL = 10.0    # pt: max distance to attach a label to a net
DEFAULT_MIN_SEG_LEN = 0.3   # pt: discard micro-segments (noise)

# Decoration heuristic: a net is flagged as a component illustration (not wiring)
# when it is both large and packed densely into a small bbox.
DECORATION_MIN_NODES = 100
# Straight-continuation test: two incident directions count as collinear when the
# cosine of their angle is below this (i.e. they point ~opposite ways).
COLLINEAR_COS = -0.95
# Grid cell (pt) used to index segment bodies for the T-tap (endpoint-on-interior)
# pass. Larger than any snap tolerance so a query never misses a covering cell.
SEG_INDEX_CELL = 12.0


def build_netlist(
    segments: list[Segment],
    words: list[Word],
    snap_tol: float = DEFAULT_SNAP_TOL,
    label_tol: float = DEFAULT_LABEL_TOL,
    min_seg_len: float = DEFAULT_MIN_SEG_LEN,
    max_width: float | None = None,
    junctions: list[Point] | None = None,
    decoration_density: float | None = None,
) -> Netlist:
    """Group connected segments into nets and attach the nearest text labels.

    ``max_width`` optionally keeps only thin strokes (likely wires), discarding
    thick strokes that tend to be symbol outlines or borders.

    ``junctions`` enables **junction semantics** (roadmap #2): when a list of
    junction-dot points is supplied, two segments meeting at a shared node are
    only merged if a junction dot sits there, the node is a T-joint (3 incident
    ends), or the ends are a straight continuation. A plain 4-way crossing (two
    wires passing through with no dot) is *not* merged. A wire ending on the
    interior of another wire (a T-tap) is merged regardless of dots. When
    ``None``, every shared endpoint merges (legacy behaviour).

    ``decoration_density`` enables the wire-vs-decoration filter (roadmap #1):
    nets with at least ``DECORATION_MIN_NODES`` nodes and a node-density at or
    above this threshold (nodes per pt²) are flagged ``is_decoration`` and
    dropped from :meth:`Netlist.labeled_nets`.
    """
    min_len_sq = min_seg_len * min_seg_len
    kept = [
        s for s in segments
        if s.length_sq() >= min_len_sq
        and (max_width is None or s.width is None or s.width <= max_width)
    ]

    snapped = [(snap(s.p1, snap_tol), snap(s.p2, snap_tol)) for s in kept]

    # Union-find over segment indices: two segments share a root when they are
    # electrically connected. Cross-segment merging happens at shared nodes,
    # gated by junction semantics when ``junctions`` is provided.
    uf = UnionFind()
    for i in range(len(kept)):
        uf.find(i)

    if junctions is None:
        _union_all_shared_nodes(uf, snapped)
    else:
        _union_with_junctions(uf, kept, snapped, junctions, snap_tol)
        _union_tee_taps(uf, kept, snapped, junctions, snap_tol)

    nets_nodes: dict = defaultdict(set)
    nets_segcount: dict = defaultdict(int)
    for i, (sa, sb) in enumerate(snapped):
        root = uf.find(i)
        nets_nodes[root].update((sa, sb))
        nets_segcount[root] += 1

    root_to_net: dict = {}
    nets: list[Net] = []
    for i, (root, nodes) in enumerate(nets_nodes.items()):
        net = Net(
            id=i,
            nodes=set(nodes),
            segment_count=nets_segcount[root],
            representative=next(iter(nodes)) if nodes else None,
        )
        if (decoration_density is not None
                and net.node_count >= DECORATION_MIN_NODES
                and net.node_density >= decoration_density):
            net.is_decoration = True
        root_to_net[root] = net
        nets.append(net)

    # Associate each label to the nearest *wire body* (segment), not merely the
    # nearest endpoint node: labels routinely sit mid-segment, far from either
    # endpoint, so node-only association drops most of them. Distance-to-segment
    # is always <= distance-to-endpoint, so this is strictly more correct.
    grid = SegmentGrid(cell=label_tol)
    for i, root in enumerate(uf.find(j) for j in range(len(kept))):
        grid.add(kept[i].p1, kept[i].p2, root)

    unmatched: list[str] = []
    for word in words:
        root = grid.nearest_within(word.center, label_tol)
        if root is not None:
            root_to_net[root].labels.append(word.text)
        else:
            unmatched.append(word.text)

    return Netlist(
        nets=nets,
        unmatched_labels=unmatched,
        segment_count=len(kept),
        word_count=len(words),
    )


def _union_all_shared_nodes(uf: UnionFind, snapped: list[tuple[Point, Point]]) -> None:
    """Legacy connectivity: any two segments sharing a snapped endpoint merge."""
    node_to_segs: dict = defaultdict(list)
    for i, (a, b) in enumerate(snapped):
        node_to_segs[a].append(i)
        node_to_segs[b].append(i)
    for segs in node_to_segs.values():
        first = segs[0]
        for other in segs[1:]:
            uf.union(first, other)


def _union_with_junctions(uf: UnionFind, kept: list[Segment],
                          snapped: list[tuple[Point, Point]],
                          junctions: list[Point], snap_tol: float) -> None:
    """Connectivity gated by junction semantics (roadmap #2).

    At each shared node, merge incident segments only when:
      * a junction dot sits on the node, or
      * exactly 3 ends meet (a T-joint), or
      * exactly 2 ends meet (a continuation / corner), or
      * (degree >= 4) the ends form a straight continuation pair.
    A 4-way crossing with no dot leaves the crossing pair unmerged.
    """
    dot_set = {snap(p, snap_tol) for p in junctions}

    # node -> list of (segment index, unit direction pointing away from the node)
    incident: dict = defaultdict(list)
    for i, (a, b) in enumerate(snapped):
        incident[a].append((i, _direction(kept[i].p1, kept[i].p2)))
        incident[b].append((i, _direction(kept[i].p2, kept[i].p1)))

    for node, ends in incident.items():
        if len(ends) < 2:
            continue
        if node in dot_set or len(ends) == 3:
            first = ends[0][0]
            for other, _ in ends[1:]:
                uf.union(first, other)
        elif len(ends) == 2:
            uf.union(ends[0][0], ends[1][0])
        else:
            # Degree >= 4: union only straight-through (collinear, opposite) pairs.
            for x in range(len(ends)):
                for y in range(x + 1, len(ends)):
                    if _collinear_opposite(ends[x][1], ends[y][1]):
                        uf.union(ends[x][0], ends[y][0])


def _union_tee_taps(uf: UnionFind, kept: list[Segment],
                    snapped: list[tuple[Point, Point]],
                    junctions: list[Point], snap_tol: float) -> None:
    """Merge dotted T-taps where a wire ends on the *interior* of another wire.

    The node-based pass only sees shared endpoints. When the through-wire is a
    single segment passing straight by, a branch wire ending on its body has a
    dangling (degree-1) endpoint that shares no node — so it would be left split.

    This is gated on a **junction dot** sitting at the dangling endpoint: most
    endpoints that merely touch a segment body are not electrical taps (they
    abut connector outlines, symbols or decoration), so unioning all of them
    re-creates the over-merge. A dot is the schematic's explicit "connected here"
    marker, so we only tap there.
    """
    dot_set = {snap(p, snap_tol) for p in junctions}
    if not dot_set:
        return

    # degree of each snapped node and the segments owning each node
    degree: dict = defaultdict(int)
    node_segs: dict = defaultdict(list)
    for i, (a, b) in enumerate(snapped):
        degree[a] += 1
        degree[b] += 1
        node_segs[a].append(i)
        node_segs[b].append(i)

    # index segment bodies by the grid cells their bounding box covers
    cell = SEG_INDEX_CELL
    buckets: dict = defaultdict(list)
    for i, s in enumerate(kept):
        x0, x1 = sorted((s.p1[0], s.p2[0]))
        y0, y1 = sorted((s.p1[1], s.p2[1]))
        for cx in range(int(x0 // cell), int(x1 // cell) + 1):
            for cy in range(int(y0 // cell), int(y1 // cell) + 1):
                buckets[(cx, cy)].append(i)

    tol_sq = snap_tol * snap_tol
    for node, deg in degree.items():
        if deg != 1 or node not in dot_set:
            continue
        owners = node_segs[node]
        cx, cy = int(node[0] // cell), int(node[1] // cell)
        # union the dangling end with the SINGLE closest body it lands on; merging
        # every body within tolerance would bridge distinct parallel bus wires.
        best_i = None
        best_d = tol_sq
        for gx in (cx - 1, cx, cx + 1):
            for gy in (cy - 1, cy, cy + 1):
                for i in buckets.get((gx, gy), ()):
                    if i in owners:
                        continue
                    s = kept[i]
                    d_sq, t = point_segment(node, s.p1, s.p2)
                    if d_sq >= best_d:
                        continue
                    # ignore hits at the body's own endpoints (handled by nodes)
                    if min(t, 1.0 - t) * _seg_len(s) <= snap_tol:
                        continue
                    best_d, best_i = d_sq, i
        if best_i is not None:
            uf.union(owners[0], best_i)


def _seg_len(s: Segment) -> float:
    return math.sqrt(s.length_sq())


def _direction(from_pt: Point, to_pt: Point) -> Point:
    dx, dy = to_pt[0] - from_pt[0], to_pt[1] - from_pt[1]
    length = math.hypot(dx, dy)
    if length == 0:
        return (0.0, 0.0)
    return (dx / length, dy / length)


def _collinear_opposite(d1: Point, d2: Point) -> bool:
    return (d1[0] * d2[0] + d1[1] * d2[1]) <= COLLINEAR_COS
