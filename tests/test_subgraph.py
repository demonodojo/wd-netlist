"""Tests for component neighborhood subgraph extraction (synthetic geometry)."""
from __future__ import annotations

import pytest

from wd_netlist.models import Segment, Word
from wd_netlist.netlist import build_netlist
from wd_netlist.standard import build_standard_netlist
from wd_netlist.subgraph import (
    build_component_graph,
    layout_positions,
    neighborhood,
    to_dot,
)


def _chain_netlist():
    """Linear chain A1 — B1 — C1 — D1 (three isolated nets, four connectors)."""
    segs = [
        Segment((0, 0), (100, 0)),
        Segment((200, 40), (300, 40)),
        Segment((400, 80), (500, 80)),
    ]
    words = [
        Word("A1", -2, 8, 6, 16), Word("1", -2, -8, 6, 0),
        Word("B1", 96, 8, 104, 16), Word("2", 96, -8, 104, 0),
        Word("B1", 196, 48, 204, 56), Word("3", 196, 32, 204, 40),
        Word("C1", 296, 48, 304, 56), Word("4", 296, 32, 304, 40),
        Word("C1", 396, 88, 404, 96), Word("5", 396, 72, 404, 80),
        Word("D1", 496, 88, 504, 96), Word("6", 496, 72, 504, 80),
        Word("BK-1,0", 45, -3, 58, 3),
        Word("RD-1,0", 245, 37, 258, 43),
        Word("GR-1,0", 445, 77, 458, 83),
    ]
    nl = build_netlist(segs, words, snap_tol=1.0, label_tol=12.0)
    std = build_standard_netlist(
        nl, words, label_tol=12.0, segments=segs, wire_tol=8.0)
    return std, nl, words, segs


class TestBuildComponentGraph:
    def test_chain_adjacency(self):
        std, *_ = _chain_netlist()
        adj, net_by_id = build_component_graph(std)
        assert "A1" in adj["B1"]
        assert "C1" in adj["B1"]
        assert "D1" in adj["C1"]
        assert "A1" not in adj["D1"]  # not directly adjacent
        assert len(net_by_id) >= 3


class TestNeighborhood:
    def test_hops_one_direct_neighbors(self):
        std, *_ = _chain_netlist()
        sub, dist = neighborhood(std, "B1", hops=1)
        refs = {c.ref for c in sub.components}
        assert refs == {"A1", "B1", "C1"}
        assert dist["B1"] == 0
        assert dist["A1"] == 1
        assert dist["C1"] == 1
        assert "D1" not in refs

    def test_hops_two_extends_chain(self):
        std, *_ = _chain_netlist()
        sub, dist = neighborhood(std, "B1", hops=2)
        refs = {c.ref for c in sub.components}
        assert refs == {"A1", "B1", "C1", "D1"}
        assert dist["D1"] == 2
        assert dist["A1"] == 1

    def test_hops_zero_only_start(self):
        std, *_ = _chain_netlist()
        sub, dist = neighborhood(std, "B1", hops=0)
        refs = {c.ref for c in sub.components}
        assert refs == {"B1"}
        assert sub.nets == []

    def test_unknown_start_raises(self):
        std, *_ = _chain_netlist()
        with pytest.raises(KeyError, match="Unknown component"):
            neighborhood(std, "ZZ9", hops=1)

    def test_negative_hops_raises(self):
        std, *_ = _chain_netlist()
        with pytest.raises(ValueError, match="hops"):
            neighborhood(std, "A1", hops=-1)

    def test_filtered_nets_only_between_reached(self):
        std, *_ = _chain_netlist()
        sub, _ = neighborhood(std, "A1", hops=1)
        refs_per_net = [
            {c for c, _ in net.terminals} for net in sub.nets
        ]
        for refs in refs_per_net:
            assert refs <= {"A1", "B1"}


class TestLayoutPositions:
    def test_all_components_positioned(self):
        std, *_ = _chain_netlist()
        sub, _ = neighborhood(std, "B1", hops=2)
        pos = layout_positions(sub)
        assert set(pos.keys()) == {c.ref for c in sub.components}
        for ref, (x, y) in pos.items():
            assert isinstance(x, float) and isinstance(y, float)


class TestToDot:
    def test_contains_nodes_and_edges(self):
        std, *_ = _chain_netlist()
        sub, hops_map = neighborhood(std, "B1", hops=1)
        text = to_dot(sub, hop_by_ref=hops_map, start_ref="B1")
        assert "graph subgraph" in text
        assert '"A1"' in text
        assert '"B1"' in text
        assert '"C1"' in text
        assert "--" in text
        assert "hop 0" in text or "hop 1" in text
