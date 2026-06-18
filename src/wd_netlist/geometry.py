"""Geometric helpers: union-find, endpoint snapping and a spatial grid index."""
from __future__ import annotations

import math
from collections import defaultdict

from .models import Point


class UnionFind:
    """Disjoint-set with path compression, keyed by arbitrary hashable nodes."""

    def __init__(self) -> None:
        self.parent: dict = {}

    def find(self, x):
        self.parent.setdefault(x, x)
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != root:
            self.parent[x], x = root, self.parent[x]
        return root

    def union(self, a, b) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[ra] = rb


def snap(pt: Point, tol: float) -> Point:
    """Quantize a point to a grid of size ``tol`` so near-touching endpoints merge."""
    return (round(pt[0] / tol) * tol, round(pt[1] / tol) * tol)


def dist_sq(a: Point, b: Point) -> float:
    dx = a[0] - b[0]
    dy = a[1] - b[1]
    return dx * dx + dy * dy


def point_segment(p: Point, a: Point, b: Point) -> tuple[float, float]:
    """Squared distance from point ``p`` to segment ``a``-``b`` and the parameter
    ``t`` in ``[0, 1]`` of the closest point (0 = at ``a``, 1 = at ``b``)."""
    ax, ay = a
    bx, by = b
    px, py = p
    dx, dy = bx - ax, by - ay
    len_sq = dx * dx + dy * dy
    if len_sq == 0:
        return dist_sq(p, a), 0.0
    t = ((px - ax) * dx + (py - ay) * dy) / len_sq
    t = 0.0 if t < 0 else 1.0 if t > 1 else t
    cx, cy = ax + t * dx, ay + t * dy
    return (px - cx) ** 2 + (py - cy) ** 2, t


class SpatialGrid:
    """Bucket points into ``cell`` sized cells for fast nearest-neighbour queries."""

    def __init__(self, cell: float) -> None:
        self.cell = cell
        self._buckets: dict[tuple[int, int], list[tuple[Point, object]]] = defaultdict(list)

    def _key(self, pt: Point) -> tuple[int, int]:
        return (int(pt[0] // self.cell), int(pt[1] // self.cell))

    def add(self, pt: Point, payload) -> None:
        self._buckets[self._key(pt)].append((pt, payload))

    def nearest_within(self, pt: Point, radius: float):
        """Return the payload of the closest stored point within ``radius`` (or None)."""
        cx, cy = self._key(pt)
        radius_sq = radius * radius
        best = None
        best_d = radius_sq
        for gx in (cx - 1, cx, cx + 1):
            for gy in (cy - 1, cy, cy + 1):
                for stored_pt, payload in self._buckets.get((gx, gy), ()):
                    d = dist_sq(pt, stored_pt)
                    if d < best_d:
                        best_d, best = d, payload
        return best


class SegmentGrid:
    """Bucket line *segments* into ``cell`` sized cells for fast nearest-segment
    queries.

    A label usually sits *along a wire's body*, not at one of its endpoints, so
    associating it to the nearest endpoint node misses most labels on long wires.
    This index measures the true point-to-segment distance instead. Each segment
    is registered in every cell its length passes through (sampled at ~one step
    per ``cell``), so a nearest query only has to scan the 3x3 neighbourhood when
    ``cell >= radius``.
    """

    def __init__(self, cell: float) -> None:
        self.cell = cell
        self._buckets: dict[tuple[int, int], list[tuple[Point, Point, object]]] = defaultdict(list)

    def add(self, p1: Point, p2: Point, payload) -> None:
        entry = (p1, p2, payload)
        cell = self.cell
        x0, y0 = p1
        dx, dy = p2[0] - x0, p2[1] - y0
        steps = int(math.hypot(dx, dy) // cell) + 1
        seen: set[tuple[int, int]] = set()
        for k in range(steps + 1):
            t = k / steps
            key = (int((x0 + dx * t) // cell), int((y0 + dy * t) // cell))
            if key not in seen:
                seen.add(key)
                self._buckets[key].append(entry)

    def nearest_within(self, pt: Point, radius: float):
        """Return the payload of the closest stored segment within ``radius`` (or None)."""
        cx, cy = int(pt[0] // self.cell), int(pt[1] // self.cell)
        radius_sq = radius * radius
        best = None
        best_d = radius_sq
        for gx in (cx - 1, cx, cx + 1):
            for gy in (cy - 1, cy, cy + 1):
                for p1, p2, payload in self._buckets.get((gx, gy), ()):
                    d, _ = point_segment(pt, p1, p2)
                    if d < best_d:
                        best_d, best = d, payload
        return best
