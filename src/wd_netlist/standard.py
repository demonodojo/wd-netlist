"""Export a reconstructed netlist to standard interchange formats.

Builds a neutral intermediate representation (IR) from the pipeline output, then
serializes it to wire lists, graph formats, SPICE, KiCad, EDIF, and automotive
KBL/VEC subsets. Pure (no PyMuPDF) so it is testable.
"""
from __future__ import annotations

import csv
import io
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from xml.dom import minidom

from .export import (
    DEFAULT_CONNECTOR_MAX_DIST,
    _net_wire,
    _one_pin_per_connector,
    attribute_terminals,
    classify_label,
    classify_labels,
    infer_component_type,
)
from .models import Netlist, Segment, Word

STANDARD_FORMATS = (
    "wirelist", "graphml", "jsongraph", "dot", "spice", "kicad", "edif", "kbl",
    "vec",
)
FORMAT_EXTENSIONS = {
    "wirelist": "csv",
    "graphml": "graphml",
    "jsongraph": "jsongraph.json",
    "dot": "dot",
    "spice": "cir",
    "kicad": "kicad_net",
    "edif": "edif",
    "kbl": "kbl.xml",
    "vec": "vec.xml",
}
PSEUDO_PREFIX = "N"


@dataclass(frozen=True)
class Pin:
    """One pin on a component."""

    number: str
    pos: tuple[float, float] | None = None


@dataclass
class Component:
    """A connector or pseudo-component in the harness."""

    ref: str
    pins: list[Pin] = field(default_factory=list)
    kind: str = "connector"  # connector | relay | fuse | pseudo


@dataclass
class StdNet:
    """One labeled electrical net in the IR."""

    id: int
    name: str
    wire: str | None
    signal: str | None
    terminals: list[tuple[str, str]] = field(default_factory=list)  # (comp_ref, pin)


@dataclass
class StandardNetlist:
    """Neutral IR consumed by all standard-format serializers."""

    components: list[Component] = field(default_factory=list)
    nets: list[StdNet] = field(default_factory=list)
    source: str | None = None

    def component_by_ref(self) -> dict[str, Component]:
        return {c.ref: c for c in self.components}


def _pseudo_ref(net_id: int) -> str:
    return f"{PSEUDO_PREFIX}{net_id}"


def _net_signal(net) -> str | None:
    cls = classify_labels(net.labels)
    if cls["signals"]:
        return cls["signals"][0]
    if cls["wires"]:
        return cls["wires"][0]
    if cls["colors"]:
        return cls["colors"][0]
    return None


def _net_name(net) -> str:
    sig = _net_signal(net)
    return sig if sig else f"net{net.id}"


def _pseudo_endpoints(nodes: set, count: int = 2) -> list[tuple[float, float]]:
    if not nodes:
        return []
    pts = sorted(nodes, key=lambda p: (p[0], p[1]))
    if len(pts) <= count:
        return list(pts)
    return [pts[0], pts[-1]]


def _terminals_for_net(net, items: list, terminals: list[dict]) -> list[tuple[str, str]]:
    """Map attributed terminal indices to (component_ref, pin) pairs."""
    kept = _one_pin_per_connector(items, terminals)
    out: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for i in kept:
        t = terminals[i]
        if t["connector"]:
            ref, pin = t["connector"], t["pin"]
        else:
            ref, pin = _pseudo_ref(net.id), t["pin"]
        key = (ref, pin)
        if key not in seen:
            seen.add(key)
            out.append(key)
    return out


def _supplement_pseudo_terminals(net, std_terms: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Ensure at least two terminals using geometry pseudo-pins when needed."""
    if len(std_terms) >= 2 or not net.nodes:
        return std_terms
    ref = _pseudo_ref(net.id)
    existing = {pin for comp, pin in std_terms if comp == ref}
    out = list(std_terms)
    for k, _ in enumerate(_pseudo_endpoints(net.nodes, 2 - len(std_terms)), start=1):
        pin = str(k)
        while pin in existing:
            k += 1
            pin = str(k)
        existing.add(pin)
        out.append((ref, pin))
        if len(out) >= 2:
            break
    return out


def build_standard_netlist(
    netlist: Netlist,
    words: list[Word],
    label_tol: float = 10.0,
    connector_max_dist: float = DEFAULT_CONNECTOR_MAX_DIST,
    segments: list[Segment] | None = None,
    snap_tol: float = 1.5,
    wire_tol: float = 15.0,
    source: str | None = None,
) -> StandardNetlist:
    """Build the neutral IR covering all labeled, non-decoration nets."""
    terminals, wire_by_net, net_terms, merged_words = attribute_terminals(
        netlist, words, label_tol=label_tol,
        connector_max_dist=connector_max_dist,
        segments=segments, snap_tol=snap_tol, wire_tol=wire_tol)
    wire_words = [(w.text, w.center) for w in merged_words
                  if classify_label(w.text) == "wire"]

    std_nets: list[StdNet] = []
    comp_pins: dict[str, dict[str, tuple[float, float] | None]] = {}
    comp_kinds: dict[str, str] = {}

    for net in netlist.labeled_nets():
        items = net_terms.get(net.id, [])
        std_terms = _terminals_for_net(net, items, terminals)
        std_terms = _supplement_pseudo_terminals(net, std_terms)

        wire = wire_by_net.get(net.id) or _net_wire(net, wire_words)
        signal = _net_signal(net)
        name = _net_name(net)
        std_nets.append(StdNet(
            id=net.id, name=name, wire=wire, signal=signal, terminals=std_terms,
        ))

        for comp_ref, pin in std_terms:
            if comp_ref not in comp_pins:
                comp_pins[comp_ref] = {}
            if pin not in comp_pins[comp_ref]:
                pos = None
                if comp_ref.startswith(PSEUDO_PREFIX):
                    pos = None
                else:
                    for t in terminals:
                        if t.get("connector") == comp_ref and t["pin"] == pin:
                            pos = tuple(t["pos"])
                            break
                comp_pins[comp_ref][pin] = pos

    for comp_ref, pins in sorted(comp_pins.items()):
        if comp_ref.startswith(PSEUDO_PREFIX):
            kind = "pseudo"
        else:
            pin_nums = sorted(pins.keys())
            kind = infer_component_type(comp_ref, pin_nums)
        comp_kinds[comp_ref] = kind

    components = [
        Component(
            ref=ref,
            pins=[Pin(number=p, pos=pos) for p, pos in sorted(pins.items())],
            kind=comp_kinds.get(ref, "connector"),
        )
        for ref, pins in sorted(comp_pins.items())
    ]
    std_nets.sort(key=lambda n: n.id)
    return StandardNetlist(components=components, nets=std_nets, source=source)


def _terminal_id(comp_ref: str, pin: str) -> str:
    return f"{comp_ref}.{pin}"


def _pairwise_edges(terminals: list[tuple[str, str]]) -> list[tuple[tuple[str, str], tuple[str, str]]]:
    """Star expansion: first terminal to every other (avoids n² cliques)."""
    if len(terminals) < 2:
        return []
    hub = terminals[0]
    return [(hub, t) for t in terminals[1:]]


def to_wirelist_csv(std: StandardNetlist) -> str:
    """CSV wire list: from_ref,from_pin,to_ref,to_pin,net,wire,signal."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["from_ref", "from_pin", "to_ref", "to_pin", "net", "wire", "signal"])
    for net in std.nets:
        for (fc, fp), (tc, tp) in _pairwise_edges(net.terminals):
            writer.writerow([fc, fp, tc, tp, net.id, net.wire or "", net.signal or net.name])
    return buf.getvalue()


def to_json_graph(std: StandardNetlist) -> str:
    """JSON graph with pin nodes and net edges."""
    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    for comp in std.components:
        for pin in comp.pins:
            nid = _terminal_id(comp.ref, pin.number)
            nodes[nid] = {
                "id": nid,
                "component": comp.ref,
                "pin": pin.number,
                "kind": comp.kind,
            }
    for net in std.nets:
        for (fc, fp), (tc, tp) in _pairwise_edges(net.terminals):
            edges.append({
                "source": _terminal_id(fc, fp),
                "target": _terminal_id(tc, tp),
                "net": net.id,
                "name": net.name,
                "wire": net.wire,
                "signal": net.signal,
            })
    payload = {
        "version": 1,
        "source": std.source,
        "nodes": list(nodes.values()),
        "edges": edges,
        "stats": {"components": len(std.components), "nets": len(std.nets),
                  "edges": len(edges)},
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


def to_graphml(std: StandardNetlist) -> str:
    """GraphML export: nodes are component.pin, edges are nets."""
    root = ET.Element("graphml", xmlns="http://graphml.graphdrawing.org/xmlns")
    ET.SubElement(root, "key", id="k_net", **{"for": "edge", "attr.name": "net", "attr.type": "int"})
    ET.SubElement(root, "key", id="k_wire", **{"for": "edge", "attr.name": "wire", "attr.type": "string"})
    ET.SubElement(root, "key", id="k_signal", **{"for": "edge", "attr.name": "signal", "attr.type": "string"})
    ET.SubElement(root, "key", id="k_name", **{"for": "edge", "attr.name": "name", "attr.type": "string"})
    ET.SubElement(root, "key", id="k_comp", **{"for": "node", "attr.name": "component", "attr.type": "string"})
    ET.SubElement(root, "key", id="k_pin", **{"for": "node", "attr.name": "pin", "attr.type": "string"})
    ET.SubElement(root, "key", id="k_kind", **{"for": "node", "attr.name": "kind", "attr.type": "string"})
    graph = ET.SubElement(root, "graph", id="G", edgedefault="undirected")
    node_ids: set[str] = set()
    for comp in std.components:
        for pin in comp.pins:
            nid = _terminal_id(comp.ref, pin.number)
            if nid in node_ids:
                continue
            node_ids.add(nid)
            node = ET.SubElement(graph, "node", id=nid)
            for kid, val in (("k_comp", comp.ref), ("k_pin", pin.number), ("k_kind", comp.kind)):
                d = ET.SubElement(node, "data", key=kid)
                d.text = val
    edge_id = 0
    for net in std.nets:
        for (fc, fp), (tc, tp) in _pairwise_edges(net.terminals):
            edge_id += 1
            edge = ET.SubElement(graph, "edge", id=f"e{edge_id}",
                                 source=_terminal_id(fc, fp),
                                 target=_terminal_id(tc, tp))
            for kid, val in (("k_net", str(net.id)),
                             ("k_wire", net.wire or ""),
                             ("k_signal", net.signal or ""),
                             ("k_name", net.name)):
                d = ET.SubElement(edge, "data", key=kid)
                d.text = val
    return _pretty_xml(root)


def _pretty_xml(element: ET.Element) -> str:
    rough = ET.tostring(element, encoding="unicode")
    return minidom.parseString(rough).toprettyxml(indent="  ")


def _spice_node_name(comp_ref: str, pin: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_]", "_", f"{comp_ref}_{pin}")
    if safe[0].isdigit():
        safe = "n_" + safe
    return safe


def to_spice(std: StandardNetlist) -> str:
    """SPICE-style connectivity netlist (not electrically simulable).

    Each net becomes a comment block and a 0-ohm resistor (R*) linking its
    terminals. This preserves connectivity for parsers without implying real
    component values.
    """
    lines = [
        "* wd-netlist connectivity export",
        "* NOT electrically simulable — 0-ohm resistors denote shared nets only",
    ]
    if std.source:
        lines.append(f"* source: {std.source}")
    lines.append("")
    r_count = 0
    for net in std.nets:
        if len(net.terminals) < 2:
            continue
        wire_note = f" wire={net.wire}" if net.wire else ""
        lines.append(f"* net {net.id} ({net.name}){wire_note}")
        nodes = [_spice_node_name(c, p) for c, p in net.terminals]
        hub = nodes[0]
        for leaf in nodes[1:]:
            r_count += 1
            lines.append(f"R{net.id}_{r_count} {hub} {leaf} 0")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _kicad_escape(s: str) -> str:
    return s.replace('"', '\\"')


def to_kicad(std: StandardNetlist) -> str:
    """KiCad netlist (S-expression subset): components + nets/nodes."""
    lines = ["(export (version D)", "  (components"]
    for comp in std.components:
        val = comp.kind if comp.kind != "pseudo" else "?"
        lines.append(f'    (comp (ref "{_kicad_escape(comp.ref)}")'
                     f' (value "{_kicad_escape(val)}"))')
    lines.append("  )")
    lines.append("  (nets")
    for net in std.nets:
        if len(net.terminals) < 2:
            continue
        lines.append(f'    (net (code {net.id}) (name "{_kicad_escape(net.name)}")')
        for comp_ref, pin in net.terminals:
            lines.append(f'      (node (ref "{_kicad_escape(comp_ref)}")'
                         f' (pin "{_kicad_escape(pin)}"))')
        lines.append("    )")
    lines.append("  )")
    lines.append(")")
    return "\n".join(lines) + "\n"


def _edif_name(s: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_]", "_", s)
    if not safe or safe[0].isdigit():
        safe = "n_" + safe
    return safe


def to_edif(std: StandardNetlist) -> str:
    """Minimal EDIF 2 0 0 netlist: instances + nets with portRef joins."""
    design = _edif_name(std.source or "wd_netlist")
    parts: list[str] = [
        f'(edif {design}',
        '  (edifversion 2 0 0)',
        '  (edifLevel 0)',
        '  (technology (number "") )',
        '  (design ' + design,
        '    (cellType GENERIC)',
        '    (view netlist_view',
        '      (viewType NETLIST)',
        '      (interface)',
        '      (contents',
    ]
    seen_cells: set[str] = set()
    for comp in std.components:
        cell = _edif_name(comp.ref)
        if cell not in seen_cells:
            seen_cells.add(cell)
            parts.append(f'        (cell {cell}')
            parts.append('          (view netlist_view')
            parts.append('            (viewType NETLIST)')
            parts.append('            (interface')
            for pin in comp.pins:
                parts.append(f'              (port { _edif_name(pin.number)} )')
            parts.append('            )')
            parts.append('          )')
            parts.append('        )')
        parts.append(f'        (instance (rename {cell}_I "{comp.ref}") {cell})')

    for net in std.nets:
        if len(net.terminals) < 2:
            continue
        nname = _edif_name(net.name)
        parts.append(f'        (net {nname}')
        parts.append('          (joined')
        for comp_ref, pin in net.terminals:
            cell = _edif_name(comp_ref)
            parts.append('            (portRef')
            parts.append(f'              (instance (member {cell}_I {cell}))')
            parts.append(f'              (port { _edif_name(pin)} )')
            parts.append('            )')
        parts.append('          )')
        parts.append('        )')

    parts.extend([
        '      )',
        '    )',
        '  )',
        ')',
    ])
    return "\n".join(parts) + "\n"


def to_kbl(std: StandardNetlist) -> str:
    """KBL subset (prostep iViP cable-harness XML).

    Exports connectors/cavities and connection/wire elements. This is a pragmatic
    subset, not a full KBL 2.x validation-ready document.
    """
    root = ET.Element("KBL_container", attrib={
        "xmlns": "http://www.prostep.org/Car_electric_container/KBL2.3/KBLSchema",
        "xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
    })
    harness = ET.SubElement(root, "Harness", id="H1")
    ET.SubElement(harness, "Description").text = std.source or "wd-netlist export"

    conn_ids: dict[str, str] = {}
    for comp in std.components:
        if comp.kind == "pseudo":
            continue
        cid = f"CONN_{_edif_name(comp.ref)}"
        conn_ids[comp.ref] = cid
        conn = ET.SubElement(harness, "Connector", id=cid)
        ET.SubElement(conn, "Part_number").text = comp.ref
        ET.SubElement(conn, "Type").text = comp.kind
        for pin in comp.pins:
            cav = ET.SubElement(conn, "Cavity", id=f"{cid}_{_edif_name(pin.number)}")
            ET.SubElement(cav, "Cavity_number").text = pin.number

    for net in std.nets:
        if len(net.terminals) < 2:
            continue
        wire_el = ET.SubElement(harness, "Wire", id=f"W_{net.id}")
        ET.SubElement(wire_el, "Wire_number").text = str(net.id)
        if net.wire:
            ET.SubElement(wire_el, "Wire_type").text = net.wire
        if net.signal:
            ET.SubElement(wire_el, "Signal").text = net.signal
        for comp_ref, pin in net.terminals[:2]:
            if comp_ref not in conn_ids:
                continue
            end = ET.SubElement(wire_el, "Connection")
            ET.SubElement(end, "Connector_id").text = conn_ids[comp_ref]
            ET.SubElement(end, "Cavity_number").text = pin

    return _pretty_xml(root)


def to_vec(std: StandardNetlist) -> str:
    """VEC subset (prostep iViP vector harness exchange XML).

    Maps components to Vec_connector and nets to Vec_connection entries.
    """
    root = ET.Element("Vec_content", attrib={
        "xmlns": "http://www.prostep.org/ecad-if/2013/vec",
    })
    meta = ET.SubElement(root, "Document")
    ET.SubElement(meta, "Document_type").text = "wiring_diagram_netlist"
    if std.source:
        ET.SubElement(meta, "Document_number").text = std.source

    connectors = ET.SubElement(root, "Connectors")
    for comp in std.components:
        if comp.kind == "pseudo":
            continue
        conn = ET.SubElement(connectors, "Connector", id=comp.ref)
        ET.SubElement(conn, "Component_type").text = comp.kind
        cavities = ET.SubElement(conn, "Cavities")
        for pin in comp.pins:
            cav = ET.SubElement(cavities, "Cavity", id=f"{comp.ref}.{pin.number}")
            ET.SubElement(cav, "Cavity_number").text = pin.number

    connections = ET.SubElement(root, "Connections")
    for net in std.nets:
        if len(net.terminals) < 2:
            continue
        conn = ET.SubElement(connections, "Connection", id=f"net_{net.id}")
        ET.SubElement(conn, "Signal_name").text = net.signal or net.name
        if net.wire:
            ET.SubElement(conn, "Wire_specification").text = net.wire
        ends = ET.SubElement(conn, "Endpoints")
        for comp_ref, pin in net.terminals:
            ep = ET.SubElement(ends, "Endpoint")
            ET.SubElement(ep, "Connector_id").text = comp_ref
            ET.SubElement(ep, "Cavity_number").text = pin

    return _pretty_xml(root)


def to_dot(std: StandardNetlist) -> str:
    """Graphviz DOT export at component level (one node per component)."""
    from .subgraph import to_dot as _to_dot
    return _to_dot(std)


SERIALIZERS = {
    "wirelist": to_wirelist_csv,
    "graphml": to_graphml,
    "jsongraph": to_json_graph,
    "dot": to_dot,
    "spice": to_spice,
    "kicad": to_kicad,
    "edif": to_edif,
    "kbl": to_kbl,
    "vec": to_vec,
}


def parse_std_formats(spec: str) -> list[str]:
    """Parse a comma-separated --std spec ('all' or individual format names)."""
    if spec.strip().lower() == "all":
        return list(STANDARD_FORMATS)
    names = [s.strip().lower() for s in spec.split(",") if s.strip()]
    unknown = [n for n in names if n not in STANDARD_FORMATS]
    if unknown:
        raise ValueError(f"Unknown --std format(s): {', '.join(unknown)}. "
                         f"Choose from: {', '.join(STANDARD_FORMATS)}, all")
    return names


def write_standard_exports(std: StandardNetlist, out_dir: str,
                           formats: list[str]) -> list[tuple[str, str]]:
    """Write selected standard-format files under ``out_dir``.

    Returns ``[(format, path), ...]`` for each file written.
    """
    import os
    os.makedirs(out_dir, exist_ok=True)
    written: list[tuple[str, str]] = []
    for fmt in formats:
        serializer = SERIALIZERS[fmt]
        ext = FORMAT_EXTENSIONS[fmt]
        path = os.path.join(out_dir, f"netlist.{ext}")
        content = serializer(std)
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(content)
        written.append((fmt, path))
    return written
