"""Core data structures for the netlist extraction pipeline."""
from __future__ import annotations

from dataclasses import dataclass, field

Point = tuple[float, float]


@dataclass(frozen=True)
class Segment:
    """A straight line segment from a vector drawing, with stroke metadata."""

    p1: Point
    p2: Point
    width: float | None = None
    color: tuple[float, ...] | None = None

    def length_sq(self) -> float:
        dx = self.p1[0] - self.p2[0]
        dy = self.p1[1] - self.p2[1]
        return dx * dx + dy * dy


@dataclass(frozen=True)
class Word:
    """A text token with its bounding box (PDF coordinates)."""

    text: str
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def center(self) -> Point:
        return ((self.x0 + self.x1) / 2, (self.y0 + self.y1) / 2)


@dataclass
class Net:
    """A group of segments that are electrically connected (a wire/node)."""

    id: int
    nodes: set[Point] = field(default_factory=set)
    segment_count: int = 0
    labels: list[str] = field(default_factory=list)
    representative: Point | None = None
    is_decoration: bool = False

    @property
    def node_count(self) -> int:
        return len(self.nodes)

    @property
    def bbox(self) -> tuple[float, float, float, float] | None:
        """Axis-aligned bounding box (minx, miny, maxx, maxy) over all nodes.

        ``None`` when the net has no nodes. Used to render an image crop around
        this net for visual validation.
        """
        if not self.nodes:
            return None
        xs = [p[0] for p in self.nodes]
        ys = [p[1] for p in self.nodes]
        return (min(xs), min(ys), max(xs), max(ys))

    @property
    def node_density(self) -> float:
        """Nodes per unit bbox area. High for component illustrations (dense
        blobs of short segments), low for real wire runs (sparse, linear).

        The area is floored at 1.0 to avoid blow-ups on degenerate (zero-area)
        bounding boxes.
        """
        box = self.bbox
        if box is None:
            return 0.0
        area = max((box[2] - box[0]) * (box[3] - box[1]), 1.0)
        return self.node_count / area


@dataclass
class Netlist:
    """Result of reconstructing connectivity from a page."""

    nets: list[Net] = field(default_factory=list)
    unmatched_labels: list[str] = field(default_factory=list)
    segment_count: int = 0
    word_count: int = 0

    def labeled_nets(self) -> list[Net]:
        """Nets with at least one label, excluding those flagged as decoration."""
        return [n for n in self.nets if n.labels and not n.is_decoration]

    def stats(self) -> dict:
        sizes = sorted((n.node_count for n in self.nets), reverse=True)
        matched = sum(len(n.labels) for n in self.nets if not n.is_decoration)
        return {
            "segments": self.segment_count,
            "words": self.word_count,
            "nets": len(self.nets),
            "largest_net_nodes": sizes[0] if sizes else 0,
            "nets_single_node": sum(1 for s in sizes if s == 1),
            "nets_2_5_nodes": sum(1 for s in sizes if 2 <= s <= 5),
            "nets_over_5_nodes": sum(1 for s in sizes if s > 5),
            "nets_decoration": sum(1 for n in self.nets if n.is_decoration),
            "labels_matched": matched,
            "labels_unmatched": len(self.unmatched_labels),
        }
