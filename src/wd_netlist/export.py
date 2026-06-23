"""Normalize a reconstructed netlist into an LLM-friendly JSON structure.

The raw netlist groups geometry into nets with a flat list of nearby text
labels. For downstream reasoning we want those labels classified: which are
connector pin numbers, which are wire color/gauge codes, which are connector
references or part numbers. This module is pure (no PyMuPDF) so it is testable.

Each labeled, non-decoration net becomes one node of a connectivity graph. True
pin-to-pin *edges* require the terminal/pin model (roadmap #3) and are left for a
later step; this export already separates the signal-bearing labels so that model
has clean inputs.
"""
from __future__ import annotations

import re
from collections import defaultdict

from .geometry import SpatialGrid, dist_sq, point_segment, snap
from .models import Netlist, Segment, Word

EXPORT_FORMAT_VERSION = 1
DEFAULT_CONNECTOR_MAX_DIST = 220.0  # pt: a pin belongs to a connector within this
_SEG_INDEX_CELL = 16.0  # pt: grid cell for indexing segment bodies (wire labels)

# Multi-letter connector designator prefixes that the PDF text layer commonly
# emits as a token *separate* from their number ("CN" + "8"). Single-letter
# designators (X1, J1) arrive as one token and are handled by _CONNECTOR_RE.
CONNECTOR_PREFIXES = {"CN", "CON", "PL", "SK", "TB", "JP", "XS", "XP", "XT", "RL"}
SPLIT_DESIGNATOR_GAP = 9.0    # pt: max centre distance between prefix and number
SPLIT_DESIGNATOR_ALIGN = 3.0  # pt: number must sit axis-aligned (above/beside)
_SPLIT_NUM_RE = re.compile(r"^\d{1,3}$")

# Common wire colour abbreviations seen on these schematics.
WIRE_COLORS = {
    "BK", "WH", "BL", "RD", "GR", "GY", "PU", "OR", "BR", "PK", "YE",
    "VT", "GN", "SB", "AM", "TQ", "PG", "BU", "GD", "SR",
}
# Vendor / boilerplate tokens that are not signals (matched case-insensitively,
# trailing ':' stripped, e.g. "TE:", "MOLEX:", "Sanz").
VENDOR_TOKENS = {"TE", "PN", "SANZ", "MAXWELL", "MADE", "BRAZIL", "IN",
                 "MOLEX", "AMP", "DEUTSCH", "DELPHI", "APTIV", "DIN", "ISO",
                 "TYCO", "BOSCH", "YAZAKI", "JST", "FCI", "HIRSCHMANN"}
# Named signal keywords. A token matches when it equals one of these or is the
# keyword followed by a non-letter (so "CAN1-L"/"SIGNAL+" match but "ACCORDING"
# does not — a plain prefix match wrongly swept up English prose like that).
SIGNAL_KEYWORDS = ("GND", "CAN", "SIGNAL", "VCC", "VBAT", "SRV", "ACC", "IGN")
# Drawing title-block / legal boilerplate and English function words. The
# "all-caps alphabetic token >= 3 chars -> signal" fallback otherwise classifies
# disclaimer prose ("THE INFORMATION ... SHALL NOT BE DISCLOSED ... UNLESS
# OTHERWISE SPECIFIED ALL DIMENSIONS ARE ...") as named signals, polluting the
# export. These are demoted to ``other`` (matched case-insensitively).
STOPWORDS = {
    # function words / common prose
    "THE", "AND", "ARE", "FOR", "NOT", "ALL", "WITH", "WITHOUT", "THIS", "THAT",
    "FROM", "WAS", "HAS", "HAVE", "WILL", "SHALL", "MUST", "MAY",
    "BEEN", "BE", "IS", "OF", "ON", "IN", "TO", "AT", "AS", "BY", "IF", "IT",
    "OR", "AN", "NO", "DO", "SO", "THAN", "THEN", "MORE", "ANY", "EACH", "PER",
    "USE", "USED", "ONLY", "SAME", "SUCH", "WHOLE", "PART", "UNLESS",
    "OTHERWISE", "ACCORDING",
    # title-block / drawing metadata
    "DIMENSION", "DIMENSIONS", "TOLERANCE", "TOLERANCES", "SPECIFIED",
    "SHOWN", "IMPERIAL", "METRIC", "SCALE", "SHEET", "SIZE", "DATE", "NAME",
    "TITLE", "REV", "REVISION", "DWG", "DRAWING", "DRAWN", "CHECKED", "APPROVED",
    "MATERIAL", "FINISH", "PROJECTION", "ANGLE", "THIRD", "FILE", "SUPPLIER",
    "CORPORATION", "COMPANY", "PROPERTY", "CONFIDENTIAL", "REPRODUCED",
    "PERMISSION", "WRITTEN", "RIGHTS", "RESERVED", "COPYRIGHT", "INFORMATION",
    "NOTE", "NOTES", "DISCLOSED", "DISTRIBUTED", "DOCUMENT",
    # revision-table / legal block prose
    "PROPRIETARY", "AUTHORIZATION", "APPROVAL", "CONTAINED", "THEREIN",
    "CONVERSIONS", "COMMODITY", "REFERENCE", "REFERRING", "INITIAL",
    "DESCRIPTION", "RECORD", "RELEASE", "REVISE", "REVISED", "PRINT",
    "SPACING", "SURFACES", "PROVIDING", "APPLICATION", "ADDED", "FIRST",
    "NEXT", "OLD", "SYM",
}

# color-gauge, incl. two-tone, e.g. BK-2,5  RD-0,5  (YE-2,5)  YE/WH-0,5
_WIRE_RE = re.compile(r"^\(?[A-Z]{2,3}(?:/[A-Z]{2,3})?-\d+(?:[.,]\d+)?\)?$")
# relay/connector pin, e.g. 1 .. 99, 87a. Capped at two digits: real connector
# pins here top out at ~36 (and even large connectors stay < 100), whereas every
# observed 3-digit token (120, 208, 315, 747, 761) was a dimension / code /
# part-number fragment, not a pin — admitting them only polluted the terminals
# and the per-connector vision index.
_PIN_RE = re.compile(r"^\d{1,2}[a-z]?$")
# connector designator, e.g. X1 X16 A1 C10 J1 X12'  B2'  RL5  P1
_CONNECTOR_RE = re.compile(r"^[A-Z]{1,2}\d{1,3}['’]?$")
# housing/part type, e.g. HSG24W
_HOUSING_RE = re.compile(r"^HSG\d+[A-Z]?$")
# part number, e.g. 183025-1  1318917-1  8-968970-2  KJ0044225  0430300001
_PARTNUM_RE = re.compile(r"^[A-Z]{0,3}\d[\dA-Z]{3,}(?:-\d+)?$")
# power rail / voltage — requires a sign or a trailing V so bare pin numbers
# (1, 13) are NOT swallowed, e.g. +15  -12  5V  +5V  24V
_RAIL_RE = re.compile(r"^(?:[+-]\d+(?:[.,]\d+)?V?|\d+(?:[.,]\d+)?V)$")
# fuse/current rating, e.g. 20A  3A  25A (uppercase A; lowercase '87a' is a pin)
_RATING_RE = re.compile(r"^\d+(?:[.,]\d+)?A$")
# short polarity signal, e.g. B+  B-  D+  D-
_POLARITY_RE = re.compile(r"^[A-Z]{1,3}\d?[+-]$")


def _keyword_match(up: str, keyword: str) -> bool:
    """True when ``up`` is ``keyword`` or ``keyword`` followed by a non-letter.

    So "CAN1-L", "SIGNAL+", "SRV.5V" match their keyword but English prose like
    "ACCORDING" (which merely starts with "ACC") does not."""
    if not up.startswith(keyword):
        return False
    rest = up[len(keyword):]
    return rest == "" or not rest[0].isalpha()


def classify_label(text: str) -> str:
    """Classify one label into a signal category.

    Returns one of: ``wire`` (colour+gauge), ``color`` (bare colour), ``signal``
    (power rail / named signal), ``rating`` (fuse/current), ``pin``, ``connector``
    (designator like X16), ``partnum`` (housing or part number), ``vendor``
    (boilerplate), ``other``.
    """
    t = text.strip()
    if not t:
        return "other"
    up = t.upper()
    if _WIRE_RE.match(up):
        return "wire"
    # A bare colour code that is also a common English word (only "OR" today)
    # is far more often title-block prose than an orange wire on these diagrams,
    # so the stopword reading wins for the ambiguous set. Colour+gauge ("OR-1,0")
    # still matches _WIRE_RE above and is unaffected.
    if up in WIRE_COLORS and up.rstrip(":") not in STOPWORDS:
        return "color"
    if up.rstrip(":") in VENDOR_TOKENS:
        return "vendor"
    if _RATING_RE.match(t):
        return "rating"
    if t in ("+", "-"):
        return "other"
    if up.rstrip(":") in STOPWORDS:
        return "other"
    if (_POLARITY_RE.match(up) or _RAIL_RE.match(up)
            or any(_keyword_match(up, k) for k in SIGNAL_KEYWORDS)):
        return "signal"
    if _HOUSING_RE.match(up):
        return "partnum"
    if _PIN_RE.match(t):
        return "pin"
    if _CONNECTOR_RE.match(up):
        return "connector"
    if _PARTNUM_RE.match(up) and any(c.isdigit() for c in t):
        return "partnum"
    # an all-uppercase alphabetic token of length >= 3 is a function/signal name
    # (TMP, HEAT, CLUTCH, PUMP, DIAGN, COMPR); lowercase note words stay 'other'
    if len(t) >= 3 and t.isupper() and t.isalpha():
        return "signal"
    return "other"


def classify_labels(labels: list[str]) -> dict:
    """Group a net's labels by category, preserving order and de-duplicating."""
    buckets: dict[str, list[str]] = {
        "wires": [], "colors": [], "signals": [], "ratings": [], "pins": [],
        "connectors": [], "partnums": [], "vendor": [], "other": [],
    }
    key = {"wire": "wires", "color": "colors", "signal": "signals",
           "rating": "ratings", "pin": "pins", "connector": "connectors",
           "partnum": "partnums", "vendor": "vendor", "other": "other"}
    seen: dict[str, set] = {k: set() for k in buckets}
    for lab in labels:
        bucket = key[classify_label(lab)]
        if lab not in seen[bucket]:
            seen[bucket].add(lab)
            buckets[bucket].append(lab)
    return buckets


def merge_split_designators(words: list[Word],
                            prefixes: set[str] = CONNECTOR_PREFIXES,
                            max_gap: float = SPLIT_DESIGNATOR_GAP,
                            align_tol: float = SPLIT_DESIGNATOR_ALIGN
                            ) -> list[Word]:
    """Fuse a split connector designator (``"CN"`` + ``"8"``) into one token
    (``"CN8"``) so it classifies as a ``connector`` instead of ``other`` + ``pin``.

    Wiring diagrams routinely place the connector label as the designator prefix
    and its number in two separate text tokens (vertically stacked or side by
    side). Left split, the prefix ("CN") is unclassifiable and the number ("8")
    looks like a pin, so the connector is never attributed and its wires emit no
    connection. This pairs each prefix token in ``prefixes`` with the *nearest*
    short numeric token within ``max_gap`` that sits axis-aligned to it (within
    ``align_tol`` on one axis), greedily by distance so each token is used once.

    Returns a new word list with each matched pair replaced by one :class:`Word`
    spanning both bboxes; unmatched words pass through unchanged. Pure and
    idempotent (an already-joined "CN8" token has no bare "CN" to pair).
    """
    nums = [i for i, w in enumerate(words) if _SPLIT_NUM_RE.match(w.text)]
    prefs = [i for i, w in enumerate(words) if w.text.upper() in prefixes]
    if not nums or not prefs:
        return list(words)

    gap_sq = max_gap * max_gap
    candidates: list[tuple[float, int, int]] = []
    for pi in prefs:
        pc = words[pi].center
        for ni in nums:
            nc = words[ni].center
            dx, dy = nc[0] - pc[0], nc[1] - pc[1]
            if (dx * dx + dy * dy) > gap_sq:
                continue
            if abs(dx) > align_tol and abs(dy) > align_tol:
                continue  # diagonal -> not a stacked/inline designator
            candidates.append((dx * dx + dy * dy, pi, ni))

    candidates.sort()
    used_p: set[int] = set()
    used_n: set[int] = set()
    merged: dict[int, Word] = {}
    consumed: set[int] = set()
    for _, pi, ni in candidates:
        if pi in used_p or ni in used_n:
            continue
        used_p.add(pi)
        used_n.add(ni)
        p, n = words[pi], words[ni]
        merged[pi] = Word(text=p.text + n.text,
                          x0=min(p.x0, n.x0), y0=min(p.y0, n.y0),
                          x1=max(p.x1, n.x1), y1=max(p.y1, n.y1))
        consumed.add(ni)

    return [merged.get(i, w) for i, w in enumerate(words) if i not in consumed]


def attribute_terminals(netlist: Netlist, words: list[Word],
                        label_tol: float = 10.0,
                        connector_max_dist: float = DEFAULT_CONNECTOR_MAX_DIST,
                        segments: list[Segment] | None = None,
                        snap_tol: float = 1.5,
                        wire_tol: float = 15.0
                        ) -> tuple[list[dict], dict[int, str | None],
                                   dict[int, list[tuple[int, float]]], list[Word]]:
    """Attribute pin labels to connectors and nets.

    Returns ``(terminals, wire_by_net, net_terms, merged_words)`` where each
    terminal is ``{connector, pin, pos, net?}``, ``wire_by_net`` maps net id to
    wire colour/gauge, and ``net_terms`` maps net id to ``(terminal_idx, dist)``
    pairs (used to pick one pin per connector).
    """
    words = merge_split_designators(words)
    connectors = [(w.text, w.center) for w in words
                  if classify_label(w.text) == "connector"]
    pins = [(w.text, w.center) for w in words if classify_label(w.text) == "pin"]

    terminals: list[dict] = []
    for ptext, ppos in pins:
        best, best_d = None, connector_max_dist * connector_max_dist
        for ctext, cpos in connectors:
            d = dist_sq(ppos, cpos)
            if d < best_d:
                best_d, best = d, ctext
        terminals.append({"connector": best, "pin": ptext,
                          "pos": [round(ppos[0], 2), round(ppos[1], 2)]})

    grid = SpatialGrid(cell=label_tol)
    for net in netlist.nets:
        for node in net.nodes:
            grid.add(node, net.id)
    net_by_id = {n.id: n for n in netlist.nets}
    net_terms: dict = defaultdict(list)
    for i, t in enumerate(terminals):
        pos = tuple(t["pos"])
        nid = grid.nearest_within(pos, label_tol)
        if nid is not None:
            t["net"] = nid
            d = min((dist_sq(pos, node) for node in net_by_id[nid].nodes),
                    default=0.0)
            net_terms[nid].append((i, d))

    wire_words = [(w.text, w.center) for w in words
                  if classify_label(w.text) == "wire"]
    wire_by_net = _wire_by_net(netlist, segments, wire_words, snap_tol, wire_tol)
    return terminals, wire_by_net, dict(net_terms), words


def build_terminal_graph(netlist: Netlist, words: list[Word],
                         label_tol: float = 10.0,
                         connector_max_dist: float = DEFAULT_CONNECTOR_MAX_DIST,
                         segments: list[Segment] | None = None,
                         snap_tol: float = 1.5,
                         wire_tol: float = 15.0
                         ) -> tuple[list[dict], list[dict]]:
    """Build connector-pin terminals and the wire edges between them (roadmap #3).

    A *terminal* is a pin attributed to a connector (the nearest connector
    designator within ``connector_max_dist``). A terminal sits on the net whose
    node is nearest the pin label (within ``label_tol``). A net touching two or
    more terminals yields edges ``A.P — wire — B.Q`` annotated with the net's wire
    colour/gauge. Needs ``words`` (with positions); the flat ``netlist`` alone has
    lost them.

    Returns ``(terminals, edges)``.
    """
    terminals, wire_by_net, net_terms, words = attribute_terminals(
        netlist, words, label_tol=label_tol,
        connector_max_dist=connector_max_dist,
        segments=segments, snap_tol=snap_tol, wire_tol=wire_tol)
    net_by_id = {n.id: n for n in netlist.nets}
    wire_words = [(w.text, w.center) for w in words
                  if classify_label(w.text) == "wire"]

    # A net is one connection joining a *set* of terminals (a hyperedge); emitting
    # all pairwise edges would explode as n² and misrepresent a multi-pin net.
    connections: list[dict] = []
    for nid, items in net_terms.items():
        kept = _one_pin_per_connector(items, terminals)
        # Only name terminals attributed to a real connector. Pins with no
        # connector ("?") otherwise form spurious n-way cliques (a net grazing
        # many unattributed pin labels), polluting the edge list with noise that
        # names nothing useful.
        names = sorted({_terminal_name(terminals[i]) for i in kept
                        if terminals[i]["connector"] is not None})
        if len(names) < 2:
            continue
        wire = wire_by_net.get(nid) or _net_wire(net_by_id[nid], wire_words)
        connections.append({"net": nid, "wire": wire, "terminals": names})
    connections.sort(key=lambda c: len(c["terminals"]), reverse=True)
    return terminals, connections


def _one_pin_per_connector(items: list, terminals: list[dict]) -> list[int]:
    """From (terminal_idx, dist) pairs of one net, keep the single closest pin per
    connector. A wire normally lands on one pin of a given connector; a net that
    grazes several pin labels of the same connector would otherwise emit a
    spurious clique. Terminals with no connector are all kept."""
    best: dict = {}
    loose: list[int] = []
    for i, d in items:
        conn = terminals[i]["connector"]
        if conn is None:
            loose.append(i)
        elif conn not in best or d < best[conn][1]:
            best[conn] = (i, d)
    return [i for i, _ in best.values()] + loose


def _wire_by_net(netlist, segments, wire_words, snap_tol, wire_tol) -> dict:
    """Map net id -> wire colour by which net's segment a wire label lies on.

    Wire labels sit along the wire body (not at endpoint nodes), so node-based
    label association misses them. Here each wire word is matched to the nearest
    segment within ``wire_tol`` and attributed to that segment's net.
    """
    if not segments or not wire_words:
        return {}
    node_to_net: dict = {}
    for net in netlist.nets:
        for node in net.nodes:
            node_to_net[node] = net.id

    cell = _SEG_INDEX_CELL
    buckets: dict = defaultdict(list)
    for i, s in enumerate(segments):
        x0, x1 = sorted((s.p1[0], s.p2[0]))
        y0, y1 = sorted((s.p1[1], s.p2[1]))
        for cx in range(int(x0 // cell), int(x1 // cell) + 1):
            for cy in range(int(y0 // cell), int(y1 // cell) + 1):
                buckets[(cx, cy)].append(i)

    out: dict = {}
    tol_sq = wire_tol * wire_tol
    for text, pos in wire_words:
        cx, cy = int(pos[0] // cell), int(pos[1] // cell)
        best_i, best_d = None, tol_sq
        for gx in (cx - 1, cx, cx + 1):
            for gy in (cy - 1, cy, cy + 1):
                for i in buckets.get((gx, gy), ()):
                    d_sq, _ = point_segment(pos, segments[i].p1, segments[i].p2)
                    if d_sq < best_d:
                        best_d, best_i = d_sq, i
        if best_i is None:
            continue
        s = segments[best_i]
        nid = node_to_net.get(snap(s.p1, snap_tol)) or node_to_net.get(snap(s.p2, snap_tol))
        if nid is not None and nid not in out:
            out[nid] = text
    return out


def _net_wire(net, wire_words, margin: float = 12.0) -> str | None:
    """Wire colour/gauge of a net: a label already attached to it, else a wire
    word lying within the net's bbox (wire labels sit mid-segment, not at the
    endpoint nodes, so they often miss the node-based label association)."""
    attached = classify_labels(net.labels)["wires"]
    if attached:
        return attached[0]
    box = net.bbox
    if box is None:
        return None
    x0, y0, x1, y1 = box
    for text, (px, py) in wire_words:
        if x0 - margin <= px <= x1 + margin and y0 - margin <= py <= y1 + margin:
            return text
    return None


def _terminal_name(t: dict) -> str:
    conn = t["connector"] or "?"
    return f"{conn}.{t['pin']}"


def _safe_name(name: str) -> str:
    """Filesystem-safe slug for a connector designator (X12' -> X12_)."""
    return re.sub(r"[^A-Za-z0-9._-]", "_", name)


# A relay's coil terminals are numbered 85/86 (DIN 72552); their co-occurrence on
# one component is a distinctive, text-reliable relay signature (30/87/87a are the
# switched contacts but appear alone too often to key on).
RELAY_COIL_PINS = {"85", "86"}
_FUSE_DESIGNATOR_RE = re.compile(r"^F\d")


def infer_component_type(connector: str | None, pins: list[str]) -> str:
    """Classify a connector as ``relay``, ``fuse`` or ``connector`` from cheap,
    text-reliable signals: the DIN-72552 relay coil pins (85 & 86) and the ``F``
    fuse designator prefix. Vision (#5) refines the rest from the symbol."""
    if RELAY_COIL_PINS <= set(pins):
        return "relay"
    if connector and _FUSE_DESIGNATOR_RE.match(connector.upper()):
        return "fuse"
    return "connector"


def connector_label_points(words: list[Word],
                           connector_max_dist: float = DEFAULT_CONNECTOR_MAX_DIST
                           ) -> dict:
    """Attribute each signal / wire / colour word to its nearest connector
    designator and return ``{connector: [label centres]}``.

    Used to widen the per-connector vision crop so it frames the *annotations*
    (signal names, wire colours) sitting around the connector, not just the pin
    row — the text an LLM needs to resolve pin→signal. Pure (no PyMuPDF)."""
    words = merge_split_designators(words)
    connectors = [(w.text, w.center) for w in words
                  if classify_label(w.text) == "connector"]
    if not connectors:
        return {}
    max_sq = connector_max_dist * connector_max_dist
    out: dict = defaultdict(list)
    for w in words:
        if classify_label(w.text) not in ("signal", "wire", "color"):
            continue
        pos = w.center
        best, best_d = None, max_sq
        for ctext, cpos in connectors:
            d = dist_sq(pos, cpos)
            if d < best_d:
                best_d, best = d, ctext
        if best is not None:
            out[best].append(pos)
    return out


def build_vision_index(terminals: list[dict], connections: list[dict],
                       margin: float = 14.0,
                       extra_points: dict | None = None) -> list[dict]:
    """Index connectors to image-crop regions for the hybrid-vision step (#5).

    Groups terminals by connector, computes a crop bbox over that connector's pin
    positions (expanded by ``margin``), and links the connections that touch it.
    ``extra_points`` (connector name -> extra label centres, e.g. from
    :func:`connector_label_points`) widens the bbox to also frame the signal/wire
    annotations near the connector, so the crop shows the text an LLM needs and
    not just the pin row. Pure (no PyMuPDF) so the bbox/index logic is testable;
    the CLI renders one PNG per entry via ``render_page(clip=bbox)``. An LLM can
    then read each crop to resolve what the geometry can't: component type from
    its symbol, the colour of unlabeled wires, free annotations.
    """
    by_conn: dict = defaultdict(list)
    for t in terminals:
        if t.get("connector"):
            by_conn[t["connector"]].append(t)

    index: list[dict] = []
    for name, ts in sorted(by_conn.items()):
        xs = [t["pos"][0] for t in ts]
        ys = [t["pos"][1] for t in ts]
        for px, py in (extra_points or {}).get(name, ()):
            xs.append(px)
            ys.append(py)
        bbox = [round(min(xs) - margin, 2), round(min(ys) - margin, 2),
                round(max(xs) + margin, 2), round(max(ys) + margin, 2)]
        pins = sorted({t["pin"] for t in ts})
        touching = [c for c in connections
                    if any(term.split(".", 1)[0] == name for term in c["terminals"])]
        index.append({
            "connector": name,
            "type": infer_component_type(name, pins),
            "crop": f"{_safe_name(name)}.png",
            "bbox": bbox,
            "pins": pins,
            "connections": touching,
        })
    return index


def build_normalized(netlist: Netlist, words: list[Word] | None = None,
                     label_tol: float = 10.0,
                     segments: list[Segment] | None = None,
                     snap_tol: float = 1.5) -> dict:
    """Build the normalized, LLM-friendly netlist graph from a :class:`Netlist`.

    Nodes are the labeled, non-decoration nets with their labels classified.
    Pin-to-pin edges are deferred to the terminal/pin model (roadmap #3).
    """
    nodes = []
    for net in netlist.labeled_nets():
        cls = classify_labels(net.labels)
        rep = net.representative
        nodes.append({
            "id": net.id,
            "pos": [round(rep[0], 2), round(rep[1], 2)] if rep else None,
            "bbox": [round(v, 2) for v in net.bbox] if net.bbox else None,
            "node_count": net.node_count,
            "wires": cls["wires"],
            "colors": cls["colors"],
            "signals": cls["signals"],
            "ratings": cls["ratings"],
            "pins": cls["pins"],
            "connectors": cls["connectors"],
            "partnums": cls["partnums"],
            "vendor": cls["vendor"],
            "other": cls["other"],
        })
    nodes.sort(key=lambda n: n["node_count"], reverse=True)
    out = {
        "version": EXPORT_FORMAT_VERSION,
        "stats": netlist.stats(),
        "nodes": nodes,
    }
    if words is not None:
        terminals, connections = build_terminal_graph(
            netlist, words, label_tol=label_tol,
            segments=segments, snap_tol=snap_tol)
        out["terminals"] = terminals
        out["connections"] = connections
    else:
        out["connections_note"] = "pass words to build pin connections (roadmap #3)"
    return out


# --- Semantic resolution layer (hybrid vision #5) -------------------------------
# The geometry yields connections as bare terminals ("CN9.4"). A vision model reads
# each connector crop and returns a pin->signal map; this layer is the pure,
# testable glue that (a) builds the per-connector resolution prompt and (b) merges
# the returned map back into a *semantic* netlist whose edges carry signal names.

def build_resolution_prompt(entry: dict) -> str:
    """Build the per-connector instruction a vision model answers from its crop.

    ``entry`` is one :func:`build_vision_index` element. The model is asked for a
    ``{pin: signal}`` JSON map for exactly the geometric pins, so the answer slots
    straight into :func:`apply_resolution`. Pure (no model call)."""
    pins = ", ".join(entry.get("pins", []))
    kind = entry.get("type", "connector")
    return (
        f"This crop shows {kind} {entry['connector']} of a wiring diagram. "
        f"For each of its pins [{pins}], read the signal/function label printed "
        f"next to that pin (e.g. 'CAN L', 'GND', 'WATER VALVE (+) (-) A'). "
        f"Return a JSON object mapping pin number to signal name; use null when a "
        f"pin has no legible label. Report only these pins."
    )


def apply_resolution(normalized: dict, resolution: dict) -> dict:
    """Merge a vision ``resolution`` ({connector: {pin: signal}}) into the
    normalized netlist, producing a *semantic* netlist whose edges carry the
    resolved signal of each terminal and a derived net ``name``.

    A net's ``name`` is the signal shared by its terminals (the common case: a
    wire carries one signal end to end); if the resolved signals differ it lists
    the distinct ones, and is ``null`` when nothing resolved. Pure / testable."""
    def sig(conn: str, pin: str):
        return (resolution.get(conn) or {}).get(pin)

    edges: list[dict] = []
    for c in normalized.get("connections", []):
        terms = []
        for name in c["terminals"]:
            conn, _, pin = name.partition(".")
            terms.append({"connector": conn, "pin": pin, "signal": sig(conn, pin)})
        resolved = [t["signal"] for t in terms if t["signal"]]
        distinct = list(dict.fromkeys(resolved))  # order-preserving unique
        net_name = distinct[0] if len(distinct) == 1 else (
            " / ".join(distinct) if distinct else None)
        edges.append({"net": c["net"], "wire": c.get("wire"),
                      "name": net_name, "terminals": terms})

    resolved_pins = sum(len(v) for v in resolution.values())
    return {
        "version": EXPORT_FORMAT_VERSION,
        "stats": {**normalized.get("stats", {}),
                  "connectors_resolved": len(resolution),
                  "pins_resolved": resolved_pins,
                  "edges": len(edges),
                  "edges_named": sum(1 for e in edges if e["name"])},
        "edges": edges,
    }
