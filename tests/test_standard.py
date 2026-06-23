"""Tests for standard-format netlist export (synthetic geometry only)."""
from __future__ import annotations

import csv
import io
import json
import xml.etree.ElementTree as ET

import pytest

from wd_netlist.export import attribute_terminals
from wd_netlist.models import Segment, Word
from wd_netlist.netlist import build_netlist
from wd_netlist.standard import (
    build_standard_netlist,
    parse_std_formats,
    to_edif,
    to_graphml,
    to_json_graph,
    to_kbl,
    to_kicad,
    to_spice,
    to_vec,
    to_wirelist_csv,
    write_standard_exports,
)


def _two_connector_net():
    """One wire A1.1 — B2.2 with colour BK-2,5 and signal GND on the net."""
    segs = [Segment((0, 0), (100, 0))]
    words = [
        Word("A1", -2, 8, 6, 16), Word("1", -2, -8, 6, 0),
        Word("B2", 96, 8, 104, 16), Word("2", 96, -8, 104, 0),
        Word("BK-2,5", 45, -6, 60, 4),
        Word("GND", 48, 4, 58, 10),
    ]
    nl = build_netlist(segs, words, label_tol=12.0)
    return nl, words, segs


def _labeled_wire_no_pins():
    """Labeled net with no connector pins — should get pseudo-terminals."""
    segs = [Segment((0, 0), (50, 0))]
    words = [Word("CAN", 20, -3, 30, 3)]
    nl = build_netlist(segs, words, label_tol=8.0)
    return nl, words, segs


class TestAttributeTerminals:
    def test_returns_net_terms(self):
        nl, words, segs = _two_connector_net()
        terminals, wire_by_net, net_terms, merged = attribute_terminals(
            nl, words, label_tol=12.0, segments=segs, wire_tol=8.0)
        assert len(terminals) == 2
        assert net_terms
        assert merged is not words  # merged is new list from merge_split_designators


class TestStandardIR:
    def test_two_named_terminals(self):
        nl, words, segs = _two_connector_net()
        std = build_standard_netlist(nl, words, label_tol=12.0,
                                     segments=segs, wire_tol=8.0)
        assert len(std.nets) == 1
        net = std.nets[0]
        assert set(net.terminals) == {("A1", "1"), ("B2", "2")}
        assert net.wire == "BK-2,5"
        assert net.signal == "GND"
        refs = {c.ref for c in std.components}
        assert refs == {"A1", "B2"}

    def test_pseudo_terminals_for_unpinned_net(self):
        nl, words, segs = _labeled_wire_no_pins()
        std = build_standard_netlist(nl, words, label_tol=8.0, segments=segs)
        assert len(std.nets) == 1
        net = std.nets[0]
        assert len(net.terminals) >= 2
        assert all(ref.startswith("N") for ref, _ in net.terminals)
        assert net.signal == "CAN"

    def test_all_labeled_nets_exported(self):
        segs = [
            Segment((0, 0), (100, 0)),
            Segment((0, 40), (100, 40)),
        ]
        words = [
            Word("A1", -2, 8, 6, 16), Word("1", -2, -8, 6, 0),
            Word("B1", 96, 8, 104, 16), Word("2", 96, -8, 104, 0),
            Word("RD-1,0", 48, -3, 60, 3),
            Word("C1", -2, 48, 6, 56), Word("3", -2, 32, 6, 40),
            Word("D1", 96, 48, 104, 56), Word("4", 96, 32, 104, 40),
            Word("GR-1,0", 48, 37, 60, 43),
        ]
        nl = build_netlist(segs, words, snap_tol=1.0, label_tol=12.0)
        std = build_standard_netlist(nl, words, label_tol=12.0,
                                     segments=segs, wire_tol=8.0)
        assert len(std.nets) == 2


class TestWirelistCsv:
    def test_csv_row(self):
        nl, words, segs = _two_connector_net()
        std = build_standard_netlist(nl, words, label_tol=12.0,
                                     segments=segs, wire_tol=8.0)
        text = to_wirelist_csv(std)
        rows = list(csv.reader(io.StringIO(text)))
        assert rows[0] == ["from_ref", "from_pin", "to_ref", "to_pin",
                           "net", "wire", "signal"]
        assert rows[1][0:4] == ["A1", "1", "B2", "2"]
        assert rows[1][5] == "BK-2,5"
        assert rows[1][6] == "GND"


class TestJsonGraph:
    def test_structure(self):
        nl, words, segs = _two_connector_net()
        std = build_standard_netlist(nl, words, label_tol=12.0,
                                     segments=segs, wire_tol=8.0)
        data = json.loads(to_json_graph(std))
        assert data["stats"]["edges"] == 1
        node_ids = {n["id"] for n in data["nodes"]}
        assert "A1.1" in node_ids
        assert data["edges"][0]["wire"] == "BK-2,5"


class TestGraphml:
    def test_parseable_xml(self):
        nl, words, segs = _two_connector_net()
        std = build_standard_netlist(nl, words, label_tol=12.0,
                                     segments=segs, wire_tol=8.0)
        root = ET.fromstring(to_graphml(std))
        assert root.tag.endswith("graphml")
        edges = root.findall(".//{*}edge")
        assert len(edges) == 1


class TestSpice:
    def test_not_simulable_comment_and_resistor(self):
        nl, words, segs = _two_connector_net()
        std = build_standard_netlist(nl, words, label_tol=12.0,
                                     segments=segs, wire_tol=8.0)
        text = to_spice(std)
        assert "NOT electrically simulable" in text
        assert text.strip().endswith("0")
        assert "R" in text


class TestKicad:
    def test_sexpr_components_and_nets(self):
        nl, words, segs = _two_connector_net()
        std = build_standard_netlist(nl, words, label_tol=12.0,
                                     segments=segs, wire_tol=8.0)
        text = to_kicad(std)
        assert "(export (version D)" in text
        assert '(ref "A1")' in text
        assert '(name "GND")' in text
        assert '(node (ref "B2") (pin "2"))' in text


class TestEdif:
    def test_edif_version_and_net(self):
        nl, words, segs = _two_connector_net()
        std = build_standard_netlist(nl, words, label_tol=12.0,
                                     segments=segs, wire_tol=8.0, source="test.pdf")
        text = to_edif(std)
        assert "(edifversion 2 0 0)" in text
        assert "(net GND" in text
        assert "(portRef" in text


class TestKbl:
    def test_connector_and_wire(self):
        nl, words, segs = _two_connector_net()
        std = build_standard_netlist(nl, words, label_tol=12.0,
                                     segments=segs, wire_tol=8.0)
        root = ET.fromstring(to_kbl(std))
        assert root.find(".//{*}Connector") is not None
        assert root.find(".//{*}Wire") is not None


class TestVec:
    def test_connections(self):
        nl, words, segs = _two_connector_net()
        std = build_standard_netlist(nl, words, label_tol=12.0,
                                     segments=segs, wire_tol=8.0, source="test.pdf")
        root = ET.fromstring(to_vec(std))
        conns = root.findall(".//{*}Connection")
        assert len(conns) == 1
        assert root.find(".//{*}Signal_name").text == "GND"


class TestParseStdFormats:
    def test_all(self):
        assert len(parse_std_formats("all")) == 9

    def test_list(self):
        assert parse_std_formats("wirelist,spice") == ["wirelist", "spice"]

    def test_unknown_raises(self):
        with pytest.raises(ValueError, match="Unknown"):
            parse_std_formats("foo")


class TestWriteStandardExports:
    def test_writes_files(self, tmp_path):
        nl, words, segs = _two_connector_net()
        std = build_standard_netlist(nl, words, label_tol=12.0,
                                     segments=segs, wire_tol=8.0)
        written = write_standard_exports(std, str(tmp_path), ["wirelist", "spice"])
        assert len(written) == 2
        for _, path in written:
            assert path.startswith(str(tmp_path))
